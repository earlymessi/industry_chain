"""At-least-once delivery with fenced leases. Consumers deduplicate event_id."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pymongo import ReturnDocument


def deliver_one(collection, handler, *, now=None, lease_seconds=30):
    now = now or datetime.now(timezone.utc)
    token = uuid4().hex
    event = collection.find_one_and_update(
        {"$or": [{"status": "pending", "next_attempt_at": {"$lte": now}},
                 {"status": "processing", "lease_until": {"$lte": now}}]},
        {"$set": {"status": "processing", "lease_token": token,
                  "lease_until": now + timedelta(seconds=lease_seconds)}, "$inc": {"attempts": 1}},
        sort=[("occurred_at", 1)], return_document=ReturnDocument.AFTER)
    if not event:
        return False
    fence = {"_id": event["_id"], "lease_token": token, "status": "processing"}
    try:
        handler(event)
    except Exception as exc:
        delay = min(300, 2 ** min(event["attempts"], 8))
        collection.update_one(fence, {"$set": {"status": "pending", "last_error_type": type(exc).__name__,
            "next_attempt_at": now + timedelta(seconds=delay)}, "$unset": {"lease_token": "", "lease_until": ""}})
    else:
        collection.update_one(fence, {"$set": {"status": "sent", "sent_at": datetime.now(timezone.utc)},
                                      "$unset": {"lease_token": "", "lease_until": "", "last_error_type": ""}})
    return True


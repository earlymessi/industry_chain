"""Idempotent outbox consumer and an ordered, dataset-scoped change feed."""
from datetime import datetime, timezone

from pymongo import ReturnDocument


def consume(foundation, event):
    db = foundation.db
    def transaction(session):
        key = {"consumer": "module_change_feed", "event_id": event["event_id"]}
        if db.df_consumed_events.find_one(key, session=session):
            return
        head = db.df_feed_heads.find_one_and_update({"_id": "active"}, {"$inc": {"sequence": 1}},
            upsert=True, return_document=ReturnDocument.AFTER, session=session)
        db.df_change_feed.insert_one({"_id": event["event_id"], "dataset_id": event["dataset_id"],
            "sequence": head["sequence"], "event_id": event["event_id"], "type": event["type"],
            "object_id": event["aggregate_id"], "occurred_at": event["occurred_at"],
            "published_at": datetime.now(timezone.utc)}, session=session)
        db.df_consumed_events.insert_one(key, session=session)
    with foundation.client.start_session() as session:
        session.with_transaction(transaction)

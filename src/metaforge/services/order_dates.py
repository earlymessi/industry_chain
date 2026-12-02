"""Absolute Beijing delivery windows; relative values are migration-only."""
from datetime import datetime, timedelta, timezone
from math import isfinite

BEIJING = timezone(timedelta(hours=8))


def absolute_date(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and ('T' in value or ' ' in value):
        try:
            parsed = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except ValueError:
            raise ValueError('交付时间必须为具体日期时间') from None
    else:
        raise ValueError('交付时间必须为具体日期时间，不再支持相对分钟数')
    return parsed.replace(tzinfo=BEIJING) if parsed.tzinfo is None else parsed.astimezone(BEIJING)


def delivery_window(start, end):
    start, end = absolute_date(start), absolute_date(end)
    if start > end:
        raise ValueError('交付开始时间不能晚于结束时间')
    return start.isoformat(timespec='minutes'), end.isoformat(timespec='minutes')


def migrate_window(order, origin):
    """Old stored numeric windows use hours, even when the old UI showed minutes."""
    start, end = order['order_time_start'], order['order_time_end']
    try:
        return delivery_window(start, end)
    except ValueError:
        if order.get('delivery_time_type') == 'datetime':
            raise
    values = [float(start), float(end)]
    if not all(isfinite(v) and v >= 0 for v in values):
        raise ValueError('旧交付窗口包含无效相对时间')
    origin = absolute_date(origin)
    return delivery_window(*(origin + timedelta(hours=v) for v in values))

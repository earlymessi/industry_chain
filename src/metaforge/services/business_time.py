"""Calendar metadata for native-hour algorithms behind the minute-based UI."""
from datetime import datetime, timezone, timedelta

BEIJING = timezone(timedelta(hours=8))

def plan_time_document(document):
    """BSON plan anchors are UTC even when decoded as naive datetimes."""
    result=dict(document)
    for field in ('time_origin_at','shared_origin_at'):
        value=result.get(field)
        if isinstance(value,datetime) and value.tzinfo is None:
            result[field]=value.replace(tzinfo=timezone.utc)
    return result

def default_plan_origin():
    return datetime.now(BEIJING).replace(hour=8,minute=0,second=0,microsecond=0).astimezone(timezone.utc)

def aware_origin(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('计划时间起点必须带时区')
    return value.astimezone(timezone.utc)

def hour_tick_label(value, origin):
    # Matplotlib can pass NumPy integer tick scalars rather than Python floats.
    return (aware_origin(origin)+timedelta(hours=float(value))).astimezone(BEIJING).strftime('%m-%d\n%H:%M')

def hour_range_label(values, origin):
    labels=[hour_tick_label(value,origin).split('\n') for value in values]
    if len({label[0] for label in labels})==1:
        return labels[0][0]+'\n'+'/'.join(label[1] for label in labels)
    return '\n'.join(' '.join(label) for label in labels)

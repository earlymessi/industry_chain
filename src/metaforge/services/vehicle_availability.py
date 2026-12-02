"""Vehicle release dates are saved in absolute business time."""
from metaforge.services.order_dates import absolute_date


def available_at(value):
    if value in (None, ''):
        return None
    return absolute_date(value).isoformat(timespec='seconds')


def available_hours(vehicle, origin):
    value = vehicle.get('available_at')
    if value in (None, ''):
        return 0.0
    return max(0.0, (absolute_date(value)-absolute_date(origin)).total_seconds()/3600)

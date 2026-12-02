"""Piecewise MES clock: slow the shared clock at physical motion windows."""


def clock_spans(until, speed, windows=()):
    edges = sorted({0.0, float(until), *(float(w[k]) for w in windows for k in ('start', 'end') if 0 < float(w[k]) < until)})
    for start, end in zip(edges, edges[1:]):
        rate = float(speed)
        for w in windows:
            if float(w['start']) < end and float(w['end']) > start:
                rate = min(rate, (float(w['end']) - float(w['start'])) * 3600 / float(w['seconds']))
        yield start, end, rate


def elapsed_for_time(sim_time, speed, windows=()):
    return sum((end - start) * 3600 / rate for start, end, rate in clock_spans(sim_time, speed, windows))


def time_for_elapsed(seconds, makespan, speed, windows=()):
    remaining = max(0, seconds)
    for start, end, rate in clock_spans(makespan, speed, windows):
        duration = (end - start) * 3600 / rate
        if remaining <= duration:
            return start + remaining * rate / 3600
        remaining -= duration
    return float(makespan)

"""Fetch all events matching a query by recursively bisecting the date range
to work around query_events' 100-result-per-call cap. OpenPanel's query_events
tool only accepts day-granularity startDate/endDate (no time-of-day), so the
finest window this can bisect down to is a single day. If a single day still
returns the 100-result cap, that day's results may be truncated — a warning
is printed and that day's capped results are used rather than looping forever.
"""
from datetime import timedelta

CAP = 100


async def fetch_all_events(fetch_fn, start, end):
    """
    fetch_fn(start: date, end: date) -> awaitable list[dict], each dict has an 'id' key.
    Returns a deduped list of event dicts covering [start, end] inclusive.
    """
    results = await fetch_fn(start, end)
    if len(results) < CAP:
        return results
    if start == end:
        print(
            f"WARNING: {start.isoformat()} returned {CAP} results (the API cap) "
            f"and cannot be split further (day-level granularity only) — "
            f"this day's data may be truncated."
        )
        return results

    total_days = (end - start).days
    mid = start + timedelta(days=total_days // 2)
    left = await fetch_all_events(fetch_fn, start, mid)
    right = await fetch_all_events(fetch_fn, mid + timedelta(days=1), end)

    merged = {}
    for event in left + right:
        merged[event["id"]] = event
    return list(merged.values())

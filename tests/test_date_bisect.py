from datetime import date, timedelta

import pytest

from date_bisect import fetch_all_events

CAP = 100


def _make_dataset(start, num_days, per_day):
    """One event per day, `per_day` events on each day, id = f'{day_offset}-{i}'."""
    dataset = []
    for day_offset in range(num_days):
        day = start + timedelta(days=day_offset)
        for i in range(per_day):
            dataset.append({"id": f"{day_offset}-{i}", "created_at": day.isoformat()})
    return dataset


def _fetch_fn_over(dataset):
    async def fetch_fn(window_start, window_end):
        matches = [
            e for e in dataset
            if window_start <= date.fromisoformat(e["created_at"]) <= window_end
        ]
        return matches[:CAP]
    return fetch_fn


@pytest.mark.asyncio
async def test_single_call_when_under_cap():
    dataset = _make_dataset(date(2026, 7, 1), num_days=3, per_day=5)
    fetch_fn = _fetch_fn_over(dataset)
    result = await fetch_all_events(fetch_fn, date(2026, 7, 1), date(2026, 7, 3))
    assert len(result) == 15


@pytest.mark.asyncio
async def test_bisects_when_total_exceeds_cap():
    # 10 days, 20 events/day = 200 total, well over the 100 cap for the full range,
    # but each individual day (20) is well under it.
    dataset = _make_dataset(date(2026, 7, 1), num_days=10, per_day=20)
    fetch_fn = _fetch_fn_over(dataset)
    result = await fetch_all_events(fetch_fn, date(2026, 7, 1), date(2026, 7, 10))
    assert len(result) == 200
    assert len({e["id"] for e in result}) == 200


@pytest.mark.asyncio
async def test_warns_and_returns_capped_when_single_day_exceeds_cap(capsys):
    dataset = _make_dataset(date(2026, 7, 1), num_days=1, per_day=150)
    fetch_fn = _fetch_fn_over(dataset)
    result = await fetch_all_events(fetch_fn, date(2026, 7, 1), date(2026, 7, 1))
    assert len(result) == CAP
    captured = capsys.readouterr()
    assert "WARNING" in captured.out


@pytest.mark.asyncio
async def test_dedupes_overlapping_windows():
    async def fetch_fn(window_start, window_end):
        # Always returns the same 100 ids regardless of window, to simulate
        # an API that doesn't respect the date filter — bisection must still
        # terminate and dedupe rather than double-counting.
        return [{"id": str(i)} for i in range(100)]

    result = await fetch_all_events(fetch_fn, date(2026, 7, 1), date(2026, 7, 4))
    assert len(result) == 100

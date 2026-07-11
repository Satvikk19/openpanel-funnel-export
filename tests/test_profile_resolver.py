import pytest

from profile_resolver import resolve_profiles


@pytest.mark.asyncio
async def test_dedupes_by_profile_id_and_fetches_once_each():
    events = [
        {"id": "e1", "profile_id": "p1"},
        {"id": "e2", "profile_id": "p1"},
        {"id": "e3", "profile_id": "p2"},
    ]
    fetch_calls = []

    async def get_profile_fn(profile_id):
        fetch_calls.append(profile_id)
        return {"id": profile_id, "properties": {}}

    profiles = await resolve_profiles(events, get_profile_fn, [])
    assert fetch_calls == ["p1", "p2"]
    assert [p["id"] for p in profiles] == ["p1", "p2"]


@pytest.mark.asyncio
async def test_filters_out_profiles_not_matching_profile_filters():
    events = [{"id": "e1", "profile_id": "p1"}, {"id": "e2", "profile_id": "p2"}]

    async def get_profile_fn(profile_id):
        year = "2026" if profile_id == "p1" else "2020"
        return {"id": profile_id, "properties": {"twelfthPassingOutYearVerbose": year}}

    profile_filters = [("twelfthPassingOutYearVerbose", ["2026", "2025"])]
    profiles = await resolve_profiles(events, get_profile_fn, profile_filters)
    assert [p["id"] for p in profiles] == ["p1"]


@pytest.mark.asyncio
async def test_empty_events_returns_empty_list():
    async def get_profile_fn(profile_id):
        raise AssertionError("should not be called")

    profiles = await resolve_profiles([], get_profile_fn, [])
    assert profiles == []

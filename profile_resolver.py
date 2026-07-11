"""Resolve unique profile IDs from a list of events, fetch each profile once,
and keep only those matching any profile-level step filters."""
from filter_mapper import profile_matches


async def resolve_profiles(events, get_profile_fn, profile_filters):
    """
    events: list[dict] with a 'profile_id' key (as returned by query_events).
    get_profile_fn(profile_id: str) -> awaitable dict — the 'profile' field
      of get_profile's response (has 'id', 'properties', etc.).
    profile_filters: list[tuple[str, list[str]]] from filter_mapper.build_query_variants.
    Returns list[dict] — one profile dict per unique matching profile_id, in
    first-seen order.
    """
    seen = set()
    matched = []
    for event in events:
        pid = event["profile_id"]
        if pid in seen:
            continue
        seen.add(pid)
        profile = await get_profile_fn(pid)
        if profile_matches(profile, profile_filters):
            matched.append(profile)
    return matched

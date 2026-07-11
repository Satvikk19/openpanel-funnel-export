"""Turn an OpenPanel funnel step's `event.filters` into (a) the query_events
property-filter variants needed to express OR'd values via multiple calls,
and (b) profile-level filters to check after fetching each profile."""
from itertools import product


def build_query_variants(filters):
    """
    filters: list of dicts like {"name": "properties.eventName", "operator": "is", "value": ["userCreation"]}
             or {"name": "profile.properties.twelfthPassingOutYearVerbose", "operator": "is", "value": ["2026", "2025"]}
    Returns (event_property_variants, profile_filters):
      event_property_variants: list[dict[str, str]] — cartesian product of all
        properties.* filters' values, one dict per combination, each value a
        single string suitable for query_events(properties=...). [{}] if there
        are no properties.* filters.
      profile_filters: list[tuple[str, list[str]]] — (profile property key,
        allowed values) pairs for profile.properties.* filters, checked via
        profile_matches() after fetching each profile.
    Raises ValueError for any filter with an operator other than "is", or a
    name that isn't prefixed "properties." or "profile.properties.".
    """
    event_filter_options = []
    profile_filters = []
    for f in filters:
        if f["operator"] != "is":
            raise ValueError(
                f"Unsupported filter operator {f['operator']!r} for {f['name']!r} — only 'is' is supported."
            )
        name = f["name"]
        values = f["value"]
        if name.startswith("properties."):
            key = name[len("properties."):]
            event_filter_options.append((key, values))
        elif name.startswith("profile.properties."):
            key = name[len("profile.properties."):]
            profile_filters.append((key, values))
        else:
            raise ValueError(f"Unrecognized filter name prefix: {name!r}")

    if not event_filter_options:
        return [{}], profile_filters

    keys = [key for key, _ in event_filter_options]
    value_lists = [values for _, values in event_filter_options]
    variants = [dict(zip(keys, combo)) for combo in product(*value_lists)]
    return variants, profile_filters


def profile_matches(profile, profile_filters):
    """profile: dict as returned by get_profile's 'profile' field (has a 'properties' dict).
    profile_filters: list[tuple[str, list[str]]] as returned by build_query_variants.
    Returns True if profile['properties'].get(key) is in allowed_values for every filter.
    """
    props = profile.get("properties", {})
    for key, allowed_values in profile_filters:
        if props.get(key) not in allowed_values:
            return False
    return True

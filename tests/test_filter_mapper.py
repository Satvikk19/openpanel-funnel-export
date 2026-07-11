import pytest

from filter_mapper import build_query_variants, profile_matches


def test_no_filters_returns_single_empty_variant():
    variants, profile_filters = build_query_variants([])
    assert variants == [{}]
    assert profile_filters == []


def test_single_value_event_property_filter():
    filters = [{"name": "properties.eventName", "operator": "is", "value": ["userCreation"]}]
    variants, profile_filters = build_query_variants(filters)
    assert variants == [{"eventName": "userCreation"}]
    assert profile_filters == []


def test_multi_value_event_property_filter_expands_to_variants():
    filters = [
        {"name": "properties.courseStructureSlug", "operator": "is",
         "value": ["btech-computer-science", "newton-coding-entrance-test"]},
    ]
    variants, profile_filters = build_query_variants(filters)
    assert len(variants) == 2
    assert {"courseStructureSlug": "btech-computer-science"} in variants
    assert {"courseStructureSlug": "newton-coding-entrance-test"} in variants


def test_multiple_event_filters_cartesian_product():
    filters = [
        {"name": "properties.eventName", "operator": "is", "value": ["courseUserMappingCreation"]},
        {"name": "properties.courseStructureSlug", "operator": "is", "value": ["a", "b"]},
    ]
    variants, _ = build_query_variants(filters)
    assert len(variants) == 2
    assert {"eventName": "courseUserMappingCreation", "courseStructureSlug": "a"} in variants
    assert {"eventName": "courseUserMappingCreation", "courseStructureSlug": "b"} in variants


def test_profile_property_filter_is_separated_out():
    filters = [
        {"name": "profile.properties.twelfthPassingOutYearVerbose", "operator": "is", "value": ["2026", "2025"]},
    ]
    variants, profile_filters = build_query_variants(filters)
    assert variants == [{}]
    assert profile_filters == [("twelfthPassingOutYearVerbose", ["2026", "2025"])]


def test_unsupported_operator_raises():
    filters = [{"name": "properties.eventName", "operator": "contains", "value": ["foo"]}]
    with pytest.raises(ValueError):
        build_query_variants(filters)


def test_unrecognized_name_prefix_raises():
    filters = [{"name": "somethingElse.foo", "operator": "is", "value": ["bar"]}]
    with pytest.raises(ValueError):
        build_query_variants(filters)


def test_profile_matches_all_filters_satisfied():
    profile = {"properties": {"twelfthPassingOutYearVerbose": "2026"}}
    assert profile_matches(profile, [("twelfthPassingOutYearVerbose", ["2026", "2025"])])


def test_profile_matches_fails_when_value_not_allowed():
    profile = {"properties": {"twelfthPassingOutYearVerbose": "2020"}}
    assert not profile_matches(profile, [("twelfthPassingOutYearVerbose", ["2026", "2025"])])


def test_profile_matches_no_filters_always_true():
    assert profile_matches({"properties": {}}, [])

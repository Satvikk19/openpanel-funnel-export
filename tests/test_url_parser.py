import pytest

from url_parser import parse_report_url


def test_parses_valid_report_url():
    url = "https://openpanel.example.com/newton-school/platform/reports/00000000-0000-0000-0000-000000000000"
    org_slug, project_id, report_id = parse_report_url(url)
    assert org_slug == "newton-school"
    assert project_id == "platform"
    assert report_id == "00000000-0000-0000-0000-000000000000"


def test_rejects_malformed_url():
    with pytest.raises(ValueError):
        parse_report_url("https://openpanel.example.com/newton-school/platform/dashboards/cpl")


def test_rejects_url_missing_report_id():
    with pytest.raises(ValueError):
        parse_report_url("https://openpanel.example.com/newton-school/platform/reports/")

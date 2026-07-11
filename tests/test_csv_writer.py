import csv

from csv_writer import write_profiles_csv


def test_writes_fixed_columns(tmp_path):
    profiles = [
        {
            "id": "p1",
            "email": "test.user@example.com",
            "properties": {"name": "Test User", "phone": "+10000000000", "city": "Delhi", "country": "IN"},
        }
    ]
    output_path = tmp_path / "out.csv"
    count = write_profiles_csv(profiles, output_path)
    assert count == 1

    with open(output_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["profile_id"] == "p1"
    assert rows[0]["name"] == "Test User"
    assert rows[0]["email"] == "test.user@example.com"
    assert rows[0]["phone"] == "+10000000000"
    assert rows[0]["city"] == "Delhi"
    assert rows[0]["country"] == "IN"


def test_falls_back_to_first_last_name_when_no_properties_name(tmp_path):
    profiles = [{"id": "p1", "first_name": "Jane", "last_name": "Doe", "email": "jane@example.com", "properties": {}}]
    output_path = tmp_path / "out.csv"
    write_profiles_csv(profiles, output_path)
    with open(output_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["name"] == "Jane Doe"


def test_dynamic_columns_union_across_profiles_with_blanks(tmp_path):
    profiles = [
        {"id": "p1", "email": "a@x.com", "properties": {"name": "A", "codingExperience": "beginner"}},
        {"id": "p2", "email": "b@x.com", "properties": {"name": "B", "jeeMainPercentile": "95"}},
    ]
    output_path = tmp_path / "out.csv"
    write_profiles_csv(profiles, output_path)
    with open(output_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert "codingExperience" in rows[0]
    assert "jeeMainPercentile" in rows[0]
    assert rows[0]["jeeMainPercentile"] == ""
    assert rows[1]["codingExperience"] == ""


def test_skips_dunder_and_dollar_prefixed_keys(tmp_path):
    profiles = [
        {
            "id": "p1",
            "email": "a@x.com",
            "properties": {"name": "A", "__deviceId": "abc123", "$email": "a@x.com", "username": "a_user"},
        }
    ]
    output_path = tmp_path / "out.csv"
    write_profiles_csv(profiles, output_path)
    with open(output_path, newline="", encoding="utf-8") as f:
        header = next(csv.reader(f))
    assert "__deviceId" not in header
    assert "$email" not in header
    assert "username" in header

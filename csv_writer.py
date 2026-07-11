"""Write a list of OpenPanel profile dicts to CSV with fixed contact columns
plus a dynamic union of every other property seen, so the export always
surfaces whatever custom fields exist rather than a hardcoded subset."""
import csv

FIXED_COLUMNS = ["profile_id", "name", "email", "phone", "city", "country"]
_SKIP_PREFIXES = ("__", "$")
_ALREADY_MAPPED = {"name", "email", "phone", "city", "country"}


def _row_for(profile):
    props = profile.get("properties", {})
    name = props.get("name") or f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
    email = profile.get("email") or props.get("email")
    row = {
        "profile_id": profile.get("id", ""),
        "name": name,
        "email": email or "",
        "phone": props.get("phone", ""),
        "city": props.get("city", ""),
        "country": props.get("country", ""),
    }
    for key, value in props.items():
        if key in _ALREADY_MAPPED or key.startswith(_SKIP_PREFIXES):
            continue
        row[key] = value
    return row


def write_profiles_csv(profiles, output_path):
    """profiles: list[dict] as returned by profile_resolver.resolve_profiles.
    output_path: str or Path to the CSV file to create.
    Returns the number of rows written.
    """
    rows = [_row_for(p) for p in profiles]
    extra_columns = sorted({key for row in rows for key in row if key not in FIXED_COLUMNS})
    fieldnames = FIXED_COLUMNS + extra_columns

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, restval="")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return len(rows)

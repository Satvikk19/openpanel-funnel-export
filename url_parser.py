"""Parse an OpenPanel report URL into its org slug, project ID, and report ID."""
from urllib.parse import urlparse


def parse_report_url(url):
    """
    url: e.g. "https://openpanel.example.com/newton-school/platform/reports/00000000-0000-0000-0000-000000000000"
    Returns (org_slug, project_id, report_id) — e.g. ("newton-school", "platform", "72f18276-...").
    Raises ValueError if the URL doesn't match the expected /<org>/<project>/reports/<id> shape.
    """
    path = urlparse(url).path.strip("/")
    parts = path.split("/")
    if len(parts) != 4 or parts[2] != "reports" or not parts[3]:
        raise ValueError(
            f"Expected a URL like https://<host>/<org>/<project>/reports/<report_id>, got: {url!r}"
        )
    org_slug, project_id, _, report_id = parts
    return org_slug, project_id, report_id

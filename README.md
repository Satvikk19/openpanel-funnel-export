# OpenPanel Funnel Export

Export contact data (name, email, phone, and every other profile property)
for every profile that reached a chosen step in an OpenPanel funnel report —
run as a standalone script so repeated exports don't cost LLM tokens.

Given a funnel report URL, it lists that report's steps, lets you pick one,
fetches every matching event (bisecting by date under the hood to work
around the API's 100-results-per-call cap), resolves each unique profile,
and writes everything to a CSV.

## Requirements

- Python 3.11+
- Access to an OpenPanel MCP server (URL + Bearer token) — see
  [OpenPanel's docs](https://openpanel.dev) for how to obtain these for your
  own instance/project.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and fill in `OPENPANEL_MCP_URL` and `OPENPANEL_MCP_TOKEN` with
your own OpenPanel MCP server's URL and Bearer token.

## Usage

```bash
python export.py <report_url>
python export.py <report_url> --start 2026-07-01 --end 2026-07-08
```

1. The script fetches the report and prints its funnel steps with counts.
2. Pick a step number.
3. It fetches every matching event for that step (default: the report's own
   saved date range, or `--start`/`--end` to override), auto-bisecting by day
   if a step has more than 100 matches.
4. After fetching, it prints a reconciliation line comparing what it found
   against the step's own reported count — a loud warning if the export
   looks incomplete (see Known limitations).
5. It resolves each unique profile (with rate-limit backoff/retry) and
   writes a CSV to `../outputs/`, named
   `openpanel-export-<report id prefix>-step<N>-<timestamp>.csv`.

No file is written unless the full fetch + resolve completes — a failed or
interrupted run leaves no partial CSV.

## Output columns

Fixed: `profile_id, name, email, phone, city, country`, plus a dynamic union
of every other property found across the exported profiles — blank where a
given profile doesn't have that field.

## Known limitations

- `query_events` only accepts day-granularity dates and caps at 100
  results/call. The script bisects by day to work around this, but if a
  *single day* has more than 100 matches for the chosen step, that day's
  data is undercounted (a warning is printed per capped day, plus the
  overall reconciliation warning described above).
- Only the `"is"` filter operator is supported on funnel step filters.
- Only `get_profile` calls are retried on rate-limiting; the initial
  report/event-fetch calls are not.
- Exported CSVs contain real contact PII — treat them accordingly and don't
  leave them lying around longer than needed.

## Running tests

```bash
source venv/bin/activate
python -m pytest -v
```

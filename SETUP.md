# OpenPanel Funnel Export

Exports contact data (name, email, phone, + all other profile properties) for
every profile that reached a chosen step in an OpenPanel funnel report — run
as a standalone script so repeated exports don't cost Claude tokens.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and fill in `OPENPANEL_MCP_URL` and `OPENPANEL_MCP_TOKEN` — these
are the same values Claude Code uses for the OpenPanel MCP connection (see
this project's `.claude.json`, under `mcpServers.openpanel`).

## Usage

```bash
python export.py <report_url>
python export.py <report_url> --start 2026-07-01 --end 2026-07-08
```

The script lists the report's funnel steps, prompts you to pick one, fetches
every matching profile (bisecting the date range automatically if a step has
more than 100 matches), and writes a CSV to `../outputs/`.

## Known limitations

- `query_events` only accepts day-granularity dates and caps at 100
  results/call. The script bisects by day to work around this, but if a
  *single day* has more than 100 matches for the chosen step, that day's
  data may be undercounted (a warning is printed when this happens).
- Only the `"is"` filter operator is supported on funnel step filters.

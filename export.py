"""CLI: given an OpenPanel report URL, pick a funnel step and export contact
data for every profile that reached it to a CSV in Claude Workshop/outputs/."""
import argparse
import asyncio
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv
from mcp.shared.exceptions import McpError

from csv_writer import write_profiles_csv
from date_bisect import fetch_all_events
from filter_mapper import build_query_variants
from mcp_client import OpenPanelMCPClient, load_config
from profile_resolver import resolve_profiles
from url_parser import parse_report_url

OUTPUTS_DIR = Path(__file__).resolve().parent.parent / "outputs"

# --- Rate-limit retry/backoff for get_profile calls -------------------------
#
# Investigation (see task-8-report.md for the full live reproduction) found
# that this project's mcp==1.28.1 SDK does NOT surface a 429 from the
# OpenPanel MCP endpoint as a clean httpx.HTTPStatusError at the call site.
# `streamable_http.py`'s `_handle_post_request` calls `response.raise_for_status()`
# inside a task spawned via `tg.start_soon()`; when that raises, anyio crashes
# the whole transport task group and cancels every task registered as a
# member of that task group's cancel scope. The *caller* — whichever task
# originally called `await client.__aenter__()` to open that session — is
# ALWAYS one of those members (that's how `async with anyio.create_task_group()`
# works), so it observes this as a bare `asyncio.CancelledError` at its
# current checkpoint — the real 429/status code is lost.
#
# Live reproduction (against the real ~800-profile stress test, report
# d3eb0c5c..., step 1, and several smaller isolated probes) went further than
# that first-order finding and uncovered something more serious: once that
# crash happens, the task that opened the session is a PERMANENT member of
# the now-cancelled scope for the rest of the process's lifetime — anyio
# keeps re-delivering a fresh CancelledError to that task at literally every
# subsequent checkpoint (every `asyncio.sleep`, every later unrelated await),
# whether or not the code catches and ignores the first one, and whether or
# not it ever tries to explicitly close/reconnect the session. Trying to
# `await client.__aexit__()` on the crashed session — from that same task, or
# even from a separately spawned task — does not fix this either; it just
# adds a second failure (`RuntimeError: Attempted to exit cancel scope in a
# different task than it was entered in`) on top. If the poisoned task is our
# own long-running orchestrator (the one resolving hundreds of profiles), the
# entire export is permanently wedged — confirmed live, repeatedly, across
# multiple retry-design attempts before landing on the fix below.
#
# The only reproduced-to-work fix: never let our orchestrator task be the one
# that calls `client.__aenter__()` in the first place. `_OwnedSession` (below)
# runs each session's `__aenter__`/`__aexit__` lifecycle inside its own
# disposable `asyncio.Task` (the "owner task"); our orchestrator only ever
# calls `session.call_tool(...)`, which is a plain cross-task-safe stream
# operation, not a scope-entering one. When a request crashes, only the
# throwaway owner task is poisoned — confirmed live: our orchestrator task's
# OWN subsequent `asyncio.sleep()` backoff completed normally for the first
# time across every reproduction attempt once sessions were isolated this
# way. On a crash we simply abandon that owner task (never signal it to
# close, never await it) and open a brand new `_OwnedSession` for the retry.

RATE_LIMIT_BACKOFF_SCHEDULE = (1, 2, 4, 8)  # seconds; capped exponential backoff
MAX_RATE_LIMIT_ATTEMPTS = len(RATE_LIMIT_BACKOFF_SCHEDULE) + 1  # 1 initial try + up to 4 retries
PROFILE_FETCH_PACING_SECONDS = 0.3  # small delay between get_profile calls, to reduce how often the limit is hit


class _OwnedSession:
    """Wraps an OpenPanelMCPClient whose __aenter__/__aexit__ lifecycle runs
    inside its own dedicated "owner" asyncio.Task, instead of directly in the
    caller's task — see the module-level comment above for why this is
    necessary (a live-confirmed anyio/mcp interaction, not a style choice).

    Usage: `session = await _OwnedSession(url, token).open()`, then
    `await session.call_tool(name, arguments)` as normal. On a rate-limit
    crash, just abandon the instance (drop the reference) and open a new one
    — do NOT call close() on a session known to be broken; close() is only
    safe for a session that's still healthy."""

    def __init__(self, url, token):
        self._url = url
        self._token = token
        self._ready_event = asyncio.Event()
        self._close_event = asyncio.Event()
        self._holder = {}
        self.client = None
        self._owner_task = asyncio.ensure_future(self._own())

    async def _own(self):
        client = OpenPanelMCPClient(self._url, self._token)
        try:
            await client.__aenter__()
            self._holder["client"] = client
        except BaseException as exc:
            self._holder["error"] = exc
            return
        finally:
            self._ready_event.set()
        await self._close_event.wait()
        try:
            await client.__aexit__(None, None, None)
        except BaseException:
            pass  # only reached via close(), on a session we're intentionally done with

    async def open(self):
        await self._ready_event.wait()
        if "error" in self._holder:
            raise self._holder["error"]
        self.client = self._holder["client"]
        return self

    async def call_tool(self, name, arguments):
        return await self.client.call_tool(name, arguments)

    async def close(self):
        """Cooperative close for a session that's still healthy (e.g. the
        final one, once the export has finished normally). Never call this
        on a session already known to be broken — see the module-level
        comment for why that reliably makes things worse, not better."""
        self._close_event.set()
        try:
            await asyncio.wait_for(self._owner_task, timeout=10)
        except BaseException:
            pass


def is_retryable_profile_error(exc):
    """True if exc looks like a 429/rate-limit response from the OpenPanel
    MCP server, in any of the shapes described above."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response is not None and exc.response.status_code == 429
    if isinstance(exc, json.JSONDecodeError):
        text = (exc.doc or "").lower()
        return "429" in text or "too many requests" in text or "rate limit" in text
    if isinstance(exc, McpError):
        text = str(exc).lower()
        return "429" in text or "too many requests" in text or "rate limit" in text
    if isinstance(exc, asyncio.CancelledError):
        return True
    return False


def retry_after_seconds(exc):
    """Extracts a Retry-After delay in seconds from exc if it's an
    httpx.HTTPStatusError exposing that header; otherwise None (caller falls
    back to the default backoff schedule)."""
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response is None:
        return None
    raw = exc.response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


async def _reconnect_with_backoff(connect_fn, description):
    """Retries connect_fn() with its own bounded exponential backoff
    (RATE_LIMIT_BACKOFF_SCHEDULE, up to MAX_RATE_LIMIT_ATTEMPTS total
    attempts), for when reconnecting itself fails (e.g. the server is still
    saturated and a brand new session's own handshake also gets
    rate-limited). Kept separate from fetch_with_rate_limit_retry's own
    call_fn retry budget so a flaky reconnect can't silently halve the
    number of real data-call attempts a caller gets. Raises a clear
    RuntimeError, chained from the last underlying error, if exhausted."""
    last_exc = None
    for attempt in range(MAX_RATE_LIMIT_ATTEMPTS):
        try:
            await connect_fn()
            return
        except BaseException as exc:
            last_exc = exc
        if attempt == MAX_RATE_LIMIT_ATTEMPTS - 1:
            break
        delay = RATE_LIMIT_BACKOFF_SCHEDULE[min(attempt, len(RATE_LIMIT_BACKOFF_SCHEDULE) - 1)]
        print(
            f"WARNING: reconnecting while {description} also failed "
            f"({type(last_exc).__name__}) — waiting {delay:.0f}s before retrying...",
            file=sys.stderr,
        )
        await asyncio.sleep(delay)
    raise RuntimeError(
        f"Gave up reconnecting while {description} after {MAX_RATE_LIMIT_ATTEMPTS} attempts — "
        f"the OpenPanel MCP server kept rejecting new sessions too. Try again later."
    ) from last_exc


async def fetch_with_rate_limit_retry(call_fn, connect_fn, description):
    """Calls `call_fn()` (an awaitable-returning zero-arg callable) and
    returns its result. On a retryable rate-limit failure (see
    is_retryable_profile_error), backs off (honoring Retry-After when
    available, else RATE_LIMIT_BACKOFF_SCHEDULE) and reconnects via
    `connect_fn()` before retrying, up to MAX_RATE_LIMIT_ATTEMPTS total
    attempts at `call_fn()` itself. Any non-retryable exception is re-raised
    immediately. Raises a clear RuntimeError, chained from the last
    underlying error, if retries are exhausted.

    There is deliberately no `disconnect_fn` — the crashed session is simply
    abandoned (the caller just stops referencing it once `connect_fn()`
    assigns a new one). See the module-level comment above and
    `_OwnedSession` for why: live testing showed that attempting to close a
    session whose transport has already crashed a request is what triggers
    the fatal `anyio` cancel-scope cascade, not something that avoids it —
    and thanks to `_OwnedSession` isolating each session's lifecycle in its
    own disposable task, our caller's task was never a member of the crashed
    scope in the first place, so this plain `asyncio.sleep(delay)` is safe to
    await directly (confirmed live).

    Reconnecting (`connect_fn()`) is retried separately, via
    `_reconnect_with_backoff`, with its own bounded backoff — it does NOT
    consume one of `call_fn()`'s MAX_RATE_LIMIT_ATTEMPTS retries, so a flaky
    reconnect can't silently halve the number of real data-call attempts.
    `call_fn()` is never invoked again until a reconnect has actually
    succeeded — retrying it on the known-broken session instead could hang
    rather than fail fast, since that session's crashed scope belongs to ITS
    OWN (already-idle) owner task, not this one."""
    last_exc = None
    for attempt in range(MAX_RATE_LIMIT_ATTEMPTS):
        try:
            return await call_fn()
        except (httpx.HTTPStatusError, json.JSONDecodeError, McpError, asyncio.CancelledError) as exc:
            if not is_retryable_profile_error(exc):
                raise
            last_exc = exc

        if attempt == MAX_RATE_LIMIT_ATTEMPTS - 1:
            break

        delay = retry_after_seconds(last_exc)
        if delay is None:
            delay = RATE_LIMIT_BACKOFF_SCHEDULE[min(attempt, len(RATE_LIMIT_BACKOFF_SCHEDULE) - 1)]
        print(
            f"WARNING: rate-limited while {description} "
            f"(attempt {attempt + 1}/{MAX_RATE_LIMIT_ATTEMPTS}) — "
            f"waiting {delay:.0f}s and reconnecting before retrying...",
            file=sys.stderr,
        )
        await asyncio.sleep(delay)
        await _reconnect_with_backoff(connect_fn, description)

    raise RuntimeError(
        f"Gave up {description} after {MAX_RATE_LIMIT_ATTEMPTS} attempts — "
        f"the OpenPanel MCP server kept rate-limiting/failing this request. "
        f"Try again later, possibly against a smaller date range."
    ) from last_exc


def print_reconciliation_warning(args, step, all_events):
    """Prints a loud, hard-to-miss signal comparing the number of unique
    events actually fetched against the funnel step's own reported count, so
    a day-cap-truncated high-volume export doesn't look like a clean,
    complete result. Skipped (with an explanation) when --start/--end is
    overriding the report's own date range: step['count'] reflects only the
    report's saved default range, so comparing it against a fetch over a
    different custom range would not be apples-to-apples and could mislead in
    either direction (looks incomplete when it isn't, or vice versa)."""
    fetched = len(all_events)
    reported = step.get("count")
    print()
    print("=" * 72)
    if args.start and args.end:
        print("RECONCILIATION CHECK SKIPPED (--start/--end override is active):")
        print(f"  Fetched {fetched} unique event(s) for your custom range {args.start} to {args.end}.")
        print(f"  This step's reported count ({reported}) reflects the report's own default")
        print("  date range, not your custom range, so it isn't a fair comparison here.")
    elif reported is None:
        print("RECONCILIATION CHECK SKIPPED: this step has no reported count to compare against.")
    elif fetched < reported:
        pct = (fetched / reported * 100) if reported else 0
        print("!!! POSSIBLE INCOMPLETE EXPORT — RECONCILIATION MISMATCH !!!")
        print(f"  Fetched {fetched} unique event(s), but this funnel step's own reported")
        print(f"  count is {reported} for its default date range — only {pct:.0f}% of the expected total.")
        print("  This usually means one or more days hit the 100-result-per-call API cap")
        print("  (see any 'WARNING: ... returned 100 results' lines above) and were truncated.")
        print("  The CSV this run produces is likely MISSING a material number of real")
        print("  contacts — do not treat it as a complete list.")
    else:
        print(f"Reconciliation OK: fetched {fetched} unique event(s) vs. this step's reported")
        print(f"count of {reported} for its default date range.")
    print("=" * 72)
    print()


def parse_args():
    parser = argparse.ArgumentParser(description="Export OpenPanel funnel-step contacts to CSV")
    parser.add_argument("report_url", help="OpenPanel report URL")
    parser.add_argument("--start", help="Override start date, YYYY-MM-DD (requires --end)")
    parser.add_argument("--end", help="Override end date, YYYY-MM-DD (requires --start)")
    args = parser.parse_args()
    if bool(args.start) != bool(args.end):
        parser.error("--start and --end must be passed together")
    return args


def resolve_date_range(args, report):
    if args.start and args.end:
        return date.fromisoformat(args.start), date.fromisoformat(args.end)
    start = datetime.fromisoformat(report["startDate"]).date()
    end = datetime.fromisoformat(report["endDate"]).date()
    return start, end


def print_steps(report):
    if report.get("chartType") != "funnel":
        print(f"Error: report chartType is {report.get('chartType')!r}, expected 'funnel'.", file=sys.stderr)
        sys.exit(1)
    steps = report["data"][0]["steps"]
    for i, step in enumerate(steps, start=1):
        event = step["event"]
        print(f"{i}. {event.get('displayName') or event['name']}  (count={step['count']})")
        for f in event.get("filters", []):
            print(f"     filter: {f['name']} {f['operator']} {f['value']}")
    return steps


def prompt_step_choice(steps):
    while True:
        raw = input(f"Pick a step number (1-{len(steps)}): ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(steps):
            return int(raw)
        print("Invalid choice, try again.")


def make_fetch_fn(client, project_id, event_name, variant):
    async def fetch_fn(window_start, window_end):
        # query_events' startDate/endDate window is half-open — [startDate,
        # endDate) at midnight — not the [start, end] inclusive range
        # date_bisect.py works in. A single-day window (window_start ==
        # window_end) would otherwise produce a zero-width range and
        # silently return no results even when that day has matching
        # events. Pass endDate as the day *after* window_end so the API
        # call covers window_end's full day.
        return await client.call_tool("query_events", {
            "projectId": project_id,
            "eventNames": [event_name],
            "properties": variant,
            "startDate": window_start.isoformat(),
            "endDate": (window_end + timedelta(days=1)).isoformat(),
            "limit": 100,
        })
    return fetch_fn


async def run(args):
    url, token = load_config()
    org_slug, project_id, report_id = parse_report_url(args.report_url)

    # Using _OwnedSession (not a bare OpenPanelMCPClient) even for this first
    # connection — see the module-level comment above and _OwnedSession's
    # docstring for why: get_profile_fn's rate-limit retry needs to be able
    # to reconnect mid-export (swap `session` for a fresh one) without ever
    # poisoning THIS task, and that requires every session's __aenter__ to
    # run in its own disposable owner task from the start, not just the ones
    # created after a crash.
    session = await _OwnedSession(url, token).open()
    crashed = False
    try:
        report = await session.call_tool("get_report_data", {"reportId": report_id, "projectId": project_id})
        steps = print_steps(report)
        step_number = prompt_step_choice(steps)
        step = steps[step_number - 1]
        start, end = resolve_date_range(args, report)

        event_name = step["event"]["name"]
        variants, profile_filters = build_query_variants(step["event"].get("filters", []))

        all_events = {}
        for variant in variants:
            fetch_fn = make_fetch_fn(session, project_id, event_name, variant)
            events = await fetch_all_events(fetch_fn, start, end)
            for e in events:
                all_events[e["id"]] = e
            print(f"Variant {variant or '(no filter)'}: {len(events)} events, {len(all_events)} unique total so far")

        print_reconciliation_warning(args, step, all_events)

        print(f"Found {len(all_events)} unique matching events. Resolving profiles...")

        async def get_profile_fn(profile_id):
            async def call():
                await asyncio.sleep(PROFILE_FETCH_PACING_SECONDS)
                result = await session.call_tool("get_profile", {"profileId": profile_id, "projectId": project_id})
                return result["profile"]

            async def connect():
                # No disconnect step: the crashed session is simply abandoned
                # (never closed) — see fetch_with_rate_limit_retry's and
                # _OwnedSession's docstrings for why. If this new session's
                # own __aenter__ (inside _OwnedSession.open()) also gets
                # rate-limited, that raises here, and
                # fetch_with_rate_limit_retry catches it and retries this
                # same connect() again with backoff — see its docstring.
                nonlocal session, crashed
                crashed = True
                session = await _OwnedSession(url, token).open()

            return await fetch_with_rate_limit_retry(call, connect, f"fetching profile {profile_id}")

        profiles = await resolve_profiles(list(all_events.values()), get_profile_fn, profile_filters)
        crashed = False  # every profile resolved on a session that's still healthy
    finally:
        if not crashed:
            try:
                await session.close()
            except BaseException:
                pass
        # else: the last session we were using got rate-limited and was never
        # confirmed healthy again — deliberately not closing it (see
        # _OwnedSession's docstring). Its owner task is simply abandoned; it
        # sits idle for the rest of this short-lived process and is torn
        # down when the interpreter exits.

    if not profiles:
        print("0 matches for this step and date range — no file written.")
        return

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output_path = OUTPUTS_DIR / f"openpanel-export-{report_id[:8]}-step{step_number}-{timestamp}.csv"
    count = write_profiles_csv(profiles, output_path)
    print(f"Wrote {count} profiles to {output_path}")


def main():
    load_dotenv()
    args = parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()

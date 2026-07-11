"""Unit tests for export.py's rate-limit retry/backoff, session isolation,
and reconciliation warning — the Task 8 fixes. These use mocked
call_fn/connect_fn (and a fake OpenPanelMCPClient for _OwnedSession) rather
than a real MCP client (export.py has no other automated coverage; see
task-8-report.md for why a live/manual verification was also used, and for
why the design landed here after two earlier, live-disproven approaches)."""
import argparse
import asyncio
import json

import httpx
import pytest
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData

import export
from export import (
    _OwnedSession,
    fetch_with_rate_limit_retry,
    is_retryable_profile_error,
    print_reconciliation_warning,
    retry_after_seconds,
)


def _http_429(retry_after=None):
    headers = {"retry-after": str(retry_after)} if retry_after is not None else {}
    request = httpx.Request("POST", "https://example.com/mcp")
    response = httpx.Response(429, headers=headers, request=request)
    return httpx.HTTPStatusError("429 Too Many Requests", request=request, response=response)


def _http_500():
    request = httpx.Request("POST", "https://example.com/mcp")
    response = httpx.Response(500, request=request)
    return httpx.HTTPStatusError("500 Internal Server Error", request=request, response=response)


def _json_decode_error(text):
    try:
        json.loads(text)
    except json.JSONDecodeError as e:
        return e
    raise AssertionError("expected json.loads to fail")


class TestIsRetryableProfileError:
    def test_http_429_is_retryable(self):
        assert is_retryable_profile_error(_http_429()) is True

    def test_http_500_is_not_retryable(self):
        assert is_retryable_profile_error(_http_500()) is False

    def test_json_decode_error_mentioning_429_is_retryable(self):
        exc = _json_decode_error("MCP error -32000: upstream 429 Too Many Requests")
        assert is_retryable_profile_error(exc) is True

    def test_json_decode_error_unrelated_is_not_retryable(self):
        exc = _json_decode_error("MCP error -32602: Input validation error: bad arguments")
        assert is_retryable_profile_error(exc) is False

    def test_mcp_error_mentioning_rate_limit_is_retryable(self):
        exc = McpError(ErrorData(code=-32000, message="rate limit exceeded, try again"))
        assert is_retryable_profile_error(exc) is True

    def test_mcp_error_unrelated_is_not_retryable(self):
        exc = McpError(ErrorData(code=-32602, message="invalid params"))
        assert is_retryable_profile_error(exc) is False

    def test_cancelled_error_is_retryable(self):
        assert is_retryable_profile_error(asyncio.CancelledError("cancelled")) is True

    def test_unrelated_exception_type_is_not_retryable(self):
        assert is_retryable_profile_error(ValueError("boom")) is False


class TestRetryAfterSeconds:
    def test_reads_retry_after_header(self):
        assert retry_after_seconds(_http_429(retry_after=7)) == 7.0

    def test_none_when_no_header(self):
        assert retry_after_seconds(_http_429()) is None

    def test_none_for_non_http_error(self):
        assert retry_after_seconds(asyncio.CancelledError()) is None

    def test_none_when_header_not_numeric(self):
        request = httpx.Request("POST", "https://example.com/mcp")
        response = httpx.Response(429, headers={"retry-after": "Wed, 21 Oct"}, request=request)
        exc = httpx.HTTPStatusError("429", request=request, response=response)
        assert retry_after_seconds(exc) is None


async def _noop():
    return None


@pytest.mark.asyncio
class TestFetchWithRateLimitRetry:
    async def test_succeeds_on_first_try_without_reconnect(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", lambda *_: _noop())
        connects = []

        async def call():
            return "profile-data"

        async def connect():
            connects.append(1)

        result = await fetch_with_rate_limit_retry(call, connect, "fetching profile x")
        assert result == "profile-data"
        assert connects == []

    async def test_retries_after_rate_limit_then_succeeds(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", lambda *_: _noop())
        attempts = {"n": 0}
        connects = []

        async def call():
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise asyncio.CancelledError("cancelled")
            return "profile-data"

        async def connect():
            connects.append(1)

        result = await fetch_with_rate_limit_retry(call, connect, "fetching profile x")
        assert result == "profile-data"
        assert attempts["n"] == 3
        assert len(connects) == 2  # one reconnect before each retry of call()

    async def test_never_calls_call_fn_again_immediately_after_a_failed_connect(self, monkeypatch):
        """If connect_fn() itself fails, the next attempt must retry
        connect_fn() again -- NOT call_fn() on the still-broken session
        (which could hang rather than fail fast; see the docstring)."""
        monkeypatch.setattr(asyncio, "sleep", lambda *_: _noop())
        call_count = {"n": 0}
        connect_attempts = {"n": 0}

        async def call():
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise asyncio.CancelledError("cancelled")
            return "ok"

        async def connect():
            connect_attempts["n"] += 1
            if connect_attempts["n"] == 1:
                raise asyncio.CancelledError("reconnect also rate-limited")
            # second connect attempt succeeds

        result = await fetch_with_rate_limit_retry(call, connect, "fetching profile x")
        assert result == "ok"
        # call() should only ever have been invoked while a session was
        # believed healthy: once at the start, and once after connect()
        # finally succeeded -- never right after connect() failed.
        assert call_count["n"] == 2
        assert connect_attempts["n"] == 2

    async def test_gives_up_cleanly_after_exhausting_retries(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", lambda *_: _noop())
        connects = []

        async def call():
            raise _http_429()

        async def connect():
            connects.append(1)

        with pytest.raises(RuntimeError, match="Gave up fetching profile x after"):
            await fetch_with_rate_limit_retry(call, connect, "fetching profile x")

        assert len(connects) == export.MAX_RATE_LIMIT_ATTEMPTS - 1

    async def test_gives_up_cleanly_if_connect_never_succeeds(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", lambda *_: _noop())
        call_count = {"n": 0}

        async def call():
            call_count["n"] += 1
            raise asyncio.CancelledError("cancelled")

        async def connect():
            raise asyncio.CancelledError("still rate-limited")

        with pytest.raises(RuntimeError, match="Gave up reconnecting while fetching profile x after"):
            await fetch_with_rate_limit_retry(call, connect, "fetching profile x")
        # call_fn() should have been tried exactly once before we ever got to
        # (repeatedly failing to) reconnect -- never retried on its own.
        assert call_count["n"] == 1

    async def test_non_retryable_error_propagates_immediately_without_retry(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", lambda *_: _noop())
        calls = {"n": 0}
        connects = []

        async def call():
            calls["n"] += 1
            raise _http_500()

        async def connect():
            connects.append(1)

        with pytest.raises(httpx.HTTPStatusError):
            await fetch_with_rate_limit_retry(call, connect, "fetching profile x")

        assert calls["n"] == 1
        assert connects == []

    async def test_honors_retry_after_header_over_default_schedule(self, monkeypatch):
        sleeps = []

        async def fake_sleep(seconds):
            sleeps.append(seconds)

        monkeypatch.setattr(asyncio, "sleep", fake_sleep)
        attempts = {"n": 0}

        async def call():
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise _http_429(retry_after=42)
            return "ok"

        async def connect():
            pass

        result = await fetch_with_rate_limit_retry(call, connect, "fetching profile x")
        assert result == "ok"
        assert 42.0 in sleeps


class _FakeMCPClient:
    """Stand-in for OpenPanelMCPClient, monkeypatched into export's module
    namespace so _OwnedSession's owner-task machinery can be tested without
    a real MCP server."""

    instances = []

    def __init__(self, url, token, enter_error=None):
        self.url = url
        self.token = token
        self._enter_error = enter_error
        self.entered = False
        self.exited = False
        _FakeMCPClient.instances.append(self)

    async def __aenter__(self):
        if self._enter_error is not None:
            raise self._enter_error
        self.entered = True
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.exited = True

    async def call_tool(self, name, arguments):
        return {"tool": name, "arguments": arguments}


@pytest.mark.asyncio
class TestOwnedSession:
    async def setup_fake(self, monkeypatch, enter_error=None):
        _FakeMCPClient.instances = []
        monkeypatch.setattr(
            export, "OpenPanelMCPClient", lambda url, token: _FakeMCPClient(url, token, enter_error=enter_error)
        )

    async def test_open_succeeds_and_exposes_client(self, monkeypatch):
        await self.setup_fake(monkeypatch)
        session = await _OwnedSession("url", "token").open()
        assert session.client is not None
        assert session.client.entered is True

    async def test_call_tool_delegates_to_underlying_client(self, monkeypatch):
        await self.setup_fake(monkeypatch)
        session = await _OwnedSession("url", "token").open()
        result = await session.call_tool("get_profile", {"profileId": "abc"})
        assert result == {"tool": "get_profile", "arguments": {"profileId": "abc"}}

    async def test_open_propagates_enter_failure(self, monkeypatch):
        await self.setup_fake(monkeypatch, enter_error=RuntimeError("boom"))
        with pytest.raises(RuntimeError, match="boom"):
            await _OwnedSession("url", "token").open()

    async def test_close_runs_aexit_on_the_owner_task(self, monkeypatch):
        await self.setup_fake(monkeypatch)
        session = await _OwnedSession("url", "token").open()
        client = session.client
        assert client.exited is False
        await session.close()
        assert client.exited is True

    async def test_a_second_session_is_independent_of_the_first(self, monkeypatch):
        """Each _OwnedSession gets its own OpenPanelMCPClient instance and
        owner task -- abandoning one (never calling close()) must not affect
        opening or using another."""
        await self.setup_fake(monkeypatch)
        session_a = await _OwnedSession("url", "token").open()
        # session_a is abandoned here without close() -- simulating a crash
        session_b = await _OwnedSession("url", "token").open()
        result = await session_b.call_tool("get_profile", {"profileId": "xyz"})
        assert result == {"tool": "get_profile", "arguments": {"profileId": "xyz"}}
        assert session_a.client is not session_b.client


class TestPrintReconciliationWarning:
    def _args(self, start=None, end=None):
        return argparse.Namespace(start=start, end=end)

    def test_skips_with_explanation_when_override_active(self, capsys):
        print_reconciliation_warning(self._args("2026-07-01", "2026-07-09"), {"count": 500}, {"a": {}})
        out = capsys.readouterr().out
        assert "RECONCILIATION CHECK SKIPPED" in out
        assert "--start/--end override is active" in out

    def test_flags_mismatch_when_fetched_less_than_reported(self, capsys):
        events = {str(i): {} for i in range(10)}
        print_reconciliation_warning(self._args(), {"count": 100}, events)
        out = capsys.readouterr().out
        assert "POSSIBLE INCOMPLETE EXPORT" in out
        assert "10" in out and "100" in out

    def test_reports_ok_when_fetched_meets_reported(self, capsys):
        events = {str(i): {} for i in range(100)}
        print_reconciliation_warning(self._args(), {"count": 100}, events)
        out = capsys.readouterr().out
        assert "Reconciliation OK" in out
        assert "POSSIBLE INCOMPLETE EXPORT" not in out

    def test_skips_when_no_reported_count(self, capsys):
        events = {"a": {}}
        print_reconciliation_warning(self._args(), {"count": None}, events)
        out = capsys.readouterr().out
        assert "RECONCILIATION CHECK SKIPPED" in out

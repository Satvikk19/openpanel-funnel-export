"""Thin MCP client wrapper for the OpenPanel MCP server, reusing the same
URL + Bearer token already configured for Claude Code's MCP connection."""
import json
import os

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


def load_config():
    """Reads OPENPANEL_MCP_URL and OPENPANEL_MCP_TOKEN from the environment
    (via python-dotenv, loaded by the caller). Raises ValueError with a clear
    message if either is missing."""
    url = os.environ.get("OPENPANEL_MCP_URL")
    token = os.environ.get("OPENPANEL_MCP_TOKEN")
    missing = [name for name, val in [("OPENPANEL_MCP_URL", url), ("OPENPANEL_MCP_TOKEN", token)] if not val]
    if missing:
        raise ValueError(
            f"Missing required environment variable(s): {', '.join(missing)}. "
            f"Copy .env.example to .env and fill them in."
        )
    return url, token


class OpenPanelMCPClient:
    """Async context manager wrapping a streamable-HTTP MCP session."""

    def __init__(self, url, token):
        self._url = url
        self._token = token
        self._http_ctx = None
        self._session_ctx = None
        self.session = None

    async def __aenter__(self):
        self._http_ctx = streamablehttp_client(
            self._url, headers={"Authorization": f"Bearer {self._token}"}
        )
        read, write, _ = await self._http_ctx.__aenter__()
        self._session_ctx = ClientSession(read, write)
        self.session = await self._session_ctx.__aenter__()
        await self.session.initialize()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self._session_ctx.__aexit__(exc_type, exc, tb)
        await self._http_ctx.__aexit__(exc_type, exc, tb)

    async def call_tool(self, name, arguments):
        """Calls an MCP tool and returns its parsed JSON result (the tool's
        text content parsed as JSON)."""
        result = await self.session.call_tool(name, arguments)
        text = result.content[0].text
        return json.loads(text)

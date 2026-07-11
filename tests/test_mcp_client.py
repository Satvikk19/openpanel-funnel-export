import pytest

from mcp_client import load_config


def test_load_config_reads_both_env_vars(monkeypatch):
    monkeypatch.setenv("OPENPANEL_MCP_URL", "https://example.com/mcp")
    monkeypatch.setenv("OPENPANEL_MCP_TOKEN", "secret-token")
    url, token = load_config()
    assert url == "https://example.com/mcp"
    assert token == "secret-token"


def test_load_config_raises_when_url_missing(monkeypatch):
    monkeypatch.delenv("OPENPANEL_MCP_URL", raising=False)
    monkeypatch.setenv("OPENPANEL_MCP_TOKEN", "secret-token")
    with pytest.raises(ValueError, match="OPENPANEL_MCP_URL"):
        load_config()


def test_load_config_raises_when_token_missing(monkeypatch):
    monkeypatch.setenv("OPENPANEL_MCP_URL", "https://example.com/mcp")
    monkeypatch.delenv("OPENPANEL_MCP_TOKEN", raising=False)
    with pytest.raises(ValueError, match="OPENPANEL_MCP_TOKEN"):
        load_config()

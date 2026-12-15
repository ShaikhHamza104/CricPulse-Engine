"""Tests for the remote FastMCP HTTP client and Stdio proxy bridge."""

import asyncio
import json
from unittest.mock import patch

import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from ipl_analytics.mcp_client import (
    DEFAULT_MCP_URL,
    build_auth_headers,
    build_remote_transport,
    call_remote_tool,
    create_remote_proxy,
    list_remote_capabilities,
    main,
    normalize_mcp_url,
    resolve_api_key,
)
from ipl_analytics.mcp_server import mcp

_DUMMY_API_KEY = "cric_live_0123456789abcdef0123456789abcdef"


def _run(coro):
    return asyncio.run(coro)


class TestMCPClientConfig:
    """Verify URL normalization, API key resolution, and auth header building."""

    def test_normalize_mcp_url_variants(self) -> None:
        assert normalize_mcp_url() == DEFAULT_MCP_URL
        assert (
            normalize_mcp_url("https://cricpulse-engine.onrender.com")
            == "https://cricpulse-engine.onrender.com/mcp/"
        )
        assert (
            normalize_mcp_url("https://cricpulse-engine.onrender.com/mcp")
            == "https://cricpulse-engine.onrender.com/mcp/"
        )
        assert (
            normalize_mcp_url("  http://localhost:8000/mcp/?foo=bar#frag  ")
            == "http://localhost:8000/mcp/"
        )

    @pytest.mark.parametrize(
        "bad_url", ["", "   ", "ftp://example.com/mcp", "not-a-url"]
    )
    def test_normalize_mcp_url_rejects_invalid(self, bad_url: str) -> None:
        with pytest.raises(ValueError):
            normalize_mcp_url(bad_url)

    def test_resolve_api_key_from_arg_and_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with patch("ipl_analytics.mcp_client.load_dotenv"):
            monkeypatch.delenv("CRICPULSE_API_KEY", raising=False)
            assert resolve_api_key(f"  {_DUMMY_API_KEY}  ") == _DUMMY_API_KEY

            monkeypatch.setenv("CRICPULSE_API_KEY", _DUMMY_API_KEY)
            assert resolve_api_key() == _DUMMY_API_KEY

    def test_resolve_api_key_rejects_missing_or_whitespace(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with patch("ipl_analytics.mcp_client.load_dotenv"):
            monkeypatch.delenv("CRICPULSE_API_KEY", raising=False)
            with pytest.raises(ValueError, match="Missing CricPulse API key"):
                resolve_api_key()

            with pytest.raises(ValueError, match="whitespace"):
                resolve_api_key("cric_live_abc 123")

    def test_build_remote_transport_sets_auth_headers(self) -> None:
        headers = build_auth_headers(_DUMMY_API_KEY)
        assert headers == {
            "Authorization": f"Bearer {_DUMMY_API_KEY}",
            "X-API-Key": _DUMMY_API_KEY,
        }

        transport = build_remote_transport(
            mcp_url="https://cricpulse-engine.onrender.com",
            api_key=_DUMMY_API_KEY,
        )
        assert isinstance(transport, StreamableHttpTransport)
        assert str(transport.url) == "https://cricpulse-engine.onrender.com/mcp/"
        assert transport.headers["X-API-Key"] == _DUMMY_API_KEY
        assert transport.headers["Authorization"] == f"Bearer {_DUMMY_API_KEY}"


class TestMCPClientExecution:
    """Verify tool listing, invocation, proxy bridge, and CLI entry points."""

    def test_list_and_call_remote_tool_via_client(self) -> None:
        with patch(
            "ipl_analytics.mcp_client.build_remote_client",
            side_effect=lambda **kwargs: Client(mcp),
        ):
            caps = _run(list_remote_capabilities(api_key=_DUMMY_API_KEY))
            tool_names = {tool["name"] for tool in caps["tools"]}
            assert "get_head_to_head" in tool_names
            assert "get_seasons" in tool_names

            resource_uris = {res["uri"] for res in caps["resources"]}
            assert "ipl://teams/aliases" in resource_uris

            payload = _run(
                call_remote_tool(
                    "get_head_to_head",
                    {"team1": "CSK", "team2": "RCB"},
                    api_key=_DUMMY_API_KEY,
                )
            )
            assert payload["total_matches"] > 0

    def test_create_remote_proxy_relays_tools(self) -> None:
        with patch(
            "ipl_analytics.mcp_client.build_remote_client",
            return_value=Client(mcp),
        ):
            proxy = create_remote_proxy(api_key=_DUMMY_API_KEY)

        async def _check() -> list[str]:
            async with Client(proxy) as proxy_client:
                tools = await proxy_client.list_tools()
                return [tool.name for tool in tools]

        names = _run(_check())
        assert "get_head_to_head" in names
        assert "get_orange_cap" in names

    def test_cli_list_and_tool_outputs_json(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with patch(
            "ipl_analytics.mcp_client.build_remote_client",
            side_effect=lambda **kwargs: Client(mcp),
        ):
            main(["--list", "--api-key", _DUMMY_API_KEY])
            listed = json.loads(capsys.readouterr().out)
            assert any(t["name"] == "get_seasons" for t in listed["tools"])

            main(
                [
                    "--tool",
                    "get_head_to_head",
                    "--args",
                    '{"team1": "CSK", "team2": "MI"}',
                    "--api-key",
                    _DUMMY_API_KEY,
                ]
            )
            called = json.loads(capsys.readouterr().out)
            assert called["total_matches"] > 0

    def test_cli_errors_cleanly_on_invalid_args_or_missing_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(SystemExit) as bad_json_exc:
            main(
                [
                    "--tool",
                    "get_seasons",
                    "--args",
                    "{not-json",
                    "--api-key",
                    _DUMMY_API_KEY,
                ]
            )
        assert bad_json_exc.value.code == 1

        with patch("ipl_analytics.mcp_client.load_dotenv"):
            monkeypatch.delenv("CRICPULSE_API_KEY", raising=False)
            with pytest.raises(SystemExit) as missing_key_exc:
                main(["--list"])
            assert missing_key_exc.value.code == 1

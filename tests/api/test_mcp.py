"""Tests for the FastMCP 4.2.9 server tools, resources, and FastAPI mount."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client
from fastmcp.exceptions import ToolError

from ipl_analytics.main import app
from ipl_analytics.mcp_server import mcp


def _run(coro):
    return asyncio.run(coro)


class TestFastMCPServer:
    """Verify FastMCP tool registration, execution, and error handling."""

    def test_mcp_lists_expected_tools(self) -> None:
        async def _check() -> set[str]:
            async with Client(mcp) as client:
                tools = await client.list_tools()
                return {t.name for t in tools}

        tool_names = _run(_check())
        expected = {
            "get_seasons",
            "list_matches",
            "get_match",
            "list_players",
            "get_player",
            "get_head_to_head",
            "get_toss_impact",
            "get_venue_stats",
            "get_orange_cap",
            "get_purple_cap",
        }
        assert expected.issubset(tool_names)

    def test_get_seasons_and_list_matches(self) -> None:
        async def _check():
            async with Client(mcp) as client:
                seasons_res = await client.call_tool("get_seasons", {})
                matches_res = await client.call_tool(
                    "list_matches", {"season": 2024, "team": "CSK", "limit": 5}
                )
                return seasons_res.data, matches_res.data

        seasons_data, matches_data = _run(_check())
        assert 2024 in seasons_data["seasons"]
        assert matches_data["total"] > 0
        assert len(matches_data["items"]) <= 5

    def test_get_match_and_not_found(self) -> None:
        async def _check_found():
            async with Client(mcp) as client:
                listed = await client.call_tool("list_matches", {"limit": 1})
                match_id = listed.data["items"][0]["match_id"]
                return await client.call_tool("get_match", {"match_id": match_id})

        found = _run(_check_found())
        assert "match_id" in found.data

        async def _check_missing():
            async with Client(mcp) as client:
                await client.call_tool("get_match", {"match_id": 999_999_999})

        with pytest.raises(ToolError, match="not found"):
            _run(_check_missing())

    def test_players_and_analytics_tools(self) -> None:
        async def _check():
            async with Client(mcp) as client:
                players = await client.call_tool(
                    "list_players", {"search": "Kohli", "limit": 5}
                )
                profile = await client.call_tool(
                    "get_player", {"player_id": "ba607b88"}
                )
                h2h = await client.call_tool(
                    "get_head_to_head", {"team1": "CSK", "team2": "RCB"}
                )
                toss = await client.call_tool("get_toss_impact", {})
                venue = await client.call_tool(
                    "get_venue_stats", {"venue": "Wankhede Stadium"}
                )
                orange = await client.call_tool(
                    "get_orange_cap", {"season": 2024, "limit": 3}
                )
                purple = await client.call_tool(
                    "get_purple_cap", {"season": 2024, "limit": 3}
                )
                return (
                    players.data,
                    profile.data,
                    h2h.data,
                    toss.data,
                    venue.data,
                    orange.data,
                    purple.data,
                )

        players, profile, h2h, toss, venue, orange, purple = _run(_check())
        assert players["total"] >= 2
        assert profile["player_name"] == "v kohli"
        assert h2h["total_matches"] > 0
        assert toss["total_matches"] > 0
        assert venue["total_matches"] > 0
        assert len(orange) == 3
        assert len(purple) == 3

    def test_head_to_head_same_team_error(self) -> None:
        async def _check():
            async with Client(mcp) as client:
                await client.call_tool(
                    "get_head_to_head",
                    {"team1": "RCB", "team2": "Royal Challengers Bangalore"},
                )

        with pytest.raises(ToolError, match="two different teams"):
            _run(_check())

    def test_team_aliases_resource(self) -> None:
        async def _check():
            async with Client(mcp) as client:
                contents = await client.read_resource("ipl://teams/aliases")
                return json.loads(contents[0].text)

        aliases = _run(_check())
        assert "csk" in aliases
        assert "rcb" in aliases

    def test_mcp_mounted_on_fastapi_app(self) -> None:
        mount_paths = {getattr(route, "path", None) for route in app.routes}
        assert "/mcp" in mount_paths

    def test_mcp_http_requires_api_key_when_enforced(self) -> None:
        with (
            patch("ipl_analytics.main.ENFORCE_API_KEYS", True),
            TestClient(app) as http_client,
        ):
            resp = http_client.post(
                "/mcp/",
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                headers={"Accept": "application/json, text/event-stream"},
            )
            assert resp.status_code == 401

    def test_mcp_http_bearer_and_api_key_tool_call(self) -> None:
        mock_verify = AsyncMock(
            return_value={
                "valid": True,
                "is_active": True,
                "tier": "pro",
                "rate_limit_per_minute": 300,
            }
        )
        token = "cric_live_9a7b2c4d8e1f0a2b3c4d5e6f7a8b9c0d"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        }
        with (
            patch("ipl_analytics.main.ENFORCE_API_KEYS", True),
            patch("ipl_analytics.main.verify_api_key_with_portal", mock_verify),
            TestClient(app) as http_client,
        ):
            init_resp = http_client.post(
                "/mcp/",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "pytest", "version": "1.0"},
                    },
                },
                headers=headers,
            )
            assert init_resp.status_code == 200

            call_resp = http_client.post(
                "/mcp/",
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "get_seasons", "arguments": {}},
                },
                headers=headers,
            )
            assert call_resp.status_code == 200
            assert "2024" in call_resp.text

    def test_mcp_http_without_trailing_slash_no_redirect(self) -> None:
        mock_verify = AsyncMock(
            return_value={
                "valid": True,
                "is_active": True,
                "tier": "pro",
                "rate_limit_per_minute": 300,
            }
        )
        token = "cric_live_9a7b2c4d8e1f0a2b3c4d5e6f7a8b9c0d"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        }
        with (
            patch("ipl_analytics.main.ENFORCE_API_KEYS", True),
            patch("ipl_analytics.main.verify_api_key_with_portal", mock_verify),
            TestClient(app) as http_client,
        ):
            init_resp = http_client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "claude-connector", "version": "1.0"},
                    },
                },
                headers=headers,
                follow_redirects=False,
            )
            assert init_resp.status_code == 200

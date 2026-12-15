"""Remote MCP client and Stdio proxy bridge for CricPulse-Engine FastAPI."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlparse, urlunparse

from dotenv import load_dotenv
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server import create_proxy
from fastmcp.server.providers.proxy import FastMCPProxy

DEFAULT_MCP_URL = "https://cricpulse-engine.onrender.com/mcp/"
DEFAULT_TIMEOUT_SECONDS = 60.0
_PORTAL_SIGNUP_URL = "https://cricpulse-portal.onrender.com/accounts/signup/"


def normalize_mcp_url(raw_url: str | None = None) -> str:
    """Normalize a base API URL or MCP URL to an explicit `/mcp/` endpoint."""
    candidate = (raw_url if raw_url is not None else DEFAULT_MCP_URL).strip()
    if not candidate:
        raise ValueError("MCP URL must not be empty.")

    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(
            f"Invalid MCP URL '{candidate}'. Expected an http:// or https:// URL."
        )

    path = parsed.path.rstrip("/")
    if not path.endswith("/mcp"):
        path = f"{path}/mcp" if path else "/mcp"
    normalized = parsed._replace(path=f"{path}/", params="", query="", fragment="")
    return urlunparse(normalized)


def resolve_api_key(api_key: str | None = None) -> str:
    """Resolve and validate the CricPulse API key from argument or environment."""
    load_dotenv()
    raw = api_key if api_key is not None else os.getenv("CRICPULSE_API_KEY", "")
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError(
            "Missing CricPulse API key. Set CRICPULSE_API_KEY or pass --api-key "
            f"(get a free key at {_PORTAL_SIGNUP_URL})."
        )
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("Invalid CricPulse API key: whitespace is not allowed.")
    return cleaned


def build_auth_headers(api_key: str) -> dict[str, str]:
    """Build authentication headers accepted by CricPulse-Engine `/mcp/`."""
    return {
        "Authorization": f"Bearer {api_key}",
        "X-API-Key": api_key,
    }


def build_remote_transport(
    mcp_url: str | None = None,
    api_key: str | None = None,
) -> StreamableHttpTransport:
    """Create a Streamable HTTP transport authenticated for CricPulse-Engine."""
    resolved_url = normalize_mcp_url(mcp_url)
    resolved_key = resolve_api_key(api_key)
    return StreamableHttpTransport(
        url=resolved_url,
        headers=build_auth_headers(resolved_key),
    )


def build_remote_client(
    mcp_url: str | None = None,
    api_key: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Client[StreamableHttpTransport]:
    """Build an authenticated FastMCP client targeting the live FastAPI MCP endpoint."""
    transport = build_remote_transport(mcp_url=mcp_url, api_key=api_key)
    return Client(transport, timeout=timeout, init_timeout=timeout)


def create_remote_proxy(
    mcp_url: str | None = None,
    api_key: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> FastMCPProxy:
    """Build a local Stdio-capable MCP proxy backed by the remote FastAPI MCP server."""
    remote_client = build_remote_client(
        mcp_url=mcp_url,
        api_key=api_key,
        timeout=timeout,
    )
    return create_proxy(remote_client, name="CricPulse-Engine-Client")


def _extract_result_payload(result: Any) -> Any:
    """Extract structured JSON data or text blocks from a FastMCP CallToolResult."""
    if getattr(result, "data", None) is not None:
        return result.data
    if getattr(result, "structured_content", None) is not None:
        return result.structured_content
    contents = getattr(result, "content", None) or []
    texts = [getattr(item, "text", str(item)) for item in contents]
    if len(texts) == 1:
        try:
            return json.loads(texts[0])
        except json.JSONDecodeError:
            return texts[0]
    return texts


async def list_remote_capabilities(
    mcp_url: str | None = None,
    api_key: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """List remote tools and resources exposed by CricPulse-Engine MCP."""
    async with build_remote_client(
        mcp_url=mcp_url,
        api_key=api_key,
        timeout=timeout,
    ) as client:
        tools = await client.list_tools()
        resources = await client.list_resources()
    return {
        "tools": [
            {"name": tool.name, "description": tool.description or ""} for tool in tools
        ],
        "resources": [
            {"uri": str(res.uri), "name": res.name or ""} for res in resources
        ],
    }


async def call_remote_tool(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    mcp_url: str | None = None,
    api_key: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Any:
    """Call a tool on the remote CricPulse-Engine MCP endpoint and return its payload."""
    async with build_remote_client(
        mcp_url=mcp_url,
        api_key=api_key,
        timeout=timeout,
    ) as client:
        result = await client.call_tool(tool_name, arguments or {})
    return _extract_result_payload(result)


def _parse_json_object(raw_json: str) -> dict[str, Any]:
    """Parse CLI --args JSON and guarantee it decodes to a dictionary."""
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON passed to --args: {exc}") from exc
    if not isinstance(parsed, dict):
        raise TypeError('--args must be a JSON object (e.g. \'{"team1":"CSK"}\').')
    return parsed


def _build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser for the CricPulse remote MCP client."""
    parser = argparse.ArgumentParser(
        prog="ipl-mcp-client",
        description="Connect to CricPulse-Engine FastAPI MCP endpoint or run a Stdio bridge.",
    )
    parser.add_argument(
        "--url",
        default=os.getenv("CRICPULSE_MCP_URL", DEFAULT_MCP_URL),
        help=f"Remote CricPulse FastAPI or /mcp/ URL (default: {DEFAULT_MCP_URL})",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="CricPulse API key (overrides CRICPULSE_API_KEY env var).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Request & cold-start timeout in seconds (default: 60).",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--list",
        action="store_true",
        help="List remote MCP tools and resources as JSON.",
    )
    mode_group.add_argument(
        "--tool",
        metavar="NAME",
        help="Call a specific remote MCP tool and print JSON output.",
    )
    mode_group.add_argument(
        "--stdio",
        action="store_true",
        help="Run a local Stdio MCP bridge for Claude/Cursor/Antigravity (default).",
    )
    parser.add_argument(
        "--args",
        default="{}",
        help="JSON object of arguments for --tool (default: '{}').",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entry point for listing, calling, or bridging CricPulse-Engine MCP."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        if args.list:
            payload = asyncio.run(
                list_remote_capabilities(
                    mcp_url=args.url,
                    api_key=args.api_key,
                    timeout=args.timeout,
                )
            )
            print(json.dumps(payload, indent=2))
            return

        if args.tool:
            tool_args = _parse_json_object(args.args)
            payload = asyncio.run(
                call_remote_tool(
                    tool_name=args.tool,
                    arguments=tool_args,
                    mcp_url=args.url,
                    api_key=args.api_key,
                    timeout=args.timeout,
                )
            )
            print(json.dumps(payload, indent=2, default=str))
            return

        proxy = create_remote_proxy(
            mcp_url=args.url,
            api_key=args.api_key,
            timeout=args.timeout,
        )
        proxy.run(show_banner=False)
    except (ValueError, TypeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

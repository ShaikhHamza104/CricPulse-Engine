from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any

import duckdb
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from ipl_analytics.db.session import get_connection
from ipl_analytics.pipelines.transform import TEAM_MAPPING
from ipl_analytics.repositories.analytics_repository import AnalyticsRepository
from ipl_analytics.repositories.match_repository import MatchRepository
from ipl_analytics.repositories.player_repository import PlayerRepository

mcp = FastMCP(
    name="CricPulse-Engine",
    version="1.0.0",
    instructions=(
        "IPL Cricket Analytics MCP server powered by DuckDB and Parquet "
        "(1,243 matches & 295,732 deliveries, 2008-2026). "
        "Supports team acronyms like CSK, RCB, MI, KKR, SRH, DC, RR, PBKS, LSG, GT."
    ),
)


@contextmanager
def _open_db() -> Iterator[duckdb.DuckDBPyConnection]:
    """Open a read-only DuckDB connection and guarantee cleanup."""
    conn = get_connection(read_only=True)
    try:
        yield conn
    finally:
        conn.close()


@mcp.tool(tags={"matches"})
def get_seasons() -> dict[str, list[int]]:
    """Return all IPL seasons available in the database, sorted descending."""
    with _open_db() as conn:
        seasons = MatchRepository(connection=conn).get_seasons()
    return {"seasons": seasons}


@mcp.tool(tags={"matches"})
def list_matches(
    season: Annotated[
        int | None, Field(ge=2008, le=2100, description="Filter by IPL season year")
    ] = None,
    team: Annotated[
        str | None,
        Field(max_length=100, description="Team name or alias (e.g. 'CSK', 'MI')"),
    ] = None,
    venue: Annotated[
        str | None, Field(max_length=150, description="Stadium venue name")
    ] = None,
    city: Annotated[
        str | None, Field(max_length=100, description="Host city name")
    ] = None,
    limit: Annotated[int, Field(ge=1, le=100, description="Max results (1-100)")] = 20,
    offset: Annotated[int, Field(ge=0, description="Pagination offset")] = 0,
) -> dict[str, Any]:
    """List IPL matches with optional filtering by season, team, venue, or city."""
    with _open_db() as conn:
        result = MatchRepository(connection=conn).list_matches(
            season=season,
            team=team,
            venue=venue,
            city=city,
            limit=limit,
            offset=offset,
        )
    return result.model_dump(mode="json")


@mcp.tool(tags={"matches"})
def get_match(
    match_id: Annotated[
        int, Field(ge=1, le=2_147_483_647, description="Unique Cricsheet match ID")
    ],
) -> dict[str, Any]:
    """Get full match details and metadata by Cricsheet match ID."""
    with _open_db() as conn:
        match = MatchRepository(connection=conn).get_by_id(match_id)
    if match is None:
        raise ToolError(f"Match {match_id} not found.")
    return match.model_dump(mode="json")


@mcp.tool(tags={"players"})
def list_players(
    search: Annotated[
        str | None,
        Field(max_length=100, description="Case-insensitive player name search"),
    ] = None,
    limit: Annotated[int, Field(ge=1, le=100, description="Max results (1-100)")] = 20,
    offset: Annotated[int, Field(ge=0, description="Pagination offset")] = 0,
) -> dict[str, Any]:
    """Search and paginate IPL players in the database."""
    with _open_db() as conn:
        result = PlayerRepository(connection=conn).list_players(
            search=search, limit=limit, offset=offset
        )
    return result.model_dump(mode="json")


@mcp.tool(tags={"players"})
def get_player(
    player_id: Annotated[
        str,
        Field(
            min_length=1,
            max_length=64,
            pattern=r"^[a-zA-Z0-9_\-]+$",
            description="Unique Cricsheet player identifier",
        ),
    ],
) -> dict[str, Any]:
    """Get career batting and bowling statistics for a player by player_id."""
    with _open_db() as conn:
        player = PlayerRepository(connection=conn).get_by_id(player_id)
    if player is None:
        raise ToolError(f"Player '{player_id}' not found.")
    return player.model_dump(mode="json")


@mcp.tool(tags={"analytics"})
def get_head_to_head(
    team1: Annotated[
        str,
        Field(min_length=1, max_length=100, description="First team (e.g. 'CSK')"),
    ],
    team2: Annotated[
        str,
        Field(min_length=1, max_length=100, description="Second team (e.g. 'MI')"),
    ],
) -> dict[str, Any]:
    """Get historical head-to-head rivalry statistics between two IPL teams."""
    raw_t1 = team1.strip().lower()
    raw_t2 = team2.strip().lower()
    if not raw_t1 or not raw_t2:
        raise ToolError("team1 and team2 must not be empty.")

    norm1 = TEAM_MAPPING.get(raw_t1, raw_t1)
    norm2 = TEAM_MAPPING.get(raw_t2, raw_t2)
    if norm1 == norm2:
        raise ToolError("team1 and team2 must be two different teams.")

    with _open_db() as conn:
        result = AnalyticsRepository(connection=conn).get_head_to_head(
            team1=team1, team2=team2
        )
    return result.model_dump(mode="json")


@mcp.tool(tags={"analytics"})
def get_toss_impact() -> dict[str, Any]:
    """Get historical toss decision impact analysis across all IPL matches."""
    with _open_db() as conn:
        result = AnalyticsRepository(connection=conn).get_toss_impact()
    return result.model_dump(mode="json")


@mcp.tool(tags={"analytics"})
def get_venue_stats(
    venue: Annotated[
        str,
        Field(
            min_length=1,
            max_length=150,
            description="Stadium venue name (e.g. 'Wankhede Stadium')",
        ),
    ],
) -> dict[str, Any]:
    """Get stadium scoring records, par first-innings average, and match counts."""
    with _open_db() as conn:
        stats = AnalyticsRepository(connection=conn).get_venue_stats(venue=venue)
    if stats is None:
        raise ToolError(f"Venue '{venue}' not found.")
    return stats.model_dump(mode="json")


@mcp.tool(tags={"analytics"})
def get_orange_cap(
    season: Annotated[
        int | None, Field(ge=2008, le=2100, description="Filter by IPL season year")
    ] = None,
    limit: Annotated[
        int, Field(ge=1, le=100, description="Leaderboard size (default 10)")
    ] = 10,
) -> list[dict[str, Any]]:
    """Get the top run-scorers leaderboard (Orange Cap) for all-time or a season."""
    with _open_db() as conn:
        rows = AnalyticsRepository(connection=conn).get_orange_cap(
            season=season, limit=limit
        )
    return [row.model_dump(mode="json") for row in rows]


@mcp.tool(tags={"analytics"})
def get_purple_cap(
    season: Annotated[
        int | None, Field(ge=2008, le=2100, description="Filter by IPL season year")
    ] = None,
    limit: Annotated[
        int, Field(ge=1, le=100, description="Leaderboard size (default 10)")
    ] = 10,
) -> list[dict[str, Any]]:
    """Get the top wicket-takers leaderboard (Purple Cap) for all-time or a season."""
    with _open_db() as conn:
        rows = AnalyticsRepository(connection=conn).get_purple_cap(
            season=season, limit=limit
        )
    return [row.model_dump(mode="json") for row in rows]


@mcp.resource("ipl://teams/aliases")
def team_aliases_resource() -> dict[str, str]:
    """Mapping of supported team acronyms and historical names to canonical franchises."""
    return dict(TEAM_MAPPING)


def main() -> None:
    """Run the CricPulse-Engine FastMCP server (stdio by default)."""
    mcp.run()


if __name__ == "__main__":
    main()

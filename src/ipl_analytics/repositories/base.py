from typing import Any

import duckdb

from ipl_analytics.db.session import get_connection


class BaseRepository:
    """Shared DuckDB repository helpers for dict conversion and LIKE wildcard escaping."""

    def __init__(self, connection: duckdb.DuckDBPyConnection | None = None) -> None:
        self.con = (
            connection if connection is not None else get_connection(read_only=True)
        )

    @staticmethod
    def _fetch_dicts(cursor: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
        """Convert DuckDB cursor rows into dicts while preserving SQL NULL as Python None.

        Avoids `.df().to_dict(orient="records")` because Pandas converts SQL NULL into
        `float('nan')`, which fails Pydantic Optional[str] validation.
        """
        if cursor.description is None:
            return []
        columns = [col[0] for col in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    @staticmethod
    def _escape_like(value: str) -> str:
        """Escape SQL LIKE wildcards (\\, %, _) so user strings match literally."""
        return (
            value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )

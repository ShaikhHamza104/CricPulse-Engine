"""Global Pytest Configuration and Shared Test Fixtures.

This module sets up:
1. `db_conn`: A DuckDB connection configured in read-only mode with guaranteed cleanup.
2. `client`: A FastAPI TestClient for testing HTTP endpoints without network dependencies.
"""

from collections.abc import Generator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import duckdb
import pytest
from fastapi.testclient import TestClient

from ipl_analytics.main import app, key_verification_cache, request_history

# Path to the processed DuckDB database
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "processed" / "ipl.duckdb"


@pytest.fixture(autouse=True)
def _reset_engine_caches() -> Generator[None]:
    """Reset in-memory auth and rate-limiter state around every test."""
    key_verification_cache.clear()
    request_history.clear()
    yield
    key_verification_cache.clear()
    request_history.clear()


@pytest.fixture(scope="session")
def test_db_path() -> Path:
    """Provide the absolute path to the processed DuckDB database."""
    assert DB_PATH.exists(), f"Database not found at {DB_PATH}. Run pipeline first."
    return DB_PATH


@pytest.fixture(scope="function")
def db_conn(test_db_path: Path) -> Generator[duckdb.DuckDBPyConnection]:
    """Yield a read-only DuckDB connection per test and guarantee teardown/cleanup."""
    con = duckdb.connect(database=str(test_db_path), read_only=True)
    try:
        yield con
    finally:
        con.close()


@pytest.fixture(scope="module")
def client() -> Generator[TestClient]:
    """Provide an authenticated FastAPI TestClient session without external Portal calls."""
    mock_verify = AsyncMock(
        return_value={
            "valid": True,
            "is_active": True,
            "tier": "pro",
            "rate_limit_per_minute": 300,
        }
    )
    with (
        patch("ipl_analytics.main.verify_api_key_with_portal", mock_verify),
        TestClient(app) as test_client,
    ):
        test_client.headers["X-API-Key"] = "cric_live_9a7b2c4d8e1f0a2b3c4d5e6f7a8b9c0d"
        yield test_client

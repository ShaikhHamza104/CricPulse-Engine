import duckdb

from ipl_analytics.core.config import DUCKDB_PATH, PROJECT_ROOT  # noqa: F401

DB_PATH = DUCKDB_PATH


def get_connection(read_only: bool = True):
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    return duckdb.connect(
        database=str(DB_PATH),
        read_only=read_only,
    )

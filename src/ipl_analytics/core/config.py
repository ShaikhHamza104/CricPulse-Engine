"""
Configuration settings for CricPulse-Engine backend.
Manages environment variables for storage, API key enforcement, rate limiting, and observability.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(PROJECT_ROOT / ".env")

# Environment
ENVIRONMENT = os.getenv(
    "ENVIRONMENT",
    "production" if not os.getenv("DEBUG") else "development",
)

# Storage
_raw_duckdb_path = os.getenv("DUCKDB_PATH", "data/processed/ipl.duckdb")
_duckdb_candidate = Path(_raw_duckdb_path)
DUCKDB_PATH = (
    _duckdb_candidate
    if _duckdb_candidate.is_absolute()
    else PROJECT_ROOT / _duckdb_candidate
)

# API Key Security
ENFORCE_API_KEYS = os.getenv("ENFORCE_API_KEYS", "true").lower() in ("true", "1", "yes")
master_keys_raw = os.getenv("MASTER_API_KEYS", "")
MASTER_API_KEYS = [k.strip() for k in master_keys_raw.split(",") if k.strip()]

# Portal Verification & Sync
PORTAL_INTERNAL_URL = os.getenv(
    "PORTAL_INTERNAL_URL", "https://cricpulse-portal.onrender.com"
).rstrip("/")
INTERNAL_SERVICE_SECRET = os.getenv("INTERNAL_SERVICE_SECRET", "").strip()
ALLOW_OFFLINE_KEY_FALLBACK = os.getenv(
    "ALLOW_OFFLINE_KEY_FALLBACK",
    "false" if ENVIRONMENT == "production" else "true",
).lower() in ("true", "1", "yes")
DATABASE_URL = os.getenv("DATABASE_URL", "")

# Rate Limiting & Reverse Proxy
RATE_LIMIT_REQUESTS = max(1, int(os.getenv("RATE_LIMIT_REQUESTS", "60")))
RATE_LIMIT_WINDOW_SECONDS = max(1, int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60")))
NUM_PROXIES = max(1, int(os.getenv("NUM_PROXIES", "1")))

# CORS Security
cors_raw = os.getenv("CORS_ALLOWED_ORIGINS", "*")
CORS_ALLOWED_ORIGINS = [o.strip() for o in cors_raw.split(",") if o.strip()]

# Caching & Performance
CACHE_MAX_AGE_SECONDS = int(os.getenv("CACHE_MAX_AGE_SECONDS", "3600"))

# Observability
SENTRY_DSN = os.getenv("SENTRY_DSN", "")

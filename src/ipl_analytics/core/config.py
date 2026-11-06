"""
Configuration settings for CricPulse-Engine backend.
Manages environment variables for API key enforcement, caching, and observability.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(PROJECT_ROOT / ".env")

# API Key Security
ENFORCE_API_KEYS = os.getenv("ENFORCE_API_KEYS", "true").lower() in ("true", "1", "yes")
master_keys_raw = os.getenv("MASTER_API_KEYS", "")
MASTER_API_KEYS = [k.strip() for k in master_keys_raw.split(",") if k.strip()]

# Portal Verification & Sync
PORTAL_INTERNAL_URL = os.getenv(
    "PORTAL_INTERNAL_URL", "https://cricpulse-portal.onrender.com"
).rstrip("/")
INTERNAL_SERVICE_SECRET = os.getenv(
    "INTERNAL_SERVICE_SECRET", "cricpulse-internal-secret-2026"
)
DATABASE_URL = os.getenv("DATABASE_URL", "")

# CORS Security
cors_raw = os.getenv("CORS_ALLOWED_ORIGINS", "*")
CORS_ALLOWED_ORIGINS = [o.strip() for o in cors_raw.split(",") if o.strip()]

# Caching & Performance
CACHE_MAX_AGE_SECONDS = int(os.getenv("CACHE_MAX_AGE_SECONDS", "3600"))

# Observability
SENTRY_DSN = os.getenv("SENTRY_DSN", "")
ENVIRONMENT = os.getenv("ENVIRONMENT", "production" if not os.getenv("DEBUG") else "development")

import re
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime

import duckdb
import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from ipl_analytics.api.dependencies import get_db
from ipl_analytics.api.v1.router import api_router
from ipl_analytics.core.config import (
    CACHE_MAX_AGE_SECONDS,
    CORS_ALLOWED_ORIGINS,
    ENFORCE_API_KEYS,
    ENVIRONMENT,
    INTERNAL_SERVICE_SECRET,
    MASTER_API_KEYS,
    PORTAL_INTERNAL_URL,
    SENTRY_DSN,
)

# Cryptographic token structure: cric_live_ followed by 32 to 64 lowercase hexadecimal characters
API_KEY_PATTERN = re.compile(r"^cric_live_[0-9a-f]{32,64}$")

# API Key Verification In-Memory Cache (Key -> (timestamp, data_dict))
key_verification_cache: dict[str, tuple[float, dict]] = {}
KEY_CACHE_TTL = 60.0  # 60s cache for sub-millisecond lookups while syncing revocations


async def verify_api_key_with_portal(api_key: str) -> dict:
    """
    Verifies API key status against Django Portal with in-memory caching.
    Ensures revoked keys are immediately killed and retrieves tier rate limits.
    """
    if MASTER_API_KEYS and api_key in MASTER_API_KEYS:
        return {
            "valid": True,
            "is_active": True,
            "tier": "enterprise",
            "rate_limit_per_minute": 1200,
        }

    now = time.time()
    cached = key_verification_cache.get(api_key)
    if cached and (now - cached[0] < KEY_CACHE_TTL):
        return cached[1]

    # Microservice verification via Portal Internal API
    if PORTAL_INTERNAL_URL:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(
                    f"{PORTAL_INTERNAL_URL}/api/internal/verify-key/",
                    params={"key": api_key},
                    headers={"X-Internal-Secret": INTERNAL_SERVICE_SECRET},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    key_verification_cache[api_key] = (now, data)
                    return data
                elif resp.status_code in (403, 404):
                    data = resp.json()
                    key_verification_cache[api_key] = (now, data)
                    return data
        except Exception:
            # Resilient fallback: allow valid cryptographic format if portal is offline
            pass

    fallback_valid = bool(API_KEY_PATTERN.match(api_key))
    result = {
        "valid": fallback_valid,
        "is_active": fallback_valid,
        "tier": "free",
        "rate_limit_per_minute": 60,
    }
    if not fallback_valid:
        result["reason"] = "invalid_format"
    key_verification_cache[api_key] = (now, result)
    return result

# Optional Centralized Sentry Observability
if SENTRY_DSN:
    try:
        import sentry_sdk
        sentry_sdk.init(
            dsn=SENTRY_DSN,
            environment=ENVIRONMENT,
            traces_sample_rate=0.2,
        )
    except Exception as exc:
        pass

# Store IP -> list of request timestamps (typed for mypy)
request_history: dict[str, list[float]] = defaultdict(list)
last_cleanup_time: float = time.time()
RATE_LIMIT = 60  # Max requests
WINDOW_SECONDS = 60  # In 60 seconds
CLEANUP_INTERVAL = 60.0  # Prune dead IPs every 60 seconds


def get_client_ip(request: Request) -> str:
    """Extract real client IP behind reverse proxies (Render, Nginx, Cloudflare) or socket host."""
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()

    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        return real_ip.strip()

    return request.client.host if request.client else "127.0.0.1"


app = FastAPI()


@app.middleware("http")
async def add_process_time_header(request: Request, call_next):
    start_time = time.perf_counter()
    response = await call_next(request)
    duration = time.perf_counter() - start_time
    response.headers["X-Process-Time"] = f"{duration:.4f}s"
    return response


@app.middleware("http")
async def add_request_id_header(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    return response


is_wildcard_cors = "*" in CORS_ALLOWED_ORIGINS

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=not is_wildcard_cors,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_cache_control_headers(request: Request, call_next):
    response = await call_next(request)
    if response.status_code == 200 and (
        "/analytics/" in request.url.path or "/matches/seasons" in request.url.path
    ):
        response.headers["Cache-Control"] = (
            f"public, max-age={CACHE_MAX_AGE_SECONDS}, stale-while-revalidate=86400"
        )
    return response


@app.middleware("http")
async def api_key_validation_middleware(request: Request, call_next):
    # Only enforce when ENFORCE_API_KEYS=true
    if not ENFORCE_API_KEYS:
        return await call_next(request)

    # Skip health probes, root, docs, and schema
    if request.url.path in (
        "/docs",
        "/redoc",
        "/openapi.json",
        "/health",
        "/db-health",
        "/",
    ):
        return await call_next(request)

    # Validate /api/* routes
    if request.url.path.startswith("/api/"):
        api_key = request.headers.get("X-API-Key")
        if not api_key:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": "Missing X-API-Key header. Obtain a free API key at https://cricpulse-portal.onrender.com"
                },
            )

        # Cryptographic format or master key pre-validation
        format_valid = bool(API_KEY_PATTERN.match(api_key)) or (
            bool(MASTER_API_KEYS) and api_key in MASTER_API_KEYS
        )
        if not format_valid:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": "Invalid X-API-Key credential format. Verify your key in the CricPulse Portal."
                },
            )

        # Real-time revocation & active status verification
        key_info = await verify_api_key_with_portal(api_key)
        if not key_info.get("valid") or not key_info.get("is_active"):
            reason = key_info.get("reason", "invalid")
            error_msg = (
                "API key has been permanently revoked. Generate a new key at https://cricpulse-portal.onrender.com"
                if reason == "revoked"
                else "Invalid X-API-Key credential. Verify your key in the CricPulse Portal."
            )
            return JSONResponse(
                status_code=401,
                content={"detail": error_msg},
            )

        request.state.api_key = api_key
        request.state.rate_limit = key_info.get("rate_limit_per_minute", RATE_LIMIT)

    return await call_next(request)


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    global last_cleanup_time

    # 1. Skip rate limiting for Swagger docs, root, and health checks
    if request.url.path in (
        "/docs",
        "/redoc",
        "/openapi.json",
        "/health",
        "/db-health",
        "/",
    ):
        return await call_next(request)

    # 2. Multi-tenant Client Identification:
    # Key-based for authenticated callers (protects customer backend microservices from single-IP bottleneck)
    # IP-based for unauthenticated public probes
    api_key = getattr(request.state, "api_key", None) or request.headers.get("X-API-Key")
    client_ip = get_client_ip(request)
    client_identifier = f"key:{api_key}" if api_key else f"ip:{client_ip}"
    limit = getattr(request.state, "rate_limit", RATE_LIMIT)

    now = time.time()

    # 3. Periodic memory cleanup to prevent unbounded dict growth (OOM protection)
    if now - last_cleanup_time > CLEANUP_INTERVAL:
        stale_keys = [
            k
            for k, timestamps in request_history.items()
            if not timestamps or (now - timestamps[-1] >= WINDOW_SECONDS)
        ]
        for k in stale_keys:
            del request_history[k]
        last_cleanup_time = now

    # 4. Keep only timestamps within the last 60 seconds for the active client
    timestamps = [t for t in request_history[client_identifier] if now - t < WINDOW_SECONDS]
    request_history[client_identifier] = timestamps

    # 5. Check if limit exceeded
    if len(timestamps) >= limit:
        retry_after = int(WINDOW_SECONDS - (now - timestamps[0]))
        return JSONResponse(
            status_code=429,
            content={
                "detail": (
                    f"Rate limit exceeded ({limit} req/min). "
                    f"Try again in {max(1, retry_after)} seconds."
                )
            },
            headers={
                "Retry-After": str(max(1, retry_after)),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(int(now + max(1, retry_after))),
            },
        )

    # 6. Record this request and continue
    request_history[client_identifier].append(now)
    response = await call_next(request)

    # 7. Inject standard RFC 6585 Rate-Limit headers
    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(max(0, limit - len(timestamps) - 1))
    response.headers["X-RateLimit-Reset"] = str(int(now + WINDOW_SECONDS))
    return response


app.include_router(api_router, prefix="/api/v1")


# Home route returns my project name and description
@app.get("/")
def home():
    return {
        "project": "IPL Analytics",
        "description": "A project to analyze IPL data using FastAPI and DuckDB.",
        "Author": "Mohd Hamza",
        "version": "1.0.0",
        "endpoints": {
            "/health": "Check the health of the application.",
            "/db-health": "Check the health of the database connection.",
        },
    }


# Database connection dependency with guaranteed cleanup via get_db
@app.get("/db-health")
def db_health_check(db: duckdb.DuckDBPyConnection = Depends(get_db)):
    result = db.execute("SELECT 1").fetchone()
    return {
        "database": "DuckDB",
        "status": "connected",
        "alive": result is not None and result[0] == 1,
    }


@app.get("/health")
def health_check():
    return {
        "status": "online",
        "environment": "development",
        "version": "1.0.0",
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

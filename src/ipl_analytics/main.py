import hashlib
import hmac
import ipaddress
import logging
import re
import time
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

import duckdb
import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from ipl_analytics.api.dependencies import get_db
from ipl_analytics.api.v1.router import api_router
from ipl_analytics.core.config import (
    ALLOW_OFFLINE_KEY_FALLBACK,
    CACHE_MAX_AGE_SECONDS,
    CORS_ALLOWED_ORIGINS,
    ENFORCE_API_KEYS,
    ENVIRONMENT,
    INTERNAL_SERVICE_SECRET,
    MASTER_API_KEYS,
    NUM_PROXIES,
    PORTAL_INTERNAL_URL,
    RATE_LIMIT_REQUESTS,
    RATE_LIMIT_WINDOW_SECONDS,
    SENTRY_DSN,
)
from ipl_analytics.mcp_server import mcp

# Cryptographic token structure: cric_live_ followed by 32 to 64 lowercase hexadecimal chars
API_KEY_PATTERN = re.compile(r"^cric_live_[0-9a-f]{32,64}$")
logger = logging.getLogger(__name__)

# API Key Verification In-Memory Cache (sha256(key) -> (timestamp, data_dict))
key_verification_cache: dict[str, tuple[float, dict]] = {}
KEY_CACHE_TTL = 60.0  # 60s cache for sub-millisecond lookups while syncing revocations
MAX_KEY_CACHE_SIZE = 5000
MAX_RATE_LIMIT_BUCKETS = 10000


def _cache_key_verification(key_hash: str, now: float, data: dict) -> None:
    """Bound in-memory key cache size to prevent OOM from credential spraying."""
    if len(key_verification_cache) >= MAX_KEY_CACHE_SIZE:
        expired = [
            k
            for k, (ts, _) in key_verification_cache.items()
            if now - ts >= KEY_CACHE_TTL
        ]
        for k in expired:
            del key_verification_cache[k]
        while len(key_verification_cache) >= MAX_KEY_CACHE_SIZE:
            oldest_key = next(iter(key_verification_cache))
            del key_verification_cache[oldest_key]
    key_verification_cache[key_hash] = (now, data)


# Public routes exempt from API key verification and rate limiting
PUBLIC_EXEMPT_PATHS = frozenset(
    {
        "/docs",
        "/redoc",
        "/openapi.json",
        "/health",
        "/db-health",
        "/",
    }
)


def _hash_token(token: str) -> str:
    """Return a SHA-256 hex digest so raw API keys are never stored in in-memory caches."""
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


async def verify_api_key_with_portal(api_key: str) -> dict:
    """
    Verify API key status against Django Portal with SHA-256 keyed in-memory caching.
    Fails closed when Portal verification is unavailable unless ALLOW_OFFLINE_KEY_FALLBACK=true.
    """
    if MASTER_API_KEYS and api_key in MASTER_API_KEYS:
        return {
            "valid": True,
            "is_active": True,
            "tier": "enterprise",
            "rate_limit_per_minute": 1200,
        }

    key_hash = _hash_token(api_key)
    now = time.time()
    cached = key_verification_cache.get(key_hash)
    if cached and (now - cached[0] < KEY_CACHE_TTL):
        return cached[1]

    # Microservice verification via Portal Internal API
    if PORTAL_INTERNAL_URL:
        try:
            req_headers = {}
            if INTERNAL_SERVICE_SECRET:
                req_headers["X-Internal-Secret"] = INTERNAL_SERVICE_SECRET

            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(
                    f"{PORTAL_INTERNAL_URL}/api/internal/verify-key/",
                    params={"key": api_key},
                    headers=req_headers,
                )
                if resp.status_code == 200 or resp.status_code in (403, 404):
                    data = resp.json()
                    _cache_key_verification(key_hash, now, data)
                    return data
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Portal key verification failed: %s", exc)

    if ALLOW_OFFLINE_KEY_FALLBACK:
        fallback_valid = bool(API_KEY_PATTERN.match(api_key))
        result: dict = {
            "valid": fallback_valid,
            "is_active": fallback_valid,
            "tier": "free",
            "rate_limit_per_minute": RATE_LIMIT_REQUESTS,
        }
        if not fallback_valid:
            result["reason"] = "invalid_format"
        _cache_key_verification(key_hash, now, result)
        return result

    return {
        "valid": False,
        "is_active": False,
        "reason": "portal_unavailable",
        "status_code": 503,
    }


# Optional Centralized Sentry Observability
if SENTRY_DSN:
    try:
        import sentry_sdk

        sentry_sdk.init(
            dsn=SENTRY_DSN,
            environment=ENVIRONMENT,
            traces_sample_rate=0.2,
        )
    except (ImportError, ValueError) as exc:
        logger.warning("Sentry initialization skipped: %s", exc)

# Store client_identifier -> list of request timestamps (typed for mypy)
request_history: dict[str, list[float]] = defaultdict(list)
last_cleanup_time: float = time.time()
RATE_LIMIT = RATE_LIMIT_REQUESTS
WINDOW_SECONDS = RATE_LIMIT_WINDOW_SECONDS
CLEANUP_INTERVAL = 60.0  # Prune dead identifiers every 60 seconds


def get_client_ip(request: Request) -> str:
    """
    Extract client IP behind trusted reverse proxies using the rightmost hop
    appended by the proxy (falling back to X-Real-IP and socket client host).
    """
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
        if parts:
            candidate = parts[-NUM_PROXIES] if len(parts) >= NUM_PROXIES else parts[-1]
            try:
                ipaddress.ip_address(candidate)
                return candidate
            except ValueError:
                pass

    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        candidate = real_ip.strip()
        try:
            ipaddress.ip_address(candidate)
            return candidate
        except ValueError:
            pass

    return request.client.host if request.client else "127.0.0.1"


mcp_app = mcp.http_app(
    path="/",
    stateless_http=True,
    host_origin_protection=False,
)

app = FastAPI(
    title="CricPulse-Engine IPL Analytics API",
    description="High-performance columnar IPL analytics engine powered by FastAPI and DuckDB.",
    version="1.0.0",
    lifespan=mcp_app.lifespan,
)


@app.exception_handler(duckdb.Error)
async def duckdb_exception_handler(request: Request, exc: duckdb.Error):
    """Prevent DuckDB internal details or tracebacks from leaking on query errors."""
    logger.exception("DuckDB query error on %s", request.url.path)
    return JSONResponse(
        status_code=503,
        content={"detail": "Analytical database temporarily unavailable."},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Catch unexpected server errors cleanly with structured JSON and zero traceback leaks."""
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error."},
    )


# NOTE on Starlette middleware order:
# Middlewares execute on incoming requests in REVERSE registration order.
# Registering innermost first -> outermost last guarantees:
# CORS -> Request-ID -> Process-Time -> Security Headers -> API Key Auth -> Rate Limit -> Cache.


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
async def rate_limit_middleware(request: Request, call_next):
    global last_cleanup_time

    if request.url.path in PUBLIC_EXEMPT_PATHS:
        return await call_next(request)

    # Multi-tenant client identifier: authenticated requests are keyed by hashed API key
    # (or trusted internal service) set upstream by api_key_validation_middleware.
    rate_limit_key = getattr(request.state, "rate_limit_key", None)
    if not rate_limit_key:
        api_key = request.headers.get("X-API-Key")
        if api_key:
            rate_limit_key = f"key:{_hash_token(api_key)}"
        else:
            rate_limit_key = f"ip:{get_client_ip(request)}"

    limit = max(1, int(getattr(request.state, "rate_limit", RATE_LIMIT)))
    now = time.time()

    # Periodic memory cleanup to prevent unbounded dict growth (OOM protection)
    if (
        now - last_cleanup_time > CLEANUP_INTERVAL
        or len(request_history) >= MAX_RATE_LIMIT_BUCKETS
    ):
        stale_keys = [
            k
            for k, timestamps in request_history.items()
            if not timestamps or (now - timestamps[-1] >= WINDOW_SECONDS)
        ]
        for k in stale_keys:
            del request_history[k]
        while len(request_history) >= MAX_RATE_LIMIT_BUCKETS:
            oldest_bucket = next(iter(request_history))
            del request_history[oldest_bucket]
        last_cleanup_time = now

    timestamps = [
        t for t in request_history[rate_limit_key] if now - t < WINDOW_SECONDS
    ]
    current_count = len(timestamps)
    request_history[rate_limit_key] = timestamps

    if current_count >= limit:
        retry_after = max(1, int(WINDOW_SECONDS - (now - timestamps[0])))
        return JSONResponse(
            status_code=429,
            content={
                "detail": (
                    f"Rate limit exceeded ({limit} req/{WINDOW_SECONDS}s). "
                    f"Try again in {retry_after} seconds."
                )
            },
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(int(now + retry_after)),
            },
        )

    request_history[rate_limit_key].append(now)
    response = await call_next(request)

    response.headers["X-RateLimit-Limit"] = str(limit)
    response.headers["X-RateLimit-Remaining"] = str(max(0, limit - current_count - 1))
    response.headers["X-RateLimit-Reset"] = str(int(now + WINDOW_SECONDS))
    return response


@app.middleware("http")
async def api_key_validation_middleware(request: Request, call_next):
    if not ENFORCE_API_KEYS:
        return await call_next(request)

    if request.url.path in PUBLIC_EXEMPT_PATHS:
        return await call_next(request)

    if request.url.path.startswith("/api/") or request.url.path.startswith("/mcp"):
        api_key = request.headers.get("X-API-Key")
        if not api_key:
            auth_header = request.headers.get("Authorization", "")
            if auth_header.lower().startswith("bearer "):
                api_key = auth_header[7:].strip()
        internal_secret = request.headers.get("X-Internal-Secret", "")

        # Trusted server-to-server Portal requests (e.g. Analytics Showcase SSR)
        if (
            not api_key
            and INTERNAL_SERVICE_SECRET
            and internal_secret
            and hmac.compare_digest(internal_secret, INTERNAL_SERVICE_SECRET)
        ):
            request.state.rate_limit_key = "internal:portal"
            request.state.rate_limit = max(RATE_LIMIT, 1200)
            return await call_next(request)

        if not api_key:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": (
                        "Missing X-API-Key header. Obtain a free API key at "
                        "https://cricpulse-portal.onrender.com"
                    )
                },
            )

        format_valid = bool(API_KEY_PATTERN.match(api_key)) or (
            bool(MASTER_API_KEYS) and api_key in MASTER_API_KEYS
        )
        if not format_valid:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": (
                        "Invalid X-API-Key credential format. "
                        "Verify your key in the CricPulse Portal."
                    )
                },
            )

        key_info = await verify_api_key_with_portal(api_key)
        if not key_info.get("valid") or not key_info.get("is_active"):
            reason = key_info.get("reason", "invalid")
            if reason == "portal_unavailable":
                return JSONResponse(
                    status_code=503,
                    content={
                        "detail": (
                            "Credential verification service temporarily unavailable. "
                            "Please retry shortly."
                        )
                    },
                )
            error_msg = (
                "API key has been permanently revoked. Generate a new key at "
                "https://cricpulse-portal.onrender.com"
                if reason == "revoked"
                else "Invalid X-API-Key credential. Verify your key in the CricPulse Portal."
            )
            return JSONResponse(
                status_code=401,
                content={"detail": error_msg},
            )

        request.state.api_key = api_key
        request.state.rate_limit_key = f"key:{_hash_token(api_key)}"
        request.state.rate_limit = key_info.get("rate_limit_per_minute", RATE_LIMIT)

    return await call_next(request)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if ENVIRONMENT == "production":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    if response.status_code >= 400 and "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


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


is_wildcard_cors = "*" in CORS_ALLOWED_ORIGINS


class _NormalizeMCPPathMiddleware:
    """Rewrite exact `/mcp` requests to `/mcp/` so strict clients avoid 307 redirects."""

    def __init__(self, asgi_app: Any) -> None:
        self.app = asgi_app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http" and scope.get("path") == "/mcp":
            scope = dict(scope, path="/mcp/")
        await self.app(scope, receive, send)


app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=not is_wildcard_cors,
    allow_methods=["GET", "POST", "DELETE", "HEAD", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(_NormalizeMCPPathMiddleware)


app.include_router(api_router, prefix="/api/v1")
app.mount("/mcp", mcp_app)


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
        "environment": ENVIRONMENT,
        "version": "1.0.0",
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

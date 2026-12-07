from unittest.mock import AsyncMock, MagicMock, patch

import duckdb
import httpx
from fastapi.testclient import TestClient

from ipl_analytics.api.dependencies import get_db
from ipl_analytics.main import (
    _cache_key_verification,
    _hash_token,
    app,
    key_verification_cache,
)

client = TestClient(app)
VALID_TOKEN = "cric_live_9a7b2c4d8e1f0a2b3c4d5e6f7a8b9c0d"


def _mock_active_portal(tier: str = "free", rate_limit: int = 60) -> AsyncMock:
    return AsyncMock(
        return_value={
            "valid": True,
            "is_active": True,
            "tier": tier,
            "rate_limit_per_minute": rate_limit,
        }
    )


def test_public_routes_exempt_from_api_key():
    with (
        patch("ipl_analytics.main.ENFORCE_API_KEYS", True),
        patch("ipl_analytics.main.ENVIRONMENT", "production"),
    ):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["environment"] == "production"

        resp_db = client.get("/db-health")
        assert resp_db.status_code == 200


def test_api_key_enforcement_missing_header_has_security_and_cors_headers():
    with patch("ipl_analytics.main.ENFORCE_API_KEYS", True):
        resp = client.get(
            "/api/v1/matches/seasons",
            headers={"Origin": "https://cricpulse-portal.onrender.com"},
        )
        assert resp.status_code == 401
        assert "Missing X-API-Key" in resp.json()["detail"]
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert "x-request-id" in resp.headers
        assert "x-process-time" in resp.headers
        assert resp.headers.get("access-control-allow-origin") == "*"


def test_api_key_enforcement_invalid_token():
    with patch("ipl_analytics.main.ENFORCE_API_KEYS", True):
        resp = client.get(
            "/api/v1/matches/seasons", headers={"X-API-Key": "fake_token_short"}
        )
        assert resp.status_code == 401
        assert "Invalid X-API-Key" in resp.json()["detail"]


def test_api_key_enforcement_non_hex_or_malicious_token_rejected():
    with patch("ipl_analytics.main.ENFORCE_API_KEYS", True):
        resp1 = client.get(
            "/api/v1/matches/seasons",
            headers={"X-API-Key": "cric_live_non_hex_characters_with_symbols!_123"},
        )
        assert resp1.status_code == 401

        resp2 = client.get(
            "/api/v1/matches/seasons",
            headers={"X-API-Key": "cric_live_' OR 1=1 -- 1234567890abcdef"},
        )
        assert resp2.status_code == 401


def test_api_key_enforcement_valid_token_succeeds_and_caches_by_hash():
    mock_http_resp = MagicMock()
    mock_http_resp.status_code = 200
    mock_http_resp.json.return_value = {
        "valid": True,
        "is_active": True,
        "tier": "pro",
        "rate_limit_per_minute": 300,
    }
    mock_get = AsyncMock(return_value=mock_http_resp)

    with (
        patch("ipl_analytics.main.ENFORCE_API_KEYS", True),
        patch("ipl_analytics.main.PORTAL_INTERNAL_URL", "https://portal.test"),
        patch("ipl_analytics.main.INTERNAL_SERVICE_SECRET", "test-secret"),
        patch("httpx.AsyncClient.get", mock_get),
    ):
        resp1 = client.get(
            "/api/v1/matches/seasons", headers={"X-API-Key": VALID_TOKEN}
        )
        assert resp1.status_code == 200
        assert "seasons" in resp1.json()
        assert mock_get.await_count == 1
        assert VALID_TOKEN not in key_verification_cache
        assert _hash_token(VALID_TOKEN) in key_verification_cache

        # Second call uses cached hashed verification without calling Portal again
        resp2 = client.get(
            "/api/v1/matches/seasons", headers={"X-API-Key": VALID_TOKEN}
        )
        assert resp2.status_code == 200
        assert mock_get.await_count == 1


def test_portal_unavailable_fails_closed_when_offline_fallback_disabled():
    mock_get = AsyncMock(side_effect=httpx.ConnectError("portal offline"))

    with (
        patch("ipl_analytics.main.ENFORCE_API_KEYS", True),
        patch("ipl_analytics.main.ALLOW_OFFLINE_KEY_FALLBACK", False),
        patch("ipl_analytics.main.PORTAL_INTERNAL_URL", "https://portal.test"),
        patch("httpx.AsyncClient.get", mock_get),
    ):
        resp = client.get("/api/v1/matches/seasons", headers={"X-API-Key": VALID_TOKEN})
        assert resp.status_code == 503
        assert "unavailable" in resp.json()["detail"].lower()
        assert _hash_token(VALID_TOKEN) not in key_verification_cache


def test_portal_unavailable_allows_regex_when_offline_fallback_enabled():
    mock_get = AsyncMock(side_effect=httpx.ConnectError("portal offline"))

    with (
        patch("ipl_analytics.main.ENFORCE_API_KEYS", True),
        patch("ipl_analytics.main.ALLOW_OFFLINE_KEY_FALLBACK", True),
        patch("ipl_analytics.main.PORTAL_INTERNAL_URL", "https://portal.test"),
        patch("httpx.AsyncClient.get", mock_get),
    ):
        resp = client.get("/api/v1/matches/seasons", headers={"X-API-Key": VALID_TOKEN})
        assert resp.status_code == 200


def test_internal_service_secret_authenticates_portal_showcase():
    with (
        patch("ipl_analytics.main.ENFORCE_API_KEYS", True),
        patch("ipl_analytics.main.INTERNAL_SERVICE_SECRET", "shared-portal-secret"),
    ):
        resp_ok = client.get(
            "/api/v1/matches/seasons",
            headers={"X-Internal-Secret": "shared-portal-secret"},
        )
        assert resp_ok.status_code == 200

        resp_bad = client.get(
            "/api/v1/matches/seasons",
            headers={"X-Internal-Secret": "wrong-secret"},
        )
        assert resp_bad.status_code == 401


def test_cache_control_headers_injected():
    with patch(
        "ipl_analytics.main.verify_api_key_with_portal", _mock_active_portal("free", 60)
    ):
        resp = client.get("/api/v1/matches/seasons", headers={"X-API-Key": VALID_TOKEN})
        assert resp.status_code == 200
        assert "Cache-Control" in resp.headers
        assert "max-age=" in resp.headers["Cache-Control"]


def test_api_key_revocation_enforced():
    with patch("ipl_analytics.main.verify_api_key_with_portal") as mock_verify:
        mock_verify.return_value = {
            "valid": False,
            "is_active": False,
            "reason": "revoked",
        }
        resp = client.get("/api/v1/matches/seasons", headers={"X-API-Key": VALID_TOKEN})
        assert resp.status_code == 401
        assert "revoked" in resp.json()["detail"].lower()


def test_tier_aware_rate_limit_headers_applied_in_middleware():
    with patch(
        "ipl_analytics.main.verify_api_key_with_portal", _mock_active_portal("pro", 300)
    ):
        resp_pro = client.get(
            "/api/v1/matches/seasons", headers={"X-API-Key": VALID_TOKEN}
        )
        assert resp_pro.status_code == 200
        assert resp_pro.headers["X-RateLimit-Limit"] == "300"
        assert resp_pro.headers["X-RateLimit-Remaining"] == "299"

    with patch(
        "ipl_analytics.main.verify_api_key_with_portal",
        _mock_active_portal("enterprise", 1200),
    ):
        ent_token = "cric_live_11112222333344445555666677778888"
        resp_ent = client.get(
            "/api/v1/matches/seasons", headers={"X-API-Key": ent_token}
        )
        assert resp_ent.status_code == 200
        assert resp_ent.headers["X-RateLimit-Limit"] == "1200"
        assert resp_ent.headers["X-RateLimit-Remaining"] == "1199"


def test_rate_limit_enforced_with_429_and_security_headers():
    with (
        patch(
            "ipl_analytics.main.verify_api_key_with_portal",
            _mock_active_portal("free", 2),
        ),
    ):
        for _ in range(2):
            ok_resp = client.get(
                "/api/v1/matches/seasons", headers={"X-API-Key": VALID_TOKEN}
            )
            assert ok_resp.status_code == 200

        blocked = client.get(
            "/api/v1/matches/seasons", headers={"X-API-Key": VALID_TOKEN}
        )
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers
        assert blocked.headers["X-RateLimit-Limit"] == "2"
        assert blocked.headers["X-RateLimit-Remaining"] == "0"
        assert blocked.headers.get("x-content-type-options") == "nosniff"
        assert "x-request-id" in blocked.headers


def test_rotating_left_x_forwarded_for_cannot_bypass_rate_limit():
    real_ip = "198.51.100.77"
    with (
        patch("ipl_analytics.main.ENFORCE_API_KEYS", False),
        patch("ipl_analytics.main.RATE_LIMIT", 2),
        patch("ipl_analytics.main.NUM_PROXIES", 1),
    ):
        for i in range(2):
            resp = client.get(
                "/api/v1/matches/seasons",
                headers={"X-Forwarded-For": f"10.0.0.{i + 1}, {real_ip}"},
            )
            assert resp.status_code == 200

        blocked = client.get(
            "/api/v1/matches/seasons",
            headers={"X-Forwarded-For": f"10.99.99.99, {real_ip}"},
        )
        assert blocked.status_code == 429


def test_extended_security_headers_and_error_no_store():
    with (
        patch("ipl_analytics.main.ENFORCE_API_KEYS", True),
        patch("ipl_analytics.main.ENVIRONMENT", "production"),
    ):
        resp = client.get("/api/v1/matches/seasons")
        assert resp.status_code == 401
        assert resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert "geolocation=()" in resp.headers.get("permissions-policy", "")
        assert "max-age=31536000" in resp.headers.get("strict-transport-security", "")
        assert resp.headers.get("cache-control") == "no-store"


def test_key_verification_cache_respects_max_size_cap():
    with patch("ipl_analytics.main.MAX_KEY_CACHE_SIZE", 3):
        for i in range(6):
            _cache_key_verification(f"hash_{i}", 1000.0 + i, {"valid": False})
        assert len(key_verification_cache) == 3


def test_duckdb_error_returns_safe_503_without_traceback():
    def _broken_db():
        raise duckdb.IOException("simulated internal db lock path /secret/ipl.duckdb")

    app.dependency_overrides[get_db] = _broken_db
    try:
        resp = client.get("/db-health")
        assert resp.status_code == 503
        body = resp.json()
        assert body["detail"] == "Analytical database temporarily unavailable."
        assert "/secret/" not in resp.text
    finally:
        app.dependency_overrides.pop(get_db, None)

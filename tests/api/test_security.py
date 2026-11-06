from unittest.mock import patch
from fastapi.testclient import TestClient
from ipl_analytics.main import app

client = TestClient(app)


def test_public_routes_exempt_from_api_key():
    with patch("ipl_analytics.main.ENFORCE_API_KEYS", True):
        # Health check does not require API key
        resp = client.get("/health")
        assert resp.status_code == 200

        # DB Health check does not require API key
        resp_db = client.get("/db-health")
        assert resp_db.status_code == 200


def test_api_key_enforcement_missing_header():
    with patch("ipl_analytics.main.ENFORCE_API_KEYS", True):
        resp = client.get("/api/v1/matches/seasons")
        assert resp.status_code == 401
        assert "Missing X-API-Key" in resp.json()["detail"]


def test_api_key_enforcement_invalid_token():
    with patch("ipl_analytics.main.ENFORCE_API_KEYS", True):
        resp = client.get("/api/v1/matches/seasons", headers={"X-API-Key": "fake_token_short"})
        assert resp.status_code == 401
        assert "Invalid X-API-Key" in resp.json()["detail"]


def test_api_key_enforcement_non_hex_or_malicious_token_rejected():
    with patch("ipl_analytics.main.ENFORCE_API_KEYS", True):
        # Non-hex characters or spaces/special chars are blocked
        resp1 = client.get(
            "/api/v1/matches/seasons",
            headers={"X-API-Key": "cric_live_non_hex_characters_with_symbols!_123"},
        )
        assert resp1.status_code == 401

        # Shell injection characters or SQL injection strings in API key are blocked
        resp2 = client.get(
            "/api/v1/matches/seasons",
            headers={"X-API-Key": "cric_live_' OR 1=1 -- 1234567890abcdef"},
        )
        assert resp2.status_code == 401


def test_api_key_enforcement_valid_token_succeeds():
    with patch("ipl_analytics.main.ENFORCE_API_KEYS", True):
        valid_token = "cric_live_9a7b2c4d8e1f0a2b3c4d5e6f7a8b9c0d"
        resp = client.get("/api/v1/matches/seasons", headers={"X-API-Key": valid_token})
        assert resp.status_code == 200
        assert "seasons" in resp.json()


def test_cache_control_headers_injected():
    valid_token = "cric_live_9a7b2c4d8e1f0a2b3c4d5e6f7a8b9c0d"
    resp = client.get("/api/v1/matches/seasons", headers={"X-API-Key": valid_token})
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
        revoked_token = "cric_live_9a7b2c4d8e1f0a2b3c4d5e6f7a8b9c0d"
        resp = client.get(
            "/api/v1/matches/seasons",
            headers={"X-API-Key": revoked_token},
        )
        assert resp.status_code == 401
        assert "revoked" in resp.json()["detail"].lower()


def test_rate_limit_headers_injected():
    valid_token = "cric_live_9a7b2c4d8e1f0a2b3c4d5e6f7a8b9c0d"
    resp = client.get("/api/v1/matches/seasons", headers={"X-API-Key": valid_token})
    assert resp.status_code == 200
    assert "X-RateLimit-Limit" in resp.headers
    assert "X-RateLimit-Remaining" in resp.headers
    assert "X-RateLimit-Reset" in resp.headers

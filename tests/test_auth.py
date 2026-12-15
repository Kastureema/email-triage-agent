import pytest
from fastapi.testclient import TestClient

from app.auth import get_reviewer_keys, parse_keys
from app.main import app


def test_parse_keys():
    assert parse_keys("alice@co.com:k1, bob:k2") == {"k1": "alice@co.com", "k2": "bob"}
    assert parse_keys("") == {} and parse_keys("nocolon,:nokey,noname:") == {}


@pytest.fixture
def anon():
    """A client with NO key. Keys are configured unless a test says otherwise."""
    app.dependency_overrides[get_reviewer_keys] = lambda: {"good-key": "alice"}
    yield TestClient(app)
    app.dependency_overrides.clear()


PROTECTED = [("get", "/api/runs"), ("get", "/api/runs/x"), ("get", "/api/outbox"), ("post", "/api/runs"),
             ("post", "/api/runs/x/decision"), ("post", "/api/triage"), ("post", "/api/triage/batch")]


@pytest.mark.parametrize("method,path", PROTECTED)
def test_protected_endpoints_reject_a_missing_key(anon, method, path):
    assert getattr(anon, method)(path).status_code == 401


@pytest.mark.parametrize("method,path", PROTECTED)
def test_protected_endpoints_reject_a_wrong_key(anon, method, path):
    assert getattr(anon, method)(path, headers={"X-API-Key": "bad"}).status_code == 401


def test_health_and_sample_emails_stay_open(anon):
    assert anon.get("/health").status_code == 200
    assert anon.get("/api/emails").status_code == 200


def test_no_configured_keys_fails_closed():
    app.dependency_overrides[get_reviewer_keys] = lambda: {}
    try:
        r = TestClient(app).get("/api/runs", headers={"X-API-Key": "anything"})
        assert r.status_code == 503 and "REVIEWER_KEYS" in r.json()["detail"]
    finally:
        app.dependency_overrides.clear()

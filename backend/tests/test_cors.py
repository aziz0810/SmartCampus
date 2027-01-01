from fastapi.testclient import TestClient

from app.main import app


def _preflight(origin: str):
    client = TestClient(app)
    try:
        return client.options(
            "/api/v1/auth/login",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
    finally:
        client.close()


def test_local_frontend_origins_pass_auth_preflight():
    for origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
        response = _preflight(origin)

        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert response.headers["access-control-allow-credentials"] == "true"


def test_unlisted_frontend_origin_is_not_allowed():
    response = _preflight("http://untrusted.example")

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers

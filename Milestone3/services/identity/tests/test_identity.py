import jwt
import pytest
from fastapi.testclient import TestClient

from common import auth
from common.app_factory import create_app
from common.db import make_engine
from common.testing import install_test_keys
from services.identity.app import models  # noqa: F401
from services.identity.app.api import router
from services.identity.app.seed import seed_password


@pytest.fixture
def client():
    install_test_keys()
    app = create_app("identity-service", [router], [], enable_relay=False, uses_bus=False,
                     engine=make_engine(url="sqlite://"), start_background=False)
    with app.state.session_factory() as s:
        from services.identity.app.seed import seed
        seed(s)
    return TestClient(app)


def login(c, username="receptionist1"):
    r = c.post("/v1/auth/login", json={"username": username, "password": seed_password()})
    assert r.status_code == 200, r.text
    return r.json()


def test_login_returns_rs256_token_with_role(client):
    body = login(client, "doctor1")
    assert body["token_type"] == "Bearer" and body["expires_in"] == 1800 and body["role"] == "doctor"
    assert body["user"]["doctor_id"] == "D-1001"
    hdr = jwt.get_unverified_header(body["access_token"])
    assert hdr["alg"] == "RS256"
    claims = jwt.decode(body["access_token"], auth.get_public_key(), algorithms=["RS256"],
                        audience=auth.audience(), issuer=auth.issuer())
    assert claims["role"] == "doctor" and claims["doctor_id"] == "D-1001" and "patient_id" not in claims


def test_login_bad_credentials_same_message(client):
    r1 = client.post("/v1/auth/login", json={"username": "nobody1", "password": "whatever123"})
    r2 = client.post("/v1/auth/login", json={"username": "doctor1", "password": "wrongpass123"})
    assert r1.status_code == r2.status_code == 401
    assert r1.json()["error"]["code"] == "AUTH_INVALID" and r1.json()["error"]["message"] == r2.json()["error"]["message"]
    assert client.post("/v1/auth/login", json={"username": "doctor1", "password": "x"}).status_code == 400


def test_me_roles_and_401(client):
    assert client.get("/v1/auth/me").status_code == 401
    tok = login(client)["access_token"]
    me = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {tok}"}).json()
    assert me["role"] == "receptionist" and me["username"] == "receptionist1" and "patient:W" in me["permissions"]
    items = client.get("/v1/roles", headers={"Authorization": f"Bearer {tok}"}).json()["items"]
    assert len(items) == 10


def test_jwks_and_openid(client):
    r = client.get("/.well-known/jwks.json")
    assert r.status_code == 200 and r.json()["keys"][0]["alg"] == "RS256"
    assert "max-age=300" in r.headers["cache-control"]
    assert client.get("/.well-known/openid-configuration").json()["id_token_signing_alg_values_supported"] == ["RS256"]


def test_service_token_flow(client):
    body = {"grant_type": "client_credentials", "client_id": "notification-service",
            "client_secret": "dev-secret-" + "notification-service", "scope": "patient:contact:read"}
    r = client.post("/v1/auth/token", json=body)
    assert r.status_code == 200 and r.json()["scope"] == "patient:contact:read" and r.json()["expires_in"] == 600
    claims = jwt.decode(r.json()["access_token"], auth.get_public_key(), algorithms=["RS256"],
                        audience=auth.audience(), issuer=auth.issuer())
    assert claims["sub"] == "svc:notification-service" and claims["role"] == "service"
    assert client.post("/v1/auth/token", json={**body, "client_secret": "nope"}).status_code == 401
    r = client.post("/v1/auth/token", json={**body, "scope": "lab:ref:read"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_user_admin_rbac_and_crud(client):
    rc = login(client)["access_token"]
    assert client.get("/v1/users", headers={"Authorization": f"Bearer {rc}"}).status_code == 403
    ad = {"Authorization": f"Bearer {login(client, 'admin1')['access_token']}"}
    new = {"username": "newnurse", "password": "longenough1", "role": "nurse", "display_name": "New Nurse"}
    r = client.post("/v1/users", json=new, headers=ad)
    assert r.status_code == 201 and r.json()["active"] is True and "password_hash" not in r.json()
    assert client.post("/v1/users", json=new, headers=ad).status_code == 409
    bad = {**new, "username": "badbind", "patient_id": "P-1001"}
    assert client.post("/v1/users", json=bad, headers=ad).status_code == 422
    sub = r.json()["sub"]
    assert client.put(f"/v1/users/{sub}", json={"active": False}, headers=ad).json()["active"] is False
    assert client.post("/v1/auth/login", json={"username": "newnurse", "password": "longenough1"}).status_code == 401
    assert client.put("/v1/users/U-NOPE0000", json={"active": False}, headers=ad).status_code == 404
    lst = client.get("/v1/users?role=nurse", headers=ad).json()
    assert lst["total"] == 2 and lst["items"][0]["username"] == "newnurse"
    assert client.get("/v1/audit?resource_type=session", headers=ad).status_code == 200

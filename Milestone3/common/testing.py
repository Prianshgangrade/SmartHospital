"""Test helpers: make_test_app(), mint_token(), test keypair."""
from __future__ import annotations

from typing import Any

from sqlalchemy.pool import StaticPool  # noqa: F401

from common import auth
from common.app_factory import create_app
from common.db import make_engine
from common.events.bus import InMemoryBus

_pair: dict[str, str] = {}


def get_test_keypair() -> tuple[str, str]:
    if not _pair:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        _pair["priv"] = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()).decode()
        _pair["pub"] = k.public_key().public_bytes(serialization.Encoding.PEM,
                                                   serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return _pair["pub"], _pair["priv"]




def install_test_keys() -> None:
    pub, priv = get_test_keypair()
    auth.configure_keys(public_pem=pub, private_pem=priv)


def mint_token(role: str, patient_id: str | None = None, sub: str | None = None, doctor_id: str | None = None,
               scope: str | list[str] | None = None, expires_in_s: float | None = None) -> str:
    install_test_keys()
    return auth.issue_token(role, sub or f"u-{role}", patient_id=patient_id, doctor_id=doctor_id, scope=scope,
                            expires_in_s=expires_in_s)


def auth_headers(role: str, patient_id: str | None = None, **kw: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {mint_token(role, patient_id, **kw)}"}


def make_test_app(service_name: str = "test-service", routers: list | None = None, consumers: list | None = None,
                  bus: Any = None, enable_relay: bool = False, **kw: Any):
    """FastAPI app on in-memory SQLite + InMemoryBus; relay/consumers not auto-started (use app.state.relay.run_once()
    and consumer.poll_once()). Returns the app; app.state.session_factory / .bus / .engine are available."""
    install_test_keys()
    engine = make_engine(url="sqlite://")
    return create_app(service_name, routers or [], consumers or [], enable_relay=True,
                      engine=engine, bus=bus or InMemoryBus(), start_background=False, **kw)

"""Identity seed (05 section 7.3, 02 section 14). Idempotent; run: python -m services.identity.app.seed

Password of every synthetic user = env SEED_PASSWORD (fallback DEMO_PASSWORD, then a local-dev default).
Fixture keys (usernames): admin1 (+ alias admin), receptionist1, doctor1..doctor20 (bound to D-1001..D-1020 in
doctor_staff seed order), nurse1, labtech1, pharmacist1, billing1, sre1, patient1 (bound to PAT_DERM = P-1011),
patient01..patient10 (bound to P-1001..P-1010), synthetic-monitor (role patient, unbound).
Service clients: 11 (10 services + orchestrator); secret = env SERVICE_CLIENT_SECRET_<KEY> or dev default
'dev-secret-<client_id>' (local only).
"""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from common import config
from common.db import create_all, make_engine, make_session_factory, service_key, utcnow
from common.ids import new_id

from . import logic
from .models import ServiceClient, User

DEV_DEFAULT_PASSWORD = "Local-Dev-Passw0rd!"


def seed_password() -> str:
    return config.get("SEED_PASSWORD") or config.get("DEMO_PASSWORD") or DEV_DEFAULT_PASSWORD


def client_secret(client_id: str) -> str:
    return config.get("SERVICE_CLIENT_SECRET_" + service_key(client_id)) or f"dev-secret-{client_id}"


def persona_specs() -> list[tuple[str, str, str, str | None, str | None]]:
    """(username, display_name, role, patient_id, doctor_id)"""
    specs: list[tuple[str, str, str, str | None, str | None]] = [
        ("admin1", "Admin One", "administrator", None, None),
        ("admin", "Admin", "administrator", None, None),
        ("receptionist1", "Rhea Rao", "receptionist", None, None),
        ("nurse1", "Nina Nair", "nurse", None, None),
        ("labtech1", "Lakshmi Tech", "lab_technician", None, None),
        ("pharmacist1", "Pranav Pharma", "pharmacist", None, None),
        ("billing1", "Bela Billing", "billing_officer", None, None),
        ("sre1", "Sanjay Sre", "sre", None, None),
        ("patient1", "Patient Derm", "patient", "P-1011", None),
        ("synthetic-monitor", "Synthetic Monitor", "patient", None, None),
    ]
    for i in range(1, 21):
        specs.append((f"doctor{i}", f"Doctor {i}", "doctor", None, f"D-{1000 + i}"))
    for i in range(1, 11):
        specs.append((f"patient{i:02d}", f"Patient {i:02d}", "patient", f"P-{1000 + i}", None))
    return specs


def seed(session: Session, personas: bool = True, clients: bool = True) -> dict[str, str]:
    """Create missing users/clients. Returns {username: sub} of all personas."""
    out: dict[str, str] = {}
    if personas:
        pw_hash = logic.hash_password(seed_password())
        for username, display, role, pid, did in persona_specs():
            u = session.scalars(select(User).where(User.username_key == username.lower())).first()
            if u is None:
                now = utcnow()
                u = User(sub=new_id("U"), username=username, username_key=username.lower(), display_name=display,
                         role=role, password_hash=pw_hash, patient_id=pid, doctor_id=did, active=True,
                         created_at=now, updated_at=now)
                session.add(u)
            out[username] = u.sub
    if clients:
        for cid, scopes in logic.CLIENT_SCOPES.items():
            if session.get(ServiceClient, cid) is None:
                now = utcnow()
                session.add(ServiceClient(client_id=cid, secret_hash=logic.hash_password(client_secret(cid)),
                                          allowed_scopes_json=json.dumps(scopes), active=True,
                                          created_at=now, updated_at=now))
    session.commit()
    return out


def bootstrap(app) -> None:
    """Startup hook: RSA key pair under .work/keys (first start) + users/clients when the users table is empty."""
    import base64
    import hashlib

    from cryptography.hazmat.primitives import serialization

    from common import auth
    auth.get_private_key(generate=True)
    pub = auth.get_public_key()
    der = serialization.load_pem_public_key(pub.encode()).public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    kid = base64.urlsafe_b64encode(hashlib.sha256(der).digest()).decode().rstrip("=")[:16]
    auth.configure_keys(kid=kid)
    with app.state.session_factory() as s:
        if s.scalars(select(User).limit(1)).first() is None or s.get(ServiceClient, "orchestrator") is None:
            seed(s)


def main() -> None:
    eng = make_engine("identity-service")
    create_all(eng)
    sf = make_session_factory(eng)
    with sf() as s:
        out = seed(s)
    print(f"identity seed ok: {len(out)} users")


if __name__ == "__main__":
    main()

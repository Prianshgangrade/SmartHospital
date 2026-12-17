"""T1 / TST-001: 20 parallel bookings of one slot (real threads, file SQLite) -> exactly one 201, 19 x 409."""
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from common import metrics
from common.app_factory import create_app
from common.db import Outbox, make_engine, session_scope
from common.events.bus import InMemoryBus
from common.testing import auth_headers, make_test_app  # noqa: F401
from services.appointment.app.api import router
from services.appointment.app.models import Appointment, SlotClaim


def test_t1_twenty_parallel_bookings_one_wins(tmp_path, ds):
    metrics.reset_totals()
    engine = make_engine(url=f"sqlite:///{(tmp_path / 'appt.db').as_posix()}")
    app = create_app("appointment-service", [router], engine=engine, bus=InMemoryBus(), start_background=False)
    client = TestClient(app)

    def attempt(i: int):
        h = auth_headers("receptionist")
        h["Idempotency-Key"] = f"key-{i}"
        r = client.post("/v1/appointments", json={"patient_id": f"P-{2000 + i}", "slot_id": "SL-1"}, headers=h)
        return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(attempt, range(20)))
    codes = sorted(c for c, _ in results)
    assert codes.count(201) == 1 and codes.count(409) == 19, codes
    assert all(b["error"]["code"] == "DB_CONFLICT" for c, b in results if c == 409)
    with session_scope(app.state.session_factory) as s:
        assert s.scalar(select(func.count()).select_from(Appointment)) == 1
        assert s.scalar(select(func.count()).select_from(SlotClaim)) == 1
        assert s.scalar(select(func.count()).select_from(Outbox).where(Outbox.event_type == "AppointmentBooked")) == 1
    assert metrics.get_total("sh.appointments.booked", channel="reception") == 1

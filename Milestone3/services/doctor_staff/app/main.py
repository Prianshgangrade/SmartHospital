"""doctor-staff-service on :8103  (uvicorn services.doctor_staff.app.main:app --port 8103). Consumes appointment events."""
from common.app_factory import create_app

from . import models  # noqa: F401  (register tables)
from .api import router
from .consumers import make_consumer

app = create_app("doctor-staff-service", [router], [make_consumer()], title="doctor-staff-service")

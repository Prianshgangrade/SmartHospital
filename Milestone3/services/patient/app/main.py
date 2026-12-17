"""patient-service on :8102  (uvicorn services.patient.app.main:app --port 8102). Publishes PatientRegistered."""
from common.app_factory import create_app

from . import models  # noqa: F401  (register tables)
from .api import router

app = create_app("patient-service", [router], [], title="patient-service")

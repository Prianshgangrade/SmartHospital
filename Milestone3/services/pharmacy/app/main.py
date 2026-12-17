"""pharmacy-service (:8107). Run: python -m uvicorn services.pharmacy.app.main:app --port 8107"""
from common.app_factory import create_app
from services.pharmacy.app import models  # noqa: F401  (register tables)
from services.pharmacy.app.api import router
from services.pharmacy.app.consumers import make_consumer

app = create_app("pharmacy-service", [router], [make_consumer()], title="Pharmacy Service")

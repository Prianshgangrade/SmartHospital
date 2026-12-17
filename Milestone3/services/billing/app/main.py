"""billing-service (:8108). Run: python -m uvicorn services.billing.app.main:app --port 8108"""
from common.app_factory import create_app
from services.billing.app import models  # noqa: F401  (register tables)
from services.billing.app.api import router
from services.billing.app.consumers import make_consumer

app = create_app("billing-service", [router], [make_consumer()], title="Billing Service")

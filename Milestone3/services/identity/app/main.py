"""identity-service on :8101  (uvicorn services.identity.app.main:app --port 8101)."""
from common.app_factory import create_app

from . import models  # noqa: F401  (register tables)
from .api import router
from .seed import bootstrap

app = create_app("identity-service", [router], [], enable_relay=False, uses_bus=False,
                 on_startup=[bootstrap], title="identity-service")

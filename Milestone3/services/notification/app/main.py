"""notification-service on :8110 (uvicorn services.notification.app.main:app --port 8110)."""
from common.app_factory import create_app
from services.notification.app import (
                 models,  # noqa: F401
                 scheduler,
)
from services.notification.app.api import router
from services.notification.app.consumers import make_consumer

app = create_app("notification-service", [router], [make_consumer()],
                 on_startup=[scheduler.start], on_shutdown=[scheduler.stop])

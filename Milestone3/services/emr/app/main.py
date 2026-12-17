"""emr-service :8105 (run: python -m uvicorn services.emr.app.main:app --port 8105)."""
from common.app_factory import create_app

from .api import router
from .consumers import make_consumer


def build_app(**kw):
    return create_app("emr-service", [router], [make_consumer()], **kw)


app = build_app()

"""lab-service :8106 (run: python -m uvicorn services.lab.app.main:app --port 8106)."""
from common.app_factory import create_app
from common.db import session_scope

from .api import router
from .consumers import make_consumer, start_scheduler, stop_scheduler
from .service import seed_ranges


def _seed_ranges(app) -> None:
    with session_scope(app.state.session_factory) as s:
        seed_ranges(s)


def build_app(**kw):
    bg = kw.get("start_background", True)
    return create_app("lab-service", [router], [make_consumer()],
                      on_startup=[_seed_ranges] + ([start_scheduler] if bg else []),
                      on_shutdown=[stop_scheduler], **kw)


app = build_app()

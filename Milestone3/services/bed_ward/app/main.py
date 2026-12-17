"""bed-ward-service on :8109 (uvicorn services.bed_ward.app.main:app --port 8109)."""
from common.app_factory import create_app
from services.bed_ward.app import models  # noqa: F401  (register tables)
from services.bed_ward.app.api import install_gauge, router

app = create_app("bed-ward-service", [router], [], on_startup=[install_gauge])

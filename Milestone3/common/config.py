"""Settings: process env wins over repo-root .env (simple KEY=VALUE parser). Never prints values."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
WORK_DIR = Path(os.environ.get("WORK_DIR") or (REPO_ROOT / ".work"))

_dotenv: dict[str, str] | None = None
_service_name: str | None = None


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:]
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k] = v
    return out


def load_dotenv(force: bool = False) -> dict[str, str]:
    """Load .env then .env.generated (later wins). Cached."""
    global _dotenv
    if _dotenv is None or force:
        d: dict[str, str] = {}
        for name in (".env", ".env.generated"):
            d.update(_parse_env_file(REPO_ROOT / name))
        _dotenv = d
    return _dotenv


def get(name: str, default: Any = None) -> Any:
    """Process env first, then .env files, then default. Empty string counts as unset."""
    v = os.environ.get(name)
    if v is None or v == "":
        v = load_dotenv().get(name)
    if v is None or v == "":
        return default
    return v


def get_int(name: str, default: int) -> int:
    try:
        return int(get(name, default))
    except (TypeError, ValueError):
        return default


def get_float(name: str, default: float) -> float:
    try:
        return float(get(name, default))
    except (TypeError, ValueError):
        return default


def get_bool(name: str, default: bool = False) -> bool:
    v = get(name, None)
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def set_service_name(name: str) -> None:
    global _service_name
    _service_name = name


def service_name() -> str:
    return _service_name or get("SERVICE_NAME", "unknown-service")


def env_name() -> str:
    return get("ENV_NAME", "local")


def work_dir(*parts: str) -> Path:
    p = WORK_DIR.joinpath(*parts)
    p.parent.mkdir(parents=True, exist_ok=True) if parts else p.mkdir(parents=True, exist_ok=True)
    return p


class Settings:
    """Attribute-style access: Settings().get('X', default); common fields as properties."""

    def get(self, name: str, default: Any = None) -> Any:
        return get(name, default)

    int = staticmethod(get_int)
    float = staticmethod(get_float)
    bool = staticmethod(get_bool)

    @property
    def service_name(self) -> str:
        return service_name()

    @property
    def env_name(self) -> str:
        return env_name()

    @property
    def log_level(self) -> str:
        return str(get("LOG_LEVEL", "INFO")).upper()

    @property
    def event_max_delivery(self) -> int:
        return get_int("EVENT_MAX_DELIVERY", 5)

    @property
    def outbox_poll_ms(self) -> int:
        return get_int("OUTBOX_POLL_MS", 500)

    @property
    def outbox_batch(self) -> int:
        return get_int("OUTBOX_BATCH", 50)


settings = Settings()

"""Consent-gated preference store (SQLite under .work/). Only keys language and reminder_channel; written only
when the patient has consented to preference storage; forget() removes everything for a patient."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from common import config
from common.errors import RuleViolationError

ALLOWED_KEYS = {"language": None, "reminder_channel": {"sms", "email"}}


class PreferenceStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else config.WORK_DIR / "memory.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS prefs (patient_id TEXT, key TEXT, value TEXT, PRIMARY KEY(patient_id, key))")

    def _db(self):
        return sqlite3.connect(self.path)

    def set(self, patient_id: str, key: str, value: str, *, consent: bool) -> bool:
        """Returns False (nothing stored) without consent. Unknown key/value -> RuleViolationError."""
        if key not in ALLOWED_KEYS or (ALLOWED_KEYS[key] and value not in ALLOWED_KEYS[key]):
            raise RuleViolationError("unsupported preference")
        if not consent:
            return False
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO prefs VALUES (?,?,?)", (patient_id, key, value))
        return True

    def get(self, patient_id: str, *, consent: bool = True) -> dict[str, str]:
        if not consent:
            return {}
        with self._db() as db:
            return dict(db.execute("SELECT key, value FROM prefs WHERE patient_id=?", (patient_id,)).fetchall())

    def forget(self, patient_id: str) -> int:
        with self._db() as db:
            return db.execute("DELETE FROM prefs WHERE patient_id=?", (patient_id,)).rowcount

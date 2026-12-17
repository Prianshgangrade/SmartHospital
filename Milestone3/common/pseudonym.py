"""patient_ref = 'p_' + first 12 hex of HMAC-SHA256(PATIENT_REF_HMAC_KEY, patient_id)  (05 section 6)."""
from __future__ import annotations

import hashlib
import hmac

from common import config

_DEV_KEY = "dev-patient-ref-key"


def patient_ref(patient_id: str | None, key: str | None = None) -> str | None:
    if not patient_id:
        return None
    k = key if key is not None else config.get("PATIENT_REF_HMAC_KEY", _DEV_KEY)
    digest = hmac.new(k.encode("utf-8"), str(patient_id).encode("utf-8"), hashlib.sha256).hexdigest()
    return "p_" + digest[:12]

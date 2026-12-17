from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

MONEY = r"^\d{1,12}(\.\d{1,2})?$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class TariffIn(Strict):
    description: str = Field(min_length=1, max_length=200)
    category: str = Field(pattern="^(consultation|lab|medicine|stay|procedure)$")
    unit_price: str = Field(pattern=MONEY)
    active: bool = True


class ChargeIn(Strict):
    patient_id: str = Field(min_length=1, max_length=24)
    tariff_code: str = Field(min_length=1, max_length=64)
    quantity: int = Field(default=1, gt=0, le=10000)
    encounter_id: str | None = Field(default=None, max_length=24)
    admission_id: str | None = Field(default=None, max_length=24)


class VoidIn(Strict):
    reason: str = Field(min_length=1, max_length=200)


class InvoiceIn(Strict):
    patient_id: str = Field(min_length=1, max_length=24)
    type: str = Field(pattern="^(opd|ipd)$")
    encounter_id: str | None = Field(default=None, max_length=24)
    admission_id: str | None = Field(default=None, max_length=24)


class PaymentIn(Strict):
    invoice_id: str = Field(min_length=1, max_length=24)
    amount: str = Field(pattern=MONEY)
    method: str = Field(pattern="^(cash|card|upi|insurance)$")
    reference: str | None = Field(default=None, max_length=80)


class DocIn(Strict):
    invoice_id: str = Field(min_length=1, max_length=24)
    doc_type: str = Field(pattern="^(claim_form|id_proof|discharge_summary|pre_authorization|lab_reports)$")
    filename: str = Field(min_length=1, max_length=120)


class PrecheckIn(Strict):
    invoice_id: str = Field(min_length=1, max_length=24)


class ClaimIn(Strict):
    invoice_id: str = Field(min_length=1, max_length=24)
    precheck_id: str = Field(min_length=1, max_length=24)


class InsurerIn(Strict):
    policy_number: str = Field(max_length=64)
    amount: str = Field(pattern=MONEY)
    invoice_id: str = Field(min_length=1, max_length=24)

"""Authoritative 19-event schema catalogue and sample payloads (03 section 2 + common/events/topology.py)."""
from __future__ import annotations

import copy
from typing import Any

from common.events.topology import EVENT_TOPIC, PRODUCERS, SUBSCRIPTIONS, TOPICS

ENVELOPE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "urn:sh:event:envelope:v1",
    "title": "EventEnvelope",
    "type": "object",
    "required": [
        "event_id",
        "event_type",
        "event_version",
        "occurred_at",
        "producer",
        "correlation_id",
        "traceparent",
        "patient_ref",
        "data",
    ],
    "properties": {
        "event_id": {
            "type": "string",
            "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
        },
        "event_type": {"type": "string", "pattern": "^[A-Z][A-Za-z]{2,63}$"},
        "event_version": {"type": "integer", "minimum": 1},
        "occurred_at": {
            "type": "string",
            "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]{1,6})?Z$",
        },
        "producer": {"type": "string", "pattern": "^[a-z][a-z-]{2,40}-service$"},
        "correlation_id": {"type": "string", "pattern": "^[A-Za-z0-9._-]{1,64}$"},
        "traceparent": {"type": "string", "pattern": "^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$"},
        "patient_ref": {"type": ["string", "null"], "pattern": "^p_[0-9a-f]{12}$"},
        "data": {"type": "object"},
    },
}

_ID = {"type": "string", "pattern": "^[A-Za-z0-9._-]{1,64}$"}
_ID_OPT = {"type": ["string", "null"], "pattern": "^[A-Za-z0-9._-]{1,64}$"}
_CODE = {"type": "string", "pattern": "^[A-Za-z0-9._-]{1,32}$"}
_TS = {
    "type": "string",
    "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]{1,6})?Z$",
}
_INT0 = {"type": "integer", "minimum": 0}
_INT1 = {"type": "integer", "minimum": 1}
_BOOL = {"type": "boolean"}
_CUR = {"type": "string", "pattern": "^[A-Z]{3}$"}


def _event_entry(producer: str, required: list[str], props: dict[str, Any], example_data: dict[str, Any],
                 *, null_patient_ref: bool = False) -> dict[str, Any]:
    return {
        "producer": producer,
        "required": required,
        "properties": props,
        "null_patient_ref": null_patient_ref,
        "example_data": example_data,
    }


EVENTS: dict[str, dict[str, Any]] = {
    "PatientRegistered": _event_entry(
        "patient-service",
        ["patient_id", "payer_type", "consent_recorded"],
        {"patient_id": _ID, "payer_type": {"type": "string", "enum": ["self", "insured"]}, "consent_recorded": _BOOL},
        {"patient_id": "P-1001", "payer_type": "insured", "consent_recorded": True},
    ),
    "AppointmentBooked": _event_entry(
        "appointment-service",
        ["appointment_id", "patient_id", "doctor_id", "department_id", "slot_id", "slot_start", "slot_end", "channel"],
        {
            "appointment_id": _ID,
            "patient_id": _ID,
            "doctor_id": _ID,
            "department_id": _ID,
            "department_code": _CODE,
            "slot_id": _ID,
            "slot_start": _TS,
            "slot_end": _TS,
            "channel": {"type": "string", "enum": ["agent", "portal", "reception"]},
            "appointment_version": _INT1,
        },
        {
            "appointment_id": "A-1001",
            "patient_id": "P-1001",
            "doctor_id": "D-1005",
            "department_id": "DEP-0002",
            "department_code": "DERM",
            "slot_id": "SL-1001",
            "slot_start": "2026-12-18T03:30:00Z",
            "slot_end": "2026-12-18T04:00:00Z",
            "channel": "agent",
            "appointment_version": 1,
        },
    ),
    "AppointmentRescheduled": _event_entry(
        "appointment-service",
        ["appointment_id", "patient_id", "doctor_id", "department_id", "slot_id", "slot_start", "slot_end",
         "previous_slot_id", "previous_slot_start", "channel"],
        {
            "appointment_id": _ID,
            "patient_id": _ID,
            "doctor_id": _ID,
            "department_id": _ID,
            "slot_id": _ID,
            "slot_start": _TS,
            "slot_end": _TS,
            "previous_slot_id": _ID,
            "previous_slot_start": _TS,
            "channel": {"type": "string", "enum": ["agent", "portal", "reception"]},
            "appointment_version": _INT1,
        },
        {
            "appointment_id": "A-1001",
            "patient_id": "P-1001",
            "doctor_id": "D-1005",
            "department_id": "DEP-0002",
            "slot_id": "SL-1002",
            "slot_start": "2026-12-18T04:00:00Z",
            "slot_end": "2026-12-18T04:30:00Z",
            "previous_slot_id": "SL-1001",
            "previous_slot_start": "2026-12-18T03:30:00Z",
            "channel": "portal",
            "appointment_version": 2,
        },
    ),
    "AppointmentCancelled": _event_entry(
        "appointment-service",
        ["appointment_id", "patient_id", "doctor_id", "department_id", "slot_id"],
        {
            "appointment_id": _ID,
            "patient_id": _ID,
            "doctor_id": _ID,
            "department_id": _ID,
            "slot_id": _ID,
            "slot_start": _TS,
            "reason": _CODE,
            "appointment_version": _INT1,
        },
        {
            "appointment_id": "A-1001",
            "patient_id": "P-1001",
            "doctor_id": "D-1005",
            "department_id": "DEP-0002",
            "slot_id": "SL-1002",
            "slot_start": "2026-12-18T04:00:00Z",
            "reason": "PATIENT_REQUEST",
            "appointment_version": 3,
        },
    ),
    "AppointmentNoShow": _event_entry(
        "appointment-service",
        ["appointment_id", "patient_id", "doctor_id", "department_id", "slot_id"],
        {
            "appointment_id": _ID,
            "patient_id": _ID,
            "doctor_id": _ID,
            "department_id": _ID,
            "slot_id": _ID,
            "slot_start": _TS,
            "appointment_version": _INT1,
        },
        {
            "appointment_id": "A-1002",
            "patient_id": "P-1002",
            "doctor_id": "D-1005",
            "department_id": "DEP-0002",
            "slot_id": "SL-1003",
            "slot_start": "2026-12-18T04:30:00Z",
            "appointment_version": 2,
        },
    ),
    "PatientCheckedIn": _event_entry(
        "appointment-service",
        ["appointment_id", "patient_id", "doctor_id", "department_id", "checked_in_at"],
        {
            "appointment_id": _ID,
            "patient_id": _ID,
            "doctor_id": _ID,
            "department_id": _ID,
            "checked_in_at": _TS,
            "walk_in": _BOOL,
        },
        {
            "appointment_id": "A-1003",
            "patient_id": "P-1001",
            "doctor_id": "D-1001",
            "department_id": "DEP-0001",
            "checked_in_at": "2026-12-17T09:05:00Z",
            "walk_in": False,
        },
    ),
    "LabOrdered": _event_entry(
        "emr-service",
        ["order_id", "encounter_id", "patient_id", "doctor_id", "tests", "priority"],
        {
            "order_id": _ID,
            "encounter_id": _ID,
            "admission_id": _ID_OPT,
            "patient_id": _ID,
            "doctor_id": _ID,
            "tests": {"type": "array", "items": _CODE, "minItems": 1, "maxItems": 20},
            "priority": {"type": "string", "enum": ["routine", "urgent", "stat"]},
        },
        {
            "order_id": "LO-1001",
            "encounter_id": "E-1001",
            "admission_id": None,
            "patient_id": "P-1001",
            "doctor_id": "D-1001",
            "tests": ["HGB", "WBC"],
            "priority": "routine",
        },
    ),
    "PrescriptionIssued": _event_entry(
        "emr-service",
        ["prescription_id", "encounter_id", "patient_id", "doctor_id", "items"],
        {
            "prescription_id": _ID,
            "encounter_id": _ID,
            "admission_id": _ID_OPT,
            "patient_id": _ID,
            "doctor_id": _ID,
            "items": {
                "type": "array",
                "minItems": 1,
                "maxItems": 20,
                "items": {
                    "type": "object",
                    "required": ["drug_id", "quantity"],
                    "properties": {
                        "drug_id": _ID,
                        "dose_mg": {"type": "number", "exclusiveMinimum": 0},
                        "frequency_per_day": _INT1,
                        "days": _INT1,
                        "quantity": _INT1,
                    },
                },
            },
            "allergy_classes": {"type": "array", "items": _CODE, "maxItems": 20},
            "current_medication_drug_ids": {"type": "array", "items": _ID, "maxItems": 20},
        },
        {
            "prescription_id": "RX-1001",
            "encounter_id": "E-1001",
            "admission_id": None,
            "patient_id": "P-1001",
            "doctor_id": "D-1001",
            "items": [{"drug_id": "DR-1", "dose_mg": 500, "frequency_per_day": 2, "days": 5, "quantity": 10}],
            "allergy_classes": [],
            "current_medication_drug_ids": [],
        },
    ),
    "EncounterClosed": _event_entry(
        "emr-service",
        ["encounter_id", "patient_id", "doctor_id", "type", "services"],
        {
            "encounter_id": _ID,
            "admission_id": _ID_OPT,
            "patient_id": _ID,
            "doctor_id": _ID,
            "type": {"type": "string", "enum": ["opd", "ipd", "emergency"]},
            "services": {"type": "array", "items": _CODE, "maxItems": 20},
            "diagnosis_codes": {"type": "array", "items": _CODE, "maxItems": 20},
        },
        {
            "encounter_id": "E-1001",
            "admission_id": None,
            "patient_id": "P-1001",
            "doctor_id": "D-1001",
            "type": "opd",
            "services": ["CONS-GENMED"],
            "diagnosis_codes": ["J02.9"],
        },
    ),
    "LabResultReady": _event_entry(
        "lab-service",
        ["order_id", "patient_id", "tests", "abnormal"],
        {
            "order_id": _ID,
            "encounter_id": _ID,
            "admission_id": _ID_OPT,
            "patient_id": _ID,
            "doctor_id": _ID,
            "tests": {"type": "array", "items": _CODE, "minItems": 1, "maxItems": 20},
            "abnormal": _BOOL,
        },
        {
            "order_id": "LO-1001",
            "encounter_id": "E-1001",
            "admission_id": None,
            "patient_id": "P-1001",
            "doctor_id": "D-1001",
            "tests": ["HGB", "WBC"],
            "abnormal": True,
        },
    ),
    "CriticalLabValueDetected": _event_entry(
        "lab-service",
        ["alert_id", "order_id", "patient_id", "doctor_id", "test_code", "direction"],
        {
            "alert_id": _ID,
            "order_id": _ID,
            "encounter_id": _ID,
            "patient_id": _ID,
            "doctor_id": _ID,
            "test_code": _CODE,
            "direction": {"type": "string", "enum": ["high", "low"]},
            "detected_at": _TS,
        },
        {
            "alert_id": "CA-1001",
            "order_id": "LO-1002",
            "encounter_id": "E-1002",
            "patient_id": "P-1013",
            "doctor_id": "D-1001",
            "test_code": "K",
            "direction": "high",
            "detected_at": "2026-12-17T09:10:00Z",
        },
    ),
    "CriticalLabValueOverdue": _event_entry(
        "lab-service",
        ["alert_id", "order_id", "patient_id", "doctor_id", "test_code", "detected_at"],
        {
            "alert_id": _ID,
            "order_id": _ID,
            "patient_id": _ID,
            "doctor_id": _ID,
            "test_code": _CODE,
            "detected_at": _TS,
        },
        {
            "alert_id": "CA-1001",
            "order_id": "LO-1002",
            "patient_id": "P-1013",
            "doctor_id": "D-1001",
            "test_code": "K",
            "detected_at": "2026-12-17T09:10:00Z",
        },
    ),
    "MedicationDispensed": _event_entry(
        "pharmacy-service",
        ["dispense_id", "prescription_id", "patient_id", "items"],
        {
            "dispense_id": _ID,
            "prescription_id": _ID,
            "encounter_id": _ID,
            "admission_id": _ID_OPT,
            "patient_id": _ID,
            "items": {
                "type": "array",
                "minItems": 1,
                "maxItems": 20,
                "items": {
                    "type": "object",
                    "required": ["drug_id", "quantity", "unit_price_minor"],
                    "properties": {"drug_id": _ID, "quantity": _INT1, "unit_price_minor": _INT0},
                },
            },
        },
        {
            "dispense_id": "DSP-1001",
            "prescription_id": "RX-1001",
            "encounter_id": "E-1001",
            "admission_id": None,
            "patient_id": "P-1001",
            "items": [{"drug_id": "DR-1", "quantity": 10, "unit_price_minor": 200}],
        },
    ),
    "StockBelowReorderLevel": _event_entry(
        "pharmacy-service",
        ["drug_id", "on_hand", "reorder_level"],
        {"drug_id": _ID, "on_hand": _INT0, "reorder_level": _INT0},
        {"drug_id": "DR-LOW", "on_hand": 20, "reorder_level": 20},
        null_patient_ref=True,
    ),
    "PatientAdmitted": _event_entry(
        "bed-ward-service",
        ["admission_id", "patient_id", "ward_id", "bed_id", "ward_type", "admitted_at"],
        {
            "admission_id": _ID,
            "patient_id": _ID,
            "ward_id": _ID,
            "bed_id": _ID,
            "ward_type": {"type": "string", "enum": ["general", "icu", "paediatric", "maternity", "private", "emergency"]},
            "admitted_at": _TS,
        },
        {
            "admission_id": "ADM-1001",
            "patient_id": "P-1015",
            "ward_id": "W-GENA",
            "bed_id": "B-GENA-1",
            "ward_type": "general",
            "admitted_at": "2026-12-17T08:00:00Z",
        },
    ),
    "PatientDischarged": _event_entry(
        "bed-ward-service",
        ["admission_id", "patient_id", "ward_id", "bed_id", "ward_type", "admitted_at", "discharged_at"],
        {
            "admission_id": _ID,
            "patient_id": _ID,
            "ward_id": _ID,
            "bed_id": _ID,
            "ward_type": {"type": "string", "enum": ["general", "icu", "paediatric", "maternity", "private", "emergency"]},
            "admitted_at": _TS,
            "discharged_at": _TS,
        },
        {
            "admission_id": "ADM-1001",
            "patient_id": "P-1015",
            "ward_id": "W-GENA",
            "bed_id": "B-GENA-1",
            "ward_type": "general",
            "admitted_at": "2026-12-15T08:00:00Z",
            "discharged_at": "2026-12-17T13:00:00Z",
        },
    ),
    "AdmissionCancelled": _event_entry(
        "bed-ward-service",
        ["admission_id", "patient_id", "ward_id", "bed_id", "reason"],
        {
            "admission_id": _ID,
            "patient_id": _ID,
            "ward_id": _ID,
            "bed_id": _ID,
            "reason": _CODE,
        },
        {
            "admission_id": "ADM-1002",
            "patient_id": "P-1015",
            "ward_id": "W-GENA",
            "bed_id": "B-GENA-2",
            "reason": "PATIENT_DECLINED",
        },
    ),
    "InvoiceGenerated": _event_entry(
        "billing-service",
        ["invoice_id", "patient_id", "type", "total_minor", "currency"],
        {
            "invoice_id": _ID,
            "patient_id": _ID,
            "encounter_id": _ID_OPT,
            "admission_id": _ID_OPT,
            "type": {"type": "string", "enum": ["opd", "ipd"]},
            "total_minor": _INT0,
            "currency": _CUR,
        },
        {
            "invoice_id": "INV-1001",
            "patient_id": "P-1015",
            "encounter_id": None,
            "admission_id": "ADM-1001",
            "type": "ipd",
            "total_minor": 600000,
            "currency": "INR",
        },
    ),
    "PaymentReceived": _event_entry(
        "billing-service",
        ["payment_id", "invoice_id", "patient_id", "amount_minor", "currency", "method", "invoice_status"],
        {
            "payment_id": _ID,
            "invoice_id": _ID,
            "patient_id": _ID,
            "amount_minor": _INT0,
            "currency": _CUR,
            "method": {"type": "string", "enum": ["cash", "card", "upi", "bank_transfer", "insurer"]},
            "invoice_status": {"type": "string", "enum": ["issued", "partially_paid", "paid", "void"]},
            "balance_minor": _INT0,
        },
        {
            "payment_id": "PAY-1001",
            "invoice_id": "INV-1001",
            "patient_id": "P-1015",
            "amount_minor": 600000,
            "currency": "INR",
            "method": "upi",
            "invoice_status": "paid",
            "balance_minor": 0,
        },
    ),
}


def build_schema(event_type: str) -> dict[str, Any]:
    spec = EVENTS[event_type]
    s = copy.deepcopy(ENVELOPE_SCHEMA)
    s["$id"] = f"urn:sh:event:{event_type}:v1"
    s["title"] = event_type
    s["properties"]["event_type"] = {"const": event_type}
    s["properties"]["event_version"] = {"const": 1}
    s["properties"]["producer"] = {"const": spec["producer"]}
    s["properties"]["patient_ref"] = (
        {"type": "null"} if spec["null_patient_ref"] else {"type": "string", "pattern": "^p_[0-9a-f]{12}$"}
    )
    s["properties"]["data"] = {
        "type": "object",
        "required": spec["required"],
        "properties": spec["properties"],
    }
    return s


def build_example(event_type: str, idx: int) -> dict[str, Any]:
    spec = EVENTS[event_type]
    return {
        "event_id": f"3f1d6a52-8c0e-4b7a-9d21-5a6e0c7b1f{idx:02d}",
        "event_type": event_type,
        "event_version": 1,
        "occurred_at": "2026-12-17T09:15:00Z",
        "producer": spec["producer"],
        "correlation_id": f"c-ex{idx:04d}",
        "traceparent": "00-8f2c4d1e9a7b4c3d8e5f6a7b8c9d0e91-3b7a9c1d5e2f4a60-01",
        "patient_ref": None if spec["null_patient_ref"] else "p_7f3a91c2e4b8",
        "data": spec["example_data"],
    }


def topology_doc() -> dict[str, Any]:
    return {
        "topics": TOPICS,
        "producers": PRODUCERS,
        "event_topic": EVENT_TOPIC,
        "subscriptions": [
            {"topic": t, "subscription": sub, "event_types": evs or TOPICS[t]}
            for t, sub, evs in SUBSCRIPTIONS
        ],
    }

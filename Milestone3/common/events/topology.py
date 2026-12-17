"""Topic / subscription map (03 section 3). Built in; events/topology.json is not required."""
from __future__ import annotations

TOPICS: dict[str, list[str]] = {
    "patient-events": ["PatientRegistered"],
    "appointment-events": ["AppointmentBooked", "AppointmentRescheduled", "AppointmentCancelled",
                           "AppointmentNoShow", "PatientCheckedIn"],
    "emr-events": ["LabOrdered", "PrescriptionIssued", "EncounterClosed"],
    "lab-events": ["LabResultReady", "CriticalLabValueDetected", "CriticalLabValueOverdue"],
    "pharmacy-events": ["MedicationDispensed", "StockBelowReorderLevel"],
    "bed-ward-events": ["PatientAdmitted", "PatientDischarged", "AdmissionCancelled"],
    "billing-events": ["InvoiceGenerated", "PaymentReceived"],
}
EVENT_TOPIC: dict[str, str] = {e: t for t, es in TOPICS.items() for e in es}
PRODUCERS = {"patient-events": "patient-service", "appointment-events": "appointment-service",
             "emr-events": "emr-service", "lab-events": "lab-service", "pharmacy-events": "pharmacy-service",
             "bed-ward-events": "bed-ward-service", "billing-events": "billing-service"}

_A = TOPICS["appointment-events"]
# (topic, subscription, event types or None = all of the topic)
SUBSCRIPTIONS: list[tuple[str, str, list[str] | None]] = [
    ("patient-events", "billing-service", None), ("patient-events", "emr-service", None),
    ("patient-events", "notification-service", None),
    ("appointment-events", "notification-service", ["AppointmentBooked", "AppointmentRescheduled", "AppointmentCancelled"]),
    ("appointment-events", "doctor-staff-service", ["AppointmentBooked", "AppointmentRescheduled", "AppointmentCancelled", "AppointmentNoShow"]),
    ("appointment-events", "emr-service", ["PatientCheckedIn"]),
    ("appointment-events", "operations-agent", None),
    ("emr-events", "lab-service", ["LabOrdered"]), ("emr-events", "pharmacy-service", ["PrescriptionIssued"]),
    ("emr-events", "pharmacy-safety-agent", ["PrescriptionIssued"]),
    ("emr-events", "billing-service", ["EncounterClosed"]), ("emr-events", "clinical-docs-agent", ["EncounterClosed"]),
    ("lab-events", "emr-service", ["LabResultReady"]), ("lab-events", "billing-service", ["LabResultReady"]),
    ("lab-events", "notification-service", None),
    ("lab-events", "lab-results-agent", ["LabResultReady", "CriticalLabValueDetected"]),
    ("pharmacy-events", "billing-service", ["MedicationDispensed"]),
    ("pharmacy-events", "emr-service", ["MedicationDispensed"]),
    ("pharmacy-events", "notification-service", ["StockBelowReorderLevel"]),
    ("pharmacy-events", "operations-agent", ["StockBelowReorderLevel"]),
    ("bed-ward-events", "billing-service", None), ("bed-ward-events", "emr-service", None),
    ("bed-ward-events", "notification-service", ["PatientAdmitted", "PatientDischarged"]),
    ("bed-ward-events", "operations-agent", None),
    ("billing-events", "notification-service", None),
    ("billing-events", "billing-insurance-agent", ["InvoiceGenerated"]),
]


def topic_for(event_type: str) -> str:
    try:
        return EVENT_TOPIC[event_type]
    except KeyError:
        from common.errors import EventSchemaError
        raise EventSchemaError(f"unknown event type {event_type}")


def subscriptions_for(topic: str) -> list[tuple[str, list[str]]]:
    out = []
    for t, s, evs in SUBSCRIPTIONS:
        if t == topic:
            out.append((s, evs or TOPICS[t]))
    return out

"""Container packaging and pinned requirements static checks (group 17: CON)."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent

SERVICES = [
    "identity", "patient", "doctor_staff", "appointment", "emr",
    "lab", "pharmacy", "billing", "bed_ward", "notification",
]
MCPS = [
    "appointment_mcp", "patient_lite_mcp", "emr_read_mcp", "lab_mcp",
    "pharmacy_mcp", "billing_mcp", "operations_metrics_mcp",
]
AGENTS = [
    "concierge", "triage", "clinical_docs", "lab_results",
    "pharmacy_safety", "billing_insurance", "operations",
]


def _all_dockerfiles() -> list[Path]:
    files = [ROOT / "docker" / "Dockerfile.migrate"]
    files += [ROOT / "services" / s / "Dockerfile" for s in SERVICES]
    files += [ROOT / "mcp_servers" / m / "Dockerfile" for m in MCPS]
    files += [ROOT / "agents" / a / "Dockerfile" for a in AGENTS]
    files.append(ROOT / "agents" / "orchestrator" / "Dockerfile")
    return files


def test_CON_pinned_requirements():
    req_dir = ROOT / "requirements"
    for name in ("base.txt", "services.txt", "mcp.txt", "agents.txt", "dev.txt"):
        p = req_dir / name
        assert p.exists(), f"missing requirements/{name}"
        lines = [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines()
                 if ln.strip() and not ln.strip().startswith("#")]
        assert lines, f"empty requirements/{name}"
        for ln in lines:
            assert ln.startswith("-r ") or "==" in ln, f"unpinned requirement in {name}: {ln}"


def test_CON_dockerfiles_non_root_slim_healthcheck_and_no_secrets():
    secret_re = re.compile(r"(PASSWORD|SECRET|API_KEY)\s*=\s*\S+", re.IGNORECASE)
    files = _all_dockerfiles()
    assert len(files) == 26
    for p in files:
        assert p.exists(), f"missing {p}"
        txt = p.read_text(encoding="utf-8")
        assert re.search(r"^FROM\s+python:3\.12\.\d+-slim\b", txt, flags=re.MULTILINE), f"{p}: must use pinned slim python base"
        assert "USER appuser" in txt, f"{p}: must run as non-root USER appuser"
        assert "PYTHONDONTWRITEBYTECODE=1" in txt
        if p.name != "Dockerfile.migrate":
            assert "HEALTHCHECK" in txt, f"{p}: missing HEALTHCHECK"
            assert "/health" in txt
        assert not secret_re.search(txt), f"{p}: must not embed secrets"


def test_CON_compose_unverified_and_valid_yaml():
    compose_path = ROOT / "docker-compose.yml"
    txt = compose_path.read_text(encoding="utf-8")
    assert "UNVERIFIED" in txt
    data = yaml.safe_load(txt)
    svcs = data["services"]
    for name in ("postgres", "otel-collector", "migrate", "orchestrator",
                 "identity-service", "appointment-service", "billing-mcp", "concierge-agent"):
        assert name in svcs
    assert len(svcs) == 28

    vm_path = ROOT / "docker-compose.vm.yml"
    assert vm_path.exists()
    vm_data = yaml.safe_load(vm_path.read_text(encoding="utf-8"))
    assert len(vm_data["services"]) == 26
    assert (
        vm_data["services"]["orchestrator"]["image"]
        == "${DOCKERHUB_USERNAME}/smarthospital-orchestrator:${IMAGE_TAG:-latest}"
    )

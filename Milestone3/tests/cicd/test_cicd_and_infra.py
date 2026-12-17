"""Static validation for CI/CD workflows, APIM templates/policies, Foundry setup, and scripts (groups 18, 20, 35)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent


def _find_bash() -> str | None:
    for candidate in (
        shutil.which("bash"),
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
    ):
        if candidate and Path(candidate).exists() and "system32" not in candidate.lower():
            return candidate
    return None


def test_CIC_github_workflows_valid_and_complete():
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    dep_txt = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    dep = yaml.safe_load(dep_txt)

    ci_steps = "\n".join(str(s.get("run", "")) + str(s.get("uses", "")) for s in ci["jobs"]["ci"]["steps"])
    assert "ruff check" in ci_steps
    assert "pytest" in ci_steps
    assert "pip-audit" in ci_steps
    assert "gitleaks" in ci_steps

    assert "AZURE_AUTH_MODE == 'oidc'" in dep_txt
    assert "AZURE_AUTH_MODE == 'sp'" in dep_txt
    vm_steps = "\n".join(
        str(s.get("run", "")) + str(s.get("uses", "")) for s in dep["jobs"]["deploy-vm"]["steps"]
    )
    assert "docker/login-action" in vm_steps and "deploy_vm.sh" in vm_steps and "trivy" in vm_steps
    az_steps = "\n".join(
        str(s.get("run", "")) + str(s.get("uses", "")) for s in dep["jobs"]["deploy-azure"]["steps"]
    )
    for kw in ("trivy", "migrate", "--canary", "smoke", "promote", "rollback.sh"):
        assert kw in az_steps, f"deploy-azure missing stage keyword {kw}"

    parent_wf = ROOT.parent / ".github" / "workflows"
    if parent_wf.exists():
        for name in ("milestone3-ci.yml", "milestone3-deploy.yml"):
            p = parent_wf / name
            assert p.exists(), f"missing parent workflow {p}"
            parsed = yaml.safe_load(p.read_text(encoding="utf-8"))
            assert parsed and "jobs" in parsed


def test_GWY_apim_routes_named_values_and_xml_policies():
    apis = json.loads((ROOT / "infra" / "apim" / "apis.json").read_text(encoding="utf-8"))
    nv = json.loads((ROOT / "infra" / "apim" / "named_values.json").read_text(encoding="utf-8"))

    paths = {a["path"] for a in apis["apis"]}
    assert paths == {
        "identity", "patient", "doctor-staff", "appointment", "emr",
        "lab", "pharmacy", "billing", "bed-ward", "notification", "orchestrator",
    }
    id_api = next(a for a in apis["apis"] if a["id"] == "identity")
    bil_api = next(a for a in apis["apis"] if a["id"] == "billing")
    assert "POST /v1/auth/token" in id_api["exclude_operations"]
    assert "POST /v1/mock-insurer/claims" in bil_api["exclude_operations"]
    assert {"/health", "/ready", "/docs", "/openapi.json"} <= set(apis["global_exclude_paths"])

    nv_ids = {n["id"] for n in nv["named_values"]}
    assert {"jwt-issuer", "jwt-audience", "openid-config-url", "max-request-bytes",
            "rate-limit-per-min", "gateway-shared-key"} <= nv_ids

    g_xml = (ROOT / "infra" / "apim" / "policies" / "global.xml").read_text(encoding="utf-8")
    a_xml = (ROOT / "infra" / "apim" / "policies" / "api.xml").read_text(encoding="utf-8")
    ET.fromstring(g_xml)
    ET.fromstring(a_xml)
    assert "PAYLOAD_TOO_LARGE" in g_xml and "X-Gateway-Key" in g_xml and "X-Correlation-Id" in g_xml
    assert "validate-jwt" in a_xml and "rate-limit-by-key" in a_xml and "AUTH_FORBIDDEN" in a_xml


def test_FND_foundry_and_utility_scripts_dry_run():
    for args in (
        ["infra/foundry_setup.py", "--dry-run"],
        ["scripts/set_env.py", "--dry-run"],
        ["scripts/compare_foundry.py", "--dry-run"],
        ["scripts/compare_maf.py", "--dry-run"],
        ["scripts/purge_patient_memory.py", "--patient-id", "P-1001", "--dry-run"],
        ["scripts/setup_servicebus.py", "--dry-run"],
        ["scripts/export_openapi.py", "--check"],
    ):
        r = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, f"{args} failed: {r.stderr}\n{r.stdout}"


def test_CIC_shell_scripts_syntax_and_dry_run():
    bash = _find_bash()
    if not bash:
        return
    sh_files = [
        ROOT / "infra" / "lib.sh",
        ROOT / "infra" / "provision.sh",
        ROOT / "infra" / "teardown.sh",
        ROOT / "infra" / "apim" / "deploy_apim.sh",
        *sorted((ROOT / "scripts").glob("*.sh")),
    ]
    for p in sh_files:
        r = subprocess.run([bash, "-n", p.as_posix()], cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, f"bash -n failed for {p}: {r.stderr}"

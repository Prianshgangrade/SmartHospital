"""Documentation completeness, markdown links, OpenAPI export, and architecture boundary tests (group 48)."""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

REQUIRED_DOCS = [
    "README.md",
    "docs/observability.md",
    "docs/design_note.md",
    "docs/test_report.md",
    "docs/demo_script.md",
    "docs/evaluation_report.md",
    "docs/foundry_comparison.md",
    "docs/maf_comparison.md",
    "docs/kb_sources.md",
    "docs/drills/DRL-001.md",
    "docs/drills/DRL-002.md",
    "docs/drills/DRL-003.md",
    "docs/drills/DRL-004.md",
    "docs/drills/DRL-005.md",
    "docs/drills/DRL-006.md",
    "monitoring/runbook.md",
    "monitoring/error_catalogue.md",
    "services/identity/README.md",
    "services/patient/README.md",
    "services/doctor_staff/README.md",
    "services/appointment/README.md",
    "services/emr/README.md",
    "services/lab/README.md",
    "services/pharmacy/README.md",
    "services/billing/README.md",
    "services/bed_ward/README.md",
    "services/notification/README.md",
]

OPENAPI_PATHS = [
    "services/identity/openapi.json",
    "services/patient/openapi.json",
    "services/doctor_staff/openapi.json",
    "services/appointment/openapi.json",
    "services/emr/openapi.json",
    "services/lab/openapi.json",
    "services/pharmacy/openapi.json",
    "services/billing/openapi.json",
    "services/bed_ward/openapi.json",
    "services/notification/openapi.json",
    "agents/orchestrator/openapi.json",
]


def _runtime_py(folder: str) -> list[Path]:
    return [p for p in (ROOT / folder).rglob("*.py") if "tests" not in p.parts and "__pycache__" not in p.parts]


def _imports_in(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    mods: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.append(node.module)
    return mods


def test_DCS_required_docs_and_openapi_present():
    for rel in REQUIRED_DOCS:
        p = ROOT / rel
        assert p.exists() and p.stat().st_size > 40, f"missing or empty doc {rel}"

    for rel in OPENAPI_PATHS:
        p = ROOT / rel
        assert p.exists(), f"missing OpenAPI export {rel}"
        spec = json.loads(p.read_text(encoding="utf-8"))
        assert "paths" in spec and len(spec["paths"]) >= 1

    r = subprocess.run([sys.executable, "scripts/export_openapi.py", "--check"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, f"OpenAPI specs out of sync: {r.stderr}\n{r.stdout}"


def test_DCS_markdown_relative_links_resolve():
    link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
    for rel in ("README.md", "docs/observability.md", "docs/design_note.md", "docs/test_report.md"):
        p = ROOT / rel
        text = p.read_text(encoding="utf-8")
        for target in link_re.findall(text):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_path = target.split("#", 1)[0]
            if not target_path:
                continue
            resolved = (p.parent / target_path).resolve()
            assert resolved.exists() or (ROOT / target_path).exists(), f"broken link {target} in {rel}"


def test_DCS_component_import_boundaries():
    violations: list[tuple[str, str]] = []

    for f in _runtime_py("services"):
        svc = f.relative_to(ROOT).parts[1]
        for m in _imports_in(f):
            if m.startswith("services.") and m != f"services.{svc}" and not m.startswith(f"services.{svc}."):
                violations.append((f.as_posix(), m))
            if any(m == x or m.startswith(x + ".") for x in ("openai", "langchain", "langgraph", "agents", "mcp_servers")):
                violations.append((f.as_posix(), m))

    for f in _runtime_py("mcp_servers"):
        mcp = f.relative_to(ROOT).parts[1]
        for m in _imports_in(f):
            if any(m == x or m.startswith(x + ".") for x in ("sqlalchemy", "psycopg", "services", "agents", "openai", "langgraph")):
                violations.append((f.as_posix(), m))
            if m.startswith("mcp_servers.") and m != f"mcp_servers.{mcp}" and not m.startswith(f"mcp_servers.{mcp}.") and m != "mcp_servers.backend":
                violations.append((f.as_posix(), m))

    for f in _runtime_py("agents"):
        ag = f.relative_to(ROOT).parts[1]
        for m in _imports_in(f):
            if ag != "orchestrator" and any(m == x or m.startswith(x + ".") for x in ("sqlalchemy", "psycopg")):
                violations.append((f.as_posix(), m))
            if any(m == x or m.startswith(x + ".") for x in ("services", "mcp_servers")):
                violations.append((f.as_posix(), m))
            if (
                f.name != "inprocess.py"
                and m.startswith("agents.")
                and m != f"agents.{ag}"
                and not m.startswith(f"agents.{ag}.")
                and m != "agents.base"
                and not m.startswith("agents.base.")
            ):
                violations.append((f.as_posix(), m))

    assert violations == [], f"Boundary violations found: {violations}"


def test_DCS_no_hardcoded_azure_endpoints_or_rule_llm_imports():
    forbidden_hosts = re.compile(r"https?://[a-z0-9-]+\.(openai\.azure\.com|database\.azure\.com|azurecr\.io|search\.windows\.net|servicebus\.windows\.net)")
    for folder in ("common", "services", "mcp_servers", "agents", "guardrails", "rag"):
        for f in _runtime_py(folder):
            txt = f.read_text(encoding="utf-8")
            assert not forbidden_hosts.search(txt), f"hardcoded Azure endpoint in {f}"
    for rule_file in list((ROOT / "guardrails").glob("*.py")) + list((ROOT / "services").glob("*/app/logic.py")) + list((ROOT / "agents").glob("*/rules.py")):
        for m in _imports_in(rule_file):
            assert not (m == "openai" or m.startswith("openai.") or m == "langchain" or m.startswith("langchain.")), (
                f"LLM import {m} forbidden in deterministic module {rule_file}"
            )

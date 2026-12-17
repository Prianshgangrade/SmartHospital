"""Provision or update the Azure AI Foundry billing-insurance agent (D40 / group 35).

Usage:
    python infra/foundry_setup.py [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common import config  # noqa: E402

PROMPT_FILE = ROOT / "agents" / "billing_insurance" / "prompts" / "foundry_v1.md"


def build_agent_spec() -> dict:
    instructions = PROMPT_FILE.read_text(encoding="utf-8") if PROMPT_FILE.exists() else (
        "You are the Smart Hospital Billing and Insurance assistant. Never invent monetary amounts."
    )
    mcp_url = config.get("FOUNDRY_MCP_URL") or config.get("MCP_BILLING_URL", "")
    deployment = config.get("CHAT_DEPLOYMENT", "gpt-6-luna")
    return {
        "name": "billing-insurance-foundry",
        "model": deployment,
        "instructions_chars": len(instructions),
        "instructions": instructions,
        "mcp_server_label": "billing_mcp",
        "mcp_server_url": mcp_url,
    }


def upsert_env_generated(key: str, value: str, path: Path | None = None) -> None:
    target = path or (ROOT / ".env.generated")
    lines = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
    prefix = f"{key}="
    replaced = False
    out = []
    for ln in lines:
        if ln.startswith(prefix):
            out.append(f"{key}={value}")
            replaced = True
        else:
            out.append(ln)
    if not replaced:
        out.append(f"{key}={value}")
    target.write_text("\n".join(out) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Create/update Foundry Billing agent with billing-mcp tool.")
    ap.add_argument("--dry-run", action="store_true", help="Validate spec without calling Azure AI Foundry.")
    args = ap.parse_args(argv)

    spec = build_agent_spec()
    if args.dry_run:
        summary = {k: v for k, v in spec.items() if k != "instructions"}
        summary["dry_run"] = True
        print(json.dumps(summary, indent=2))
        return 0

    endpoint = config.get("FOUNDRY_PROJECT_ENDPOINT")
    if not endpoint:
        print("ERROR: FOUNDRY_PROJECT_ENDPOINT must be set", file=sys.stderr)
        return 2
    if not spec["mcp_server_url"]:
        print("ERROR: FOUNDRY_MCP_URL or MCP_BILLING_URL must be set", file=sys.stderr)
        return 2

    try:
        from azure.ai.projects import AIProjectClient  # type: ignore[import-not-found]
        from azure.identity import DefaultAzureCredential  # type: ignore[import-not-found]
    except ImportError as exc:
        print(f"ERROR: azure-ai-projects is required for live Foundry setup: {exc}", file=sys.stderr)
        return 2

    client = AIProjectClient(endpoint=endpoint, credential=DefaultAzureCredential())
    tools = [{
        "type": "mcp",
        "server_label": spec["mcp_server_label"],
        "server_url": spec["mcp_server_url"],
    }]
    agent = client.agents.create_agent(
        model=spec["model"],
        name=spec["name"],
        instructions=spec["instructions"],
        tools=tools,
    )
    agent_id = getattr(agent, "id", None) or str(agent)
    upsert_env_generated("FOUNDRY_AGENT_ID", agent_id)
    print(json.dumps({"name": spec["name"], "agent_id": agent_id, "dry_run": False}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

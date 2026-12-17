"""Apply the monitoring pack (07 section 1.3). Idempotent (az create-or-update); --dry-run prints the commands only.

Steps: diag group alerts avail workbooks queries budget catalogue all
Token values come from the environment (the shell wrapper sources .env). Names only are printed, never secrets.
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DRY = False
FAILED: list[str] = []

TOKENS = {
    "__SUBSCRIPTION__": "AZ_SUBSCRIPTION_ID", "__RG__": "AZ_RESOURCE_GROUP", "__LOCATION__": "AZ_LOCATION",
    "__LAW_ID__": "AZ_LAW_ID", "__APPI_ID__": "AZ_APPI_ID", "__APIM_ROLE__": "AZ_APIM_NAME",
    "__SB_NAMESPACE__": "AZ_SERVICEBUS_NAME", "__PG_NAME__": "AZ_POSTGRES_NAME", "__ACTION_GROUP_ID__": "AZ_ACTION_GROUP_ID",
    "__ACTION_GROUP_NAME__": "AZ_ACTION_GROUP_NAME", "__GATEWAY_URL__": "GATEWAY_URL", "__APP_PREFIX__": "AZ_APP_PREFIX",
    "__DAILY_TOKEN_BUDGET__": "DAILY_TOKEN_BUDGET", "__DAILY_COST_BUDGET__": "DAILY_COST_BUDGET",
    "__PG_CONN_THRESHOLD__": "PG_CONN_THRESHOLD", "__PRICE_PROMPT_PER_1K__": "PRICE_PROMPT_PER_1K",
    "__PRICE_COMPLETION_PER_1K__": "PRICE_COMPLETION_PER_1K", "__PRICE_EMBED_PER_1K__": "PRICE_EMBED_PER_1K",
    "__WORKING_HOURS_START__": "WORKING_HOURS_START", "__WORKING_HOURS_END__": "WORKING_HOURS_END",
    "__HOSPITAL_TZ__": "HOSPITAL_TZ", "__CRITICAL_ACK_TARGET_MIN__": "CRITICAL_ACK_TARGET_MIN",
    "__ALERT_EMAIL__": "ALERT_EMAIL", "__TEAMS_WEBHOOK_URL__": "TEAMS_WEBHOOK_URL", "__AZ_BUDGET_AMOUNT__": "AZ_BUDGET_AMOUNT",
    "__AZ_BUDGET_EMAIL__": "AZ_BUDGET_EMAIL", "__RG_ID__": "AZ_RG_ID", "__RG_APPS__": "AZ_RG_ID",
    "__SUBSCRIPTION_RG__": "AZ_RG_ID",
}
DEFAULTS = {"DAILY_TOKEN_BUDGET": "200000", "DAILY_COST_BUDGET": "5", "PG_CONN_THRESHOLD": "80", "PRICE_PROMPT_PER_1K": "0.0005",
            "PRICE_COMPLETION_PER_1K": "0.0015", "PRICE_EMBED_PER_1K": "0.00002", "WORKING_HOURS_START": "08:00",
            "WORKING_HOURS_END": "20:00", "HOSPITAL_TZ": "Asia/Kolkata", "CRITICAL_ACK_TARGET_MIN": "10",
            "AZ_ACTION_GROUP_NAME": "sh-alerts", "AZ_APP_PREFIX": ""}


def val(env_name: str) -> str:
    v = os.environ.get(env_name) or DEFAULTS.get(env_name)
    if v is None:
        v = f"<{env_name}>" if DRY else ""
    return v


def subst(text: str) -> str:
    for tok, env in TOKENS.items():
        text = text.replace(tok, val(env))
    return text


def load(path: Path):
    return json.loads(subst(path.read_text(encoding="utf-8")))


def scope_id(scope: str) -> str:
    """Resolve 'containerapp:<name>' / 'servicebus:<ns>' / 'postgres:<name>' to a resource id."""
    base = f"/subscriptions/{val('AZ_SUBSCRIPTION_ID')}/resourceGroups/{val('AZ_RESOURCE_GROUP')}/providers/"
    kind, _, name = scope.partition(":")
    if kind == "containerapp":
        return base + f"Microsoft.App/containerApps/{val('AZ_APP_PREFIX')}{name}"
    if kind == "servicebus":
        return base + f"Microsoft.ServiceBus/namespaces/{name}"
    if kind == "postgres":
        return base + f"Microsoft.DBforPostgreSQL/flexibleServers/{name}"
    return scope


def az(args: list[str], name: str) -> None:
    line = "az " + " ".join(a if " " not in a and len(a) < 60 else '"..."' for a in args)
    if DRY:
        print(f"[dry-run] {name}: {line}")
        return
    try:
        subprocess.run(["az", *args], check=True, capture_output=True, text=True)
        print(f"ok {name}")
    except FileNotFoundError:
        print(f"BLOCKED {name}: az CLI not installed")
        FAILED.append(name)
    except subprocess.CalledProcessError as e:
        print(f"FAILED {name}: {e.stderr.strip().splitlines()[-1] if e.stderr else 'error'}")
        FAILED.append(name)


def step_diag() -> None:
    for res in ("AZ_SERVICEBUS_NAME", "AZ_POSTGRES_NAME", "AZ_CAE_NAME", "AZ_KEYVAULT_NAME"):
        az(["monitor", "diagnostic-settings", "create", "--name", "sh-to-law", "--resource", val(res + "_ID") if os.environ.get(res + "_ID") else f"<resource-id-of-{res}>",
            "--workspace", val("AZ_LAW_ID"), "--metrics", '[{"category":"AllMetrics","enabled":true}]'], f"diag {res}")


def step_group() -> None:
    g = load(HERE / "action_group.json")
    args = ["monitor", "action-group", "create", "--name", g["name"], "--resource-group", val("AZ_RESOURCE_GROUP"), "--short-name", g["short_name"],
            "--action", "email", "oncall", val("ALERT_EMAIL"), "usecommonalertschema"]
    if os.environ.get("TEAMS_WEBHOOK_URL") or DRY:
        args += ["--action", "webhook", "teams", val("TEAMS_WEBHOOK_URL"), "usecommonalertschema"]
    az(args, f"action-group {g['name']}")


def step_alerts() -> None:
    for f in sorted(glob.glob(str(HERE / "alerts" / "alr-*.json"))):
        a = load(Path(f))
        for r in a["rules"]:
            name = f"{a['id'].lower()}-{a['name']}" + (f"-{r['suffix']}" if r.get("suffix") else "")
            if a["kind"] == "budget":
                az(["consumption", "budget", "create", "--budget-name", name, "--amount", str(r["budget_amount"]), "--category", "cost",
                    "--time-grain", "monthly", "--contact-emails", *r["contact_emails"], "--notifications", "80,100"], name)
            elif "metric" in r:
                az(["monitor", "metrics", "alert", "create", "--name", name, "--resource-group", val("AZ_RESOURCE_GROUP"), "--scopes", scope_id(r["scope"]),
                    "--condition", f"{r['aggregation'].lower()} {r['metric']} {'>' if r['operator'] == 'GreaterThan' else '<'} {r['threshold']}",
                    "--severity", str(a["severity"]), "--window-size", "15m", "--evaluation-frequency", "5m", "--action", val("AZ_ACTION_GROUP_ID"),
                    "--tags", "project=smarthospital"], name)
            else:
                az(["monitor", "scheduled-query", "create", "--name", name, "--resource-group", val("AZ_RESOURCE_GROUP"), "--scopes", r["scope"],
                    "--condition", f"count 'q' {'>' if r['operator'] == 'GreaterThan' else '>='} {r['threshold']}",
                    "--condition-query", f"q={r['query']}", "--severity", str(a["severity"]),
                    "--window-duration", r.get("window", a["window"]), "--evaluation-frequency", r.get("frequency", a["frequency"]),
                    "--action-groups", val("AZ_ACTION_GROUP_ID"), "--tags", "project=smarthospital"], name)


def step_avail() -> None:
    for t in load(HERE / "availability.json")["tests"]:
        az(["monitor", "app-insights", "web-test", "create", "--name", t["name"], "--resource-group", val("AZ_RESOURCE_GROUP"),
            "--defined-web-test-name", t["name"], "--location", val("AZ_LOCATION"), "--web-test-kind", "standard", "--frequency", str(t["frequency_sec"]),
            "--timeout", str(t["timeout_sec"]), "--http-verb", t["method"], "--request-url", t["url"], "--expected-http-status-code", str(t["expected_status"]),
            "--locations", "Id=us-va-ash-azr", "Id=emea-nl-ams-azr", "--enabled", "true"], f"web-test {t['name']}")


def step_workbooks() -> None:
    for f in sorted(glob.glob(str(HERE / "workbooks" / "*.json"))):
        p = Path(f)
        wid = str(uuid.uuid5(uuid.NAMESPACE_URL, "smarthospital/" + p.name))
        data = subst(p.read_text(encoding="utf-8"))
        az(["deployment", "group", "create", "--resource-group", val("AZ_RESOURCE_GROUP"), "--template-file", str(HERE / "workbook.arm.json"),
            "--parameters", f"workbookName={wid}", f"displayName={p.stem}", f"serializedData={data}", f"sourceId={val('AZ_APPI_ID')}",
            f"workspaceId={val('AZ_LAW_ID')}"], f"workbook {p.stem}")


def step_queries() -> None:
    pack = json.loads((HERE / "queries" / "pack.json").read_text())
    for q in pack:
        body = subst((HERE / "queries" / q["file"]).read_text(encoding="utf-8"))
        az(["rest", "--method", "put", "--url", f"/subscriptions/{val('AZ_SUBSCRIPTION_ID')}/resourceGroups/{val('AZ_RESOURCE_GROUP')}/providers/"
            f"Microsoft.OperationalInsights/queryPacks/sh-query-pack/queries/{uuid.uuid5(uuid.NAMESPACE_URL, q['id'])}?api-version=2019-09-01",
            "--body", json.dumps({"properties": {"displayName": f"{q['id']} {q['title']}", "body": body, "related": {"categories": ["monitor"]}, "tags": {"project": ["smarthospital"]}}})],
           f"query {q['id']}")


def step_budget() -> None:
    if not os.environ.get("AZ_BUDGET_AMOUNT") and not DRY:
        print("skipped budget: AZ_BUDGET_AMOUNT empty")
        return
    az(["consumption", "budget", "create", "--budget-name", "sh-monthly", "--amount", val("AZ_BUDGET_AMOUNT"), "--category", "cost",
        "--time-grain", "monthly", "--contact-emails", val("AZ_BUDGET_EMAIL")], "budget sh-monthly")


def step_catalogue() -> None:
    src = (ROOT / "context" / "07-observability.md").read_text(encoding="utf-8")
    m = re.search(r"### 5\.2 Error code table.*?\n(\| Code .*?)\n\n", src, re.S)
    print("catalogue source rows:", m.group(1).count("\n") if m else "context not found (kept existing monitoring/error_catalogue.md)")


STEPS = {"diag": step_diag, "group": step_group, "alerts": step_alerts, "avail": step_avail, "workbooks": step_workbooks,
         "queries": step_queries, "budget": step_budget, "catalogue": step_catalogue}


def main(argv: list[str]) -> int:
    global DRY
    DRY = "--dry-run" in argv
    steps = [a for a in argv if not a.startswith("--")] or ["all"]
    if steps == ["all"]:
        steps = ["diag", "group", "alerts", "avail", "workbooks", "queries", "budget"]
    for s in steps:
        if s not in STEPS:
            print("unknown step", s)
            return 2
        print(f"== {s}")
        STEPS[s]()
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

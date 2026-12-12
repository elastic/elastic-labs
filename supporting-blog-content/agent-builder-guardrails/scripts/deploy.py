#!/usr/bin/env python3
"""Deploy the Agent Builder guard rails: content guardrail plus usage guard.

Idempotent. Safe to re-run. A default run creates indices, the end-user role and
the three workflows. Anything that changes live agent behaviour is opt-in:

  --sample-data     load sample policy rows (_default, alice, bob, carol)
  --enable-tracing  turn on Agent Builder trace collection with real conversation IDs
                    (agentBuilder:tracing:includeRealIds); the meter needs both
  --trace-user-data also put the user name on traces (agentBuilder:tracing:includeUserData);
                    the meter needs it on Serverless, where it can't read .chat-conversations
  --attach          put prompt_guardrail then agent_usage_guard at the front of the
                    space-wide pre-execution list (affects EVERY agent in the space).
                    Workflows already in the list are kept, after the guards.
  --attach-guard    same as --attach but the usage guard only
  --attach-guardrail same as --attach but the content guardrail only

Space: set KIBANA_SPACE_ID in .env. The role and the meter's trace index follow it.

Usage:
  uv run scripts/deploy.py [--sample-data] [--enable-tracing] [--attach]
"""

import argparse
import json
import pathlib

from common import SPACE_ID, die, es, kbn, list_workflows, version_tuple
from render import render

ROOT = pathlib.Path(__file__).resolve().parent.parent
GUARDRAIL, GUARD, METER = "prompt_guardrail", "agent_usage_guard", "agent_usage_meter"
SPACE = SPACE_ID or "default"


def load(rel):
    return (ROOT / rel).read_text()


def ensure_index(name, mapping_file):
    status, _ = es("HEAD", f"/{name}", ok=(200, 404))
    body = json.loads(load(mapping_file))
    if status == 200:
        # Adds fields that are new in this version (such as policy.group); existing data is untouched.
        es("PUT", f"/{name}/_mapping", body["mappings"])
        print(f"  index {name}: exists, mapping brought up to date")
        return
    es("PUT", f"/{name}", body)
    print(f"  index {name}: created")


def ensure_usage_pipeline():
    es(
        "PUT",
        "/_ingest/pipeline/agentbuilder-usage-stamp",
        json.loads(load("setup/pipeline_usage.json")),
    )
    ensure_index("agentbuilder-usage", "setup/index_usage.json")
    ensure_index("agentbuilder-tokens", "setup/index_tokens.json")
    # final_pipeline cannot be skipped by a request, unlike default_pipeline.
    # Set it on existing indices too, so older deployments pick it up.
    es(
        "PUT",
        "/agentbuilder-usage/_settings",
        {"index.final_pipeline": "agentbuilder-usage-stamp"},
    )
    print(
        "  pipeline agentbuilder-usage-stamp: set as final pipeline on agentbuilder-usage"
    )


def current_pre_execution_ids():
    _, body = kbn("GET", "/internal/kibana/settings")
    entry = body.get("settings", {}).get("agentBuilder:prePromptWorkflowIds", {})
    value = entry.get("userValue", [])
    return list(value) if isinstance(value, list) else []


def ensure_role():
    # One role serves every space the guards are deployed to: keep the spaces
    # granted by earlier deployments and add this one.
    role = json.loads(load("setup/role_ab_user.json"))
    status, existing = kbn("GET", "/api/security/role/ab_user", ok=(200, 404))
    spaces = {SPACE}
    if status == 200:
        for k in existing.get("kibana", []):
            spaces.update(k.get("spaces", []))
    for k in role["kibana"]:
        k["spaces"] = sorted(spaces)
    kbn("PUT", "/api/security/role/ab_user", role)
    print(
        f"  role ab_user: created or updated (Kibana privileges in spaces {', '.join(sorted(spaces))})"
    )


def sample_data():
    payload = load("sample-data/policy.ndjson")
    _bulk(payload)
    print("  sample policy rows: loaded (_default, alice, bob, carol)")


def _bulk(payload):
    import requests
    from common import API_KEY, ADMIN_PASSWORD, ADMIN_USER, ES_URL

    headers = {"content-type": "application/x-ndjson"}
    kw = {}
    if API_KEY:
        headers["Authorization"] = f"ApiKey {API_KEY}"
    else:
        kw["auth"] = (ADMIN_USER, ADMIN_PASSWORD)
    r = requests.post(
        f"{ES_URL}/_bulk?refresh=true", data=payload, headers=headers, timeout=60, **kw
    )
    r.raise_for_status()
    if r.json().get("errors"):
        raise RuntimeError(r.text[:500])


def workflow_ids():
    return {w["name"]: w["id"] for w in list_workflows()}


def upsert_workflow(name, yaml_text):
    ids = workflow_ids()
    if name in ids:
        _, body = kbn(
            "PUT", f"/api/workflows/workflow/{ids[name]}", {"yaml": yaml_text}
        )
        wid, verb = ids[name], "updated"
    else:
        _, body = kbn("POST", "/api/workflows/workflow", {"yaml": yaml_text})
        wid, verb = body["id"], "created"
    print(f"  workflow {name}: {verb} ({wid})")
    if body.get("valid") is False:
        raise RuntimeError(
            f"workflow {name} failed validation: {json.dumps(body)[:500]}"
        )
    return wid


def set_settings(changes):
    kbn("POST", "/internal/kibana/settings", {"changes": changes})


def preflight():
    """Stop early, with a reason, if the stack can't run the guards."""
    _, status = kbn("GET", "/api/status")
    v = status.get("version", {}).get("number", "")
    if not v:
        die("could not read the Kibana version from /api/status")
    if version_tuple(v) < (9, 4):
        die(f"Kibana {v}: pre-execution workflows need 9.4 or later")
    _, lic = es("GET", "/_license")
    kind = lic.get("license", {}).get("type", "")
    if kind not in ("enterprise", "trial"):
        die(
            f"license is '{kind}': Workflows and Agent Builder need Enterprise or a trial"
        )
    flavor = status.get("version", {}).get("build_flavor", "")
    print(
        f"  Kibana {v}{' (Serverless)' if flavor == 'serverless' else ''}, license {kind}"
    )
    return flavor == "serverless"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample-data", action="store_true")
    ap.add_argument("--enable-tracing", action="store_true")
    ap.add_argument("--trace-user-data", action="store_true")
    ap.add_argument(
        "--on-error",
        choices=["block", "allow"],
        default="block",
        help="what both guards do when one of their own steps fails: block (fail closed, default) or allow (fail open)",
    )
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--attach", action="store_true")
    g.add_argument("--attach-guard", action="store_true")
    g.add_argument("--attach-guardrail", action="store_true")
    a = ap.parse_args()

    print(f"Space: {SPACE}")
    serverless = preflight()
    if serverless and not a.trace_user_data:
        print(
            "  note: on Serverless the meter can't read .chat-conversations, so token rows"
            " need --trace-user-data to name their owner"
        )
    print("Indices")
    ensure_usage_pipeline()
    ensure_index("agentbuilder-policy", "setup/index_policy.json")
    print("Role")
    ensure_role()
    if a.sample_data:
        print("Sample data")
        sample_data()
    print("Workflows")
    guardrail = render(json.loads(load("config/guardrail.json")))
    guard = load("workflows/agent_usage_guard.yaml")
    if a.on_error != "block":
        guardrail = guardrail.replace(
            "  on_error: block\n", f"  on_error: {a.on_error}\n", 1
        )
        guard = guard.replace("  on_error: block\n", f"  on_error: {a.on_error}\n", 1)
    print(f"  on_error for both guards: {a.on_error}")
    guardrail_id = upsert_workflow(GUARDRAIL, guardrail)
    guard_id = upsert_workflow(GUARD, guard)
    meter = load("workflows/agent_usage_meter.yaml")
    if SPACE != "default":
        meter = meter.replace("otel-default", f"otel-{SPACE}")
        print(f"  meter trace index: traces-agent_builder.otel-{SPACE}")
    upsert_workflow(METER, meter)

    changes = {}
    if a.enable_tracing or a.trace_user_data:
        changes["agentBuilder:experimentalFeatures"] = True
        changes["agentBuilder:tracing:enabled"] = True
        changes["agentBuilder:tracing:includeRealIds"] = True
    if a.trace_user_data:
        changes["agentBuilder:tracing:includeUserData"] = True
    if changes:
        print("Settings")
        set_settings(changes)
        print("  " + ", ".join(changes))
    if a.attach or a.attach_guard or a.attach_guardrail:
        print("Attach")
        current = current_pre_execution_ids()
        # A guard that is already attached stays attached; content guard first.
        guards = [
            i
            for flag, i in (
                (a.attach or a.attach_guardrail, guardrail_id),
                (a.attach or a.attach_guard, guard_id),
            )
            if flag or i in current
        ]
        others = [i for i in current if i not in (guardrail_id, guard_id)]
        ids = guards + others
        set_settings(
            {
                "agentBuilder:experimentalFeatures": True,
                "agentBuilder:prePromptWorkflowIds": ids,
            }
        )
        print(f"  space-wide pre-execution workflows, in order: {ids}")
        if others:
            print(
                f"  kept {len(others)} workflow(s) that were already attached, after the guards"
            )
    print("Done. Next: grant the ab_user role to end users, then run scripts/verify.py")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        die(str(e))

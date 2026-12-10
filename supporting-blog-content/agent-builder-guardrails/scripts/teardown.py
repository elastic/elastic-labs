#!/usr/bin/env python3
"""Detach and remove the guardrail and usage guard.

Order matters: the guards are detached from the space BEFORE the workflow is
deleted. Deleting or disabling an attached pre-execution workflow makes every
message to every agent in the space fail.

  --drop-data   also delete the usage, tokens and policy indices (destroys usage
                history and hand-edited limits). Asks for confirmation unless --yes.
  --drop-role   also remove this space from the ab_user role, and delete the
                role once no space uses it

Only the three guard workflows are removed from the space's pre-execution list.
Other workflows in that list are left attached.
"""
import argparse

from common import SPACE_ID, die, es, kbn, list_workflows

NAMES = ("prompt_guardrail", "agent_usage_guard", "agent_usage_meter")
INDICES = ("agentbuilder-usage", "agentbuilder-tokens", "agentbuilder-policy")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--drop-data", action="store_true")
    ap.add_argument("--drop-role", action="store_true")
    ap.add_argument(
        "--yes", action="store_true", help="skip the --drop-data confirmation"
    )
    a = ap.parse_args()

    if a.drop_data and not a.yes:
        answer = input(
            f"Delete indices {', '.join(INDICES)}? This cannot be undone. Type 'delete' to confirm: "
        )
        if answer.strip() != "delete":
            print("aborted, nothing changed")
            return

    ours = {w["id"]: w["name"] for w in list_workflows() if w["name"] in NAMES}
    _, settings = kbn("GET", "/internal/kibana/settings")
    attached = (
        settings.get("settings", {})
        .get("agentBuilder:prePromptWorkflowIds", {})
        .get("userValue", [])
        or []
    )
    keep = [i for i in attached if i not in ours]
    kbn(
        "POST",
        "/internal/kibana/settings",
        {"changes": {"agentBuilder:prePromptWorkflowIds": keep}},
    )
    print(
        f"detached the guards; {len(keep)} other pre-execution workflow(s) left attached"
    )

    for wid, name in ours.items():
        kbn("DELETE", f"/api/workflows/workflow/{wid}", ok=(200, 204))
        print(f"deleted workflow {name}")

    if a.drop_data:
        for idx in INDICES:
            es("DELETE", f"/{idx}", ok=(200, 404))
            print(f"deleted index {idx}")
    if a.drop_role:
        # The role can serve several spaces. Remove this space from it, and delete
        # the role only when no space is left.
        space = SPACE_ID or "default"
        status, role = kbn("GET", "/api/security/role/ab_user", ok=(200, 404))
        if status == 404:
            print("role ab_user: not found")
            return
        kibana = []
        for k in role.get("kibana", []):
            k["spaces"] = [s for s in k.get("spaces", []) if s != space]
            if k["spaces"]:
                kibana.append(k)
        if kibana:
            body = {"elasticsearch": role["elasticsearch"], "kibana": kibana}
            kbn("PUT", "/api/security/role/ab_user", body)
            print(f"removed space {space} from role ab_user; other spaces keep it")
        else:
            kbn("DELETE", "/api/security/role/ab_user", ok=(200, 204, 404))
            print("deleted role ab_user")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        die(str(e))

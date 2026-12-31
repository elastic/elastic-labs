"""Build replay templates from real OTLP captures (one record per event type and agent).

Usage: python extract_templates.py <captures-dir> templates.json
The captures are the collector file-exporter output of one real session per agent
(claude-logs.jsonl, codex-logs.jsonl, gemini-logs.jsonl), already anonymized.
"""

import json
import sys
from pathlib import Path

WANTED = {
    "claude": {"api_request", "user_prompt", "tool_result"},
    "codex": {
        "codex.conversation_starts",
        "codex.user_prompt",
        "codex.sse_event",
        "codex.tool_result",
    },
    "gemini": {
        "gemini_cli.user_prompt",
        "gemini_cli.api_response",
        "gemini_cli.tool_call",
    },
}


def attr(rec, key):
    for a in rec.get("attributes", []):
        if a["key"] == key:
            return next(iter(a["value"].values()), None)
    return None


def pick(agent, name, rec):
    """Choose the most useful example of each event type."""
    if name == "tool_result":  # the Claude commit, which carries vcs.ref.head.revision
        return attr(rec, "vcs.ref.head.revision") is not None
    if name == "codex.sse_event":
        return (
            attr(rec, "event.kind") == "response.completed"
            and attr(rec, "ttft_ms") is not None
        )
    if name == "codex.tool_result":
        return attr(rec, "tool_name") == "exec_command" and "git commit" in (
            attr(rec, "arguments") or ""
        )
    if name == "gemini_cli.tool_call":
        return attr(rec, "function_name") == "run_shell_command" and "git commit" in (
            attr(rec, "function_args") or ""
        )
    if name == "gemini_cli.api_response":
        return attr(rec, "role") == "main"
    return True


def main(captures, out):
    templates = {}
    for agent, names in WANTED.items():
        found = {}
        for line in Path(captures, f"{agent}-logs.jsonl").read_text().splitlines():
            for rl in json.loads(line)["resourceLogs"]:
                for sl in rl["scopeLogs"]:
                    for rec in sl["logRecords"]:
                        name = attr(rec, "event.name")
                        if (
                            name in names
                            and name not in found
                            and pick(agent, name, rec)
                        ):
                            found[name] = {
                                "resource": rl["resource"],
                                "scope": sl["scope"],
                                "record": rec,
                            }
        missing = names - found.keys()
        if missing:
            sys.exit(f"{agent}: no template for {sorted(missing)}")
        templates[agent] = found
    Path(out).write_text(json.dumps(templates, indent=1))
    print(f"wrote {out}: " + ", ".join(f"{a}={len(t)}" for a, t in templates.items()))


if __name__ == "__main__":
    main(*sys.argv[1:3])

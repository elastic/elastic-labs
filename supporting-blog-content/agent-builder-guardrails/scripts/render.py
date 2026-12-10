#!/usr/bin/env python3
"""Render the guardrail workflow from templates/ and config/guardrail.json.

  uv run scripts/render.py              write dist/prompt_guardrail.yaml
  uv run scripts/render.py --check      fail if dist/ is out of date (for CI)
  uv run scripts/render.py --config <file> --out <dir>

dist/ holds ready-to-use YAML. Paste it into Kibana (Workflows, create) or POST it
to /api/workflows/workflow. The static workflows in workflows/ need no rendering.
"""
import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def cond(var, phrases):
    return " or ".join(f"{var} contains '{x.lower()}'" for x in phrases)


def render(cfg):
    for x in (
        cfg["restricted_phrases"]
        + cfg["injection_phrases"]
        + [i["marker"] for i in cfg["identifiers"]]
    ):
        if "'" in x or "\n" in x:
            raise SystemExit(
                f"config value {x!r} must not contain a single quote or newline"
            )
    if "'" in cfg["identifier_pattern"]:
        raise SystemExit("identifier_pattern must not contain a single quote")
    ids = cfg["identifiers"]
    pattern = f"(?<marker>{cfg['identifier_pattern']})" if ids else "(?<marker>(?!x)x)"
    branches = (
        "\n".join(
            f"        {{%- elsif t contains '\"{i['marker'].lower()}\"' -%}}{i['reason']}"
            for i in ids
        )
        or "        {%- elsif false -%}unused"
    )
    out = (ROOT / "templates/prompt_guardrail.yaml.tmpl").read_text()
    for k, v in {
        "__IDENTIFIER_PATTERN__": pattern,
        "__IDENTIFIER_BRANCHES__": branches,
        "__RESTRICTED_CONDITION__": cond("p", cfg["restricted_phrases"]) or "false",
        "__INJECTION_CONDITION__": cond("p", cfg["injection_phrases"]) or "false",
        "__RESTRICTED_MESSAGE__": cfg["restricted_message"],
    }.items():
        out = out.replace(k, v)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config/guardrail.json"))
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    text = render(json.loads(pathlib.Path(a.config).read_text()))
    dest = pathlib.Path(a.out) / "prompt_guardrail.yaml"
    if a.check:
        if not dest.exists() or dest.read_text() != text:
            sys.exit(f"{dest} is out of date; run scripts/render.py")
        print("dist is up to date")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text)
    print(f"wrote {dest}")


if __name__ == "__main__":
    main()

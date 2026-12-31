"""Create or update the "Coding agents: cost, commits and deploys" dashboard (Kibana Dashboards API, 9.6).

usage: KIBANA_URL=... KIBANA_API_KEY=... python build_dashboard.py [from] [to]
Every panel is an ES|QL visualization; queries.esql holds the same queries for Discover.
"""

import json
import os
import sys
import uuid
from pathlib import Path

import requests

DASH_ID = "coding-agents-overview"
FROM = sys.argv[1] if len(sys.argv) > 1 else "now-30d"
TO = sys.argv[2] if len(sys.argv) > 2 else "now"

AGENT_LOGS = "logs-claude_code.events.otel-*, logs-codex.otel-*, logs-gemini_cli.otel-*"
DEPLOYS = "traces-generic.otel-codingagents"

# One row per model request, with a cost in USD for every agent.
REQUESTS = f"""FROM {AGENT_LOGS}
| WHERE gen_ai.usage.output_tokens IS NOT NULL
| LOOKUP JOIN coding-agent-prices ON gen_ai.request.model
| EVAL agent = COALESCE(gen_ai.agent.name, service.name),
       cached = COALESCE(gen_ai.usage.cache_read.input_tokens, 0),
       cost_usd = COALESCE(claude_code.events.cost_usd,
         ((gen_ai.usage.input_tokens - cached) * input_usd_per_mtok
          + cached * cached_input_usd_per_mtok
          + gen_ai.usage.output_tokens * output_usd_per_mtok) / 1000000)"""

# Agent spend and successful production deploys per repository.
PER_REPO = f"""FROM {AGENT_LOGS}, {DEPLOYS}
| EVAL is_deploy = COALESCE(cicd.pipeline.task.type == "deploy" AND deployment.environment.name == "production"
         AND cicd.pipeline.task.run.result == "success", false),
       repo = COALESCE(vcs.repository.name, MV_LAST(SPLIT(service.namespace, "/")))
| WHERE gen_ai.usage.output_tokens IS NOT NULL OR is_deploy
| LOOKUP JOIN coding-agent-prices ON gen_ai.request.model
| EVAL cached = COALESCE(gen_ai.usage.cache_read.input_tokens, 0),
       cost_usd = COALESCE(claude_code.events.cost_usd,
         ((gen_ai.usage.input_tokens - cached) * input_usd_per_mtok
          + cached * cached_input_usd_per_mtok
          + gen_ai.usage.output_tokens * output_usd_per_mtok) / 1000000)
| STATS spend_usd = SUM(cost_usd),
        deploys = COUNT(*) WHERE is_deploy BY repo
| WHERE repo IS NOT NULL"""

# Commits whose SHA reached a production deploy (Claude Code and Codex log the SHA; Gemini CLI does not).
SHIPPED = f"""FROM logs-claude_code.events.otel-*, logs-codex.otel-*, {DEPLOYS}
| EVAL is_deploy = COALESCE(cicd.pipeline.task.type == "deploy" AND deployment.environment.name == "production"
         AND cicd.pipeline.task.run.result == "success", false),
       short_sha = SUBSTRING(COALESCE(vcs.ref.head.revision, service.version), 1, 7)
| WHERE vcs.ref.head.revision IS NOT NULL OR is_deploy
| STATS agent = MAX(COALESCE(gen_ai.agent.name, service.name)) WHERE NOT is_deploy,
        deploys = COUNT(*) WHERE is_deploy BY short_sha
| WHERE agent IS NOT NULL"""

COMMITS = f"""FROM {AGENT_LOGS}
| EVAL is_commit = vcs.ref.head.revision IS NOT NULL OR coding_agent.commit == true,
       agent = COALESCE(gen_ai.agent.name, service.name)
| WHERE is_commit"""

AXIS = {
    "x": {
        "title": {"visible": False},
        "ticks": {"visible": True},
        "grid": {"visible": True},
        "domain": {"type": "fit", "rounding": False},
        "labels": {"orientation": "horizontal"},
        "scale": "temporal",
    },
    "y": {
        "title": {"visible": False},
        "scale": "linear",
        "ticks": {"visible": True},
        "grid": {"visible": True},
        "domain": {"type": "full", "rounding": True},
        "labels": {"orientation": "horizontal"},
    },
}
# One color per agent in every panel.
AGENT_COLORS = [
    {"values": [a], "color": {"type": "color_code", "value": c}}
    for a, c in (
        ("claude-code", "#D97757"),
        ("codex", "#10A37F"),
        ("gemini-cli", "#4285F4"),
    )
]
STYLING = {
    "overlays": {
        "partial_buckets": {"visible": False},
        "current_time_marker": {"visible": False},
    },
    "fitting": {"type": "linear"},
    "interpolation": "linear",
    "points": {"visibility": "auto"},
    "areas": {"fill_opacity": 0.3},
}


def pid(title):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "coding-agents/" + title))


def metric(title, query, grid):
    return {
        "type": "vis",
        "id": pid(title),
        "grid": grid,
        "config": {
            "description": title,
            "type": "metric",
            "sampling": 1,
            "ignore_global_filters": False,
            "data_source": {"type": "esql", "query": query},
            "metrics": [
                {"type": "primary", "column": title, "color": {"type": "auto"}}
            ],
            "styling": {
                "density": "compact",
                "primary": {
                    "position": "bottom",
                    "labels": {"alignment": "left"},
                    "value": {"sizing": "auto", "alignment": "right"},
                },
            },
        },
    }


def xy(
    title,
    description,
    query,
    grid,
    kind,
    x,
    ys,
    breakdown=None,
    temporal=True,
    legend=False,
):
    layer = {
        "type": kind,
        "data_source": {"type": "esql", "query": query},
        "sampling": 1,
        "ignore_global_filters": False,
        "x": {"column": x},
        "y": [{"column": y, "color": {"type": "auto"}} for y in ys],
    }
    if breakdown:
        layer["breakdown_by"] = {
            "column": breakdown,
            "color": {
                "mode": "categorical",
                "palette": "elastic_line_optimized",
                "mapping": AGENT_COLORS,
            },
        }
    axis = json.loads(json.dumps(AXIS))
    if not temporal:
        axis["x"]["scale"] = "ordinal"
    return {
        "type": "vis",
        "id": pid(title),
        "grid": grid,
        "config": {
            "title": title,
            "description": description,
            "type": "xy",
            "layers": [layer],
            "axis": axis,
            "styling": STYLING,
            "legend": {
                "placement": "outside",
                "position": "bottom",
                "layout": {"type": "list"},
                "visibility": "visible" if (breakdown or legend) else "hidden",
            },
        },
    }


PANELS = [
    (
        "tile",
        "Agent spend (USD)",
        REQUESTS + "\n| STATS `Agent spend (USD)` = ROUND(SUM(cost_usd), 2)",
        {"x": 0, "y": 0, "w": 12, "h": 5},
    ),
    (
        "tile",
        "Agent spend per production deploy (USD)",
        PER_REPO + "\n| STATS s = SUM(spend_usd), d = SUM(deploys)"
        "\n| EVAL `Agent spend per production deploy (USD)` = ROUND(s / d, 2)"
        "\n| KEEP `Agent spend per production deploy (USD)`",
        {"x": 12, "y": 0, "w": 12, "h": 5},
    ),
    (
        "tile",
        "Agent commits",
        COMMITS + "\n| STATS `Agent commits` = COUNT(*)",
        {"x": 24, "y": 0, "w": 12, "h": 5},
    ),
    (
        "tile",
        "Agent commits in production",
        SHIPPED
        + "\n| STATS `Agent commits in production` = COUNT(*) WHERE deploys > 0",
        {"x": 36, "y": 0, "w": 12, "h": 5},
    ),
    (
        "xy",
        "Daily spend by agent (USD)",
        "Claude Code reports cost_usd itself. Codex and Gemini CLI cost = tokens x the coding-agent-prices lookup index.",
        REQUESTS
        + "\n| STATS `Spend (USD)` = SUM(cost_usd) BY `Day` = BUCKET(@timestamp, 30, ?_tstart, ?_tend), `Agent` = agent"
        "\n| SORT `Day`",
        {"x": 0, "y": 5, "w": 24, "h": 11},
        dict(kind="bar_stacked", x="Day", ys=["Spend (USD)"], breakdown="Agent"),
    ),
    (
        "xy",
        "Tokens by type (millions)",
        "Uncached input is input minus cache reads and cache writes. Claude Code's input includes both from integration 0.4.1.",
        REQUESTS
        + "\n| EVAL cache_write = COALESCE(gen_ai.usage.cache_write.input_tokens, gen_ai.usage.cache_creation.input_tokens, 0)"
        "\n| STATS `Uncached input` = ROUND(SUM(gen_ai.usage.input_tokens - cached - cache_write) / 1000000.0, 1),"
        "\n        `Cache read` = ROUND(SUM(cached) / 1000000.0, 1),"
        "\n        `Cache write` = ROUND(SUM(cache_write) / 1000000.0, 1),"
        "\n        `Output` = ROUND(SUM(gen_ai.usage.output_tokens) / 1000000.0, 1) BY `Agent` = agent",
        {"x": 24, "y": 5, "w": 24, "h": 11},
        dict(
            kind="bar_horizontal_stacked",
            x="Agent",
            ys=["Uncached input", "Cache read", "Cache write", "Output"],
            temporal=False,
            legend=True,
        ),
    ),
    (
        "xy",
        "Spend by developer and agent (USD)",
        "user.email on every request record, set by each agent or by the collector.",
        REQUESTS
        + "\n| STATS `Spend (USD)` = ROUND(SUM(cost_usd), 2) BY `Developer` = user.email, `Agent` = agent"
        "\n| SORT `Developer`",
        {"x": 0, "y": 16, "w": 24, "h": 11},
        dict(
            kind="bar_horizontal_stacked",
            x="Developer",
            ys=["Spend (USD)"],
            breakdown="Agent",
            temporal=False,
        ),
    ),
    (
        "xy",
        "Agent spend per production deploy by repository (USD)",
        "Repository from vcs.repository.name on agent records and service.namespace on otel-cicd-action deploy spans.",
        PER_REPO + "\n| EVAL `USD per deploy` = ROUND(spend_usd / deploys, 2)"
        "\n| KEEP repo, `USD per deploy` | RENAME repo AS `Repository` | SORT `Repository`",
        {"x": 24, "y": 16, "w": 24, "h": 11},
        dict(
            kind="bar_horizontal", x="Repository", ys=["USD per deploy"], temporal=False
        ),
    ),
    (
        "xy",
        "Commits made by each agent",
        "Claude Code: vcs.ref.head.revision. Codex: SHA parsed from git output. Gemini CLI: git commit seen in the shell command.",
        COMMITS
        + "\n| STATS `Commits` = COUNT(*) BY `Day` = BUCKET(@timestamp, 30, ?_tstart, ?_tend), `Agent` = agent"
        "\n| SORT `Day`",
        {"x": 0, "y": 27, "w": 24, "h": 11},
        dict(kind="bar_stacked", x="Day", ys=["Commits"], breakdown="Agent"),
    ),
    (
        "xy",
        "Agent commits that reached production",
        "Commit SHA matched to service.version on a deploy span. Gemini CLI does not log the SHA, so it cannot be matched.",
        SHIPPED
        + "\n| STATS `Committed` = COUNT(*), `Deployed` = COUNT(*) WHERE deploys > 0 BY `Agent` = agent",
        {"x": 24, "y": 27, "w": 24, "h": 11},
        dict(
            kind="bar_horizontal",
            x="Agent",
            ys=["Committed", "Deployed"],
            temporal=False,
            legend=True,
        ),
    ),
]


def build():
    panels = []
    for kind, title, *rest in PANELS:
        if kind == "tile":
            query, grid = rest
            panels.append(metric(title, query, grid))
        else:
            description, query, grid, opts = rest
            panels.append(xy(title, description, query, grid, **opts))
    return {
        "title": "Coding agents: cost, commits and deploys",
        "description": "Claude Code, Codex and Gemini CLI telemetry on GenAI semantic conventions, joined with "
        "otel-cicd-action deploy spans by repository and commit SHA.",
        "options": {
            "auto_apply_filters": True,
            "hide_panel_borders": False,
            "hide_panel_titles": False,
            "sync_colors": True,
            "sync_cursor": True,
            "sync_tooltips": False,
            "use_margins": True,
        },
        "tags": [],
        "time_range": {"from": FROM, "to": TO},
        "filters": [],
        "query": {"expression": "", "language": "kql"},
        "pinned_panels": [],
        "panels": panels,
    }


if __name__ == "__main__":
    out = Path(__file__).with_name("queries.esql")
    out.write_text(
        "\n\n".join(f"// {p[1]}\n{p[2] if p[0] == 'tile' else p[3]}" for p in PANELS)
        + "\n"
    )
    hdr = {
        "Authorization": f"ApiKey {os.environ['KIBANA_API_KEY']}",
        "kbn-xsrf": "true",
        "Content-Type": "application/json",
        "elastic-api-version": "2023-10-31",
    }
    r = requests.put(
        f"{os.environ['KIBANA_URL']}/api/dashboards/{DASH_ID}",
        headers=hdr,
        json=build(),
        timeout=60,
    )
    print(r.status_code, r.text[:800])
    sys.exit(0 if r.ok else 1)

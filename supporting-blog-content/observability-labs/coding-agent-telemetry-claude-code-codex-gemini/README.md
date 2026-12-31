# Coding agent telemetry lab: Claude Code, Codex and Gemini CLI in one Elastic dashboard

Companion code for the Observability Labs article "Three coding agents, three telemetry schemas, one dashboard: cost, commits and deploys from Claude Code, Codex and Gemini CLI".

Claude Code sends OpenTelemetry logs straight to the Elastic managed OTLP endpoint, where the Claude Code integration (0.4.1 or later) maps them. Codex CLI and Gemini CLI send OTLP to an EDOT Collector 9.6.0 whose `transform` processors map their records onto the GenAI semantic conventions (`gen_ai.usage.*`, `gen_ai.request.model`, `user.email`, `vcs.repository.name`). An ES|QL dashboard joins the three with a price lookup index and with `otel-cicd-action` deploy spans.

## Layout

| Path | What it does |
|---|---|
| `agents/Dockerfile` | Clean image with Claude Code 2.1.346, Codex CLI 0.177.4 and Gemini CLI 0.73.0 (no prior config) |
| `agents/LOGIN.md` | How to sign each agent in inside the container |
| `agents/claude-code.sh` | Claude Code telemetry variables for the managed OTLP endpoint (integration Option A), as `export` lines |
| `agents/claude-code.env.example` | The same variables as a Docker `--env-file` |
| `agents/codex-config.toml` | The `[otel]` table for `~/.codex/config.toml` |
| `agents/gemini-settings.json` | The `telemetry` block for `~/.gemini/settings.json` |
| `agents/repo.env.example` | Per repository `.envrc` line that appends `vcs.repository.name` and `user.email` to `OTEL_RESOURCE_ATTRIBUTES` |
| `collector/otel-collector.yaml` | The EDOT Collector config from the article |
| `collector/run.sh` | Runs the collector in Docker (reads `collector/.lab.env`) |
| `elastic/` | Claude Code `@custom` pipeline and mapping for `vcs.*`, price lookup index and example prices |
| `scripts/setup-elastic.sh` | Applies everything in `elastic/` |
| `queries/*.esql` | The ES|QL queries from the article |
| `dashboard/build_dashboard.py` | Creates the "Coding agents: cost, commits and deploys" dashboard with the Kibana Dashboards API |
| `generator/extract_templates.py` | Builds replay templates from real (anonymized) OTLP captures |
| `generator/generate.py` | Sends 30 days of sample telemetry for 6 developers and 3 repositories, plus deploy spans |
| `scripts/cleanup.sh` | Deletes the lab data streams, pipeline, template, lookup index, dashboard and containers |

## Run it

Requirements: Docker, `uv`, Elastic 9.6+ with the managed OTLP endpoint, the Claude Code integration 0.4.1 or later installed in Kibana, an API key that can ingest and manage pipelines and templates.

```bash
export ES_URL=https://<deployment>.es.<region>.<provider>.cloud.es.io
export KIBANA_URL=https://<deployment>.kb.<region>.<provider>.cloud.es.io
export ES_API_KEY=<api-key>
export ELASTIC_OTLP_ENDPOINT=https://<deployment>.ingest.<region>.<provider>.elastic-cloud.com
export ELASTIC_API_KEY=$ES_API_KEY

./scripts/setup-elastic.sh            # @custom pipeline + mapping, price lookup index
./collector/run.sh                    # EDOT Collector on ports 4317/4318

# 30 days of sample data (Claude Code to the managed endpoint, Codex and Gemini CLI through the collector).
# --end makes a run reproducible; --only agents|deploys sends one half. Every run adds data: run it once.
uv run --with 'opentelemetry-proto>=1.35' --with requests python generator/generate.py

KIBANA_API_KEY=$ES_API_KEY uv run --with requests python dashboard/build_dashboard.py now-30d now
```

To get the same numbers as the post, fix the end of the data and the dashboard range:

```bash
uv run --with 'opentelemetry-proto>=1.35' --with requests python generator/generate.py --end 2026-12-13T21:20:00+00:00
KIBANA_API_KEY=$ES_API_KEY uv run --with requests python dashboard/build_dashboard.py 2026-11-13T00:00:00Z 2026-12-13T00:00:00Z
```

To send live sessions instead, build `agents/Dockerfile`, sign in (see `agents/LOGIN.md`), copy the two config files into the container's home and run the agents on the `coding-agents` Docker network, with `--env-file agents/claude-code.env.example` (filled in) for Claude Code and `-e OTEL_RESOURCE_ATTRIBUTES=...` for Codex and Gemini CLI.

## About the sample data

`generate.py` does not invent fields. Every record is a copy of a real record from Claude Code 2.1.346, Codex 0.177.4 or Gemini CLI 0.73.0 (`generator/templates.json`, anonymized: `example.com` emails, zeroed account IDs) with new timestamps, IDs, token counts, users and repositories. Token sizes follow the captured sessions; Claude Code costs use the per-token rates its own `cost_usd` implies; Codex and Gemini CLI costs come from the `coding-agent-prices` lookup index at query time. One runaway Claude Code session (320 calls, no commit) is added nine days before the end. About 55% of sessions end in a commit, and production deploys pick the latest commit in the repository, so some deploys carry an agent's SHA. Gemini CLI commits never carry a SHA (it does not log one).

## Clean up

```bash
./scripts/cleanup.sh
docker volume rm coding-agents-home   # agent logins and the Gemini API key, if you used the container
```

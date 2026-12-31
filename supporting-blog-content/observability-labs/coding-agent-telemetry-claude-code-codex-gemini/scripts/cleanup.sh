#!/usr/bin/env bash
# Removes everything the lab created in Elasticsearch and Kibana, plus the local containers.
# Needs ES_URL, ES_API_KEY and KIBANA_URL. Data stream deletes are permanent.
set -uo pipefail
A=(-H "Authorization: ApiKey $ES_API_KEY")
for ds in logs-claude_code.events.otel-default metrics-claude_code.events.otel-default \
          logs-codex.otel-default metrics-codex.otel-default \
          logs-gemini_cli.otel-default metrics-gemini_cli.otel-default \
          traces-generic.otel-codingagents metrics-transaction.1m.otel-codingagents \
          metrics-service_transaction.1m.otel-codingagents metrics-service_summary.1m.otel-codingagents; do
  curl -sS -X DELETE "${A[@]}" "$ES_URL/_data_stream/$ds"; echo " $ds"
done
curl -sS -X DELETE "${A[@]}" "$ES_URL/coding-agent-prices"; echo
curl -sS -X DELETE "${A[@]}" "$ES_URL/_ingest/pipeline/logs-claude_code.events@custom"; echo
curl -sS -X DELETE "${A[@]}" "$ES_URL/_component_template/logs-claude_code.events@custom"; echo
curl -sS -X DELETE "${A[@]}" -H "kbn-xsrf: true" -H "elastic-api-version: 2023-10-31" "$KIBANA_URL/api/dashboards/coding-agents-overview"; echo
docker rm -f edot >/dev/null 2>&1; docker network rm coding-agents >/dev/null 2>&1
echo "Optional: uninstall the Claude Code integration in Kibana, and 'docker volume rm coding-agents-home' (agent logins)."

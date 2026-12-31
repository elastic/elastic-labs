#!/usr/bin/env bash
# One-time Elasticsearch setup: Claude Code vcs.* @custom pipeline + mapping, and the price lookup index.
# Needs ES_URL and ES_API_KEY (an API key with manage_pipeline, manage_index_templates and create_index).
set -euo pipefail
: "${ES_URL:?set ES_URL}" "${ES_API_KEY:?set ES_API_KEY}"
cd "$(dirname "$0")/../elastic"
H=(-H "Authorization: ApiKey $ES_API_KEY" -H "Content-Type: application/json")
curl -fsS -X PUT "${H[@]}" "$ES_URL/_ingest/pipeline/logs-claude_code.events@custom" -d @claude-code-vcs-pipeline.json; echo
curl -fsS -X PUT "${H[@]}" "$ES_URL/_component_template/logs-claude_code.events@custom" -d @claude-code-vcs-template.json; echo
# The price index is created and filled once. Loading the prices twice would make LOOKUP JOIN count every request twice.
if curl -fsS -o /dev/null -I "${H[@]}" "$ES_URL/coding-agent-prices" 2>/dev/null; then
  echo "coding-agent-prices already exists, left as it is"
else
  curl -fsS -X PUT "${H[@]}" "$ES_URL/coding-agent-prices" -d @prices-index.json; echo
  curl -fsS -X POST -H "Authorization: ApiKey $ES_API_KEY" -H "Content-Type: application/x-ndjson" \
    "$ES_URL/coding-agent-prices/_bulk?refresh=true" --data-binary @prices.ndjson; echo
fi

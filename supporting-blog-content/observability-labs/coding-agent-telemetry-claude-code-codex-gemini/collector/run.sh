#!/usr/bin/env bash
# Runs the EDOT Collector 9.6.0 with the lab config. Needs ELASTIC_OTLP_ENDPOINT and ELASTIC_API_KEY
# (an API key that can ingest) in .lab.env next to this script or in the environment.
# The ports are published on localhost only: the receivers have no authentication.
set -euo pipefail
cd "$(dirname "$0")"
[ -f .lab.env ] && set -a && . ./.lab.env && set +a
: "${ELASTIC_OTLP_ENDPOINT:?set ELASTIC_OTLP_ENDPOINT}" "${ELASTIC_API_KEY:?set ELASTIC_API_KEY}"
docker network inspect coding-agents >/dev/null 2>&1 || docker network create coding-agents >/dev/null
docker rm -f edot >/dev/null 2>&1 || true  # replace the container of an earlier run
docker run -d --name edot --network coding-agents -p 127.0.0.1:4317:4317 -p 127.0.0.1:4318:4318 \
  -e ELASTIC_OTLP_ENDPOINT -e ELASTIC_API_KEY \
  -v "$PWD/otel-collector.yaml:/etc/otelcol/config.yaml:ro" \
  docker.elastic.co/elastic-agent/elastic-otel-collector:9.6.0 --config /etc/otelcol/config.yaml

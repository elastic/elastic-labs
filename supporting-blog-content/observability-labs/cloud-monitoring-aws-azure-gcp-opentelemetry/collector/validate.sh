#!/usr/bin/env bash
# Validate otel.yml with the same Elastic Agent image that runs it (dummy env values).
set -euo pipefail
cd "$(dirname "$0")"
docker run --rm -v "$PWD/otel.yml:/cfg/otel.yml:ro" \
  -e AWS_ACCESS_KEY_ID=x -e AWS_SECRET_ACCESS_KEY=y -e AWS_REGION=us-east-1 \
  -e AZURE_TENANT_ID=t -e AZURE_CLIENT_ID=c -e AZURE_CLIENT_SECRET=s \
  -e AZURE_SUBSCRIPTION_ID=00000000-0000-0000-0000-000000000000 -e AZURE_RESOURCE_GROUP=rg \
  -e GCP_PROJECT_ID=p -e ES_ENDPOINT=https://example.com -e ES_API_KEY=k \
  --entrypoint /usr/share/elastic-agent/elastic-agent \
  docker.elastic.co/elastic-agent/elastic-agent-complete:${AGENT_VERSION:-9.5.6} \
  otel validate --config /cfg/otel.yml

#!/usr/bin/env bash
# Run Elastic Agent in OTel mode with otel.yml. Credentials come from ../.lab.env
# (cloud identities) and ES_ENDPOINT / ES_API_KEY in your shell.
# Set API_PROXY=host:port to route cloud API calls through the counting proxy (measure/).
set -euo pipefail
cd "$(dirname "$0")"
: "${ES_ENDPOINT:?}" "${ES_API_KEY:?}"
set -a; source ../.lab.env; set +a
ADC="$HOME/.config/gcloud/application_default_credentials.json"
PROXY_ARGS=()
if [ -n "${API_PROXY:-}" ]; then
  PROXY_ARGS=(-e "HTTPS_PROXY=http://$API_PROXY" -e "NO_PROXY=${ES_ENDPOINT#https://}"
              -e SSL_CERT_FILE=/cfg/ca-bundle.pem -v "$PWD/../measure/ca-bundle.pem:/cfg/ca-bundle.pem:ro")
fi
# docker --env-file does not strip quotes: write an unquoted copy for the container.
ENVFILE=$(mktemp); trap 'rm -f "$ENVFILE"' EXIT
sed -E "s/^([A-Z0-9_]+)='(.*)'$/\1=\2/" ../.lab.env > "$ENVFILE"
docker rm -f mcl-agent >/dev/null 2>&1 || true
docker run -d --name mcl-agent --restart unless-stopped \
  --env-file "$ENVFILE" -e ES_ENDPOINT -e ES_API_KEY \
  -e "AWS_ACCESS_KEY_ID=$COLLECTOR_AWS_ACCESS_KEY_ID" -e "AWS_SECRET_ACCESS_KEY=$COLLECTOR_AWS_SECRET_ACCESS_KEY" \
  -e GOOGLE_APPLICATION_CREDENTIALS=/cfg/adc.json -v "$ADC:/cfg/adc.json:ro" \
  -v "$PWD/otel.yml:/cfg/otel.yml:ro" "${PROXY_ARGS[@]}" \
  --entrypoint /usr/share/elastic-agent/elastic-agent \
  docker.elastic.co/elastic-agent/elastic-agent-complete:${AGENT_VERSION:-9.5.6} \
  otel --config /cfg/otel.yml
mkdir -p ../evidence
date -u +%Y-%m-%dT%H:%M:%SZ > ../evidence/agent-start.txt
echo "started mcl-agent at $(cat ../evidence/agent-start.txt)"

#!/usr/bin/env bash
# Counting proxy for cloud API calls. Starts mitmdump on :8899 and builds a CA
# bundle (image CAs + mitmproxy CA) that collector/run.sh mounts when API_PROXY is set.
set -euo pipefail
cd "$(dirname "$0")"
[ -f ~/.mitmproxy/mitmproxy-ca-cert.pem ] || { uvx --from mitmproxy mitmdump -q -p 8899 & sleep 6; kill $! ; }
docker run --rm --entrypoint cat docker.elastic.co/elastic-agent/elastic-agent-complete:${AGENT_VERSION:-9.5.6} \
  /etc/pki/tls/certs/ca-bundle.crt > ca-bundle.pem
cat ~/.mitmproxy/mitmproxy-ca-cert.pem >> ca-bundle.pem
exec uvx --from mitmproxy mitmdump -q -p 8899 --set stream_large_bodies=1m -s count_calls.py

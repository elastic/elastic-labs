#!/usr/bin/env bash
set -uo pipefail
source "$(dirname "$0")/common.sh"
[ -n "${AZURE_CLIENT_ID:-}" ] && az ad app delete --id "$AZURE_CLIENT_ID"
[ -n "${AZURE_RESOURCE_GROUP:-}" ] && az group delete -n "$AZURE_RESOURCE_GROUP" --yes
echo "Azure remaining lab resources:"; az resource list --tag lab=multicloud-o11y -o table

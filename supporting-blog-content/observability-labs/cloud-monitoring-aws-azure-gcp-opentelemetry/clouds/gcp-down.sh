#!/usr/bin/env bash
set -uo pipefail
source "$(dirname "$0")/common.sh"
G="gcloud --project $GCP_PROJECT_ID --quiet"
$G compute instances delete mcl-vm --zone "${GCP_REGION:-us-central1}-a"
[ -n "${GCP_SQL_ID:-}" ] && $G sql instances delete "$GCP_SQL_ID"
[ -n "${GCP_BUCKET:-}" ] && $G storage rm -r "gs://$GCP_BUCKET"
$G projects remove-iam-policy-binding "$GCP_PROJECT_ID" --member "serviceAccount:$GCP_COLLECTOR_SA" --role roles/monitoring.viewer --condition=None >/dev/null
$G iam service-accounts delete "$GCP_COLLECTOR_SA"
echo "GCP remaining lab resources:"
$G compute instances list --filter=labels.lab=multicloud-o11y; $G sql instances list

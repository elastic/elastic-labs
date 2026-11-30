#!/usr/bin/env bash
# GCP: e2-micro VM, Cloud SQL PostgreSQL db-f1-micro, Cloud Storage bucket, monitoring.viewer service account.
set -euo pipefail
source "$(dirname "$0")/common.sh"
: "${GCP_PROJECT_ID:?set GCP_PROJECT_ID}"; save GCP_PROJECT_ID "$GCP_PROJECT_ID"
REGION="${GCP_REGION:-us-central1}"; ZONE="$REGION-a"
G="gcloud --project $GCP_PROJECT_ID --quiet"
$G services enable compute.googleapis.com sqladmin.googleapis.com storage.googleapis.com iam.googleapis.com monitoring.googleapis.com iamcredentials.googleapis.com

$G compute instances describe mcl-vm --zone "$ZONE" >/dev/null 2>&1 || \
$G compute instances create mcl-vm --zone "$ZONE" --machine-type e2-micro --no-address \
  --image-family debian-12 --image-project debian-cloud \
  --metadata-from-file startup-script="$(dirname "$0")/vm-load.sh" --labels lab=$LAB_TAG

$G sql instances create "mcl-pg-$LAB_SUFFIX" --database-version POSTGRES_16 --edition ENTERPRISE \
  --tier db-f1-micro --region "$REGION" --storage-size 10 --no-backup \
  --authorized-networks "$MY_IP/32" --root-password "$PG_PASSWORD"
$G sql users create mcl --instance "mcl-pg-$LAB_SUFFIX" --password "$PG_PASSWORD"
save GCP_PG_HOST "$($G sql instances describe "mcl-pg-$LAB_SUFFIX" --format='value(ipAddresses[0].ipAddress)')"
save GCP_SQL_ID "mcl-pg-$LAB_SUFFIX"

$G storage buckets create "gs://mcl-$LAB_SUFFIX-$GCP_PROJECT_ID" --location "$REGION" --uniform-bucket-level-access
$G storage buckets update "gs://mcl-$LAB_SUFFIX-$GCP_PROJECT_ID" --update-labels lab=$LAB_TAG
save GCP_BUCKET "mcl-$LAB_SUFFIX-$GCP_PROJECT_ID"

# Read-only identity for the collector. No key is created: the collector gets
# Application Default Credentials by impersonating this service account.
SA="mcl-collector@$GCP_PROJECT_ID.iam.gserviceaccount.com"
$G iam service-accounts create mcl-collector --display-name "Multicloud lab collector" || true
$G projects add-iam-policy-binding "$GCP_PROJECT_ID" --member "serviceAccount:$SA" --role roles/monitoring.viewer --condition=None >/dev/null
$G iam service-accounts add-iam-policy-binding "$SA" --member "user:$(gcloud config get-value account)" \
  --role roles/iam.serviceAccountTokenCreator >/dev/null
save GCP_COLLECTOR_SA "$SA"
echo "GCP ready. Now run: gcloud auth application-default login --impersonate-service-account $SA"

#!/usr/bin/env bash
# Azure: Standard_D2als_v7 VM (override with AZURE_VM_SIZE), PostgreSQL Flexible Server B1ms, Storage account, Monitoring Reader service principal.
set -euo pipefail
source "$(dirname "$0")/common.sh"
LOC="${AZURE_LOCATION:-eastus}"
RG="mcl-rg-$LAB_SUFFIX"
SUB=$(az account show --query id -o tsv); save AZURE_SUBSCRIPTION_ID "$SUB"
save AZURE_TENANT_ID "$(az account show --query tenantId -o tsv)"
# A new subscription has no resource providers registered yet.
for ns in Microsoft.Compute Microsoft.Network Microsoft.Storage Microsoft.DBforPostgreSQL Microsoft.Insights; do
  az provider register -n "$ns" --wait -o none
done
az group create -n "$RG" -l "$LOC" --tags lab=$LAB_TAG -o none
save AZURE_RESOURCE_GROUP "$RG"

# Lab-only SSH key so az does not touch ~/.ssh. No public IP, no NSG.
[ -f "$LAB_DIR/.lab_ssh" ] || ssh-keygen -q -t ed25519 -N "" -f "$LAB_DIR/.lab_ssh"
# New pay-as-you-go subscriptions can start with zero B-series quota and no B1s capacity in eastus;
# D2als_v7 (2 vCPU, 4 GiB) had both quota and capacity there. Override with AZURE_VM_SIZE.
az vm show -g "$RG" -n mcl-vm -o none 2>/dev/null || \
az vm create -g "$RG" -n mcl-vm --image Ubuntu2404 --size "${AZURE_VM_SIZE:-Standard_D2als_v7}" \
  --public-ip-address "" --nsg "" --admin-username mcl --ssh-key-values "$LAB_DIR/.lab_ssh.pub" \
  --custom-data "$(dirname "$0")/vm-load.sh" --tags lab=$LAB_TAG -o none

PG="${AZURE_PG_NAME:-mcl-pg-$LAB_SUFFIX-cus}"
# New subscriptions can be blocked from creating PostgreSQL servers in eastus
# ("The location is restricted"), so the database region is separate.
az postgres flexible-server show -g "$RG" -n "$PG" -o none 2>/dev/null || \
az postgres flexible-server create -g "$RG" -n "$PG" -l "${AZURE_PG_LOCATION:-centralus}" --tier Burstable --sku-name Standard_B1ms \
  --storage-size 32 --version 16 --admin-user mcl --admin-password "$PG_PASSWORD" \
  --public-access "$MY_IP" --tags lab=$LAB_TAG --yes -o none
save AZURE_PG_HOST "$PG.postgres.database.azure.com"

ST="mclst$LAB_SUFFIX"
az storage account create -g "$RG" -n "$ST" -l "$LOC" --sku Standard_LRS --kind StorageV2 \
  --allow-blob-public-access false --tags lab=$LAB_TAG -o none
az storage container create --account-name "$ST" -n lab --auth-mode login -o none 2>/dev/null || \
  az storage container create --account-name "$ST" -n lab --account-key "$(az storage account keys list -g "$RG" -n "$ST" --query '[0].value' -o tsv)" -o none
save AZURE_STORAGE_ACCOUNT "$ST"

# Read-only identity for the collector, scoped to this resource group.
SP=$(az ad sp create-for-rbac -n "mcl-collector-$LAB_SUFFIX" --role "Monitoring Reader" \
  --scopes "/subscriptions/$SUB/resourceGroups/$RG" --query '[appId,password]' -o tsv)
save AZURE_CLIENT_ID "$(echo "$SP" | sed -n 1p)"; save AZURE_CLIENT_SECRET "$(echo "$SP" | sed -n 2p)"
echo "Azure ready: $RG"

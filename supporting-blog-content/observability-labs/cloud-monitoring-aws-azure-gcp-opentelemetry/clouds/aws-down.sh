#!/usr/bin/env bash
set -uo pipefail
source "$(dirname "$0")/common.sh"
U="mcl-collector-$LAB_SUFFIX"
for k in $(aws iam list-access-keys --user-name "$U" --query 'AccessKeyMetadata[].AccessKeyId' --output text 2>/dev/null); do
  aws iam delete-access-key --user-name "$U" --access-key-id "$k"; done
aws iam delete-user-policy --user-name "$U" --policy-name cloudwatch-read 2>/dev/null
aws iam delete-user --user-name "$U" 2>/dev/null
[ -n "${AWS_INSTANCE_ID:-}" ] && aws ec2 terminate-instances --instance-ids "$AWS_INSTANCE_ID" >/dev/null
[ -n "${AWS_RDS_ID:-}" ] && aws rds delete-db-instance --db-instance-identifier "$AWS_RDS_ID" --skip-final-snapshot --delete-automated-backups >/dev/null
[ -n "${AWS_BUCKET:-}" ] && aws s3 rb "s3://$AWS_BUCKET" --force
[ -n "${AWS_INSTANCE_ID:-}" ] && aws ec2 wait instance-terminated --instance-ids "$AWS_INSTANCE_ID"
[ -n "${AWS_RDS_ID:-}" ] && aws rds wait db-instance-deleted --db-instance-identifier "$AWS_RDS_ID"
[ -n "${AWS_SG:-}" ] && aws ec2 delete-security-group --group-id "$AWS_SG"
echo "AWS remaining tagged resources:"
aws resourcegroupstaggingapi get-resources --tag-filters Key=lab,Values=multicloud-o11y --query 'ResourceTagMappingList[].ResourceARN' --output text

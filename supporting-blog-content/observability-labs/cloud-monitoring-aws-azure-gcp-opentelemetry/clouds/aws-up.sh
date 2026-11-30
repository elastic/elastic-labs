#!/usr/bin/env bash
# AWS: t3.micro VM, RDS PostgreSQL db.t4g.micro, S3 bucket, read-only IAM user.
set -euo pipefail
source "$(dirname "$0")/common.sh"
export AWS_REGION="${AWS_REGION:-us-east-1}"; save AWS_REGION "$AWS_REGION"
TAGS="Key=lab,Value=$LAB_TAG"

AMI=$(aws ssm get-parameter --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 --query Parameter.Value --output text)
VPC=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)
SG=$(aws ec2 create-security-group --group-name "mcl-sg-$LAB_SUFFIX" --description "multicloud lab" --vpc-id "$VPC" \
  --tag-specifications "ResourceType=security-group,Tags=[{$TAGS}]" --query GroupId --output text)
save AWS_SG "$SG"
aws ec2 authorize-security-group-ingress --group-id "$SG" --protocol tcp --port 5432 --cidr "$MY_IP/32" >/dev/null

# No public IP: the load script needs no internet and CloudWatch metrics come from the hypervisor.
SUBNET=$(aws ec2 describe-subnets --filters Name=vpc-id,Values="$VPC" Name=default-for-az,Values=true --query 'Subnets[0].SubnetId' --output text)
INSTANCE=$(aws ec2 run-instances --image-id "$AMI" --instance-type t3.micro \
  --network-interfaces "DeviceIndex=0,SubnetId=$SUBNET,Groups=$SG,AssociatePublicIpAddress=false" \
  --user-data "file://$(dirname "$0")/vm-load.sh" \
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=mcl-vm},{$TAGS}]" \
  --query 'Instances[0].InstanceId' --output text)
save AWS_INSTANCE_ID "$INSTANCE"

aws rds create-db-instance --db-instance-identifier "mcl-pg-$LAB_SUFFIX" --engine postgres \
  --db-instance-class db.t4g.micro --allocated-storage 20 --storage-type gp2 \
  --master-username mcl --master-user-password "$PG_PASSWORD" --publicly-accessible \
  --vpc-security-group-ids "$SG" --no-multi-az --backup-retention-period 0 --tags "$TAGS" >/dev/null
save AWS_RDS_ID "mcl-pg-$LAB_SUFFIX"

BUCKET="mcl-$LAB_SUFFIX-$(aws sts get-caller-identity --query Account --output text)"
aws s3api create-bucket --bucket "$BUCKET" >/dev/null
aws s3api put-bucket-tagging --bucket "$BUCKET" --tagging "TagSet=[{$TAGS}]"
save AWS_BUCKET "$BUCKET"

# Read-only identity for the collector: list and read CloudWatch metrics, nothing else.
aws iam create-user --user-name "mcl-collector-$LAB_SUFFIX" --tags "$TAGS" >/dev/null
aws iam put-user-policy --user-name "mcl-collector-$LAB_SUFFIX" --policy-name cloudwatch-read \
  --policy-document file://"$(dirname "$0")/aws-collector-policy.json"
read -r KEY SECRET < <(aws iam create-access-key --user-name "mcl-collector-$LAB_SUFFIX" \
  --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text)
# Saved under COLLECTOR_* names so they never replace your own AWS CLI identity.
save COLLECTOR_AWS_ACCESS_KEY_ID "$KEY"; save COLLECTOR_AWS_SECRET_ACCESS_KEY "$SECRET"

echo "Waiting for RDS (5-10 minutes)..."
aws rds wait db-instance-available --db-instance-identifier "mcl-pg-$LAB_SUFFIX"
save AWS_PG_HOST "$(aws rds describe-db-instances --db-instance-identifier "mcl-pg-$LAB_SUFFIX" --query 'DBInstances[0].Endpoint.Address' --output text)"
echo "AWS ready: $INSTANCE, mcl-pg-$LAB_SUFFIX, s3://$BUCKET"

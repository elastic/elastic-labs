# Multi-cloud monitoring lab: AWS, Azure and Google Cloud from one Elastic Agent

Companion code for the Observability Labs article "3 clouds, 1 Elastic Agent: cloud monitoring for AWS, Azure, and GCP".

One Elastic Agent 9.5.6 runs in OTel mode with three receivers (`aws_cloudwatch`, `azure_monitor`, `googlecloudmonitoring`), one `transform` processor and one `elasticsearch` exporter. A small workload in each cloud (a VM, a managed PostgreSQL database and an object store) gives the receivers something to read.

## Layout

| Path | What it does |
|---|---|
| `clouds/<provider>-up.sh` | Creates the workload and a read-only identity for the collector in one cloud |
| `clouds/<provider>-down.sh` | Deletes everything the matching `up` script created |
| `clouds/vm-load.sh` | First-boot script for the VMs: one core busy for 3 minutes out of every 10 |
| `clouds/aws-collector-policy.json` | IAM policy for the collector (CloudWatch read only) |
| `collector/otel.yml` | The collector configuration from the article |
| `collector/run.sh` | Runs the agent in Docker with the credentials from `.lab.env` |
| `collector/validate.sh` | `elastic-agent otel validate` with dummy values |
| `collector/variants/gcp-narrow.yml` | Google Cloud receiver with an explicit metric list (cost comparison) |
| `traffic/simulate.py` | Writes to the three databases and uploads to the three buckets with a week-shaped load, one simulated day per hour |
| `queries/*.esql` | The ES|QL queries from the article |
| `dashboard/build_dashboard.py` | Creates the "Multi-cloud overview" dashboard with the Kibana Dashboards API |
| `measure/` | Counting proxy for cloud API calls and the time-to-first-metric watcher |

## Run it

Requirements: Docker, `aws`, `az`, `gcloud`, `uv`, and an Elasticsearch 9.5.4+ endpoint with an API key.

```bash
# 1. Sign in to each cloud with an account that can create resources.
aws login            # or aws configure sso
az login
gcloud auth login

# 2. Create the workload and the read-only identities (about 15 minutes, mostly the databases).
./clouds/aws-up.sh
./clouds/azure-up.sh
GCP_PROJECT_ID=<your-project> ./clouds/gcp-up.sh

# 3. Keyless Google Cloud credentials for the collector (impersonates the read-only service account).
gcloud auth application-default login --impersonate-service-account mcl-collector@<your-project>.iam.gserviceaccount.com

# 4. Start the agent. run.sh reads the collector identities from .lab.env, which the up scripts write.
#    (The article puts the same variables in cloud.env for a plain docker run; both work.)
export ES_ENDPOINT=https://<your-deployment>.es.<region>.cloud.es.io ES_API_KEY=<api-key>
./collector/run.sh

# 5. Generate traffic for 7 hours (one simulated week).
uv run --with 'psycopg[binary]' traffic/simulate.py --hours 7

# 6. Build the dashboard.
#    ES_API_KEY can only write metrics: use a separate API key whose user can manage Kibana dashboards.
KIBANA_URL=https://<your-deployment>.kb.<region>.cloud.es.io KIBANA_API_KEY=<kibana-api-key> \
  uv run --with requests dashboard/build_dashboard.py now-8h now
```

Install **AWS EC2 Metrics OpenTelemetry Assets** and **AWS RDS Metrics OpenTelemetry Assets** from **Management > Integrations** for the AWS dashboards.

## Tear it down

```bash
docker rm -f mcl-agent
./clouds/aws-down.sh
./clouds/azure-down.sh
./clouds/gcp-down.sh
```

Each `down` script lists any resource still tagged or labelled `lab=multicloud-o11y` at the end.

## Notes from building it

- New Azure pay-as-you-go subscriptions can have zero quota for B-series VMs and may be blocked from creating PostgreSQL flexible servers in some regions. `AZURE_VM_SIZE` and `AZURE_PG_LOCATION` override the defaults.
- A deleted Azure PostgreSQL server keeps its name reserved for a while. `AZURE_PG_NAME` sets a different one.
- The collector's AWS keys are saved as `COLLECTOR_AWS_*` in `.lab.env` so they never replace your own AWS CLI identity.
- `.lab.env` holds generated passwords and collector credentials. It is git-ignored; delete it after teardown.

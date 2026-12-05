"""Time to first metric: poll Elasticsearch until each data stream has documents.

uv run measure/ttfm.py   (reads ES_ENDPOINT, ES_API_KEY; start time from evidence/agent-start.txt)
"""

import json, os, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

EV = Path(__file__).resolve().parent.parent / "evidence"
DATASETS = [
    "aws.ec2.otel",
    "aws.rds.otel",
    "aws.s3.otel",
    "azure.monitor.otel",
    "gcp.compute.otel",
    "gcp.cloudsql_postgresql.otel",
    "gcp.cloudstorage.otel",
]


def count(ds):
    req = urllib.request.Request(
        f"{os.environ['ES_ENDPOINT']}/metrics-{ds}-default/_count",
        headers={"Authorization": f"ApiKey {os.environ['ES_API_KEY']}"},
    )
    try:
        return json.load(urllib.request.urlopen(req, timeout=10))["count"]
    except Exception:
        return 0


start = datetime.fromisoformat(
    (EV / "agent-start.txt").read_text().strip().replace("Z", "+00:00")
)
seen = {}
while (
    len(seen) < len(DATASETS)
    and (datetime.now(timezone.utc) - start).total_seconds() < 6 * 3600
):
    for ds in DATASETS:
        if ds not in seen and count(ds) > 0:
            seen[ds] = (datetime.now(timezone.utc) - start).total_seconds()
            print(f"{ds}: first documents after {seen[ds]:.0f} s", flush=True)
            (EV / "ttfm.json").write_text(
                json.dumps(
                    {"agent_start": start.isoformat(), "seconds": seen}, indent=2
                )
            )
    time.sleep(10)

"""Create or update the "Multi-cloud overview" dashboard with the Kibana Dashboards API (9.5).

usage: KIBANA_URL=... KIBANA_API_KEY=... python build_dashboard.py [from_iso] [to_iso]
Every panel is an ES|QL visualization over the three clouds' data streams, grouped by cloud.provider.
"""

import json
import os
import sys
import uuid

import requests

KIBANA = os.environ["KIBANA_URL"]
HDR = {
    "Authorization": f"ApiKey {os.environ['KIBANA_API_KEY']}",
    "kbn-xsrf": "true",
    "Content-Type": "application/json",
    "elastic-api-version": "2023-10-31",
}
DASH_ID = "multicloud-overview"
FROM = sys.argv[1] if len(sys.argv) > 1 else "now-6h"
TO = sys.argv[2] if len(sys.argv) > 2 else "now"
BUCKET = "BUCKET(@timestamp, 60, ?_tstart, ?_tend)"

VM_CPU = f"""FROM metrics-aws.ec2.otel-*, metrics-azure.monitor.otel-*, metrics-gcp.compute.otel-*
| EVAL cpu_pct = CASE(
    cloud.provider == "aws" AND stat == "Average", `amazonaws.com/AWS/EC2/CPUUtilization`,
    cloud.provider == "azure", azure_percentage_cpu_average,
    cloud.provider == "gcp", `compute.googleapis.com/instance/cpu/utilization` * 100)
| WHERE cpu_pct IS NOT NULL
| STATS `CPU (%)` = AVG(cpu_pct) BY `Time` = {BUCKET}, `Cloud` = cloud.provider
| SORT `Time`"""

DB = """FROM metrics-aws.rds.otel-*, metrics-azure.monitor.otel-*, metrics-gcp.cloudsql_postgresql.otel-*
| EVAL cpu_pct = CASE(
      cloud.provider == "aws" AND stat == "Average", `amazonaws.com/AWS/RDS/CPUUtilization`,
      cloud.provider == "azure", azure_cpu_percent_average,
      cloud.provider == "gcp", `cloudsql.googleapis.com/database/cpu/utilization` * 100),
    connections = CASE(
      cloud.provider == "aws" AND stat == "Average", `amazonaws.com/AWS/RDS/DatabaseConnections`,
      cloud.provider == "azure", azure_active_connections_average,
      cloud.provider == "gcp" AND database == "postgres", `cloudsql.googleapis.com/database/postgresql/num_backends`)"""

DB_CPU = (
    DB
    + f"""
| WHERE cpu_pct IS NOT NULL
| STATS `Database CPU (%)` = AVG(cpu_pct) BY `Time` = {BUCKET}, `Cloud` = cloud.provider
| SORT `Time`"""
)

DB_CONN = (
    DB
    + f"""
| WHERE connections IS NOT NULL
| STATS `Connections` = MAX(connections) BY `Time` = {BUCKET}, `Cloud` = cloud.provider
| SORT `Time`"""
)

FRESH = """FROM metrics-aws.*.otel-*, metrics-azure.*.otel-*, metrics-gcp.*.otel-*
| WHERE cloud.provider IS NOT NULL
| STATS newest_point = MAX(@timestamp) BY `Data stream` = data_stream.dataset
| EVAL `Minutes behind` = DATE_DIFF("minute", newest_point, NOW())
| KEEP `Data stream`, `Minutes behind`
| SORT `Minutes behind` DESC"""

VOLUME = f"""FROM metrics-aws.*.otel-*, metrics-azure.*.otel-*, metrics-gcp.*.otel-*
| WHERE cloud.provider IS NOT NULL
| STATS `Documents` = COUNT(*) BY `Time` = {BUCKET}, `Data stream` = data_stream.dataset
| SORT `Time`"""

AXIS = {
    "x": {
        "title": {"visible": False},
        "ticks": {"visible": True},
        "grid": {"visible": True},
        "domain": {"type": "fit", "rounding": False},
        "labels": {"orientation": "horizontal"},
        "scale": "temporal",
    },
    "y": {
        "title": {"visible": False},
        "scale": "linear",
        "ticks": {"visible": True},
        "grid": {"visible": True},
        "domain": {"type": "full", "rounding": True},
        "labels": {"orientation": "horizontal"},
    },
}
STYLING = {
    "overlays": {
        "partial_buckets": {"visible": False},
        "current_time_marker": {"visible": False},
    },
    "fitting": {"type": "linear"},
    "interpolation": "linear",
    "points": {"visibility": "auto"},
    "areas": {"fill_opacity": 0.3},
}
# One color per cloud in every panel.
CLOUD_COLORS = [
    {"values": ["aws"], "color": {"type": "color_code", "value": "#C26A00"}},
    {"values": ["azure"], "color": {"type": "color_code", "value": "#0B64DD"}},
    {"values": ["gcp"], "color": {"type": "color_code", "value": "#1A7F5A"}},
]


def xy(title, description, query, grid, kind, ys, breakdown, mapping=None):
    layer = {
        "type": kind,
        "data_source": {"type": "esql", "query": query},
        "sampling": 1,
        "ignore_global_filters": False,
        "x": {"column": "Time"},
        "y": [{"column": y, "color": {"type": "auto"}} for y in ys],
        "breakdown_by": {
            "column": breakdown,
            "color": {
                "mode": "categorical",
                "palette": "elastic_line_optimized",
                "mapping": mapping or [],
            },
        },
    }
    return {
        "type": "vis",
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, title)),
        "grid": grid,
        "config": {
            "title": title,
            "description": description,
            "type": "xy",
            "layers": [layer],
            "axis": AXIS,
            "styling": STYLING,
            "legend": {
                "placement": "outside",
                "position": "bottom",
                "layout": {"type": "list"},
                "visibility": "visible",
            },
        },
    }


def table(title, description, query, grid, rows, metrics):
    return {
        "type": "vis",
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, title)),
        "grid": grid,
        "config": {
            "title": title,
            "description": description,
            "type": "data_table",
            "sampling": 1,
            "ignore_global_filters": False,
            "data_source": {"type": "esql", "query": query},
            "rows": [{"column": c} for c in rows],
            "metrics": [{"column": c} for c in metrics],
        },
    }


panels = [
    xy(
        "VM CPU by cloud (%)",
        "EC2 CPUUtilization, Azure Percentage CPU and Compute Engine cpu/utilization on one scale.",
        VM_CPU,
        {"x": 0, "y": 0, "w": 24, "h": 11},
        "line",
        ["CPU (%)"],
        "Cloud",
        CLOUD_COLORS,
    ),
    xy(
        "Managed PostgreSQL CPU by cloud (%)",
        "RDS, Azure Database for PostgreSQL flexible server and Cloud SQL.",
        DB_CPU,
        {"x": 24, "y": 0, "w": 24, "h": 11},
        "line",
        ["Database CPU (%)"],
        "Cloud",
        CLOUD_COLORS,
    ),
    xy(
        "Managed PostgreSQL connections by cloud",
        "Cloud SQL counts backends in the postgres database only.",
        DB_CONN,
        {"x": 0, "y": 11, "w": 24, "h": 13},
        "line",
        ["Connections"],
        "Cloud",
        CLOUD_COLORS,
    ),
    table(
        "How far behind each data stream is",
        "Age of the newest data point per data stream. CloudWatch data arrives with a built-in delay.",
        FRESH,
        {"x": 24, "y": 11, "w": 12, "h": 13},
        ["Data stream"],
        ["Minutes behind"],
    ),
    xy(
        "Documents per data stream",
        "Ingest volume from the shared pipeline.",
        VOLUME,
        {"x": 36, "y": 11, "w": 12, "h": 13},
        "bar_stacked",
        ["Documents"],
        "Data stream",
    ),
]

data = {
    "title": "Multi-cloud overview",
    "description": "AWS, Azure and Google Cloud metrics from one Elastic Agent in OTel mode, grouped by cloud.provider.",
    "options": {
        "auto_apply_filters": True,
        "hide_panel_borders": False,
        "hide_panel_titles": False,
        "sync_colors": False,
        "sync_cursor": True,
        "sync_tooltips": False,
        "use_margins": True,
    },
    "tags": [],
    "time_range": {"from": FROM, "to": TO},
    "filters": [],
    "query": {"expression": "", "language": "kql"},
    "pinned_panels": [],
    "panels": panels,
}

# PUT creates the dashboard with a fixed id, or replaces it if it already exists.
r = requests.put(
    f"{KIBANA}/api/dashboards/{DASH_ID}", headers=HDR, json=data, timeout=60
)
print(r.status_code, r.text[:6000])

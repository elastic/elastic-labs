"""mitmproxy addon: log every cloud API request the collector makes (one JSON line each)."""

import json, time
from mitmproxy import http

import os

CALLS_FILE = os.environ.get(
    "CALLS_FILE",
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "evidence", "api-calls.jsonl"
    ),
)
os.makedirs(os.path.dirname(CALLS_FILE), exist_ok=True)
OUT = open(CALLS_FILE, "a", buffering=1)


def response(flow: http.HTTPFlow):
    OUT.write(
        json.dumps(
            {
                "ts": time.time(),
                "host": flow.request.pretty_host,
                "method": flow.request.method,
                "path": flow.request.path.split("?")[0],
                "query": (
                    flow.request.path.split("?")[1][:300]
                    if "?" in flow.request.path
                    else ""
                ),
                "grpc": flow.request.headers.get("content-type", "").startswith(
                    "application/grpc"
                ),
                "status": flow.response.status_code,
                "bytes": len(flow.response.raw_content or b""),
                "target": flow.request.headers.get("x-amz-target", ""),
                "body": (
                    (flow.request.get_text(strict=False) or "")[:2000]
                    if "amazonaws" in flow.request.pretty_host
                    else ""
                ),
                # GetMetricData bills per metric query; each query in the CBOR body carries one MetricStat key.
                "gmd_queries": (
                    (flow.request.raw_content or b"").count(b"MetricStat")
                    if flow.request.path.endswith("GetMetricData")
                    else 0
                ),
            }
        )
        + "\n"
    )

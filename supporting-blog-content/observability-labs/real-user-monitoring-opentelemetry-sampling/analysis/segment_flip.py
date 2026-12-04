"""How often a session sample still flags a segment's Core Web Vitals regression.

Default segment: the mobile home page CLS of the probe copy, before the fix. Sessions are kept with
probability --rate, as session sampling does, and the p75 of what is left is compared with --threshold.
Usage:
  uv run --with requests python segment_flip.py --start 2026-11-30T18:00:00Z --end 2026-11-30T18:30:00Z \
      --out ../segment-flip.json [--stream logs-generic.otel-default] [--service bean-box-web-probe] \
      [--page home] [--mobile true] [--vital cls] [--threshold 0.1] [--rate 0.1] [--iterations 10000]
"""

import argparse, json, math, os, random
import requests

ap = argparse.ArgumentParser()
ap.add_argument("--start", required=True)
ap.add_argument("--end", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--stream", default="logs-generic.otel-default")
ap.add_argument("--service", default="bean-box-web-probe")
ap.add_argument("--page", default="home")
ap.add_argument("--mobile", default="true", choices=["true", "false"])
ap.add_argument("--vital", default="cls")
ap.add_argument("--threshold", type=float, default=0.1)
ap.add_argument("--rate", type=float, default=0.1)
ap.add_argument("--iterations", type=int, default=10000)
args = ap.parse_args()

ES, KEY = os.environ["ES_URL"], os.environ["ES_API_KEY"]
q = {
    "size": 10000,
    "query": {
        "bool": {
            "filter": [
                {"range": {"@timestamp": {"gte": args.start, "lt": args.end}}},
                {"term": {"service.name": args.service}},
                {"term": {"event_name": "browser.web_vital"}},
                {"term": {"attributes.browser.web_vital.name": args.vital}},
                {"term": {"resource.attributes.app.page.template": args.page}},
                {"term": {"resource.attributes.browser.mobile": args.mobile == "true"}},
            ]
        }
    },
    "_source": ["attributes.browser.web_vital.value", "attributes.session.id"],
}
hits = requests.post(
    f"{ES}/{args.stream}/_search",
    json=q,
    headers={"Authorization": f"ApiKey {KEY}"},
    timeout=120,
).json()["hits"]["hits"]
rows = [
    (
        h["_source"]["attributes"]["session.id"],
        float(h["_source"]["attributes"]["browser.web_vital.value"]),
    )
    for h in hits
]


def pct(v, p):
    v = sorted(v)
    k = (len(v) - 1) * p / 100
    f, c = math.floor(k), math.ceil(k)
    return v[f] if f == c else v[f] + (v[c] - v[f]) * (k - f)


sids = sorted({s for s, _ in rows})
random.seed(11)
flag, ns, empty = 0, [], 0
for _ in range(args.iterations):
    keep = {s for s in sids if random.random() < args.rate}
    vals = [v for s, v in rows if s in keep]
    if not vals:
        empty += 1
        continue
    ns.append(len(vals))
    if pct(vals, 75) > args.threshold:
        flag += 1
out = {
    "segment": {
        "stream": args.stream,
        "service": args.service,
        "page": args.page,
        "mobile": args.mobile,
        "vital": args.vital,
    },
    "window": [args.start, args.end],
    "records": len(rows),
    "sessions": len(sids),
    "full_p75": pct([v for _, v in rows], 75) if rows else None,
    "threshold": args.threshold,
    "rate": args.rate,
    "iterations": args.iterations,
    "sample_flags_regression_share": flag / args.iterations,
    "empty_samples": empty,
    "median_records_in_sample": sorted(ns)[len(ns) // 2] if ns else 0,
}
print(json.dumps(out, indent=1))
json.dump(out, open(args.out, "w"), indent=1)

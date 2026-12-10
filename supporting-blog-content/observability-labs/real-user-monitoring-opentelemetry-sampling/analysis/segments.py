"""Per-segment Core Web Vitals for each setup, plus a resample of the full capture sessions.

Segments: browser.mobile true/false. For each vital: p75, p95, share of records rated poor or
needs-improvement, and how often a session sample at --rate lands within 10% of the full value.
Lab defaults read the three rum* namespaces. On your own data, pass only the full capture stream:
  uv run --with requests python segments.py --start ... --end ... --out segments.json \
      [--setups full=logs-generic.otel-default] [--service my-web-app] [--rate 0.1] [--bootstrap 1000]
"""

import argparse, json, os, random, collections, math
import requests

ap = argparse.ArgumentParser()
ap.add_argument("--start", required=True)
ap.add_argument("--end", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--bootstrap", type=int, default=1000)
ap.add_argument(
    "--setups",
    default="full=logs-generic.otel-rumfull,sampled=logs-generic.otel-rumsampled,lean=logs-generic.otel-rumlean",
    help="name=data stream pairs, comma separated; the resample uses the one named full",
)
ap.add_argument("--service", help="keep only records with this service.name")
ap.add_argument(
    "--rate", type=float, default=0.1, help="share of sessions each resample keeps"
)
args = ap.parse_args()
S = requests.Session()
S.headers.update(
    {
        "Authorization": f"ApiKey {os.environ['ES_API_KEY']}",
        "Content-Type": "application/json",
    }
)
ES = os.environ["ES_URL"]
SETUPS = dict(pair.split("=", 1) for pair in args.setups.split(","))
if "full" not in SETUPS:
    raise SystemExit("--setups needs a stream named full")
VITALS = ["lcp", "inp", "cls"]


def pct(v, p):
    if not v:
        return None
    v = sorted(v)
    k = (len(v) - 1) * p / 100
    f, c = math.floor(k), math.ceil(k)
    return v[f] if f == c else v[f] + (v[c] - v[f]) * (k - f)


def fetch(stream):
    rows, after = [], None
    rng = {"range": {"@timestamp": {"gte": args.start, "lte": args.end}}}
    while True:
        filters = [rng, {"term": {"event_name": "browser.web_vital"}}]
        if args.service:
            filters.append({"term": {"service.name": args.service}})
        body = {
            "size": 10000,
            "query": {"bool": {"filter": filters}},
            "_source": [
                "attributes.browser.web_vital.name",
                "attributes.browser.web_vital.value",
                "attributes.browser.web_vital.rating",
                "attributes.session.id",
                "resource.attributes.browser.mobile",
            ],
            "sort": [{"@timestamp": "asc"}, {"_doc": "asc"}],
        }
        if after:
            body["search_after"] = after
        hits = S.post(
            f"{ES}/{stream}/_search", data=json.dumps(body), timeout=300
        ).json()["hits"]["hits"]
        if not hits:
            return rows
        for h in hits:
            a, r = h["_source"]["attributes"], h["_source"]["resource"]["attributes"]
            seg = "mobile" if r.get("browser.mobile") else "desktop"
            rows.append(
                (
                    seg,
                    a["browser.web_vital.name"],
                    float(a["browser.web_vital.value"]),
                    a["browser.web_vital.rating"],
                    a["session.id"],
                )
            )
        after = hits[-1]["sort"]


def stats(rows):
    out = {}
    for seg in ("all", "mobile", "desktop"):
        out[seg] = {}
        for v in VITALS:
            r = [x for x in rows if x[1] == v and (seg == "all" or x[0] == seg)]
            vals = [x[2] for x in r]
            out[seg][v] = {
                "n": len(vals),
                "p75": pct(vals, 75),
                "p95": pct(vals, 95),
                "not_good_share": (
                    (sum(1 for x in r if x[3] != "good") / len(r)) if r else None
                ),
            }
    return out


data = {s: fetch(stream) for s, stream in SETUPS.items()}
res = {
    "window": [args.start, args.end],
    "setups": {s: stats(r) for s, r in data.items()},
}

random.seed(7)
full = data["full"]
by_sid = collections.defaultdict(list)
for x in full:
    by_sid[x[4]].append(x)
sids = sorted(by_sid)
ref = res["setups"]["full"]
acc = collections.defaultdict(list)
for _ in range(args.bootstrap):
    rows = [x for sid in sids if random.random() < args.rate for x in by_sid[sid]]
    st = stats(rows)
    for seg in st:
        for v in VITALS:
            for m in ("p75", "p95", "not_good_share"):
                acc[(seg, v, m)].append((st[seg][v][m], st[seg][v]["n"]))
boot = {}
for (seg, v, m), xs in acc.items():
    r0 = ref[seg][v][m]
    est = [e for e, _ in xs if e is not None]
    if r0 in (None, 0):
        within = sum(1 for e in est if e == r0) / len(est) if est else None
    else:
        within = sum(1 for e in est if abs(e - r0) / r0 <= 0.10) / len(est)
    boot.setdefault(seg, {}).setdefault(v, {})[m] = {
        "full": r0,
        "within_10pct_share": within,
        "range_5_95": [pct(est, 5), pct(est, 95)],
        "median_n": pct([n for _, n in xs], 50),
    }
res["resample_10pct_sessions"] = {
    "rate": args.rate,
    "iterations": args.bootstrap,
    "sessions": len(sids),
    "segments": boot,
}
json.dump(res, open(args.out, "w"), indent=2)
for seg, d in boot.items():
    for v, ms in d.items():
        print(
            seg,
            v,
            {
                m: {
                    "full": round(x["full"], 3) if x["full"] is not None else None,
                    "within": (
                        round(x["within_10pct_share"], 3)
                        if x["within_10pct_share"] is not None
                        else None
                    ),
                    "5-95": [
                        round(y, 3) if y is not None else None for y in x["range_5_95"]
                    ],
                    "n": x["median_n"],
                }
                for m, x in ms.items()
            },
        )
print(
    json.dumps(
        {
            s: {
                seg: {
                    v: {
                        k: (round(x, 3) if isinstance(x, float) else x)
                        for k, x in d.items()
                    }
                    for v, d in sg.items()
                }
                for seg, sg in st.items()
            }
            for s, st in res["setups"].items()
        },
        indent=0,
    )
)

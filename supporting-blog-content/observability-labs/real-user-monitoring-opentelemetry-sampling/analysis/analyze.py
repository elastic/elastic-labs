"""Compare the three RUM collection setups after a traffic run.

Reads the visitor log (page views driven per setup), the nginx access log (OTLP requests and bytes),
and Elasticsearch (documents, storage, Core Web Vitals). Writes a JSON summary and prints tables.

Usage: uv run --with requests python analyze.py --visits ../../evidence/visits-main.ndjson \
          --nginx ../logs/access.log --start 2026-11-09T01:18:50Z --end 2026-11-09T07:19:00Z --out ../../evidence/results.json
Set ES_URL and ES_API_KEY in the environment.
"""

import argparse, json, os, random, statistics, collections, math, time
import requests

SETUPS = {"full": "rumfull", "sampled": "rumsampled", "lean": "rumlean"}
VITALS = ["lcp", "inp", "cls", "fcp", "ttfb"]
PCTS = [50, 75, 95, 99]

ap = argparse.ArgumentParser()
ap.add_argument("--visits", required=True)
ap.add_argument("--nginx", required=True)
ap.add_argument("--start", required=True)
ap.add_argument("--end", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--forcemerge", action="store_true")
ap.add_argument("--bootstrap", type=int, default=1000)
args = ap.parse_args()

ES, KEY = os.environ["ES_URL"], os.environ["ES_API_KEY"]
S = requests.Session()
S.headers.update({"Authorization": f"ApiKey {KEY}", "Content-Type": "application/json"})
hours = None


def es(method, path, body=None):
    # A force merge can take minutes and the connection may drop: retry a few times.
    for attempt in range(5):
        try:
            r = S.request(
                method,
                ES + path,
                data=json.dumps(body) if body is not None else None,
                timeout=900,
            )
            break
        except requests.ConnectionError:
            if attempt == 4:
                raise
            time.sleep(30)
    r.raise_for_status()
    return r.json()


def pct(values, p):
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p / 100
    f, c = math.floor(k), math.ceil(k)
    return v[f] if f == c else v[f] + (v[c] - v[f]) * (k - f)


out = {"window": {"start": args.start, "end": args.end}}

# ---- page views driven, per setup ----
pv = collections.Counter()
visitors = collections.Counter()
outcomes = collections.Counter()
profiles = collections.Counter()
for line in open(args.visits):
    v = json.loads(line)
    ok_pages = sum(1 for p in v["pages"] if p.get("status") in (200, None))
    pv[v["setup"]] += ok_pages
    visitors[v["setup"]] += 1
    outcomes[(v["setup"], v["outcome"].split(":")[0])] += 1
    if v["setup"] == "full":
        profiles[v["profile"]] += 1
out["page_views_driven"] = dict(pv)
out["visitors"] = dict(visitors)
out["outcomes"] = {f"{k[0]}:{k[1]}": n for k, n in outcomes.items()}
out["profiles"] = dict(profiles)

# ---- OTLP requests and bytes from nginx ----
port = {"8081": "full", "8082": "sampled", "8083": "lean"}
reqs = collections.Counter()
req_bytes = collections.Counter()
bundle = collections.Counter()
bundle_bytes = collections.Counter()
for line in open(args.nginx):
    f = line.split()
    if len(f) < 8 or f[1] not in port:
        continue
    setup, path, status = port[f[1]], f[3], f[4]
    if path.startswith("/otlp/"):
        reqs[(setup, path.rsplit("/", 1)[-1], status)] += 1
        req_bytes[setup] += int(f[5])
    elif path.endswith("elastic-otel-browser.min.js"):
        bundle[setup] += 1
        bundle_bytes[setup] += int(f[6])
out["otlp_requests"] = {f"{k[0]}:{k[1]}:{k[2]}": n for k, n in sorted(reqs.items())}
out["otlp_request_bytes"] = dict(req_bytes)
out["bundle_downloads"] = dict(bundle)
out["bundle_bytes_sent"] = dict(bundle_bytes)

# ---- documents per setup and event type ----
rng = {"range": {"@timestamp": {"gte": args.start, "lte": args.end}}}
docs = {}
for setup, ns in SETUPS.items():
    d = {}
    for kind in ("logs", "traces", "metrics"):
        idx = f"{kind}-generic.otel-{ns}"
        try:
            r = es(
                "POST",
                f"/{idx}/_search?size=0",
                {
                    "query": rng,
                    "aggs": {
                        "e": {
                            "terms": {
                                "field": "event_name",
                                "size": 50,
                                "missing": "(none)",
                            }
                        }
                    },
                },
            )
        except requests.HTTPError:
            continue
        for b in r["aggregations"]["e"]["buckets"]:
            d[f"{kind}:{b['key']}"] = b["doc_count"]
    docs[setup] = d
out["documents"] = docs

# ---- storage per setup ----
storage = {}
for setup, ns in SETUPS.items():
    total = 0
    per = {}
    for kind in ("logs", "traces", "metrics"):
        idx = f"{kind}-generic.otel-{ns}"
        try:
            if args.forcemerge:
                es("POST", f"/{idx}/_forcemerge?max_num_segments=1")
            # _stats keeps counting replaced segments for a while after a force merge:
            # read until two reads 60 s apart agree.
            st, prev = None, None
            while True:
                st = es("GET", f"/{idx}/_stats/store,docs")["_all"]["primaries"]
                if not args.forcemerge or (
                    prev and prev == st["store"]["size_in_bytes"]
                ):
                    break
                prev = st["store"]["size_in_bytes"]
                time.sleep(60)
        except requests.HTTPError:
            continue
        per[kind] = {"bytes": st["store"]["size_in_bytes"], "docs": st["docs"]["count"]}
        total += st["store"]["size_in_bytes"]
    storage[setup] = {"total_bytes": total, **per}
out["storage"] = storage


# ---- Core Web Vitals: raw values with session ids ----
def fetch_vitals(ns):
    rows, after = [], None
    while True:
        body = {
            "size": 10000,
            "query": {
                "bool": {"filter": [rng, {"term": {"event_name": "browser.web_vital"}}]}
            },
            "_source": [
                "attributes.browser.web_vital.name",
                "attributes.browser.web_vital.value",
                "attributes.session.id",
            ],
            "sort": [{"@timestamp": "asc"}, {"_doc": "asc"}],
        }
        if after:
            body["search_after"] = after
        r = es("POST", f"/logs-generic.otel-{ns}/_search", body)
        hits = r["hits"]["hits"]
        if not hits:
            return rows
        for h in hits:
            a = h["_source"]["attributes"]
            rows.append(
                (
                    a.get("browser.web_vital.name"),
                    float(a.get("browser.web_vital.value")),
                    a.get("session.id"),
                )
            )
        after = hits[-1]["sort"]


vitals = {s: fetch_vitals(ns) for s, ns in SETUPS.items()}
pcts = {}
for s, rows in vitals.items():
    pcts[s] = {}
    for v in VITALS:
        vals = [x[1] for x in rows if x[0] == v]
        pcts[s][v] = {"n": len(vals), **{f"p{p}": pct(vals, p) for p in PCTS}}
out["vitals_percentiles"] = pcts

# ---- Resample the full setup at 10% of sessions to see which percentiles hold ----
random.seed(42)
full = vitals["full"]
sessions = sorted({x[2] for x in full if x[2]})
by_session = collections.defaultdict(list)
for name, val, sid in full:
    by_session[sid].append((name, val))
boot = {v: {p: [] for p in PCTS} for v in VITALS}
for _ in range(args.bootstrap):
    pick = [sid for sid in sessions if random.random() < 0.1]
    sample = [nv for sid in pick for nv in by_session[sid]]
    for v in VITALS:
        vals = [val for name, val in sample if name == v]
        for p in PCTS:
            boot[v][p].append(pct(vals, p))
resample = {}
for v in VITALS:
    resample[v] = {}
    for p in PCTS:
        ref = pcts["full"][v][f"p{p}"]
        est = [e for e in boot[v][p] if e is not None]
        if not est or ref is None:
            continue
        if ref == 0:
            # A p75 of 0 (CLS on most sites) can't be compared in relative terms: count exact matches.
            share = sum(1 for e in est if e == 0) / len(est)
            resample[v][f"p{p}"] = {
                "full": 0,
                "within_10pct_share": share,
                "range_5_95": [pct(est, 5), pct(est, 95)],
            }
            continue
        rel = sorted(abs(e - ref) / ref for e in est)
        resample[v][f"p{p}"] = {
            "full": ref,
            "median_rel_err": statistics.median(rel),
            "p90_rel_err": pct(rel, 90),
            "within_10pct_share": sum(1 for r in rel if r <= 0.10) / len(rel),
            "range_5_95": [pct(est, 5), pct(est, 95)],
        }
out["resample_10pct_sessions"] = {
    "iterations": args.bootstrap,
    "sessions_in_full": len(sessions),
    "vitals": resample,
}

json.dump(out, open(args.out, "w"), indent=2)

# ---- print ----
print(
    json.dumps(
        {
            k: out[k]
            for k in (
                "page_views_driven",
                "visitors",
                "profiles",
                "otlp_request_bytes",
                "bundle_downloads",
                "bundle_bytes_sent",
            )
        },
        indent=1,
    )
)
for s in SETUPS:
    n = sum(docs[s].values())
    print(
        f"\n{s}: docs={n} per_1k_pv={1000 * n / max(pv[s], 1):.0f} storage={storage[s]['total_bytes']} B"
    )
    for k, c in sorted(docs[s].items(), key=lambda x: -x[1]):
        print(f"   {k:45s} {c}")
print("\npercentiles")
for v in VITALS:
    print(
        v,
        {
            s: {
                k: (round(x, 3) if isinstance(x, float) else x)
                for k, x in pcts[s][v].items()
            }
            for s in SETUPS
        },
    )
print("\nresample 10% of sessions")
for v in VITALS:
    print(
        v,
        {
            p: {
                k: (round(x, 3) if isinstance(x, float) else x)
                for k, x in d.items()
                if k != "range_5_95"
            }
            for p, d in resample[v].items()
        },
    )

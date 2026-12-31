"""Generate 30 days of coding-agent telemetry from real captured records and send it over OTLP.

Every event is a copy of a real Claude Code 2.1.346, Codex 0.177.4 or Gemini CLI 0.73.0 record
(templates.json) with new timestamps, ids, token counts, users and repositories. Records take the
same path as live telemetry:
  * Claude Code -> Elastic managed OTLP endpoint (Claude Code integration, no collector)
  * Codex, Gemini CLI -> EDOT Collector (localhost:4318), which maps them onto GenAI conventions
  * Deploy spans in the otel-cicd-action schema (as in the DORA metrics lab) -> managed OTLP endpoint

Usage:
  ELASTIC_OTLP_ENDPOINT=https://... ELASTIC_API_KEY=... \
  uv run --with 'opentelemetry-proto>=1.35' --with requests python generate.py [--days 30] [--seed 7] [--dry-run]
"""

import argparse
import base64
import copy
import json
import os
import random
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from google.protobuf import json_format
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import (
    ExportLogsServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)

HERE = Path(__file__).parent
ORG = "example-org"
REPOS = ["payments-api", "checkout-web", "inventory-service"]
# developer, main agent, home repository, activity multiplier
DEVS = [
    ("ana@example.com", "claude", "payments-api", 1.0),
    ("ben@example.com", "claude", "checkout-web", 1.4),
    ("chen@example.com", "codex", "payments-api", 1.0),
    ("dara@example.com", "codex", "inventory-service", 0.8),
    ("eli@example.com", "gemini", "checkout-web", 1.1),
    ("fay@example.com", "gemini", "inventory-service", 0.9),
]
AGENTS = ["claude", "codex", "gemini"]
# USD per token, fitted from Claude Code's own cost_usd on the captured opus requests
# (input, output, cache read, cache write 1h); the sonnet row scales them down.
CLAUDE_RATES = {
    "claude-opus-5-5": (4e-6, 20e-6, 0.2e-6, 8e-6),
    "claude-sonnet-5-5": (2.4e-6, 12e-6, 0.12e-6, 4.8e-6),
}
TASKS = [
    "fix flaky test",
    "add endpoint",
    "refactor handler",
    "update dependency",
    "add validation",
    "improve logging",
    "add retry",
    "write migration",
    "fix null check",
    "add pagination",
]


# ---------- small helpers ----------
def ns(dt):
    return str(int(dt.timestamp() * 1e9))


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def hexid(rng, n):
    return "".join(rng.choice("0123456789abcdef") for _ in range(n))


def uuid(rng):
    h = hexid(rng, 32)
    return f"{h[:8]}-{h[8:12]}-4{h[13:16]}-a{h[17:20]}-{h[20:]}"


def lognorm(rng, median, sigma, lo, hi):
    return int(min(hi, max(lo, rng.lognormvariate(0, sigma) * median)))


def set_attr(attrs, key, value):
    """Set an OTLP attribute, keeping the value type the agent used for that key."""
    for a in attrs:
        if a["key"] == key:
            kind = next(iter(a["value"]), "stringValue")
            break
    else:
        kind = (
            "boolValue"
            if isinstance(value, bool)
            else (
                "intValue"
                if isinstance(value, int)
                else "doubleValue" if isinstance(value, float) else "stringValue"
            )
        )
        a = {"key": key, "value": {}}
        attrs.append(a)
    if isinstance(value, list):
        kind, value = "arrayValue", {"values": [{"stringValue": str(x)} for x in value]}
    elif kind == "intValue":
        value = str(int(value))
    elif kind == "doubleValue":
        value = float(value)
    elif kind == "boolValue":
        value = bool(value)
    elif kind != "arrayValue":
        value = str(value)
    a["value"] = {kind: value}


def del_attr(attrs, key):
    attrs[:] = [a for a in attrs if a["key"] != key]


class Batch:
    """Collects log records per agent and session resource."""

    def __init__(self):
        self.logs = defaultdict(list)  # agent -> list of resourceLogs
        self.spans = []  # resourceSpans

    def add(self, agent, tpl, resource_attrs, records):
        res = copy.deepcopy(tpl["resource"])
        for k, v in resource_attrs.items():
            set_attr(res["attributes"], k, v)
        self.logs[agent].append(
            {
                "resource": res,
                "scopeLogs": [{"scope": tpl["scope"], "logRecords": records}],
            }
        )


def record(tpl, ts, values, drop=()):
    rec = copy.deepcopy(tpl["record"])
    for k in ("traceId", "spanId", "flags"):
        rec.pop(k, None)
    rec["timeUnixNano"] = rec["observedTimeUnixNano"] = ns(ts)
    attrs = rec["attributes"]
    set_attr(attrs, "event.timestamp", iso(ts))
    for k in drop:
        del_attr(attrs, k)
    for k, v in values.items():
        set_attr(attrs, k, v)
    return rec


# ---------- one session per agent ----------
def claude_session(rng, T, batch, dev, repo, start, n_calls, commit, stats, ident):
    email = dev[0]
    sid, model = uuid(rng), (
        "claude-opus-5-5" if rng.random() < 0.65 else "claude-sonnet-5-5"
    )
    common = {
        "session.id": sid,
        "user.email": email,
        "user.id": ident["install"],
        "user.account_uuid": ident["account"],
        "vcs.repository.name": repo,
        "vcs.repository.url.full": f"https://github.com/{ORG}/{repo}",
        "vcs.owner.name": ORG,
    }
    recs, ts, ctx = [], start, rng.randint(18000, 30000)
    prompt_id = uuid(rng)
    rin, rout, rread, rwrite = CLAUDE_RATES[model]
    for k in range(n_calls):
        if k % 8 == 0:
            prompt_id = uuid(rng)
            recs.append(
                record(
                    T["user_prompt"],
                    ts,
                    {
                        **common,
                        "prompt.id": prompt_id,
                        "prompt_length": rng.randint(40, 900),
                    },
                )
            )
            ts += timedelta(seconds=rng.uniform(0.2, 1.5))
        out = lognorm(rng, 260, 0.8, 30, 4000)
        write = ctx if k == 0 else lognorm(rng, 500, 1.0, 50, 12000)
        read = rng.randint(0, 12000) if k == 0 else ctx
        inp = rng.randint(2, 8)
        cost = inp * rin + out * rout + read * rread + write * rwrite
        dur = int(1500 + out * 12 * rng.uniform(0.7, 1.3))
        recs.append(
            record(
                T["api_request"],
                ts,
                {
                    **common,
                    "prompt.id": prompt_id,
                    "model": model,
                    "canonical_model": model,
                    "input_tokens": inp,
                    "output_tokens": out,
                    "cache_read_tokens": read,
                    "cache_creation_tokens": write,
                    "cache_creation_1h_tokens": write,
                    "cache_creation_5m_tokens": 0,
                    "cost_usd": round(cost, 7),
                    "cost_usd_micros": int(round(cost * 1e6)),
                    "duration_ms": dur,
                    "ttft_ms": rng.randint(800, 2600),
                    "request_id": "req_" + hexid(rng, 24),
                    "client_request_id": uuid(rng),
                    "cache_outcome": "cold" if k == 0 else "hit",
                },
            )
        )
        stats["claude", "calls"] += 1
        stats["claude", "cost"] += cost
        ctx += write + out
        ts += timedelta(milliseconds=dur + rng.randint(500, 40000))
    sha = None
    if commit:
        sha = hexid(rng, 40)
        msg = rng.choice(TASKS)
        recs.append(
            record(
                T["tool_result"],
                ts,
                {
                    **common,
                    "prompt.id": prompt_id,
                    "tool_use_id": "toolu_" + hexid(rng, 24),
                    "vcs.ref.head.revision": sha,
                    "vcs.ref.head.name": "main",
                    "tool_parameters": json.dumps(
                        {
                            "bash_command": "git",
                            "full_command": f'git commit -am "{msg}"',
                            "git_commit_id": sha,
                            "git_branch": "main",
                        }
                    ),
                    "tool_input": json.dumps({"command": f'git commit -am "{msg}"'}),
                },
            )
        )
    batch.add(
        "claude", T["api_request"], {"data_stream.dataset": "claude_code.events"}, recs
    )
    return sha, ts


def codex_session(rng, T, batch, dev, repo, start, n_calls, commit, stats, ident):
    email = dev[0]
    cid, model = uuid(rng), ("gpt-6-luna" if rng.random() < 0.85 else "gpt-5.6-terra")
    common = {
        "conversation.id": cid,
        "user.email": email,
        "user.account_id": ident["account"],
        "model": model,
        "slug": model,
    }
    recs, ts = [record(T["codex.conversation_starts"], start, common)], start
    ctx, prev = rng.randint(12500, 14500), 0
    for k in range(n_calls):
        if k % 7 == 0:
            recs.append(
                record(
                    T["codex.user_prompt"],
                    ts,
                    {**common, "prompt_length": rng.randint(40, 900)},
                )
            )
        out = lognorm(rng, 140, 0.9, 10, 3000)
        reasoning = int(out * rng.uniform(0, 0.4))
        cached = (prev // 128) * 128 if k > 0 and rng.random() < 0.9 else 0
        ts += timedelta(milliseconds=rng.randint(900, 30000))
        recs.append(
            record(
                T["codex.sse_event"],
                ts,
                {
                    **common,
                    "input_token_count": ctx,
                    "output_token_count": out,
                    "cached_token_count": cached,
                    "cache_write_token_count": 0,
                    "reasoning_token_count": reasoning,
                    "tool_token_count": ctx + out,
                    "ttft_ms": rng.randint(500, 2500),
                },
            )
        )
        stats["codex", "calls"] += 1
        prev, ctx = ctx, ctx + rng.randint(300, 2500) + out
    sha = None
    if commit:
        sha = hexid(rng, 40)
        msg = rng.choice(TASKS)
        added, removed = rng.randint(3, 220), rng.randint(0, 80)
        files = rng.randint(1, 6)
        ts += timedelta(seconds=rng.uniform(5, 60))
        recs.append(
            record(
                T["codex.tool_result"],
                ts,
                {
                    **common,
                    "call_id": "exec-" + uuid(rng),
                    "duration_ms": rng.randint(20, 400),
                    "arguments": json.dumps(
                        {
                            "cmd": f"git add -A && git commit -m '{msg}'",
                            "workdir": f"/home/dev/src/{repo}",
                            "max_output_tokens": 3000,
                        }
                    ),
                    "output": (
                        f"Chunk ID: {hexid(rng, 6)}\nWall time: 0.0000 seconds\nProcess exited with code 0\n"
                        f"Original token count: 21\nOutput:\n[main {sha[:7]}] {msg}\n"
                        f" {files} files changed, {added} insertions(+), {removed} deletions(-)\n"
                    ),
                },
            )
        )
    batch.add(
        "codex",
        T["codex.sse_event"],
        {"vcs.repository.name": repo, "user.email": email},
        recs,
    )
    return sha, ts


def gemini_session(rng, T, batch, dev, repo, start, n_calls, commit, stats, ident):
    email = dev[0]
    sid = uuid(rng)
    common = {"session.id": sid, "installation.id": ident["install"], "prompt_id": sid}
    recs, ts = [], start
    ctx, prev = rng.randint(8000, 11000), 0
    for k in range(n_calls):
        if k % 6 == 0:  # each prompt goes through the flash-lite router first
            recs.append(
                record(
                    T["gemini_cli.user_prompt"],
                    ts,
                    {
                        **common,
                        "prompt_length": rng.randint(40, 900),
                        "prompt": rng.choice(TASKS),
                    },
                )
            )
            ri, ro, rt = (
                rng.randint(800, 950),
                rng.randint(30, 60),
                rng.randint(300, 700),
            )
            ts += timedelta(milliseconds=rng.randint(1500, 3500))
            recs.append(
                record(
                    T["gemini_cli.api_response"],
                    ts,
                    {
                        **common,
                        "model": "gemini-3.5-flash-lite",
                        "role": "utility_router",
                        "input_token_count": ri,
                        "output_token_count": ro,
                        "thoughts_token_count": rt,
                        "cached_content_token_count": 0,
                        "tool_token_count": 0,
                        "total_token_count": ri + ro + rt,
                        "duration_ms": rng.randint(1500, 3500),
                    },
                    drop=("response_text",),
                )
            )
            stats["gemini", "calls"] += 1
        out, thoughts = lognorm(rng, 220, 0.9, 10, 4000), lognorm(
            rng, 450, 0.9, 0, 6000
        )
        cached = (
            int(prev * rng.uniform(0.85, 0.98)) if k > 0 and rng.random() < 0.7 else 0
        )
        dur = int(2000 + (out + thoughts) * 6 * rng.uniform(0.7, 1.3))
        ts += timedelta(milliseconds=dur + rng.randint(300, 25000))
        recs.append(
            record(
                T["gemini_cli.api_response"],
                ts,
                {
                    **common,
                    "model": "gemini-3.8-flash",
                    "role": "main",
                    "input_token_count": ctx,
                    "output_token_count": out,
                    "thoughts_token_count": thoughts,
                    "cached_content_token_count": cached,
                    "tool_token_count": 0,
                    "total_token_count": ctx + out + thoughts,
                    "duration_ms": dur,
                },
                drop=("response_text",),
            )
        )
        stats["gemini", "calls"] += 1
        prev, ctx = ctx, ctx + rng.randint(600, 3000) + out
    if commit:
        msg = rng.choice(TASKS)
        ts += timedelta(seconds=rng.uniform(5, 60))
        recs.append(
            record(
                T["gemini_cli.tool_call"],
                ts,
                {
                    **common,
                    "duration_ms": rng.randint(10, 300),
                    "function_args": json.dumps(
                        {
                            "description": f"Commit: {msg}",
                            "command": f'git add -A && git commit -m "{msg}"',
                        },
                        indent=2,
                    ),
                },
            )
        )
    res = {
        "vcs.repository.name": repo,
        "user.email": email,
        "session.id": sid,
        "process.command_args": ["/usr/local/bin/node", "/usr/local/bin/gemini"],
    }
    batch.add("gemini", T["gemini_cli.api_response"], res, recs)
    # Gemini logs the command, not its output: no SHA for the join.
    return ("gemini-no-sha" if commit else None), ts


SESSION = {
    "claude": (claude_session, 6, 35),
    "codex": (codex_session, 4, 25),
    "gemini": (gemini_session, 5, 30),
}


# ---------- deploy spans (otel-cicd-action schema, as in the DORA metrics lab) ----------
def b64(h):
    return base64.b64encode(bytes.fromhex(h)).decode()


def deploy_trace(rng, repo, sha, ts, result, commit_ts):
    trace, root = hexid(rng, 32), hexid(rng, 16)
    run_id = rng.randint(39_000_000_000, 40_000_000_000)
    url = f"https://github.com/{ORG}/{repo}/actions/runs/{run_id}"

    def kv(d):
        return [
            {
                "key": k,
                "value": (
                    {"intValue": str(v)}
                    if isinstance(v, int)
                    else {"stringValue": str(v)}
                ),
            }
            for k, v in d.items()
        ]

    spans, t = [], ts
    for task, kind in (
        ("build", "build"),
        ("test", "test"),
        ("deploy-production", "deploy"),
    ):
        dur = rng.randint(20, 90)
        res = "success" if (kind != "deploy" or result == "success") else "failure"
        spans.append(
            {
                "traceId": b64(trace),
                "spanId": b64(hexid(rng, 16)),
                "parentSpanId": b64(root),
                "name": task,
                "kind": "SPAN_KIND_INTERNAL",
                "startTimeUnixNano": ns(t),
                "endTimeUnixNano": ns(t + timedelta(seconds=dur)),
                "attributes": kv(
                    {
                        "cicd.pipeline.task.name": task,
                        "cicd.pipeline.task.type": kind,
                        "cicd.pipeline.task.run.result": res,
                        "cicd.pipeline.task.run.id": rng.randint(10**11, 2 * 10**11),
                        "github.job.head_sha": sha,
                        "github.job.head_branch": "main",
                    }
                ),
            }
        )
        t += timedelta(seconds=dur + rng.randint(2, 10))
    spans.insert(
        0,
        {
            "traceId": b64(trace),
            "spanId": b64(root),
            "name": f"Deliver {repo}",
            "kind": "SPAN_KIND_SERVER",
            "startTimeUnixNano": ns(ts),
            "endTimeUnixNano": ns(t),
            "attributes": kv(
                {
                    "cicd.pipeline.name": f"Deliver {repo}",
                    "cicd.pipeline.result": result,
                    "cicd.pipeline.run.id": run_id,
                    "cicd.pipeline.run.url.full": url,
                    "cicd.pipeline.action.name": "RUN",
                    "github.event": "push",
                    "github.head_sha": sha,
                    "github.head_commit.timestamp": commit_ts.strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    ),
                }
            ),
        },
    )
    resource = {
        "attributes": kv(
            {
                "service.name": f"Deliver {repo}",
                "service.namespace": f"{ORG}/{repo}",
                "service.version": sha,
                "deployment.environment.name": "production",
                "data_stream.namespace": "codingagents",
                "telemetry.sdk.language": "nodejs",
                "telemetry.sdk.name": "opentelemetry",
            }
        )
    }
    return {
        "resource": resource,
        "scopeSpans": [{"scope": {"name": "otel-cicd-action"}, "spans": spans}],
    }


# ---------- simulation ----------
def simulate(days, seed, end):
    rng = random.Random(seed)
    T = json.loads((HERE / "templates.json").read_text())
    T = {**T["claude"], **T["codex"], **T["gemini"]}
    batch, stats = Batch(), Counter()
    idents = {
        (d[0], a): {"install": hexid(rng, 64), "account": uuid(rng)}
        for d in DEVS
        for a in AGENTS
    }
    commits = defaultdict(list)  # repo -> [(ts, sha, author)]
    start_day = (end - timedelta(days=days)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    spike_day = start_day + timedelta(days=days - 9)
    for d in range(days):
        day = start_day + timedelta(days=d)
        weekend = day.weekday() >= 5
        for dev in DEVS:
            n = (
                (1 if rng.random() < 0.15 else 0)
                if weekend
                else max(0, int(rng.gauss(3 * dev[3], 1)))
            )
            for _ in range(n):
                agent = (
                    dev[1]
                    if rng.random() < 0.8
                    else rng.choice([a for a in AGENTS if a != dev[1]])
                )
                repo = dev[2] if rng.random() < 0.85 else rng.choice(REPOS)
                fn, lo, hi = SESSION[agent]
                calls = int(rng.randint(lo, hi) * dev[3])
                start = day + timedelta(hours=rng.uniform(12, 21.5))
                if start > end:
                    continue
                sha, ts = fn(
                    rng,
                    T,
                    batch,
                    dev,
                    repo,
                    start,
                    calls,
                    rng.random() < 0.55,
                    stats,
                    idents[dev[0], agent],
                )
                if sha:
                    commits[repo].append((ts, sha, agent))
                    stats[agent, "commits"] += 1
        if (
            day.date() == spike_day.date()
        ):  # one runaway session: a long agent loop that never commits
            dev = DEVS[1]
            claude_session(
                rng,
                T,
                batch,
                dev,
                dev[2],
                day + timedelta(hours=14),
                320,
                False,
                stats,
                idents[dev[0], "claude"],
            )
            stats["spike_day"] = day.date().isoformat()
        # human commits and deploys per repository
        for repo in REPOS:
            if weekend:
                continue
            for _ in range(rng.randint(1, 4)):
                commits[repo].append(
                    (
                        day + timedelta(hours=rng.uniform(11, 22)),
                        hexid(rng, 40),
                        "human",
                    )
                )
            for _ in range(rng.choice([0, 1, 1, 2, 2, 3])):
                ts = day + timedelta(hours=rng.uniform(15, 23.5))
                if ts > end:
                    continue
                before = sorted(c for c in commits[repo] if c[0] < ts)
                if not before:
                    continue
                cts, sha, author = before[-1]
                real_sha = sha if sha != "gemini-no-sha" else hexid(rng, 40)
                result = "success" if rng.random() < 0.92 else "failure"
                batch.spans.append(deploy_trace(rng, repo, real_sha, ts, result, cts))
                stats["deploys"] += 1
                stats["deploys_of_" + author] += 1
    return batch, stats


# ---------- send ----------
def post(url, headers, msg):
    for attempt in range(5):
        r = requests.post(
            url,
            data=msg.SerializeToString(),
            headers={**headers, "Content-Type": "application/x-protobuf"},
            timeout=60,
        )
        if r.status_code < 300:
            return
        time.sleep(2**attempt)
    raise SystemExit(f"{url}: HTTP {r.status_code} {r.text[:300]}")


def chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def send(batch, endpoint, api_key, collector, only=None):
    auth = {"Authorization": f"ApiKey {api_key}"}
    targets = {
        "claude": (f"{endpoint}/v1/logs", auth),
        "codex": (f"{collector}/v1/logs", {}),
        "gemini": (f"{collector}/v1/logs", {}),
    }
    # Encode every request before sending the first one: an old opentelemetry-proto then stops the run with nothing sent.
    logs = (
        {}
        if only == "deploys"
        else {
            agent: [
                json_format.ParseDict(
                    {"resourceLogs": part}, ExportLogsServiceRequest()
                )
                for part in chunks(rls, 40)
            ]
            for agent, rls in batch.logs.items()
        }
    )
    traces = (
        []
        if only == "agents"
        else [
            json_format.ParseDict({"resourceSpans": part}, ExportTraceServiceRequest())
            for part in chunks(batch.spans, 50)
        ]
    )
    for agent, msgs in logs.items():
        url, headers = targets[agent]
        for msg in msgs:
            post(url, headers, msg)
        print(f"sent {agent}: {len(batch.logs[agent])} sessions")
    if only == "agents":
        return
    for msg in traces:
        post(f"{endpoint}/v1/traces", auth, msg)
    print(f"sent deploys: {len(batch.spans)} pipeline runs")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--collector", default="http://localhost:4318")
    p.add_argument(
        "--end", help="ISO end time (default: now), to regenerate the same data later"
    )
    p.add_argument(
        "--only", choices=["agents", "deploys"], help="send one half of the data"
    )
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    end = datetime.fromisoformat(args.end) if args.end else datetime.now(timezone.utc)
    if (
        end.tzinfo is None
    ):  # an --end without offset is UTC, so the data does not depend on the machine's time zone
        end = end.replace(tzinfo=timezone.utc)
    batch, stats = simulate(args.days, args.seed, end)
    summary = {
        f"{k[0]}.{k[1]}" if isinstance(k, tuple) else k: (
            round(v, 2) if isinstance(v, float) else v
        )
        for k, v in sorted(stats.items(), key=str)
    }
    print(json.dumps(summary, indent=1))
    (HERE / "last-run-summary.json").write_text(json.dumps(summary, indent=1))
    if not args.dry_run:
        send(
            batch,
            os.environ["ELASTIC_OTLP_ENDPOINT"].rstrip("/"),
            os.environ["ELASTIC_API_KEY"],
            args.collector,
            args.only,
        )

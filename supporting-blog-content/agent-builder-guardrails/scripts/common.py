"""Shared helpers: environment loading and thin Kibana / Elasticsearch clients."""

import json
import os
import sys

import requests
from dotenv import load_dotenv

load_dotenv()

KIBANA_URL = os.environ.get("KIBANA_URL", "http://localhost:5601").rstrip("/")
ES_URL = os.environ.get("ES_URL", "http://localhost:9200").rstrip("/")
API_KEY = os.environ.get("KIBANA_API_KEY", "")
ADMIN_USER = os.environ.get("ADMIN_USER", "elastic")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "changeme")
SPACE_ID = os.environ.get("KIBANA_SPACE_ID", "")

KBN_HEADERS = {
    "kbn-xsrf": "true",
    "x-elastic-internal-origin": "kibana",
    "content-type": "application/json",
}


def _auth(user=None, password=None):
    if user:
        return {"auth": (user, password)}
    if API_KEY:
        return {"headers": {"Authorization": f"ApiKey {API_KEY}"}}
    return {"auth": (ADMIN_USER, ADMIN_PASSWORD)}


def _request(
    base,
    method,
    path,
    body=None,
    user=None,
    password=None,
    ok=(200, 201, 204),
    timeout=120,
):
    kw = _auth(user, password)
    headers = dict(KBN_HEADERS)
    headers.update(kw.pop("headers", {}))
    try:
        r = requests.request(
            method,
            base + path,
            headers=headers,
            data=json.dumps(body) if body is not None else None,
            timeout=timeout,
            **kw,
        )
    except requests.exceptions.RequestException as e:
        raise RuntimeError(
            f"cannot reach {base} ({type(e).__name__}). Check KIBANA_URL and ES_URL."
        ) from e
    if ok and r.status_code not in ok:
        hint = {
            401: " Authentication failed: check ADMIN_USER and ADMIN_PASSWORD, or KIBANA_API_KEY.",
            403: " The user lacks a privilege for this call.",
        }.get(r.status_code, "")
        raise RuntimeError(
            f"{method} {path} -> {r.status_code}.{hint} Response: {r.text[:500]}"
        )
    try:
        return r.status_code, r.json() if r.text else {}
    except ValueError:
        return r.status_code, {"raw": r.text}


def kbn(method, path, body=None, user=None, password=None, ok=(200, 201, 204)):
    prefix = f"/s/{SPACE_ID}" if SPACE_ID and not path.startswith("/s/") else ""
    return _request(KIBANA_URL, method, prefix + path, body, user, password, ok)


def es(method, path, body=None, user=None, password=None, ok=(200, 201, 204)):
    return _request(ES_URL, method, path, body, user, password, ok)


def version_tuple(v):
    """'9.5.6' or '9.6.0-SNAPSHOT' -> (9, 5)."""
    major, minor = v.split(".")[:2]
    return int(major), int(minor)


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def list_workflows():
    """All workflows in the space. The list API pages its results (default size 100)."""
    out, page = [], 1
    while True:
        _, body = kbn("GET", f"/api/workflows?page={page}&size=100")
        results = body.get("results", [])
        out.extend(results)
        if not results or len(out) >= body.get("total", 0):
            return out
        page += 1

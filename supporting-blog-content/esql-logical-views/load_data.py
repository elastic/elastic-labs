#!/usr/bin/env python3
"""Load the sample data and views for the ES|QL logical views blog posts.

Creates 19 small indices from the CSV files in ./data, then the nine views in
./views. Needs Python 3.8 or later and nothing outside the standard library.

    python3 load_data.py --url https://localhost:9200 --api-key <key>

Run with --help for all options.
"""

import argparse
import base64
import csv
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Index name prefix -> mapping file. The first matching prefix wins.
MAPPINGS = [
    ("app-events-", "app-events.json"),
    ("auth-events-", "app-events.json"),
    ("cdn-events-", "app-events.json"),
    ("nginx-access-", "web-access.json"),
    ("apache-access-", "web-access.json"),
    ("service_teams", "service_teams.json"),
]

# LOOKUP JOIN needs its right-hand index to be in lookup mode.
LOOKUP_INDICES = {"service_teams"}

# Views in dependency order: a view comes after the views it reads.
VIEWS = [
    "app_tier",
    "web_tier",
    "all_logs",
    "error_summary",
    "errors_by_team",
    "all_issues",
    "all_tiers",
    "error_hotspots",
    "hot_services",
]

# What `FROM all_logs | STATS count = COUNT() BY level` returns on this data.
EXPECTED_LEVELS = {"INFO": 10810, "WARN": 1744, "ERROR": 1607}


class Client:
    """A minimal Elasticsearch REST client."""

    def __init__(self, url, api_key=None, user=None, password=None, insecure=False):
        self.url = url.rstrip("/")
        self.headers = {"Content-Type": "application/json"}
        if api_key:
            self.headers["Authorization"] = f"ApiKey {api_key}"
        elif user:
            token = base64.b64encode(f"{user}:{password or ''}".encode()).decode()
            self.headers["Authorization"] = f"Basic {token}"
        self.context = ssl.create_default_context()
        if insecure:
            self.context.check_hostname = False
            self.context.verify_mode = ssl.CERT_NONE

    def request(self, method, path, body=None, ndjson=False):
        """Send a request. Returns (status, parsed JSON body or None)."""
        headers = dict(self.headers)
        data = None
        if body is not None:
            if ndjson:
                headers["Content-Type"] = "application/x-ndjson"
                data = body.encode()
            else:
                data = json.dumps(body).encode()
        req = urllib.request.Request(
            self.url + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, context=self.context) as response:
                status, text = response.status, response.read()
        except urllib.error.HTTPError as e:
            status, text = e.code, e.read()
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, {"raw": text.decode(errors="replace")}


def fail(message):
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def check(status, body, action):
    if status >= 300:
        fail(f"{action} failed with HTTP {status}: {json.dumps(body)}")


def mapping_for(index):
    for prefix, filename in MAPPINGS:
        if index.startswith(prefix):
            return json.loads((HERE / "mappings" / filename).read_text())
    fail(f"no mapping is configured for index [{index}]")


def field_types(properties, prefix=""):
    """Flatten a mapping's properties into {dotted.field.name: type}."""
    types = {}
    for name, definition in properties.items():
        if "properties" in definition:
            types.update(field_types(definition["properties"], f"{prefix}{name}."))
        else:
            types[prefix + name] = definition["type"]
    return types


def convert(value, field_type):
    if value == "":
        return None
    if field_type in ("long", "integer", "short", "byte"):
        return int(value)
    if field_type in ("double", "float"):
        return float(value)
    return value


def index_exists(client, index):
    status, _ = client.request("HEAD", f"/{index}")
    return status == 200


def view_exists(client, view):
    status, _ = client.request("GET", f"/_query/view/{view}")
    return status == 200


def data_files():
    return sorted((HERE / "data").glob("*.csv"))


def delete_all(client, indices, quiet=False):
    """Delete the views, then the indices. Missing ones are skipped."""
    for view in reversed(VIEWS):
        if view_exists(client, view):
            status, body = client.request("DELETE", f"/_query/view/{view}")
            check(status, body, f"deleting view [{view}]")
            if not quiet:
                print(f"  deleted view {view}")
    for index in indices:
        if index_exists(client, index):
            status, body = client.request("DELETE", f"/{index}")
            check(status, body, f"deleting index [{index}]")
            if not quiet:
                print(f"  deleted index {index}")


def load_index(client, path):
    index = path.stem
    mappings = mapping_for(index)
    types = field_types(mappings["properties"])
    create = {"mappings": mappings}
    if index in LOOKUP_INDICES:
        create["settings"] = {"index": {"mode": "lookup"}}
    status, body = client.request("PUT", f"/{index}", create)
    check(status, body, f"creating index [{index}]")

    lines = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            doc = {name: convert(value, types.get(name)) for name, value in row.items()}
            lines.append('{"index":{}}')
            lines.append(json.dumps(doc))
    status, body = client.request(
        "POST", f"/{index}/_bulk?refresh=true", "\n".join(lines) + "\n", ndjson=True
    )
    check(status, body, f"loading index [{index}]")
    if body.get("errors"):
        failed = [
            item["index"]["error"] for item in body["items"] if "error" in item["index"]
        ]
        fail(f"loading index [{index}]: {len(failed)} rows failed, first: {failed[0]}")
    print(f"  {index}: {len(lines) // 2} rows")
    return len(lines) // 2


def create_view(client, view):
    query = (HERE / "views" / f"{view}.esql").read_text().strip()
    status, body = client.request("PUT", f"/_query/view/{view}", {"query": query})
    check(status, body, f"creating view [{view}]")
    print(f"  {view}")


def verify(client):
    query = "FROM all_logs | STATS count = COUNT() BY level"
    status, body = client.request("POST", "/_query", {"query": query})
    check(status, body, f"running [{query}]")
    columns = [column["name"] for column in body["columns"]]
    rows = [dict(zip(columns, values)) for values in body["values"]]
    actual = {row["level"]: row["count"] for row in rows}
    if actual != EXPECTED_LEVELS:
        fail(f"[{query}] returned {actual}, expected {EXPECTED_LEVELS}")
    print(f"  {query}")
    for level, count in sorted(actual.items(), key=lambda item: -item[1]):
        print(f"    {count:>6}  {level}")


def parse_args():
    parser = argparse.ArgumentParser(
        description="Load the sample data and views for the ES|QL logical views "
        "blog posts into Elasticsearch 9.6 or later, or Elastic Cloud Serverless."
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("ES_URL", "http://localhost:9200"),
        help="Elasticsearch URL (default: $ES_URL, or http://localhost:9200)",
    )
    parser.add_argument(
        "--api-key",
        default=os.environ.get("ES_API_KEY"),
        help="encoded API key (default: $ES_API_KEY)",
    )
    parser.add_argument(
        "--user",
        default=os.environ.get("ES_USER"),
        help="username for basic authentication (default: $ES_USER)",
    )
    parser.add_argument(
        "--password",
        default=os.environ.get("ES_PASSWORD"),
        help="password for basic authentication (default: $ES_PASSWORD)",
    )
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="skip TLS certificate checks, for a local cluster with a "
        "self-signed certificate",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--recreate",
        action="store_true",
        help="delete this data set's indices and views if they exist, "
        "then load them again",
    )
    group.add_argument(
        "--delete",
        action="store_true",
        help="delete this data set's indices and views, and load nothing",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    client = Client(args.url, args.api_key, args.user, args.password, args.insecure)
    files = data_files()
    indices = [path.stem for path in files]

    try:
        status, body = client.request("GET", "/")
    except urllib.error.URLError as e:
        fail(f"cannot connect to {client.url}: {e.reason}")
    check(status, body, f"connecting to {client.url}")
    version = body.get("version", {})
    flavor = version.get("build_flavor", "default")
    print(
        f"Connected to {client.url} (Elasticsearch {version.get('number')}, {flavor})"
    )

    if args.delete:
        print("Deleting views and indices")
        delete_all(client, indices)
        print("Done.")
        return

    existing = [index for index in indices if index_exists(client, index)]
    existing += [f"view {view}" for view in VIEWS if view_exists(client, view)]
    if existing and not args.recreate:
        fail(
            "these already exist: "
            + ", ".join(existing)
            + ". Nothing was changed. Run again with --recreate to replace them."
        )
    if existing:
        print("Deleting existing views and indices")
        delete_all(client, indices, quiet=True)

    print(f"Loading {len(files)} indices")
    total = sum(load_index(client, path) for path in files)
    print(f"Creating {len(VIEWS)} views")
    for view in VIEWS:
        create_view(client, view)
    print("Checking the result")
    verify(client)
    print(f"Done: {total} rows in {len(files)} indices, and {len(VIEWS)} views.")


if __name__ == "__main__":
    main()

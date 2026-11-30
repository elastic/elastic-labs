"""Drive the same traffic shape against the three managed Postgres databases
and object stores, so the cloud metrics have something to show.

A "week" is compressed: by default one simulated day lasts one hour, so seven
hours of runtime replay a weekday/weekend pattern with a daily peak.

    uv run --with 'psycopg[binary]' traffic/simulate.py --hours 7

Reads hosts and the password from .lab.env (written by the clouds/*-up.sh scripts).
"""

import argparse, math, os, random, shlex, subprocess, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path

import psycopg

LAB = Path(__file__).resolve().parent.parent
WEEK = [1.0, 1.0, 1.0, 0.95, 0.85, 0.35, 0.3]  # Mon..Sun relative load


def load_env():
    env = {}
    for line in (LAB / ".lab.env").read_text().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            env[k] = shlex.split(v)[0] if v else ""
    return env


def intensity(elapsed, day_len):
    day = int(elapsed // day_len) % 7
    phase = (elapsed % day_len) / day_len  # 0..1 within the simulated day
    daily = 0.15 + 0.85 * max(
        0.0, math.sin(math.pi * (phase * 1.25 - 0.1))
    )  # night low, afternoon peak
    return round(WEEK[day] * daily, 3), day


def db_work(conn, n):
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TABLE IF NOT EXISTS orders (id bigserial PRIMARY KEY, sku int, qty int, ts timestamptz DEFAULT now())"
        )
        for _ in range(n):
            cur.execute(
                "INSERT INTO orders (sku, qty) VALUES (%s, %s)",
                (random.randint(1, 500), random.randint(1, 5)),
            )
            cur.execute(
                "SELECT sku, sum(qty) FROM orders WHERE sku = %s GROUP BY sku",
                (random.randint(1, 500),),
            )
            cur.fetchall()
        cur.execute("DELETE FROM orders WHERE ts < now() - interval '2 hours'")
    conn.commit()


def azure_key(env):
    # Account key instead of --auth-mode login, so the uploader needs no Storage Blob Data role.
    return subprocess.run(
        [
            "az",
            "storage",
            "account",
            "keys",
            "list",
            "-n",
            env["AZURE_STORAGE_ACCOUNT"],
            "-g",
            env["AZURE_RESOURCE_GROUP"],
            "--query",
            "[0].value",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def upload(env, count):
    with tempfile.NamedTemporaryFile(suffix=".json") as f:
        f.write(os.urandom(64 * 1024))
        f.flush()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        for i in range(count):
            name = f"orders/{stamp}-{i}.json"
            cmds = [
                [
                    "aws",
                    "s3",
                    "cp",
                    f.name,
                    f"s3://{env['AWS_BUCKET']}/{name}",
                    "--only-show-errors",
                ],
                [
                    "az",
                    "storage",
                    "blob",
                    "upload",
                    "--account-name",
                    env["AZURE_STORAGE_ACCOUNT"],
                    "-c",
                    "lab",
                    "-f",
                    f.name,
                    "-n",
                    name,
                    "--account-key",
                    env["AZURE_KEY"],
                    "--only-show-errors",
                    "-o",
                    "none",
                ],
                [
                    "gcloud",
                    "storage",
                    "cp",
                    f.name,
                    f"gs://{env['GCP_BUCKET']}/{name}",
                    "--quiet",
                ],
            ]
            for c in cmds:
                subprocess.run(c, check=False, stdout=subprocess.DEVNULL)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=7)
    ap.add_argument("--day-seconds", type=int, default=3600)
    ap.add_argument(
        "--max-queries", type=int, default=300, help="queries per DB per minute at peak"
    )
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument(
        "--start-epoch",
        type=float,
        help="resume an earlier run's timeline (Unix seconds)",
    )
    a = ap.parse_args()
    env = load_env()
    env["AZURE_KEY"] = azure_key(env)
    hosts = {
        "aws": env["AWS_PG_HOST"],
        "azure": env["AZURE_PG_HOST"],
        "gcp": env["GCP_PG_HOST"],
    }
    conns = {
        k: psycopg.connect(
            host=h,
            user="mcl",
            password=env["PG_PASSWORD"],
            dbname="postgres",
            sslmode="require",
            connect_timeout=10,
        )
        for k, h in hosts.items()
    }
    start = a.start_epoch or time.time()
    tick = int((time.time() - start) // 60) + 1
    while time.time() - start < a.hours * 3600:
        level, day = intensity(time.time() - start, a.day_seconds)
        n = max(1, int(a.max_queries * level))
        for name, conn in conns.items():
            try:
                db_work(conn, n)
            except Exception as e:  # keep going if one cloud blips
                print(f"{name}: {e}", file=sys.stderr)
                conns[name] = psycopg.connect(
                    host=hosts[name],
                    user="mcl",
                    password=env["PG_PASSWORD"],
                    dbname="postgres",
                    sslmode="require",
                    connect_timeout=10,
                )
        if not a.no_upload and tick % 10 == 0:
            upload(env, max(1, int(10 * level)))
        print(
            f"{datetime.now(timezone.utc):%H:%M:%S} day={day} level={level} queries/db={n}",
            flush=True,
        )
        tick += 1
        time.sleep(max(0, start + tick * 60 - time.time()))


if __name__ == "__main__":
    main()

"""Tiny "checkout" service for the lab.

Sends DogStatsD custom metrics to the Datadog Agent and writes JSON logs to
stdout (the Agent tails container logs). Create /tmp/fault in the container
to make the payment step fail and slow down.
"""

import json, os, random, socket, sys, time, uuid

STATSD = (os.getenv("DD_AGENT_HOST", "datadog-agent"), 8125)
REGIONS = ["us-east-1", "eu-west-1"]
CUSTOMERS = int(
    os.getenv("CUSTOMERS", "400")
)  # high-cardinality tag, used in the cost section
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def metric(name, value, mtype, tags):
    line = f"{name}:{value}|{mtype}|#" + ",".join(tags)
    sock.sendto(line.encode(), STATSD)


def log(level, msg, **fields):
    print(
        json.dumps(
            {
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "level": level,
                "service": "checkout",
                "message": msg,
                **fields,
            }
        ),
        flush=True,
    )


while True:
    fault = os.path.exists("/tmp/fault")
    region = random.choice(REGIONS)
    customer = f"cust-{random.randint(1, CUSTOMERS):04d}"
    tags = ["env:lab", "service:checkout", f"region:{region}"]
    latency = random.gauss(180, 40)
    failed = random.random() < (0.02 if not fault else 0.35)
    if fault:
        latency += random.gauss(900, 150)
    metric("checkout.requests", 1, "c", tags)
    metric("checkout.latency", round(max(latency, 5), 1), "d", tags)
    metric("checkout.orders_by_customer", 1, "c", tags + [f"customer_id:{customer}"])
    order = uuid.uuid4().hex[:12]
    if failed:
        metric("checkout.errors", 1, "c", tags)
        log(
            "error",
            "payment authorization timed out after 3 retries",
            order_id=order,
            customer_id=customer,
            region=region,
            error={"type": "GatewayTimeout", "upstream": "payments-gw"},
        )
    else:
        log(
            "info",
            "order placed",
            order_id=order,
            customer_id=customer,
            region=region,
            duration_ms=round(latency, 1),
        )
    time.sleep(0.25)

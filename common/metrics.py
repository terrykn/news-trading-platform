import os

from datadog import initialize, statsd

initialize(
    statsd_host=os.environ.get("STATSD_HOST", "127.0.0.1"),
    statsd_port=int(os.environ.get("STATSD_PORT", "8125")),
)


def gauge(name: str, value: float, tags: list[str] | None = None):
    statsd.gauge(name, float(value), tags=tags or [])


def increment(name: str, value: int = 1, tags: list[str] | None = None):
    statsd.increment(name, value=value, tags=tags or [])

import argparse
import os
import time

from confluent_kafka import Consumer, ConsumerGroupTopicPartitions
from confluent_kafka.admin import AdminClient
from dotenv import load_dotenv

from common.db import get_conn
from common.metrics import gauge

load_dotenv()

CONSUMER_GROUPS = [
    ("NewsFlow-news", "news.raw"),
    ("NewsFlow-prices", "prices.raw"),
]


def compute_kafka_lag(group_id: str, topic: str) -> int:
    bootstrap = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
    admin = AdminClient({"bootstrap.servers": bootstrap})
    consumer = Consumer(
        {
            "bootstrap.servers": bootstrap,
            "group.id": f"newsflow-lag-probe-{group_id}",
            "enable.auto.commit": False,
        }
    )
    total_lag = 0
    try:
        futures = admin.list_consumer_group_offsets([ConsumerGroupTopicPartitions(group_id)])
        group_result = futures[group_id].result(timeout=10)
        for tp in group_result.topic_partitions:
            if tp.topic != topic or tp.offset < 0:
                continue
            _, high = consumer.get_watermark_offsets(tp, timeout=10)
            if high > tp.offset:
                total_lag += high - tp.offset
    finally:
        consumer.close()
    return total_lag


def emit_once():
    emitted = {}
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT extract(epoch FROM now() - max(ingested_at)) FROM raw_news")
            news_fresh = float(cur.fetchone()[0] or 0.0)
            gauge("pipeline.freshness_seconds", news_fresh, tags=["source:news"])
            emitted["freshness_news_s"] = round(news_fresh, 2)

            cur.execute("SELECT extract(epoch FROM now() - max(ingested_at)) FROM raw_prices")
            prices_fresh = float(cur.fetchone()[0] or 0.0)
            gauge("pipeline.freshness_seconds", prices_fresh, tags=["source:prices"])
            emitted["freshness_prices_s"] = round(prices_fresh, 2)

            cur.execute(
                """
                SELECT DISTINCT ON (check_name) check_name, passed
                FROM dq_results
                ORDER BY check_name, run_at DESC, id DESC
                """
            )
            dq_rows = cur.fetchall()
            all_passed = 1 if dq_rows and all(bool(p) for _, p in dq_rows) else 0
            gauge("pipeline.dq_passed", all_passed)
            emitted["dq_passed"] = all_passed
            for check_name, passed in dq_rows:
                gauge("pipeline.dq_check_passed", 1 if passed else 0, tags=[f"check:{check_name}"])

            cur.execute(
                """
                SELECT equity, pnl
                FROM portfolio_snapshots s
                JOIN accounts a ON a.account_id = s.account_id AND a.name = 'main'
                ORDER BY s.ts DESC
                LIMIT 1
                """
            )
            row = cur.fetchone()
            equity = float(row[0]) if row else 100000.0
            pnl = float(row[1]) if row else 0.0
            gauge("portfolio.equity", equity)
            gauge("portfolio.pnl", pnl)
            emitted["equity"] = equity
            emitted["pnl"] = pnl

    for group_id, topic in CONSUMER_GROUPS:
        lag = compute_kafka_lag(group_id, topic)
        gauge("pipeline.kafka_lag", lag, tags=[f"group:{group_id}", f"topic:{topic}"])
        emitted[f"lag_{group_id}"] = lag

    print("emitted_metrics:", emitted)
    return emitted


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=int, default=0)
    args = parser.parse_args()
    if args.interval <= 0:
        emit_once()
        return
    while True:
        emit_once()
        time.sleep(args.interval)


if __name__ == "__main__":
    main()

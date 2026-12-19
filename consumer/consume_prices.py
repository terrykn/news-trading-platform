import argparse
import json
import os
import time

from confluent_kafka import Consumer
from dotenv import load_dotenv

from common.db import get_conn

load_dotenv()


def consume(idle_timeout: float = 0.0):
    bootstrap = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
    consumer = Consumer(
        {
            "bootstrap.servers": bootstrap,
            "group.id": "NewsFlow-prices",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
        }
    )
    consumer.subscribe(["prices.raw"])
    conn = get_conn()
    processed = 0
    inserted_total = 0
    skipped_total = 0
    last_msg_at = time.monotonic()
    try:
        while True:
            msg = consumer.poll(1.0)
            if msg is None:
                if idle_timeout > 0 and (time.monotonic() - last_msg_at) >= idle_timeout:
                    break
                continue
            if msg.error():
                print(f"kafka_error={msg.error()}")
                continue
            last_msg_at = time.monotonic()
            event = json.loads(msg.value().decode("utf-8"))
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO raw_prices (
                        ticker, ts, open, high, low, close, volume, trade_count, vwap, payload
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (ticker, ts) DO NOTHING
                    """,
                    (
                        event["ticker"],
                        event["ts"],
                        event["open"],
                        event["high"],
                        event["low"],
                        event["close"],
                        event["volume"],
                        event.get("trade_count"),
                        event.get("vwap"),
                        json.dumps(event["payload"]),
                    ),
                )
                inserted = cur.rowcount
            conn.commit()
            consumer.commit(msg)
            processed += 1
            if inserted:
                inserted_total += 1
            else:
                skipped_total += 1
    except KeyboardInterrupt:
        pass
    finally:
        consumer.close()
        conn.close()
    print(f"prices_consumed={processed} inserted={inserted_total} duplicates_skipped={skipped_total}")
    return processed, inserted_total, skipped_total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--idle-timeout", type=float, default=0.0)
    args = parser.parse_args()
    consume(idle_timeout=args.idle_timeout)


if __name__ == "__main__":
    main()

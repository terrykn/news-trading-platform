import argparse
import json
import os
import time

import requests
from confluent_kafka import Producer
from dotenv import load_dotenv

from common.watchlist import WATCHLIST

load_dotenv()


def _headers():
    return {
        "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
        "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"],
    }


def build_producer():
    bootstrap = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
    return Producer({"bootstrap.servers": bootstrap})


def poll_news(producer: Producer, limit: int = 50):
    sent = 0
    batch_size = 25
    for idx in range(0, len(WATCHLIST), batch_size):
        chunk = WATCHLIST[idx : idx + batch_size]
        resp = requests.get(
            "https://data.alpaca.markets/v1beta1/news",
            headers=_headers(),
            params={"symbols": ",".join(chunk), "limit": limit, "sort": "desc"},
            timeout=30,
        )
        resp.raise_for_status()
        for item in resp.json().get("news", []):
            for symbol in item.get("symbols", []):
                ticker = symbol.upper()
                if ticker not in WATCHLIST:
                    continue
                event = {
                    "id": int(item["id"]),
                    "ticker": ticker,
                    "headline": item["headline"],
                    "summary": item.get("summary"),
                    "source": item.get("source"),
                    "author": item.get("author"),
                    "url": item.get("url"),
                    "published_at": item["created_at"],
                    "updated_at": item.get("updated_at"),
                    "payload": item,
                }
                producer.produce(
                    "news.raw",
                    key=ticker.encode("utf-8"),
                    value=json.dumps(event).encode("utf-8"),
                )
                sent += 1
    producer.flush()
    print(f"published_news={sent}")
    return sent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    producer = build_producer()
    if args.once:
        poll_news(producer, limit=args.limit)
        return
    while True:
        poll_news(producer, limit=args.limit)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()

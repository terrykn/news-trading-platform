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


def poll_prices(producer: Producer):
    sent = 0
    batch_size = 25
    for idx in range(0, len(WATCHLIST), batch_size):
        chunk = WATCHLIST[idx : idx + batch_size]
        resp = requests.get(
            "https://data.alpaca.markets/v2/stocks/bars/latest",
            headers=_headers(),
            params={"symbols": ",".join(chunk), "feed": "iex"},
            timeout=30,
        )
        resp.raise_for_status()
        for symbol, bar in resp.json().get("bars", {}).items():
            ticker = symbol.upper()
            if ticker not in WATCHLIST:
                continue
            event = {
                "ticker": ticker,
                "ts": bar["t"],
                "open": bar["o"],
                "high": bar["h"],
                "low": bar["l"],
                "close": bar["c"],
                "volume": bar["v"],
                "trade_count": bar.get("n"),
                "vwap": bar.get("vw"),
                "payload": bar,
            }
            producer.produce(
                "prices.raw",
                key=ticker.encode("utf-8"),
                value=json.dumps(event).encode("utf-8"),
            )
            sent += 1
    producer.flush()
    print(f"published_prices={sent}")
    return sent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=60)
    args = parser.parse_args()
    producer = build_producer()
    if args.once:
        poll_prices(producer)
        return
    while True:
        poll_prices(producer)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()

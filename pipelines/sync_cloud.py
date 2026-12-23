import argparse
import json
import os
from datetime import date, timedelta

import requests
from dotenv import load_dotenv

from common.db import get_conn, run_sql_file
from common.seed import seed_all
from common.watchlist import WATCHLIST
from pipelines.decisions import evaluate_risk_exits, run_batch
from pipelines.dq_checks import run_checks
from pipelines.jobs_daily_bars import load_bars
from pipelines.jobs_sec_filings import load_filings
from pipelines.pnl import compute_pnl

load_dotenv()


def _alpaca_headers():
    return {
        "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
        "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"],
    }


def ingest_news_direct(limit: int = 50):
    batch_size = 25
    records = []
    seen_keys = set()
    for idx in range(0, len(WATCHLIST), batch_size):
        chunk = WATCHLIST[idx : idx + batch_size]
        resp = requests.get(
            "https://data.alpaca.markets/v1beta1/news",
            headers=_alpaca_headers(),
            params={"symbols": ",".join(chunk), "limit": limit, "sort": "desc"},
            timeout=30,
        )
        resp.raise_for_status()
        for item in resp.json().get("news", []):
            for symbol in item.get("symbols", []):
                ticker = symbol.upper()
                if ticker not in WATCHLIST:
                    continue
                key = (int(item["id"]), ticker)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                records.append(
                    (
                        key[0],
                        ticker,
                        item["headline"],
                        item.get("summary"),
                        item.get("source"),
                        item.get("author"),
                        item.get("url"),
                        item["created_at"],
                        item.get("updated_at"),
                        json.dumps(item),
                    )
                )
    with get_conn() as conn:
        with conn.cursor() as cur:
            if records:
                cur.executemany(
                    """
                    INSERT INTO raw_news (
                        id, ticker, headline, summary, source, author, url, published_at, updated_at, payload
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (id, ticker) DO NOTHING
                    """,
                    records,
                )
        conn.commit()
    print(f"direct_news_fetched={len(records)}")
    return len(records)


def ingest_prices_direct():
    batch_size = 25
    records = []
    for idx in range(0, len(WATCHLIST), batch_size):
        chunk = WATCHLIST[idx : idx + batch_size]
        resp = requests.get(
            "https://data.alpaca.markets/v2/stocks/bars/latest",
            headers=_alpaca_headers(),
            params={"symbols": ",".join(chunk), "feed": "iex"},
            timeout=30,
        )
        resp.raise_for_status()
        for symbol, bar in resp.json().get("bars", {}).items():
            ticker = symbol.upper()
            if ticker not in WATCHLIST:
                continue
            records.append(
                (
                    ticker,
                    bar["t"],
                    bar["o"],
                    bar["h"],
                    bar["l"],
                    bar["c"],
                    bar["v"],
                    bar.get("n"),
                    bar.get("vw"),
                    json.dumps(bar),
                )
            )
    with get_conn() as conn:
        with conn.cursor() as cur:
            if records:
                cur.executemany(
                    """
                    INSERT INTO raw_prices (
                        ticker, ts, open, high, low, close, volume, trade_count, vwap, payload
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (ticker, ts) DO NOTHING
                    """,
                    records,
                )
        conn.commit()
    print(f"direct_prices_fetched={len(records)}")
    return len(records)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bootstrap", action="store_true")
    parser.add_argument("--with-bars", action="store_true")
    parser.add_argument("--with-filings", action="store_true")
    parser.add_argument("--decision-limit", type=int, default=3)
    args = parser.parse_args()

    if args.bootstrap:
        run_sql_file("sql/001_schema.sql")
        seed_all()

    ingest_news_direct()
    ingest_prices_direct()
    run_sql_file("sql/002_transforms.sql")

    if args.with_bars:
        load_bars(date.today() - timedelta(days=1), lookback_days=7)
    if args.with_filings:
        load_filings()

    run_checks()
    evaluate_risk_exits()
    if args.decision_limit > 0:
        run_batch(limit=args.decision_limit)
    compute_pnl()


if __name__ == "__main__":
    main()

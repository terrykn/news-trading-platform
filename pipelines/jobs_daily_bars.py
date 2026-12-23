import os
import sys
from datetime import date, timedelta

import requests

from common.db import get_conn
from common.watchlist import BENCHMARK_TICKER, WATCHLIST

BAR_SYMBOLS = WATCHLIST + [BENCHMARK_TICKER]


def _headers():
    return {
        "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
        "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"],
    }


def fetch_bars(start_day: date, end_day: date):
    bars_by_ticker = {}
    batch_size = 25
    for idx in range(0, len(BAR_SYMBOLS), batch_size):
        chunk = BAR_SYMBOLS[idx : idx + batch_size]
        page_token = None
        while True:
            params = {
                "symbols": ",".join(chunk),
                "timeframe": "1Day",
                "start": start_day.isoformat(),
                "end": (end_day + timedelta(days=1)).isoformat(),
                "feed": "iex",
                "limit": 1000,
            }
            if page_token:
                params["page_token"] = page_token
            resp = requests.get(
                "https://data.alpaca.markets/v2/stocks/bars",
                headers=_headers(),
                params=params,
                timeout=30,
            )
            resp.raise_for_status()
            body = resp.json()
            for ticker, bar_list in body.get("bars", {}).items():
                bars_by_ticker.setdefault(ticker, []).extend(bar_list)
            page_token = body.get("next_page_token")
            if not page_token:
                break
    return bars_by_ticker


def load_bars(day: date, lookback_days: int = 0):
    start_day = day - timedelta(days=lookback_days)
    bars = fetch_bars(start_day, day)
    records = []
    for ticker, bar_list in bars.items():
        if ticker not in BAR_SYMBOLS:
            continue
        for b in bar_list:
            trade_date = date.fromisoformat(b["t"][:10])
            records.append(
                (
                    ticker,
                    trade_date,
                    b["o"],
                    b["h"],
                    b["l"],
                    b["c"],
                    b["v"],
                    b.get("n"),
                    b.get("vw"),
                )
            )
    rows = len(records)
    with get_conn() as conn:
        with conn.cursor() as cur:
            if records:
                cur.executemany(
                    """
                    INSERT INTO daily_bars (
                        ticker, trade_date, open, high, low, close, volume, trade_count, vwap
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (ticker, trade_date) DO UPDATE SET
                        open = EXCLUDED.open,
                        high = EXCLUDED.high,
                        low = EXCLUDED.low,
                        close = EXCLUDED.close,
                        volume = EXCLUDED.volume,
                        trade_count = EXCLUDED.trade_count,
                        vwap = EXCLUDED.vwap,
                        ingested_at = now()
                    """,
                    records,
                )
            cur.execute(
                "INSERT INTO dq_results (check_name, passed, detail) VALUES (%s, %s, %s)",
                ("daily_bars_load", rows > 0, f"{start_day}..{day}: {rows} rows upserted"),
            )
            cur.execute("SELECT count(*) FROM daily_bars")
            total_count = cur.fetchone()[0]
        conn.commit()
    print(f"upserted={rows} total_daily_bars={total_count} range={start_day}..{day}", flush=True)
    return rows


if __name__ == "__main__":
    if len(sys.argv) > 1:
        target = date.fromisoformat(sys.argv[1])
        lookback = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    else:
        target = date.today() - timedelta(days=1)
        lookback = 14
    load_bars(target, lookback_days=lookback)

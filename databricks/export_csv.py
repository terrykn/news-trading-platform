import csv
from pathlib import Path

from common.db import get_conn

OUT_DIR = Path(__file__).resolve().parent / "exports"


def export_table(table_name: str, query: str):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_file = OUT_DIR / f"{table_name}.csv"
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(query)
            cols = [desc[0] for desc in cur.description]
            rows = cur.fetchall()
    with out_file.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(cols)
        writer.writerows(rows)
    print(f"exported {len(rows)} rows to {out_file}")
    return out_file


def main():
    export_table(
        "daily_bars",
        "SELECT ticker, trade_date, open, high, low, close, volume, trade_count, vwap, ingested_at FROM daily_bars ORDER BY ticker, trade_date",
    )
    export_table(
        "news_events",
        "SELECT news_id, ticker, headline, source, url, published_at FROM news_events ORDER BY published_at DESC",
    )


if __name__ == "__main__":
    main()

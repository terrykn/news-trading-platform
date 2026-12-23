from common.db import get_conn
from common.watchlist import WATCHLIST


def record(cur, name: str, passed: bool, detail: str):
    cur.execute(
        "INSERT INTO dq_results (check_name, passed, detail) VALUES (%s, %s, %s)",
        (name, passed, detail),
    )
    status = "PASS" if passed else "FAIL"
    print(f"{name}: {status} ({detail})")


def run_checks():
    results = {}
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT max(ingested_at) FROM raw_news")
            newest_news = cur.fetchone()[0]
            if newest_news is not None:
                cur.execute("SELECT now() - %s < interval '30 minutes'", (newest_news,))
                news_fresh = bool(cur.fetchone()[0])
            else:
                news_fresh = False
            record(cur, "news_freshness", news_fresh, f"newest={newest_news}")
            results["news_freshness"] = news_fresh

            cur.execute("SELECT max(ingested_at) FROM raw_prices")
            newest_price = cur.fetchone()[0]
            if newest_price is not None:
                cur.execute("SELECT now() - %s < interval '30 minutes'", (newest_price,))
                prices_fresh = bool(cur.fetchone()[0])
            else:
                prices_fresh = False
            record(cur, "prices_freshness", prices_fresh, f"newest={newest_price}")
            results["prices_freshness"] = prices_fresh

            cur.execute(
                """
                SELECT count(*) FROM raw_prices
                WHERE open <= 0 OR high <= 0 OR low <= 0 OR close <= 0
                   OR high < low
                   OR (open > 0 AND abs(close - open) / open > 0.15)
                """
            )
            bad_prices = cur.fetchone()[0]
            price_ok = bad_prices == 0
            record(cur, "price_sanity", price_ok, f"{bad_prices} anomalous raw_prices rows")
            results["price_sanity"] = price_ok

            cur.execute(
                """
                SELECT count(*) FROM daily_bars
                WHERE open > 0 AND abs(close - open) / open > 0.15
                """
            )
            big_moves = cur.fetchone()[0]
            bars_ok = big_moves == 0
            record(cur, "daily_bars_anomaly", bars_ok, f"{big_moves} daily moves >15% (flagged, kept)")
            results["daily_bars_anomaly"] = bars_ok

            cur.execute(
                """
                SELECT count(DISTINCT d.ticker)
                FROM daily_bars d
                JOIN tickers t ON t.ticker = d.ticker AND t.is_watchlist = TRUE
                WHERE d.trade_date = (SELECT max(trade_date) FROM daily_bars)
                """
            )
            covered = cur.fetchone()[0]
            watchlist_total = len(WATCHLIST)
            min_required = max(1, int(watchlist_total * 0.8))
            coverage_ok = covered >= min_required
            record(cur, "bars_coverage", coverage_ok, f"{covered}/{watchlist_total} watchlist tickers on latest trade_date")
            results["bars_coverage"] = coverage_ok

            cur.execute(
                """
                SELECT count(*) FROM (
                    SELECT ticker, headline
                    FROM news_events
                    GROUP BY ticker, headline
                    HAVING count(*) > 1
                ) dupes
                """
            )
            dupe_headlines = cur.fetchone()[0]
            dupes_ok = dupe_headlines == 0
            record(cur, "duplicate_headlines", dupes_ok, f"{dupe_headlines} duplicate (ticker, headline) pairs")
            results["duplicate_headlines"] = dupes_ok

            cur.execute(
                """
                SELECT
                    (SELECT count(*) FROM raw_news r
                     WHERE NOT EXISTS (
                         SELECT 1 FROM news_events n WHERE n.news_id = r.id AND n.ticker = r.ticker
                     ))
                    + (SELECT count(*) FROM raw_prices p
                     WHERE NOT EXISTS (
                         SELECT 1 FROM minute_bars m WHERE m.ticker = p.ticker AND m.ts = p.ts
                     ))
                    + (SELECT count(*) FROM raw_filings rf
                     WHERE NOT EXISTS (
                         SELECT 1 FROM filings f WHERE f.accession_no = rf.accession_no
                     ))
                """
            )
            unmodeled = cur.fetchone()[0]
            parity_ok = unmodeled == 0
            record(cur, "raw_to_modeled_parity", parity_ok, f"{unmodeled} unmodeled raw rows")
            results["raw_to_modeled_parity"] = parity_ok
        conn.commit()
    return results


if __name__ == "__main__":
    run_checks()

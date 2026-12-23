from common.db import get_conn
from common.watchlist import BENCHMARK_COMPANY, BENCHMARK_TICKER, WATCHLIST_COMPANIES


def seed_all():
    with get_conn() as conn:
        with conn.cursor() as cur:
            for ticker, company_name in WATCHLIST_COMPANIES.items():
                cur.execute(
                    """
                    INSERT INTO tickers (ticker, company_name, is_watchlist)
                    VALUES (%s, %s, TRUE)
                    ON CONFLICT (ticker) DO UPDATE SET
                        company_name = EXCLUDED.company_name,
                        is_watchlist = TRUE,
                        updated_at = now()
                    """,
                    (ticker, company_name),
                )
            cur.execute(
                """
                INSERT INTO tickers (ticker, company_name, is_watchlist)
                VALUES (%s, %s, FALSE)
                ON CONFLICT (ticker) DO UPDATE SET
                    company_name = EXCLUDED.company_name,
                    updated_at = now()
                """,
                (BENCHMARK_TICKER, BENCHMARK_COMPANY),
            )
            cur.execute(
                """
                INSERT INTO accounts (name, broker, cash)
                VALUES ('main', 'alpaca_paper', 100000)
                ON CONFLICT (name) DO NOTHING
                """
            )
            cur.execute(
                """
                INSERT INTO app_settings (key, value)
                VALUES ('kill_switch', 'false'::jsonb)
                ON CONFLICT (key) DO NOTHING
                """
            )
            cur.execute("SELECT count(*) FROM tickers WHERE is_watchlist = TRUE")
            ticker_count = cur.fetchone()[0]
            cur.execute("SELECT account_id, name, broker, cash FROM accounts WHERE name = 'main'")
            account = cur.fetchone()
            cur.execute("SELECT key, value FROM app_settings WHERE key = 'kill_switch'")
            kill_switch = cur.fetchone()
        conn.commit()
    print(f"seeded watchlist_tickers={ticker_count} account={account} setting={kill_switch}")


if __name__ == "__main__":
    seed_all()

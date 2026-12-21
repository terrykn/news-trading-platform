from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd

from common.db import get_conn

STARTING_EQUITY = 100000.0


def _query_df(conn, sql: str, params=None) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql, params or ())
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
    return pd.DataFrame(rows, columns=cols)


def compute_pnl(snapshot_ts: datetime | None = None):
    ts = snapshot_ts or datetime.now(timezone.utc).replace(microsecond=0)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT account_id, cash, created_at FROM accounts WHERE name = 'main'")
            account_id, cash_val, created_at = cur.fetchone()
            cash = float(cash_val)
            cur.execute("SELECT count(*) FROM portfolio_snapshots WHERE account_id = %s", (account_id,))
            existing_snaps = cur.fetchone()[0]
            if existing_snaps == 0:
                cur.execute(
                    """
                    INSERT INTO portfolio_snapshots (account_id, ts, cash, equity, pnl)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (account_id, ts) DO NOTHING
                    """,
                    (
                        account_id,
                        created_at,
                        Decimal(str(STARTING_EQUITY)),
                        Decimal(str(STARTING_EQUITY)),
                        Decimal("0.00"),
                    ),
                )
        positions = _query_df(
            conn,
            "SELECT ticker, qty, avg_cost FROM positions WHERE account_id = %s",
            (account_id,),
        )
        minute_prices = _query_df(
            conn,
            """
            SELECT DISTINCT ON (ticker) ticker, close AS minute_close
            FROM minute_bars
            ORDER BY ticker, ts DESC
            """,
        )
        daily_prices = _query_df(
            conn,
            """
            SELECT DISTINCT ON (ticker) ticker, close AS daily_close
            FROM daily_bars
            ORDER BY ticker, trade_date DESC
            """,
        )
        if positions.empty:
            market_value = 0.0
            equity = cash
            pnl = equity - STARTING_EQUITY
        else:
            positions["qty"] = positions["qty"].astype(float)
            positions["avg_cost"] = positions["avg_cost"].astype(float)
            merged = positions.merge(minute_prices, on="ticker", how="left").merge(
                daily_prices, on="ticker", how="left"
            )
            merged["mark_price"] = (
                merged["minute_close"]
                .combine_first(merged["daily_close"])
                .combine_first(merged["avg_cost"])
                .astype(float)
            )
            merged["market_value"] = merged["qty"] * merged["mark_price"]
            merged["unrealized_pnl"] = (merged["mark_price"] - merged["avg_cost"]) * merged["qty"]
            market_value = float(merged["market_value"].sum())
            equity = cash + market_value
            pnl = equity - STARTING_EQUITY
            print(merged[["ticker", "qty", "avg_cost", "mark_price", "market_value", "unrealized_pnl"]].to_string(index=False))

        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO portfolio_snapshots (account_id, ts, cash, equity, pnl)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (account_id, ts) DO UPDATE SET
                    cash = EXCLUDED.cash,
                    equity = EXCLUDED.equity,
                    pnl = EXCLUDED.pnl
                """,
                (
                    account_id,
                    ts,
                    Decimal(str(round(cash, 2))),
                    Decimal(str(round(equity, 2))),
                    Decimal(str(round(pnl, 2))),
                ),
            )
        conn.commit()
    print(f"snapshot ts={ts.isoformat()} cash={cash:.2f} equity={equity:.2f} pnl={pnl:.2f}")
    return {"ts": ts.isoformat(), "cash": round(cash, 2), "equity": round(equity, 2), "pnl": round(pnl, 2)}


if __name__ == "__main__":
    compute_pnl()

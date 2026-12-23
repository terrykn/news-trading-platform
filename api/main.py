import hmac
import os

from fastapi import APIRouter, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from common.db import get_conn

STARTING_EQUITY = 100000.0

app = FastAPI(title="NewsFlow API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

router = APIRouter()


def _read_kill_switch(cur) -> bool:
    cur.execute("SELECT value FROM app_settings WHERE key = 'kill_switch'")
    row = cur.fetchone()
    if row is None:
        return False
    val = row[0]
    if isinstance(val, bool):
        return val
    return str(val).lower() == "true"


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/portfolio")
def portfolio():
    with get_conn() as conn:
        with conn.cursor() as cur:
            kill_switch = _read_kill_switch(cur)
            cur.execute("SELECT account_id, name, broker, cash FROM accounts WHERE name = 'main'")
            acc = cur.fetchone()
            if acc is None:
                return {
                    "account": "main",
                    "broker": "alpaca_paper",
                    "cash": STARTING_EQUITY,
                    "equity": STARTING_EQUITY,
                    "pnl": 0.0,
                    "pnl_pct": 0.0,
                    "positions_count": 0,
                    "kill_switch": kill_switch,
                    "ts": None,
                }
            account_id, account_name, broker, account_cash = acc
            cur.execute(
                """
                SELECT ts, cash, equity, pnl
                FROM portfolio_snapshots
                WHERE account_id = %s
                ORDER BY ts DESC
                LIMIT 1
                """,
                (account_id,),
            )
            snap = cur.fetchone()
            cur.execute("SELECT count(*) FROM positions WHERE account_id = %s", (account_id,))
            positions_count = cur.fetchone()[0]
    if snap:
        ts, cash, equity, pnl = snap
        cash_f = float(cash)
        equity_f = float(equity)
        pnl_f = float(pnl)
        ts_iso = ts.isoformat()
    else:
        cash_f = float(account_cash)
        equity_f = STARTING_EQUITY
        pnl_f = 0.0
        ts_iso = None
    pnl_pct = (pnl_f / STARTING_EQUITY) * 100.0
    return {
        "account": account_name,
        "broker": broker,
        "cash": round(cash_f, 2),
        "equity": round(equity_f, 2),
        "pnl": round(pnl_f, 2),
        "pnl_pct": round(pnl_pct, 4),
        "positions_count": positions_count,
        "kill_switch": kill_switch,
        "ts": ts_iso,
    }


@router.get("/positions")
def positions():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH latest_minute AS (
                    SELECT DISTINCT ON (ticker) ticker, close
                    FROM minute_bars
                    ORDER BY ticker, ts DESC
                ),
                latest_daily AS (
                    SELECT DISTINCT ON (ticker) ticker, close
                    FROM daily_bars
                    ORDER BY ticker, trade_date DESC
                )
                SELECT
                    p.ticker,
                    t.company_name,
                    p.qty,
                    p.avg_cost,
                    COALESCE(lm.close, ld.close, p.avg_cost) AS market_price,
                    p.updated_at
                FROM positions p
                JOIN accounts a ON a.account_id = p.account_id AND a.name = 'main'
                LEFT JOIN tickers t ON t.ticker = p.ticker
                LEFT JOIN latest_minute lm ON lm.ticker = p.ticker
                LEFT JOIN latest_daily ld ON ld.ticker = p.ticker
                ORDER BY p.ticker
                """
            )
            rows = cur.fetchall()
    items = []
    for ticker, company_name, qty, avg_cost, market_price, updated_at in rows:
        qty_i = int(qty)
        avg_f = float(avg_cost)
        price_f = float(market_price)
        market_value = qty_i * price_f
        cost_basis = qty_i * avg_f
        unrealized_pnl = market_value - cost_basis
        unrealized_pnl_pct = (unrealized_pnl / cost_basis * 100.0) if cost_basis > 0 else 0.0
        items.append(
            {
                "ticker": ticker,
                "company_name": company_name,
                "qty": qty_i,
                "avg_cost": round(avg_f, 4),
                "market_price": round(price_f, 4),
                "market_value": round(market_value, 2),
                "unrealized_pnl": round(unrealized_pnl, 2),
                "unrealized_pnl_pct": round(unrealized_pnl_pct, 4),
                "updated_at": updated_at.isoformat() if updated_at else None,
            }
        )
    return items


@router.get("/decisions")
def decisions(limit: int = 25):
    safe_limit = max(1, min(limit, 200))
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    d.id,
                    d.news_id,
                    d.ticker,
                    d.action,
                    d.qty,
                    d.reasoning,
                    d.model,
                    d.approved,
                    d.guardrail_checks,
                    d.created_at,
                    n.headline,
                    n.source,
                    n.url,
                    n.published_at
                FROM decisions d
                LEFT JOIN news_events n
                    ON n.news_id = d.news_id AND n.ticker = d.ticker
                ORDER BY d.created_at DESC, d.id DESC
                LIMIT %s
                """,
                (safe_limit,),
            )
            rows = cur.fetchall()
    return [
        {
            "id": r[0],
            "news_id": r[1],
            "ticker": r[2],
            "action": r[3],
            "qty": int(r[4]),
            "reasoning": r[5],
            "model": r[6],
            "approved": bool(r[7]),
            "guardrail_checks": r[8] or {},
            "created_at": r[9].isoformat() if r[9] else None,
            "headline": r[10],
            "source": r[11],
            "url": r[12],
            "published_at": r[13].isoformat() if r[13] else None,
        }
        for r in rows
    ]


@router.get("/snapshots")
def snapshots(limit: int = 100):
    safe_limit = max(1, min(limit, 1000))
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.ts, s.cash, s.equity, s.pnl
                FROM portfolio_snapshots s
                JOIN accounts a ON a.account_id = s.account_id AND a.name = 'main'
                ORDER BY s.ts DESC
                LIMIT %s
                """,
                (safe_limit,),
            )
            rows = cur.fetchall()
            cur.execute(
                """
                SELECT trade_date, close
                FROM daily_bars
                WHERE ticker = 'SPY'
                ORDER BY trade_date ASC
                """
            )
            spy_rows = cur.fetchall()
    rows.reverse()

    def spy_close_for(target_date):
        matched = None
        for td, cl in spy_rows:
            if td <= target_date:
                matched = float(cl)
            else:
                break
        if matched is None and spy_rows:
            return float(spy_rows[0][1])
        return matched

    base_spy = spy_close_for(rows[0][0].date()) if rows and spy_rows else None
    result = []
    for r in rows:
        bench_equity = None
        bench_pnl = None
        if base_spy and base_spy > 0:
            cur_spy = spy_close_for(r[0].date())
            if cur_spy is not None:
                bench_equity = round(STARTING_EQUITY * (cur_spy / base_spy), 2)
                bench_pnl = round(bench_equity - STARTING_EQUITY, 2)
        result.append(
            {
                "ts": r[0].isoformat(),
                "cash": round(float(r[1]), 2),
                "equity": round(float(r[2]), 2),
                "pnl": round(float(r[3]), 2),
                "benchmark_equity": bench_equity,
                "benchmark_pnl": bench_pnl,
            }
        )
    return result


class KillSwitchPayload(BaseModel):
    on: bool


def _require_admin(x_admin_key: str | None):
    expected = os.environ.get("ADMIN_API_KEY", "").strip()
    if not expected or not x_admin_key or not hmac.compare_digest(x_admin_key, expected):
        raise HTTPException(status_code=401, detail="Admin authorization required")


@router.post("/admin/verify")
def verify_admin(x_admin_key: str | None = Header(default=None)):
    _require_admin(x_admin_key)
    return {"authorized": True}


@router.get("/kill-switch")
def get_kill_switch_endpoint():
    with get_conn() as conn:
        with conn.cursor() as cur:
            on = _read_kill_switch(cur)
    return {"on": on}


@router.post("/kill-switch")
def set_kill_switch(body: KillSwitchPayload, x_admin_key: str | None = Header(default=None)):
    _require_admin(x_admin_key)
    value_json = "true" if body.on else "false"
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app_settings (key, value, updated_at)
                VALUES ('kill_switch', %s::jsonb, now())
                ON CONFLICT (key) DO UPDATE SET
                    value = EXCLUDED.value,
                    updated_at = now()
                RETURNING updated_at
                """,
                (value_json,),
            )
            updated_at = cur.fetchone()[0]
        conn.commit()
    return {"on": body.on, "updated_at": updated_at.isoformat()}


app.include_router(router)
app.include_router(router, prefix="/api")

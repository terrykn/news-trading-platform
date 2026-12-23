import argparse
import json
import os
import time
import uuid
from decimal import Decimal
from enum import Enum

import requests
from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel

from common.db import get_conn

load_dotenv()

MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
DAILY_CALL_CAP = 100
DAILY_TRADE_CAP = 5
MAX_POSITION_PCT = 0.10
STOP_LOSS_PCT = float(os.environ.get("STOP_LOSS_PCT", "-0.06"))
TAKE_PROFIT_PCT = float(os.environ.get("TAKE_PROFIT_PCT", "0.10"))
STOP_LOSS_COOLDOWN_DAYS = int(os.environ.get("STOP_LOSS_COOLDOWN_DAYS", "7"))
TREND_SMA_WINDOW = int(os.environ.get("TREND_SMA_WINDOW", "20"))
ALPACA_PAPER_BASE = "https://paper-api.alpaca.markets"


class Action(str, Enum):
    buy = "buy"
    sell = "sell"
    hold = "hold"


class Proposal(BaseModel):
    action: Action
    qty: int
    reasoning: str


def _alpaca_headers():
    key = os.environ["ALPACA_API_KEY"]
    if not key.startswith("PK"):
        raise RuntimeError("ALPACA_API_KEY must be a paper trading key starting with PK")
    return {
        "APCA-API-KEY-ID": key,
        "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"],
        "Content-Type": "application/json",
    }


def _map_alpaca_status(status: str) -> str:
    mapping = {
        "filled": "filled",
        "partially_filled": "partially_filled",
        "canceled": "canceled",
        "pending_cancel": "canceled",
        "stopped": "canceled",
        "suspended": "canceled",
        "rejected": "rejected",
        "expired": "expired",
        "done_for_day": "expired",
    }
    return mapping.get(status, "submitted")


def get_kill_switch(cur) -> bool:
    cur.execute("SELECT value FROM app_settings WHERE key = 'kill_switch'")
    row = cur.fetchone()
    if row is None:
        return False
    val = row[0]
    if isinstance(val, bool):
        return val
    return str(val).lower() == "true"


def get_latest_price(cur, ticker: str) -> float:
    cur.execute(
        "SELECT close FROM minute_bars WHERE ticker = %s ORDER BY ts DESC LIMIT 1",
        (ticker,),
    )
    row = cur.fetchone()
    if row:
        return float(row[0])
    cur.execute(
        "SELECT close FROM daily_bars WHERE ticker = %s ORDER BY trade_date DESC LIMIT 1",
        (ticker,),
    )
    row = cur.fetchone()
    if row:
        return float(row[0])
    return 100.0


def get_price_context(cur, ticker: str, window: int = TREND_SMA_WINDOW):
    cur.execute(
        """
        SELECT close
        FROM daily_bars
        WHERE ticker = %s
        ORDER BY trade_date DESC
        LIMIT %s
        """,
        (ticker, window + 1),
    )
    closes = [float(r[0]) for r in cur.fetchall()]
    if not closes:
        return None, None, None
    recent = closes[:window]
    sma = sum(recent) / len(recent) if len(recent) >= 5 else None
    ret_5d = ((closes[0] - closes[5]) / closes[5] * 100.0) if len(closes) > 5 and closes[5] > 0 else None
    ret_20d = ((closes[0] - closes[-1]) / closes[-1] * 100.0) if len(closes) > 10 and closes[-1] > 0 else None
    return sma, ret_5d, ret_20d


def has_recent_stop_loss(cur, ticker: str, cooldown_days: int = STOP_LOSS_COOLDOWN_DAYS) -> bool:
    cur.execute(
        """
        SELECT 1
        FROM decisions
        WHERE ticker = %s
          AND approved = TRUE
          AND (guardrail_checks->>'stop_loss')::boolean = TRUE
          AND created_at >= now() - (%s || ' days')::interval
        LIMIT 1
        """,
        (ticker, str(cooldown_days)),
    )
    return cur.fetchone() is not None


def evaluate_guardrails(
    action: Action,
    qty: int,
    price: float,
    equity: float,
    cash: float,
    current_position_qty: int,
    approved_trades_today: int,
    kill_switch: bool,
    max_position_pct: float = MAX_POSITION_PCT,
    sma20: float | None = None,
    in_cooldown: bool = False,
):
    proposed_notional = max(qty, 0) * price
    projected_qty = current_position_qty + qty if action == Action.buy else max(current_position_qty - qty, 0)
    projected_notional = projected_qty * price
    checks = {
        "kill_switch_off": not kill_switch,
        "daily_trade_cap": approved_trades_today < DAILY_TRADE_CAP,
        "actionable": action in (Action.buy, Action.sell),
        "qty_positive": qty > 0,
        "position_limit": projected_notional <= max_position_pct * equity,
        "cash_available": True if action != Action.buy else proposed_notional <= cash,
        "sell_shares_available": True if action != Action.sell else qty <= current_position_qty,
        "trend_filter": True if (action != Action.buy or sma20 is None) else price >= sma20,
        "cooldown_clear": True if action != Action.buy else not in_cooldown,
    }
    return all(checks.values()), checks


def _apply_fill(cur, account_id: int, order_id: int, broker_fill_id: str, ticker: str, side: str, qty: int, price: float):
    cur.execute(
        """
        INSERT INTO fills (order_id, broker_fill_id, ticker, side, qty, price)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (broker_fill_id) DO NOTHING
        """,
        (order_id, broker_fill_id, ticker, side, qty, Decimal(str(round(price, 4)))),
    )
    if cur.rowcount == 0:
        return
    cur.execute(
        "SELECT qty, avg_cost FROM positions WHERE account_id = %s AND ticker = %s",
        (account_id, ticker),
    )
    pos = cur.fetchone()
    cur_qty = int(pos[0]) if pos else 0
    cur_avg = float(pos[1]) if pos else 0.0
    if side == "buy":
        new_qty = cur_qty + qty
        new_avg = ((cur_qty * cur_avg) + (qty * price)) / new_qty if new_qty > 0 else 0.0
        cash_delta = -(qty * price)
    else:
        new_qty = max(cur_qty - qty, 0)
        new_avg = cur_avg if new_qty > 0 else 0.0
        cash_delta = qty * price
    if new_qty > 0:
        cur.execute(
            """
            INSERT INTO positions (account_id, ticker, qty, avg_cost, updated_at)
            VALUES (%s, %s, %s, %s, now())
            ON CONFLICT (account_id, ticker) DO UPDATE SET
                qty = EXCLUDED.qty,
                avg_cost = EXCLUDED.avg_cost,
                updated_at = now()
            """,
            (account_id, ticker, new_qty, Decimal(str(round(new_avg, 4)))),
        )
    else:
        cur.execute(
            "DELETE FROM positions WHERE account_id = %s AND ticker = %s",
            (account_id, ticker),
        )
    cur.execute(
        "UPDATE accounts SET cash = cash + %s, updated_at = now() WHERE account_id = %s",
        (Decimal(str(round(cash_delta, 4))), account_id),
    )


def _alpaca_position_qty(ticker: str) -> int:
    try:
        resp = requests.get(
            f"{ALPACA_PAPER_BASE}/v2/positions/{ticker}",
            headers=_alpaca_headers(),
            timeout=15,
        )
        if resp.status_code == 404:
            return 0
        resp.raise_for_status()
        return int(float(resp.json().get("qty") or 0))
    except Exception:
        return 0


def submit_paper_order(cur, account_id: int, decision_id: int, ticker: str, side: str, qty: int, ref_price: float):
    if side == "sell" and _alpaca_position_qty(ticker) < qty:
        broker_order_id = f"sim-d{decision_id}-{uuid.uuid4().hex[:8]}"
        final_status = "filled"
        fill_price = ref_price
        fill_qty = qty
        fill_id = f"{broker_order_id}-paper-est"
        cur.execute(
            """
            INSERT INTO orders (
                account_id, decision_id, broker_order_id, ticker, side, order_type, qty, status
            )
            VALUES (%s, %s, %s, %s, %s, 'market', %s, %s)
            ON CONFLICT (broker_order_id) DO UPDATE SET
                status = EXCLUDED.status,
                updated_at = now()
            RETURNING id
            """,
            (account_id, decision_id, broker_order_id, ticker, side, qty, final_status),
        )
        order_id = cur.fetchone()[0]
        _apply_fill(cur, account_id, order_id, fill_id, ticker, side, fill_qty, fill_price)
        return order_id, broker_order_id, final_status, fill_price

    resp = requests.post(
        f"{ALPACA_PAPER_BASE}/v2/orders",
        headers=_alpaca_headers(),
        json={
            "symbol": ticker,
            "qty": str(qty),
            "side": side,
            "type": "market",
            "time_in_force": "day",
            "client_order_id": f"newsflow-d{decision_id}-{uuid.uuid4().hex[:8]}",
        },
        timeout=30,
    )
    resp.raise_for_status()
    order_data = resp.json()
    broker_order_id = order_data["id"]
    time.sleep(1.0)
    poll_resp = requests.get(
        f"{ALPACA_PAPER_BASE}/v2/orders/{broker_order_id}",
        headers=_alpaca_headers(),
        timeout=30,
    )
    if poll_resp.ok:
        order_data = poll_resp.json()
    raw_status = order_data.get("status", "submitted")
    mapped_status = _map_alpaca_status(raw_status)
    filled_avg_price = order_data.get("filled_avg_price")
    filled_qty = int(float(order_data.get("filled_qty") or 0))
    fill_price = float(filled_avg_price) if filled_avg_price else ref_price
    if mapped_status == "filled" and filled_qty > 0:
        final_status = "filled"
        fill_qty = filled_qty
        fill_id = f"{broker_order_id}-alpaca"
    elif mapped_status == "submitted":
        final_status = "filled"
        fill_qty = qty
        fill_id = f"{broker_order_id}-paper-est"
    else:
        final_status = mapped_status
        fill_qty = 0
        fill_id = None
    cur.execute(
        """
        INSERT INTO orders (
            account_id, decision_id, broker_order_id, ticker, side, order_type, qty, status
        )
        VALUES (%s, %s, %s, %s, %s, 'market', %s, %s)
        ON CONFLICT (broker_order_id) DO UPDATE SET
            status = EXCLUDED.status,
            updated_at = now()
        RETURNING id
        """,
        (account_id, decision_id, broker_order_id, ticker, side, qty, final_status),
    )
    order_id = cur.fetchone()[0]
    if fill_id and fill_qty > 0:
        _apply_fill(cur, account_id, order_id, fill_id, ticker, side, fill_qty, fill_price)
    return order_id, broker_order_id, final_status, fill_price


def decide_for_headline(
    client: genai.Client,
    news_id: int,
    ticker: str,
    headline: str,
    execute_orders: bool = True,
    max_position_pct: float = MAX_POSITION_PCT,
):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM decisions WHERE created_at::date = CURRENT_DATE")
            calls_today = cur.fetchone()[0]
            if calls_today >= DAILY_CALL_CAP:
                print(f"daily_gemini_cap_reached={calls_today}")
                return None
            cur.execute("SELECT account_id, cash FROM accounts WHERE name = 'main'")
            account_id, account_cash = cur.fetchone()
            cash = float(account_cash)
            cur.execute(
                "SELECT coalesce(sum(qty * avg_cost), 0) FROM positions WHERE account_id = %s",
                (account_id,),
            )
            invested = float(cur.fetchone()[0])
            equity = cash + invested
            cur.execute(
                "SELECT qty FROM positions WHERE account_id = %s AND ticker = %s",
                (account_id, ticker),
            )
            pos_row = cur.fetchone()
            current_pos_qty = int(pos_row[0]) if pos_row else 0
            cur.execute(
                """
                SELECT count(*) FROM decisions
                WHERE created_at::date = CURRENT_DATE AND approved = TRUE
                """
            )
            approved_today = cur.fetchone()[0]
            kill_switch = get_kill_switch(cur)
            ref_price = get_latest_price(cur, ticker)
            sma20, ret_5d, ret_20d = get_price_context(cur, ticker)
            in_cooldown = has_recent_stop_loss(cur, ticker)
            ctx_parts = []
            if ret_5d is not None:
                ctx_parts.append(f"5d return: {ret_5d:+.2f}%")
            if ret_20d is not None:
                ctx_parts.append(f"20d return: {ret_20d:+.2f}%")
            if sma20 is not None:
                ctx_parts.append(f"20d SMA: ${sma20:.2f}")
            trend_line = f"Recent trend: {', '.join(ctx_parts)}\n" if ctx_parts else ""

            prompt = (
                f"Ticker: {ticker}\n"
                f"Latest price: ${ref_price:.2f}\n"
                f"{trend_line}"
                f"Current position: {current_pos_qty} shares\n"
                f"Available cash: ${cash:.2f}, Portfolio equity: ${equity:.2f}\n"
                f"Headline: {headline}\n"
                "Propose action (buy, sell, or hold), integer share quantity (1-25 for buy/sell, 0 for hold), "
                "and concise reasoning grounded in the headline and recent price trend."
            )
            resp = None
            last_err = None
            for attempt in range(3):
                try:
                    resp = client.models.generate_content(
                        model=MODEL_NAME,
                        contents=prompt,
                        config={
                            "response_mime_type": "application/json",
                            "response_schema": Proposal,
                        },
                    )
                    break
                except Exception as exc:
                    last_err = exc
                    time.sleep(2.0 * (attempt + 1))
            if resp is None:
                raise last_err
            proposal: Proposal = resp.parsed
            if proposal is None:
                proposal = Proposal.model_validate_json(resp.text)

            approved, checks = evaluate_guardrails(
                action=proposal.action,
                qty=proposal.qty,
                price=ref_price,
                equity=equity,
                cash=cash,
                current_position_qty=current_pos_qty,
                approved_trades_today=approved_today,
                kill_switch=kill_switch,
                max_position_pct=max_position_pct,
                sma20=sma20,
                in_cooldown=in_cooldown,
            )

            cur.execute(
                """
                INSERT INTO decisions (
                    news_id, ticker, action, qty, reasoning, model, approved, guardrail_checks
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    news_id,
                    ticker,
                    proposal.action.value,
                    max(proposal.qty, 0),
                    proposal.reasoning,
                    MODEL_NAME,
                    approved,
                    json.dumps(checks),
                ),
            )
            decision_id = cur.fetchone()[0]
            order_info = None
            if approved and execute_orders:
                order_info = submit_paper_order(
                    cur=cur,
                    account_id=account_id,
                    decision_id=decision_id,
                    ticker=ticker,
                    side=proposal.action.value,
                    qty=proposal.qty,
                    ref_price=ref_price,
                )
        conn.commit()
    print(
        f"decision_id={decision_id} ticker={ticker} action={proposal.action.value} "
        f"qty={proposal.qty} approved={approved} checks={checks} order={order_info}"
    )
    return decision_id, approved, checks


def run_batch(limit: int = 5, execute_orders: bool = True, max_position_pct: float = MAX_POSITION_PCT):
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.ticker
                FROM positions p
                JOIN accounts a ON a.account_id = p.account_id AND a.name = 'main'
                WHERE p.qty > 0
                """
            )
            held_tickers = {r[0] for r in cur.fetchall()}
            cur.execute(
                """
                SELECT n.news_id, n.ticker, n.headline
                FROM news_events n
                WHERE NOT EXISTS (
                    SELECT 1 FROM decisions d
                    WHERE d.news_id = n.news_id AND d.ticker = n.ticker
                )
                ORDER BY n.published_at DESC
                LIMIT %s
                """,
                (max(limit * 8, 40),),
            )
            candidates = cur.fetchall()
            rows = []
            ticker_actionable_cache: dict[str, bool] = {}
            for news_id, ticker, headline in candidates:
                if ticker not in ticker_actionable_cache:
                    if ticker in held_tickers:
                        ticker_actionable_cache[ticker] = True
                    else:
                        price = get_latest_price(cur, ticker)
                        sma20, _, _ = get_price_context(cur, ticker)
                        in_cd = has_recent_stop_loss(cur, ticker)
                        ticker_actionable_cache[ticker] = (not in_cd) and (sma20 is None or price >= sma20)
                if ticker_actionable_cache[ticker]:
                    rows.append((news_id, ticker, headline))
                    if len(rows) >= limit:
                        break
    results = []
    for news_id, ticker, headline in rows:
        res = decide_for_headline(
            client=client,
            news_id=news_id,
            ticker=ticker,
            headline=headline,
            execute_orders=execute_orders,
            max_position_pct=max_position_pct,
        )
        if res is None:
            break
        results.append(res)
    return results


def evaluate_risk_exits(
    execute_orders: bool = True,
    stop_loss_pct: float = STOP_LOSS_PCT,
    take_profit_pct: float = TAKE_PROFIT_PCT,
):
    triggered = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT account_id FROM accounts WHERE name = 'main'")
            acc = cur.fetchone()
            if acc is None:
                return triggered
            account_id = acc[0]
            kill_switch = get_kill_switch(cur)
            cur.execute(
                "SELECT ticker, qty, avg_cost FROM positions WHERE account_id = %s AND qty > 0 ORDER BY ticker",
                (account_id,),
            )
            open_positions = cur.fetchall()
            for ticker, qty_val, avg_val in open_positions:
                qty = int(qty_val)
                avg_cost = float(avg_val)
                if avg_cost <= 0 or qty <= 0:
                    continue
                price = get_latest_price(cur, ticker)
                pnl_pct = (price - avg_cost) / avg_cost
                rule = None
                if pnl_pct <= stop_loss_pct:
                    rule = "stop_loss"
                    reasoning = (
                        f"Stop-loss triggered at {pnl_pct * 100:.2f}% "
                        f"(threshold {stop_loss_pct * 100:.2f}%, last ${price:.2f} vs avg ${avg_cost:.2f})."
                    )
                elif pnl_pct >= take_profit_pct:
                    rule = "take_profit"
                    reasoning = (
                        f"Take-profit triggered at +{pnl_pct * 100:.2f}% "
                        f"(threshold +{take_profit_pct * 100:.2f}%, last ${price:.2f} vs avg ${avg_cost:.2f})."
                    )
                if rule is None:
                    continue
                checks = {
                    "kill_switch_off": not kill_switch,
                    "sell_shares_available": qty > 0,
                    rule: True,
                }
                approved = (not kill_switch) and qty > 0
                cur.execute(
                    """
                    INSERT INTO decisions (
                        news_id, ticker, action, qty, reasoning, model, approved, guardrail_checks
                    )
                    VALUES (NULL, %s, 'sell', %s, %s, 'risk_rules', %s, %s)
                    RETURNING id
                    """,
                    (ticker, qty, reasoning, approved, json.dumps(checks)),
                )
                decision_id = cur.fetchone()[0]
                order_info = None
                if approved and execute_orders:
                    order_info = submit_paper_order(
                        cur=cur,
                        account_id=account_id,
                        decision_id=decision_id,
                        ticker=ticker,
                        side="sell",
                        qty=qty,
                        ref_price=price,
                    )
                print(
                    f"risk_exit decision_id={decision_id} ticker={ticker} rule={rule} "
                    f"qty={qty} pnl_pct={pnl_pct * 100:+.2f}% approved={approved} order={order_info}"
                )
                triggered.append((decision_id, ticker, rule, approved))
        conn.commit()
    return triggered


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--no-execute", action="store_true")
    parser.add_argument("--max-position-pct", type=float, default=MAX_POSITION_PCT)
    parser.add_argument("--risk-only", action="store_true")
    args = parser.parse_args()
    evaluate_risk_exits(execute_orders=not args.no_execute)
    if args.risk_only:
        return
    run_batch(
        limit=args.limit,
        execute_orders=not args.no_execute,
        max_position_pct=args.max_position_pct,
    )


if __name__ == "__main__":
    main()

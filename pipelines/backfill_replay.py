import argparse
import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import requests
from dotenv import load_dotenv
from google import genai

from common.db import get_conn, run_sql_file
from common.seed import seed_all
from common.watchlist import WATCHLIST
from pipelines.decisions import (
    MAX_POSITION_PCT,
    MODEL_NAME,
    STOP_LOSS_COOLDOWN_DAYS,
    STOP_LOSS_PCT,
    TAKE_PROFIT_PCT,
    TREND_SMA_WINDOW,
    Proposal,
    evaluate_guardrails,
)
from pipelines.jobs_daily_bars import load_bars
from pipelines.pnl import STARTING_EQUITY

load_dotenv()


def _alpaca_headers():
    return {
        "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
        "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"],
    }


def backfill_news(days: int = 90, per_chunk_limit: int = 50):
    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=days)
    chunk_days = 5 if days > 45 else 3
    cursor = start_dt
    batch_size = 25
    records = []
    seen_keys = set()
    while cursor < end_dt:
        chunk_end = min(cursor + timedelta(days=chunk_days), end_dt)
        for idx in range(0, len(WATCHLIST), batch_size):
            symbols_chunk = WATCHLIST[idx : idx + batch_size]
            resp = requests.get(
                "https://data.alpaca.markets/v1beta1/news",
                headers=_alpaca_headers(),
                params={
                    "symbols": ",".join(symbols_chunk),
                    "start": cursor.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "end": chunk_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "limit": per_chunk_limit,
                    "sort": "desc",
                },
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
            time.sleep(0.15)
        cursor = chunk_end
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
    run_sql_file("sql/002_transforms.sql")
    print(f"backfilled_news_fetched={len(records)} days={days}", flush=True)
    return len(records)


def _reset_main_account(cur):
    cur.execute("SELECT account_id FROM accounts WHERE name = 'main'")
    account_id = cur.fetchone()[0]
    cur.execute("DELETE FROM fills WHERE order_id IN (SELECT id FROM orders WHERE account_id = %s)", (account_id,))
    cur.execute("DELETE FROM orders WHERE account_id = %s", (account_id,))
    cur.execute("DELETE FROM positions WHERE account_id = %s", (account_id,))
    cur.execute("DELETE FROM portfolio_snapshots WHERE account_id = %s", (account_id,))
    cur.execute("DELETE FROM decisions")
    cur.execute(
        "UPDATE accounts SET cash = %s, updated_at = now() WHERE account_id = %s",
        (Decimal(str(STARTING_EQUITY)), account_id),
    )
    return account_id


def _load_price_table(cur, start_date: date):
    cur.execute(
        """
        SELECT ticker, trade_date, open, close, vwap
        FROM daily_bars
        WHERE trade_date >= %s
        ORDER BY trade_date ASC, ticker ASC
        """,
        (start_date - timedelta(days=40),),
    )
    prices = {}
    history_by_ticker: dict[str, list[tuple[date, float]]] = {}
    trading_days = set()
    for ticker, td, op, cl, vw in cur.fetchall():
        close_f = float(cl)
        prices[(ticker, td)] = {
            "open": float(op),
            "close": close_f,
            "vwap": float(vw) if vw is not None else close_f,
        }
        history_by_ticker.setdefault(ticker, []).append((td, close_f))
        if td >= start_date and ticker in WATCHLIST:
            trading_days.add(td)
    return prices, history_by_ticker, sorted(trading_days)


def _historical_price_context(
    history_by_ticker: dict[str, list[tuple[date, float]]],
    ticker: str,
    target_day: date,
    window: int = TREND_SMA_WINDOW,
):
    series = [cl for td, cl in history_by_ticker.get(ticker, []) if td < target_day]
    if not series:
        return None, None, None
    recent = series[-window:]
    sma = sum(recent) / len(recent) if len(recent) >= 5 else None
    ret_5d = ((series[-1] - series[-6]) / series[-6] * 100.0) if len(series) >= 6 and series[-6] > 0 else None
    ret_20d = ((series[-1] - series[-21]) / series[-21] * 100.0) if len(series) >= 21 and series[-21] > 0 else None
    return sma, ret_5d, ret_20d


def _latest_bar_on_or_before(prices: dict, ticker: str, target_day: date):
    for offset in range(0, 10):
        candidate = target_day - timedelta(days=offset)
        bar = prices.get((ticker, candidate))
        if bar is not None:
            return bar
    return None


def _select_day_headlines(
    cur,
    window_start: datetime,
    window_end: datetime,
    max_per_day: int,
    td: date,
    prices: dict,
    history_by_ticker: dict[str, list[tuple[date, float]]],
    positions: dict[str, dict[str, float]],
    last_stop_loss_day: dict[str, date],
):
    cur.execute(
        """
        SELECT news_id, ticker, headline, published_at
        FROM news_events
        WHERE published_at > %s AND published_at <= %s
        ORDER BY published_at ASC
        """,
        (window_start, window_end),
    )
    rows = cur.fetchall()
    actionable = []
    fallback = []
    seen_tickers = set()
    for news_id, ticker, headline, published_at in rows:
        if ticker in seen_tickers:
            continue
        bar = _latest_bar_on_or_before(prices, ticker, td)
        if bar is None:
            continue
        seen_tickers.add(ticker)
        if ticker in positions:
            actionable.append((news_id, ticker, headline, published_at))
            continue
        sma20, _, _ = _historical_price_context(history_by_ticker, ticker, td)
        last_sl = last_stop_loss_day.get(ticker)
        in_cd = last_sl is not None and (td - last_sl).days < STOP_LOSS_COOLDOWN_DAYS
        if (not in_cd) and (sma20 is None or bar["open"] >= sma20):
            actionable.append((news_id, ticker, headline, published_at))
        else:
            fallback.append((news_id, ticker, headline, published_at))
    selected = actionable[:max_per_day]
    if len(selected) < max_per_day:
        selected.extend(fallback[: max_per_day - len(selected)])
    return selected


def _propose_with_retry(client: genai.Client, prompt: str, attempts: int = 4) -> Proposal:
    last_err = None
    for idx in range(attempts):
        try:
            resp = client.models.generate_content(
                model=MODEL_NAME,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_schema": Proposal,
                },
            )
            proposal = resp.parsed
            if proposal is None:
                proposal = Proposal.model_validate_json(resp.text)
            return proposal
        except Exception as exc:
            last_err = exc
            time.sleep(3.0 * (idx + 1))
    raise last_err


def _record_simulated_trade(
    cur,
    account_id: int,
    decision_id: int,
    ticker: str,
    side: str,
    qty: int,
    exec_price: float,
    trade_dt: datetime,
    positions: dict[str, dict[str, float]],
    cash: float,
) -> float:
    broker_order_id = f"backfill-d{decision_id}"
    cur.execute(
        """
        INSERT INTO orders (
            account_id, decision_id, broker_order_id, ticker, side, order_type, qty, status, submitted_at, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, 'market', %s, 'filled', %s, %s)
        ON CONFLICT (broker_order_id) DO NOTHING
        RETURNING id
        """,
        (account_id, decision_id, broker_order_id, ticker, side, qty, trade_dt, trade_dt),
    )
    order_id = cur.fetchone()[0]
    cur.execute(
        """
        INSERT INTO fills (order_id, broker_fill_id, ticker, side, qty, price, filled_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (broker_fill_id) DO NOTHING
        """,
        (
            order_id,
            f"{broker_order_id}-fill",
            ticker,
            side,
            qty,
            Decimal(str(round(exec_price, 4))),
            trade_dt,
        ),
    )
    if side == "buy":
        prev_qty = int(positions.get(ticker, {}).get("qty", 0))
        prev_avg = float(positions.get(ticker, {}).get("avg_cost", 0.0))
        new_qty = prev_qty + qty
        new_avg = ((prev_qty * prev_avg) + (qty * exec_price)) / new_qty
        positions[ticker] = {"qty": new_qty, "avg_cost": new_avg}
        cash -= qty * exec_price
    else:
        prev_qty = int(positions.get(ticker, {}).get("qty", 0))
        prev_avg = float(positions.get(ticker, {}).get("avg_cost", 0.0))
        new_qty = max(prev_qty - qty, 0)
        if new_qty > 0:
            positions[ticker] = {"qty": new_qty, "avg_cost": prev_avg}
        else:
            positions.pop(ticker, None)
        cash += qty * exec_price

    if ticker in positions:
        cur.execute(
            """
            INSERT INTO positions (account_id, ticker, qty, avg_cost, updated_at)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (account_id, ticker) DO UPDATE SET
                qty = EXCLUDED.qty,
                avg_cost = EXCLUDED.avg_cost,
                updated_at = EXCLUDED.updated_at
            """,
            (
                account_id,
                ticker,
                int(positions[ticker]["qty"]),
                Decimal(str(round(positions[ticker]["avg_cost"], 4))),
                trade_dt,
            ),
        )
    else:
        cur.execute(
            "DELETE FROM positions WHERE account_id = %s AND ticker = %s",
            (account_id, ticker),
        )
    cur.execute(
        "UPDATE accounts SET cash = %s, updated_at = %s WHERE account_id = %s",
        (Decimal(str(round(cash, 2))), trade_dt, account_id),
    )
    return cash


def replay(
    days: int = 90,
    max_per_day: int = 2,
    max_calls: int = 125,
    stop_loss_pct: float = STOP_LOSS_PCT,
    take_profit_pct: float = TAKE_PROFIT_PCT,
    reset: bool = True,
):
    run_sql_file("sql/001_schema.sql")
    seed_all()
    today = date.today()
    start_date = today - timedelta(days=days)
    load_bars(today, lookback_days=days + 40)
    backfill_news(days=days)

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    with get_conn() as conn:
        with conn.cursor() as cur:
            if reset:
                account_id = _reset_main_account(cur)
            else:
                cur.execute("SELECT account_id FROM accounts WHERE name = 'main'")
                account_id = cur.fetchone()[0]
            prices, history_by_ticker, trading_days = _load_price_table(cur, start_date)
        conn.commit()

    if not trading_days:
        print("no_trading_days_found", flush=True)
        return

    cash = STARTING_EQUITY
    positions: dict[str, dict[str, float]] = {}
    last_stop_loss_day: dict[str, date] = {}
    calls_used = 0
    approved_total = 0
    risk_exits_total = 0

    first_day_open = datetime(
        trading_days[0].year, trading_days[0].month, trading_days[0].day, 14, 30, tzinfo=timezone.utc
    )
    with get_conn() as conn:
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
                    first_day_open,
                    Decimal(str(round(cash, 2))),
                    Decimal(str(round(STARTING_EQUITY, 2))),
                    Decimal("0.00"),
                ),
            )
        conn.commit()

    prev_close_dt = first_day_open - timedelta(days=2)

    for td in trading_days:
        eod_dt = datetime(td.year, td.month, td.day, 21, 0, tzinfo=timezone.utc)
        now_utc = datetime.now(timezone.utc).replace(microsecond=0)
        snap_dt = min(eod_dt, now_utc)
        approved_today = 0

        with get_conn() as conn:
            with conn.cursor() as cur:
                day_headlines = _select_day_headlines(
                    cur,
                    prev_close_dt,
                    snap_dt,
                    max_per_day,
                    td,
                    prices,
                    history_by_ticker,
                    positions,
                    last_stop_loss_day,
                )

        for news_id, ticker, headline, published_at in day_headlines:
            if calls_used >= max_calls:
                break
            bar = _latest_bar_on_or_before(prices, ticker, td)
            if bar is None:
                continue
            market_open_dt = datetime(td.year, td.month, td.day, 14, 30, tzinfo=timezone.utc)
            exec_price = bar["open"] if published_at <= market_open_dt else bar["vwap"]

            invested_mv = 0.0
            for pos_ticker, pos_state in positions.items():
                pos_bar = _latest_bar_on_or_before(prices, pos_ticker, td)
                mark = pos_bar["open"] if pos_bar else pos_state["avg_cost"]
                invested_mv += pos_state["qty"] * mark
            equity_now = cash + invested_mv
            cur_pos_qty = int(positions.get(ticker, {}).get("qty", 0))
            sma20, ret_5d, ret_20d = _historical_price_context(history_by_ticker, ticker, td)
            last_sl = last_stop_loss_day.get(ticker)
            in_cooldown = last_sl is not None and (td - last_sl).days < STOP_LOSS_COOLDOWN_DAYS
            ctx_parts = []
            if ret_5d is not None:
                ctx_parts.append(f"5d return: {ret_5d:+.2f}%")
            if ret_20d is not None:
                ctx_parts.append(f"20d return: {ret_20d:+.2f}%")
            if sma20 is not None:
                ctx_parts.append(f"20d SMA: ${sma20:.2f}")
            trend_line = f"Recent trend: {', '.join(ctx_parts)}\n" if ctx_parts else ""

            prompt = (
                f"Date: {td.isoformat()}\n"
                f"Ticker: {ticker}\n"
                f"Price: ${exec_price:.2f}\n"
                f"{trend_line}"
                f"Current position: {cur_pos_qty} shares\n"
                f"Available cash: ${cash:.2f}, Portfolio equity: ${equity_now:.2f}\n"
                f"Headline: {headline}\n"
                "Evaluate this breaking headline using only the information above. "
                "Propose action (buy, sell, or hold), integer share quantity (1-25 for buy/sell, 0 for hold), "
                "and concise reasoning grounded in the headline and recent price trend."
            )
            proposal = _propose_with_retry(client, prompt)
            calls_used += 1

            approved, checks = evaluate_guardrails(
                action=proposal.action,
                qty=proposal.qty,
                price=exec_price,
                equity=equity_now,
                cash=cash,
                current_position_qty=cur_pos_qty,
                approved_trades_today=approved_today,
                kill_switch=False,
                max_position_pct=MAX_POSITION_PCT,
                sma20=sma20,
                in_cooldown=in_cooldown,
            )

            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO decisions (
                            news_id, ticker, action, qty, reasoning, model, approved, guardrail_checks, created_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                            published_at,
                        ),
                    )
                    decision_id = cur.fetchone()[0]
                    if approved:
                        approved_today += 1
                        approved_total += 1
                        cash = _record_simulated_trade(
                            cur=cur,
                            account_id=account_id,
                            decision_id=decision_id,
                            ticker=ticker,
                            side=proposal.action.value,
                            qty=proposal.qty,
                            exec_price=exec_price,
                            trade_dt=published_at,
                            positions=positions,
                            cash=cash,
                        )
                conn.commit()
            print(
                f"{td} {ticker} {proposal.action.value} qty={proposal.qty} "
                f"price={exec_price:.2f} approved={approved}",
                flush=True,
            )
            time.sleep(0.35)

        for pos_ticker in sorted(list(positions.keys())):
            pos_state = positions[pos_ticker]
            qty = int(pos_state["qty"])
            avg_cost = float(pos_state["avg_cost"])
            if qty <= 0 or avg_cost <= 0:
                continue
            pos_bar = _latest_bar_on_or_before(prices, pos_ticker, td)
            if pos_bar is None:
                continue
            close_price = pos_bar["close"]
            pnl_pct = (close_price - avg_cost) / avg_cost
            rule = None
            if pnl_pct <= stop_loss_pct:
                rule = "stop_loss"
                reasoning = (
                    f"Stop-loss triggered at {pnl_pct * 100:.2f}% "
                    f"(threshold {stop_loss_pct * 100:.2f}%, close ${close_price:.2f} vs avg ${avg_cost:.2f})."
                )
            elif pnl_pct >= take_profit_pct:
                rule = "take_profit"
                reasoning = (
                    f"Take-profit triggered at +{pnl_pct * 100:.2f}% "
                    f"(threshold +{take_profit_pct * 100:.2f}%, close ${close_price:.2f} vs avg ${avg_cost:.2f})."
                )
            if rule is None:
                continue
            checks = {
                "kill_switch_off": True,
                "sell_shares_available": True,
                rule: True,
            }
            with get_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO decisions (
                            news_id, ticker, action, qty, reasoning, model, approved, guardrail_checks, created_at
                        )
                        VALUES (NULL, %s, 'sell', %s, %s, 'risk_rules', TRUE, %s, %s)
                        RETURNING id
                        """,
                        (pos_ticker, qty, reasoning, json.dumps(checks), snap_dt),
                    )
                    decision_id = cur.fetchone()[0]
                    cash = _record_simulated_trade(
                        cur=cur,
                        account_id=account_id,
                        decision_id=decision_id,
                        ticker=pos_ticker,
                        side="sell",
                        qty=qty,
                        exec_price=close_price,
                        trade_dt=snap_dt,
                        positions=positions,
                        cash=cash,
                    )
                conn.commit()
            approved_total += 1
            risk_exits_total += 1
            if rule == "stop_loss":
                last_stop_loss_day[pos_ticker] = td
            print(
                f"{td} {pos_ticker} RISK_EXIT {rule} qty={qty} close={close_price:.2f} pnl={pnl_pct * 100:+.2f}%",
                flush=True,
            )

        eod_mv = 0.0
        for pos_ticker, pos_state in positions.items():
            pos_bar = _latest_bar_on_or_before(prices, pos_ticker, td)
            mark = pos_bar["close"] if pos_bar else pos_state["avg_cost"]
            eod_mv += pos_state["qty"] * mark
        eod_equity = cash + eod_mv
        eod_pnl = eod_equity - STARTING_EQUITY

        with get_conn() as conn:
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
                        snap_dt,
                        Decimal(str(round(cash, 2))),
                        Decimal(str(round(eod_equity, 2))),
                        Decimal(str(round(eod_pnl, 2))),
                    ),
                )
            conn.commit()
        print(
            f"EOD {td}: cash={cash:.2f} equity={eod_equity:.2f} pnl={eod_pnl:+.2f} open_positions={len(positions)}",
            flush=True,
        )
        prev_close_dt = snap_dt

    print(
        f"replay_complete days={len(trading_days)} calls={calls_used} approved={approved_total} "
        f"risk_exits={risk_exits_total} final_equity={eod_equity:.2f} final_pnl={eod_pnl:+.2f}",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--max-per-day", type=int, default=2)
    parser.add_argument("--max-calls", type=int, default=125)
    parser.add_argument("--no-reset", action="store_true")
    args = parser.parse_args()
    replay(
        days=args.days,
        max_per_day=args.max_per_day,
        max_calls=args.max_calls,
        reset=not args.no_reset,
    )


if __name__ == "__main__":
    main()

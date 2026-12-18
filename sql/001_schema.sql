BEGIN;

CREATE TABLE IF NOT EXISTS tickers (
    ticker       TEXT PRIMARY KEY,
    cik          TEXT UNIQUE,
    company_name TEXT,
    is_watchlist BOOLEAN NOT NULL DEFAULT TRUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (ticker = upper(ticker)),
    CHECK (cik IS NULL OR cik ~ '^[0-9]{10}$')
);

CREATE TABLE IF NOT EXISTS raw_news (
    id           BIGINT NOT NULL,
    ticker       TEXT NOT NULL REFERENCES tickers(ticker),
    headline     TEXT NOT NULL,
    summary      TEXT,
    source       TEXT,
    author       TEXT,
    url          TEXT,
    published_at TIMESTAMPTZ NOT NULL,
    updated_at   TIMESTAMPTZ,
    payload      JSONB NOT NULL,
    ingested_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (id, ticker)
);

CREATE TABLE IF NOT EXISTS news_events (
    news_id      BIGINT NOT NULL,
    ticker       TEXT NOT NULL REFERENCES tickers(ticker),
    headline     TEXT NOT NULL,
    summary      TEXT,
    source       TEXT,
    url          TEXT,
    published_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (news_id, ticker),
    FOREIGN KEY (news_id, ticker) REFERENCES raw_news(id, ticker)
);

CREATE TABLE IF NOT EXISTS raw_prices (
    ticker      TEXT NOT NULL REFERENCES tickers(ticker),
    ts          TIMESTAMPTZ NOT NULL,
    open        NUMERIC NOT NULL,
    high        NUMERIC NOT NULL,
    low         NUMERIC NOT NULL,
    close       NUMERIC NOT NULL,
    volume      BIGINT NOT NULL,
    trade_count BIGINT,
    vwap        NUMERIC,
    payload     JSONB NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, ts),
    CHECK (open > 0 AND high > 0 AND low > 0 AND close > 0),
    CHECK (high >= low),
    CHECK (volume >= 0),
    CHECK (trade_count IS NULL OR trade_count >= 0),
    CHECK (vwap IS NULL OR vwap > 0)
);

CREATE TABLE IF NOT EXISTS minute_bars (
    ticker      TEXT NOT NULL REFERENCES tickers(ticker),
    ts          TIMESTAMPTZ NOT NULL,
    open        NUMERIC NOT NULL,
    high        NUMERIC NOT NULL,
    low         NUMERIC NOT NULL,
    close       NUMERIC NOT NULL,
    volume      BIGINT NOT NULL,
    trade_count BIGINT,
    vwap        NUMERIC,
    PRIMARY KEY (ticker, ts),
    FOREIGN KEY (ticker, ts) REFERENCES raw_prices(ticker, ts),
    CHECK (open > 0 AND high > 0 AND low > 0 AND close > 0),
    CHECK (high >= low),
    CHECK (volume >= 0)
);

CREATE TABLE IF NOT EXISTS daily_bars (
    ticker      TEXT NOT NULL REFERENCES tickers(ticker),
    trade_date  DATE NOT NULL,
    open        NUMERIC NOT NULL,
    high        NUMERIC NOT NULL,
    low         NUMERIC NOT NULL,
    close       NUMERIC NOT NULL,
    volume      BIGINT NOT NULL,
    trade_count BIGINT,
    vwap        NUMERIC,
    ingested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, trade_date),
    CHECK (open > 0 AND high > 0 AND low > 0 AND close > 0),
    CHECK (high >= low),
    CHECK (volume >= 0),
    CHECK (trade_count IS NULL OR trade_count >= 0),
    CHECK (vwap IS NULL OR vwap > 0)
);

CREATE TABLE IF NOT EXISTS raw_filings (
    accession_no     TEXT PRIMARY KEY,
    cik              TEXT NOT NULL,
    ticker           TEXT REFERENCES tickers(ticker),
    form             TEXT NOT NULL,
    filing_date      DATE NOT NULL,
    report_date      DATE,
    primary_document TEXT,
    payload          JSONB NOT NULL,
    ingested_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (cik ~ '^[0-9]{10}$')
);

CREATE TABLE IF NOT EXISTS filings (
    accession_no     TEXT PRIMARY KEY REFERENCES raw_filings(accession_no),
    cik              TEXT NOT NULL,
    ticker           TEXT REFERENCES tickers(ticker),
    form             TEXT NOT NULL,
    filing_date      DATE NOT NULL,
    report_date      DATE,
    primary_document TEXT,
    CHECK (cik ~ '^[0-9]{10}$')
);

CREATE TABLE IF NOT EXISTS accounts (
    account_id   BIGSERIAL PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE,
    broker       TEXT NOT NULL DEFAULT 'alpaca_paper',
    cash         NUMERIC NOT NULL DEFAULT 100000,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS decisions (
    id               BIGSERIAL PRIMARY KEY,
    news_id          BIGINT,
    ticker           TEXT NOT NULL REFERENCES tickers(ticker),
    action           TEXT NOT NULL CHECK (action IN ('buy', 'sell', 'hold')),
    qty              INT NOT NULL CHECK (qty >= 0),
    reasoning        TEXT,
    model            TEXT,
    approved         BOOLEAN NOT NULL,
    guardrail_checks JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (news_id, ticker) REFERENCES news_events(news_id, ticker)
);

CREATE TABLE IF NOT EXISTS orders (
    id              BIGSERIAL PRIMARY KEY,
    account_id      BIGINT NOT NULL REFERENCES accounts(account_id),
    decision_id     BIGINT REFERENCES decisions(id),
    broker_order_id TEXT UNIQUE,
    ticker          TEXT NOT NULL REFERENCES tickers(ticker),
    side            TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    order_type      TEXT NOT NULL DEFAULT 'market'
                    CHECK (order_type IN ('market', 'limit')),
    qty             INT NOT NULL CHECK (qty > 0),
    limit_price     NUMERIC CHECK (limit_price IS NULL OR limit_price > 0),
    status          TEXT NOT NULL DEFAULT 'submitted'
                    CHECK (status IN ('submitted', 'filled', 'partially_filled',
                                      'canceled', 'rejected', 'expired')),
    submitted_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS fills (
    id            BIGSERIAL PRIMARY KEY,
    order_id      BIGINT NOT NULL REFERENCES orders(id),
    broker_fill_id TEXT UNIQUE,
    ticker        TEXT NOT NULL REFERENCES tickers(ticker),
    side          TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    qty           INT NOT NULL CHECK (qty > 0),
    price         NUMERIC NOT NULL CHECK (price > 0),
    filled_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS positions (
    account_id BIGINT NOT NULL REFERENCES accounts(account_id),
    ticker     TEXT NOT NULL REFERENCES tickers(ticker),
    qty        INT NOT NULL,
    avg_cost   NUMERIC NOT NULL CHECK (avg_cost >= 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, ticker)
);

CREATE TABLE IF NOT EXISTS portfolio_snapshots (
    account_id BIGINT NOT NULL REFERENCES accounts(account_id),
    ts         TIMESTAMPTZ NOT NULL,
    cash       NUMERIC NOT NULL,
    equity     NUMERIC NOT NULL,
    pnl        NUMERIC NOT NULL,
    PRIMARY KEY (account_id, ts)
);

CREATE TABLE IF NOT EXISTS dq_results (
    id         BIGSERIAL PRIMARY KEY,
    check_name TEXT NOT NULL,
    run_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    passed     BOOLEAN NOT NULL,
    detail     TEXT
);

CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO app_settings (key, value)
VALUES ('kill_switch', 'false'::jsonb)
ON CONFLICT (key) DO NOTHING;

CREATE INDEX IF NOT EXISTS idx_raw_news_published_at
    ON raw_news (published_at DESC);
CREATE INDEX IF NOT EXISTS idx_news_events_ticker_published
    ON news_events (ticker, published_at DESC);
CREATE INDEX IF NOT EXISTS idx_raw_prices_ts
    ON raw_prices (ts DESC);
CREATE INDEX IF NOT EXISTS idx_daily_bars_trade_date
    ON daily_bars (trade_date DESC);
CREATE INDEX IF NOT EXISTS idx_filings_ticker_filing_date
    ON filings (ticker, filing_date DESC);
CREATE INDEX IF NOT EXISTS idx_decisions_created_at
    ON decisions (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_account_submitted
    ON orders (account_id, submitted_at DESC);
CREATE INDEX IF NOT EXISTS idx_dq_results_check_run
    ON dq_results (check_name, run_at DESC);

COMMIT;

BEGIN;

INSERT INTO news_events (news_id, ticker, headline, summary, source, url, published_at)
SELECT id, ticker, headline, summary, source, url, published_at
FROM raw_news
ON CONFLICT (news_id, ticker) DO NOTHING;

INSERT INTO minute_bars (ticker, ts, open, high, low, close, volume, trade_count, vwap)
SELECT ticker, ts, open, high, low, close, volume, trade_count, vwap
FROM raw_prices
ON CONFLICT (ticker, ts) DO NOTHING;

INSERT INTO filings (accession_no, cik, ticker, form, filing_date, report_date, primary_document)
SELECT accession_no, cik, ticker, form, filing_date, report_date, primary_document
FROM raw_filings
ON CONFLICT (accession_no) DO NOTHING;

COMMIT;

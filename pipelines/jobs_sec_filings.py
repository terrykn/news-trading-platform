import json
import os
import time

import requests

from common.db import get_conn, run_sql_file
from common.watchlist import WATCHLIST


def _sec_headers():
    user_agent = os.environ.get("SEC_USER_AGENT", "NewsFlow Research research@newsflow.local")
    return {
        "User-Agent": user_agent,
        "Accept-Encoding": "gzip, deflate",
    }


def ticker_to_cik():
    resp = requests.get(
        "https://www.sec.gov/files/company_tickers.json",
        headers=_sec_headers(),
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    return {row["ticker"].upper(): str(row["cik_str"]).zfill(10) for row in data.values()}


def load_filings(max_per_ticker: int = 25):
    ciks = ticker_to_cik()
    inserted = 0
    with get_conn() as conn:
        with conn.cursor() as cur:
            for ticker in WATCHLIST:
                cik = ciks[ticker]
                cur.execute(
                    """
                    INSERT INTO tickers (ticker, cik, is_watchlist)
                    VALUES (%s, %s, TRUE)
                    ON CONFLICT (ticker) DO UPDATE SET
                        cik = EXCLUDED.cik,
                        updated_at = now()
                    """,
                    (ticker, cik),
                )
                resp = requests.get(
                    f"https://data.sec.gov/submissions/CIK{cik}.json",
                    headers=_sec_headers(),
                    timeout=30,
                )
                resp.raise_for_status()
                recent = resp.json()["filings"]["recent"]
                forms = recent.get("form", [])
                accessions = recent.get("accessionNumber", [])
                filing_dates = recent.get("filingDate", [])
                report_dates = recent.get("reportDate", [])
                primary_docs = recent.get("primaryDocument", [])
                kept = 0
                for idx in range(len(forms)):
                    form = forms[idx]
                    if form not in ("10-K", "10-Q", "8-K"):
                        continue
                    accession_no = accessions[idx]
                    filing_date = filing_dates[idx]
                    report_date = report_dates[idx] if idx < len(report_dates) and report_dates[idx] else None
                    primary_doc = primary_docs[idx] if idx < len(primary_docs) and primary_docs[idx] else None
                    payload = {
                        "ticker": ticker,
                        "cik": cik,
                        "accessionNumber": accession_no,
                        "form": form,
                        "filingDate": filing_date,
                        "reportDate": report_date,
                        "primaryDocument": primary_doc,
                    }
                    cur.execute(
                        """
                        INSERT INTO raw_filings (
                            accession_no, cik, ticker, form, filing_date, report_date, primary_document, payload
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (accession_no) DO NOTHING
                        """,
                        (
                            accession_no,
                            cik,
                            ticker,
                            form,
                            filing_date,
                            report_date,
                            primary_doc,
                            json.dumps(payload),
                        ),
                    )
                    inserted += cur.rowcount
                    kept += 1
                    if kept >= max_per_ticker:
                        break
                time.sleep(0.15)
            cur.execute(
                "INSERT INTO dq_results (check_name, passed, detail) VALUES (%s, %s, %s)",
                ("sec_filings_load", True, f"{inserted} new filings"),
            )
        conn.commit()
    run_sql_file("sql/002_transforms.sql")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM raw_filings")
            raw_count = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM filings")
            modeled_count = cur.fetchone()[0]
    print(f"inserted_new={inserted} raw_filings={raw_count} modeled_filings={modeled_count}")
    return inserted


if __name__ == "__main__":
    load_filings()

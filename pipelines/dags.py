from datetime import date, datetime, timedelta

from airflow.decorators import dag, task

from pipelines.dq_checks import run_checks
from pipelines.jobs_daily_bars import load_bars
from pipelines.jobs_sec_filings import load_filings

default_args = {
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
}


@dag(
    schedule="0 6 * * 1-5",
    start_date=datetime(2026, 1, 1),
    catchup=False,
    default_args=default_args,
    tags=["NewsFlow"],
)
def daily_bars_dag():
    @task
    def run_bars(ds=None):
        return load_bars(date.fromisoformat(ds))

    @task
    def run_dq():
        return run_checks()

    run_bars() >> run_dq()


@dag(
    schedule="0 7 * * 1-5",
    start_date=datetime(2026, 1, 1),
    catchup=False,
    default_args=default_args,
    tags=["NewsFlow"],
)
def sec_filings_dag():
    @task
    def run_filings():
        return load_filings()

    @task
    def run_dq():
        return run_checks()

    run_filings() >> run_dq()


daily_bars_dag()
sec_filings_dag()

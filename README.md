# NewsFlow

NewsFlow is a news-driven paper-trading platform that ingests market news, intraday and daily price bars, and SEC filings into PostgreSQL, evaluates headlines with Gemini under deterministic Python risk guardrails, executes paper orders through Alpaca, and serves a real-time web dashboard through FastAPI.

## How It Works

1. **Market Data & News Ingestion**: Producers stream watchlist news and 1-minute bars through Kafka (`news.raw`, `prices.raw`) into append-only raw tables (`raw_news`, `raw_prices`), with consumer offsets committed only after PostgreSQL commits. Airflow runs scheduled weekday batch jobs for daily bars (`daily_bars`) and SEC EDGAR filings (`raw_filings`).
2. **SQL Modeling & Data Quality**: SQL transforms (`sql/002_transforms.sql`) build modeled tables (`news_events`, `minute_bars`, `filings`) from raw tables. Data-quality checks (`pipelines/dq_checks.py`) validate freshness, price sanity, ticker coverage, duplicates, and raw-to-modeled parity, logging results to `dq_results`.
3. **Trade Decisions & Guardrails**: `pipelines/decisions.py` evaluates unseen headlines with Gemini structured outputs and runs deterministic Python guardrails (persisted kill switch in `app_settings`, daily call and trade caps, position size limits, cash and share checks). Every proposal—approved or rejected—is logged to `decisions` with a join to its triggering headline. Approved trades route to Alpaca Paper and update `orders`, `fills`, `positions`, and account cash.
4. **Portfolio & Monitoring**: `pipelines/pnl.py` computes mark-to-market equity and P&L snapshots into `portfolio_snapshots`. `api/main.py` exposes REST endpoints consumed by the React frontend (`app/`), and `pipelines/emit_metrics.py` sends operational metrics to Datadog via DogStatsD. A companion Databricks notebook (`databricks/newsflow_medallion.ipynb`) provides a bronze/silver/gold Delta Lake mirror.

## How to Run Locally

1. Create a `.env` file in the project root with:
   `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `GEMINI_API_KEY`, `DATADOG_API_KEY`, and `ADMIN_API_KEY`.
2. Start local infrastructure:
   ```bash
   docker compose up -d
   ```
3. Create a Python virtual environment and install dependencies:
   ```bash
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements-pipelines.txt
   ```
4. Initialize the database schema and seed the watchlist and paper account:
   ```bash
   docker compose exec -T postgres psql -U $POSTGRES_USER -d $POSTGRES_DB < sql/001_schema.sql
   python -m common.seed
   ```
5. Create Kafka topics and run pipelines:
   ```bash
   docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --create --if-not-exists --topic news.raw --partitions 3 --replication-factor 1 --bootstrap-server localhost:9092
   docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --create --if-not-exists --topic prices.raw --partitions 3 --replication-factor 1 --bootstrap-server localhost:9092
   python -m pipelines.jobs_daily_bars
   python -m pipelines.jobs_sec_filings
   python -m producer.produce_news
   python -m consumer.consume_news
   python -m pipelines.dq_checks
   python -m pipelines.decisions
   python -m pipelines.pnl
   ```
6. Start the API and frontend:
   ```bash
   uvicorn api.main:app --port 8000
   ```
   ```bash
   cd app
   npm install
   npm run dev
   ```

## How to Deploy

1. **Supabase**: Create a PostgreSQL project and copy the **Session Pooler** connection URI (`postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres?sslmode=require`).
2. **GitHub Actions**: Add repository secrets `DATABASE_URL`, `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, and `GEMINI_API_KEY`. Run the **NewsFlow Cloud Pipeline** workflow (`.github/workflows/pipeline.yml`) once manually to initialize the schema and seed data; it then runs automatically on weekdays during market hours.
3. **Vercel**: Import this GitHub repository with Root Directory `.` and Framework Preset **Other** (`vercel.json` builds `app/` and deploys `api/main.py` under `/api/*`). Set environment variables `DATABASE_URL` and `ADMIN_API_KEY`, then deploy.

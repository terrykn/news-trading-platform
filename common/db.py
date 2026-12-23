import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

try:
    import psycopg as _db_driver
    _IS_PSYCOPG3 = True
except ImportError:
    import psycopg2 as _db_driver
    _IS_PSYCOPG3 = False

ROOT_DIR = Path(__file__).resolve().parent.parent


def get_conn():
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if database_url:
        if "sslmode=" not in database_url and "localhost" not in database_url and "127.0.0.1" not in database_url:
            sep = "&" if "?" in database_url else "?"
            database_url = f"{database_url}{sep}sslmode=require"
        if _IS_PSYCOPG3:
            return _db_driver.connect(database_url, prepare_threshold=None)
        return _db_driver.connect(database_url)
    return _db_driver.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
    )


def run_sql_file(relative_path: str):
    sql_path = ROOT_DIR / relative_path
    sql_text = sql_path.read_text(encoding="utf-8")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql_text)
        conn.commit()

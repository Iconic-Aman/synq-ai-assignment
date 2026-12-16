import os
import secrets
from pathlib import Path
import psycopg
import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from app.auth import hash_token
from app.db import close_pool
from app.main import app

load_dotenv()

MIGRATION_SQL = Path("migrations/001_init.sql").read_text(encoding="utf-8")
IDENTITIES = [
    ("alder", "feed", "alder_feed"),
    ("alder", "operations", "alder_ops"),
    ("alder", "finance", "alder_fin"),
    ("birch", "feed", "birch_feed"),
    ("birch", "operations", "birch_ops"),
    ("birch", "finance", "birch_fin"),
]


@pytest.fixture(scope="session", autouse=True)
def _setup_db():
    db_url = os.getenv("TEST_DATABASE_URL")
    if not db_url:
        pytest.skip("TEST_DATABASE_URL is not set")
    os.environ["DATABASE_URL_POOLED"] = db_url
    with psycopg.connect(db_url, prepare_threshold=None) as conn:
        conn.execute(MIGRATION_SQL)
    yield
    close_pool()


@pytest.fixture()
def tokens(_setup_db) -> dict[str, str]:
    db_url = os.environ["TEST_DATABASE_URL"]
    issued: dict[str, str] = {}
    with psycopg.connect(db_url, prepare_threshold=None) as conn:
        with conn.transaction():
            conn.execute("TRUNCATE api_credentials, events, documents")
            for company, role, label in IDENTITIES:
                tok = secrets.token_urlsafe(24)
                conn.execute(
                    "INSERT INTO api_credentials (token_hash, company, role, label) "
                    "VALUES (%s, %s, %s, %s)",
                    (hash_token(tok), company, role, label),
                )
                issued[label] = tok
    return issued


@pytest.fixture()
def client(tokens) -> TestClient:
    return TestClient(app)


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}

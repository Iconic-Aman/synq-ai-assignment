import os
import random
import threading
from concurrent.futures import ThreadPoolExecutor
import psycopg
from app.ingest import ConflictError, ingest_event
from app.schemas import EventRequest


def _run_ingest(db_url: str, barrier: threading.Barrier, company: str, ev: EventRequest) -> str:
    with psycopg.connect(db_url, prepare_threshold=None) as conn:
        barrier.wait()
        try:
            return ingest_event(conn, company, ev)
        except ConflictError:
            return "conflict"


def test_concurrent_revisions_highest_wins(tokens):
    db_url = os.environ["TEST_DATABASE_URL"]
    revs = list(range(1, 21))
    random.shuffle(revs)
    barrier = threading.Barrier(20)
    events = [
        EventRequest(event_id=f"e-{r}", document_id="doc-race", revision=r, operation="upsert", supplier="Kite", visibility="operations", excerpt=f"Payment terms: net {r} days.")
        for r in revs
    ]
    with ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(lambda ev: _run_ingest(db_url, barrier, "alder", ev), events))

    assert all(r in ("applied", "stale") for r in results)
    with psycopg.connect(db_url, prepare_threshold=None) as conn:
        rev = conn.execute("SELECT current_revision FROM documents WHERE company='alder' AND document_id='doc-race'").fetchone()[0]
        count = conn.execute("SELECT count(*) FROM events WHERE company='alder' AND document_id='doc-race'").fetchone()[0]
    assert rev == 20 and count == 20


def test_concurrent_same_event_id(tokens):
    db_url = os.environ["TEST_DATABASE_URL"]
    barrier = threading.Barrier(10)
    ev = EventRequest(event_id="same-id", document_id="doc-dup", revision=1, operation="upsert", supplier="Kite", visibility="operations", excerpt="Payment terms: net 30 days.")
    with ThreadPoolExecutor(max_workers=10) as ex:
        results = list(ex.map(lambda _: _run_ingest(db_url, barrier, "alder", ev), range(10)))

    assert results.count("applied") == 1
    assert results.count("retry") == 9


def test_concurrent_same_revision_conflict(tokens):
    db_url = os.environ["TEST_DATABASE_URL"]
    barrier = threading.Barrier(2)
    ev1 = EventRequest(event_id="c-1", document_id="doc-conf", revision=1, operation="upsert", supplier="Kite", visibility="operations", excerpt="Payment terms: net 30 days.")
    ev2 = EventRequest(event_id="c-2", document_id="doc-conf", revision=1, operation="upsert", supplier="Kite", visibility="operations", excerpt="Payment terms: net 45 days.")
    with ThreadPoolExecutor(max_workers=2) as ex:
        results = sorted(ex.map(lambda ev: _run_ingest(db_url, barrier, "alder", ev), [ev1, ev2]))

    assert results == ["applied", "conflict"]

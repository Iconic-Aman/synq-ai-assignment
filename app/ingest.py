from psycopg import Connection
from app.schemas import EventRequest


class ConflictError(Exception):
    pass


def _business_tuple(ev: EventRequest) -> tuple[str, str | None, str | None, str | None]:
    return (ev.operation, ev.supplier, ev.visibility, ev.excerpt)


def _full_tuple(ev: EventRequest) -> tuple[str, int, str, str | None, str | None, str | None]:
    return (ev.document_id, ev.revision, ev.operation, ev.supplier, ev.visibility, ev.excerpt)


def _write_document(conn: Connection, company: str, ev: EventRequest) -> None:
    state = "active" if ev.operation == "upsert" else "withdrawn"
    conn.execute(
        """
        INSERT INTO documents (company, document_id, current_revision, state, supplier, visibility, excerpt)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (company, document_id) DO UPDATE SET
            current_revision = EXCLUDED.current_revision,
            state = EXCLUDED.state,
            supplier = EXCLUDED.supplier,
            visibility = EXCLUDED.visibility,
            excerpt = EXCLUDED.excerpt,
            updated_at = now()
        WHERE documents.current_revision < EXCLUDED.current_revision
        """,
        (company, ev.document_id, ev.revision, state, ev.supplier, ev.visibility, ev.excerpt),
    )


def ingest_event(conn: Connection, company: str, ev: EventRequest) -> str:
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{company}\0{ev.document_id}",))

        inserted = conn.execute(
            """
            INSERT INTO events (company, event_id, document_id, revision, operation, supplier, visibility, excerpt)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (company, event_id) DO NOTHING
            RETURNING event_id
            """,
            (company, ev.event_id, ev.document_id, ev.revision, ev.operation, ev.supplier, ev.visibility, ev.excerpt),
        ).fetchone()

        if inserted is None:
            old = conn.execute(
                "SELECT document_id, revision, operation, supplier, visibility, excerpt "
                "FROM events WHERE company = %s AND event_id = %s",
                (company, ev.event_id),
            ).fetchone()
            if old == _full_tuple(ev):
                return "retry"
            raise ConflictError()

        other = conn.execute(
            "SELECT operation, supplier, visibility, excerpt FROM events "
            "WHERE company = %s AND document_id = %s AND revision = %s AND event_id <> %s LIMIT 1",
            (company, ev.document_id, ev.revision, ev.event_id),
        ).fetchone()

        if other is not None:
            if other != _business_tuple(ev):
                raise ConflictError()
            status = "duplicate_revision"
        else:
            cur = conn.execute(
                "SELECT current_revision FROM documents WHERE company = %s AND document_id = %s",
                (company, ev.document_id),
            ).fetchone()
            if cur is None or ev.revision > cur[0]:
                _write_document(conn, company, ev)
                status = "applied"
            else:
                status = "stale"

        conn.execute(
            "UPDATE events SET status = %s WHERE company = %s AND event_id = %s",
            (status, company, ev.event_id),
        )
        return status

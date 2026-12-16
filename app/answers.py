import re
from psycopg import Connection

TERM = re.compile(r"Payment terms: net ([1-9][0-9]*) days\.")


def decide(rows: list[tuple[str, int, str]]) -> dict:
    hits = [
        (doc_id, rev, line, int(m.group(1)))
        for doc_id, rev, excerpt in rows
        for line in excerpt.splitlines()
        if (m := TERM.fullmatch(line))
    ]
    if not hits:
        return {"status": "insufficient_evidence", "citations": []}
    days = {h[3] for h in hits}
    cites = [{"document_id": d, "revision": r, "line": l} for d, r, l, _ in hits]
    if len(days) == 1:
        return {"status": "answered", "net_days": days.pop(), "citations": cites}
    return {"status": "conflicting_evidence", "citations": cites}


def answer_question(conn: Connection, company: str, role: str, supplier: str) -> dict:
    allowed = ["operations", "finance"] if role == "finance" else ["operations"]
    rows = conn.execute(
        """
        SELECT document_id, current_revision, excerpt
        FROM documents
        WHERE company = %s
          AND state = 'active'
          AND lower(btrim(supplier, E' \t\r\n')) = lower(btrim(%s, E' \t\r\n'))
          AND visibility = ANY(%s)
        ORDER BY document_id
        """,
        (company, supplier, allowed),
    ).fetchall()
    return decide(rows)

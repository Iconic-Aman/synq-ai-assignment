from tests.conftest import auth


def _ev(eid="e1", doc="d1", rev=1, op="upsert", sup="Kite", vis="operations", exc="Payment terms: net 30 days."):
    if op == "withdraw":
        return {"event_id": eid, "document_id": doc, "revision": rev, "operation": "withdraw"}
    return {
        "event_id": eid,
        "document_id": doc,
        "revision": rev,
        "operation": op,
        "supplier": sup,
        "visibility": vis,
        "excerpt": exc,
    }


def test_withdraw_marker_and_restore(client, tokens):
    h = auth(tokens["alder_feed"])
    assert client.post("/events", json=_ev("e1", "d1", 5, "withdraw"), headers=h).json() == {"status": "applied"}
    assert client.post("/events", json=_ev("e2", "d1", 4), headers=h).json() == {"status": "stale"}
    r = client.post("/answers", json={"supplier": "Kite", "question": "What are the payment terms?"}, headers=auth(tokens["alder_ops"]))
    assert r.json() == {"status": "insufficient_evidence", "citations": []}

    assert client.post("/events", json=_ev("e3", "d1", 6), headers=h).json() == {"status": "applied"}
    r = client.post("/answers", json={"supplier": "Kite", "question": "What are the payment terms?"}, headers=auth(tokens["alder_ops"]))
    assert r.json()["status"] == "answered"
    assert r.json()["net_days"] == 30


def test_retry_and_conflicts(client, tokens):
    h = auth(tokens["alder_feed"])
    assert client.post("/events", json=_ev("e1", "d1", 3), headers=h).json() == {"status": "applied"}
    # Reordered keys -> retry
    reordered = {"excerpt": "Payment terms: net 30 days.", "visibility": "operations", "supplier": "Kite", "operation": "upsert", "revision": 3, "document_id": "d1", "event_id": "e1"}
    assert client.post("/events", json=reordered, headers=h).json() == {"status": "retry"}
    # Same event_id, changed payload -> 409
    assert client.post("/events", json=_ev("e1", "d1", 3, exc="Payment terms: net 45 days."), headers=h).status_code == 409

    # Stale revision 2, then duplicate_revision, then conflicting stale revision 2 -> 409
    assert client.post("/events", json=_ev("e2", "d1", 2), headers=h).json() == {"status": "stale"}
    assert client.post("/events", json=_ev("e3", "d1", 2), headers=h).json() == {"status": "duplicate_revision"}
    assert client.post("/events", json=_ev("e4", "d1", 2, exc="Payment terms: net 61 days."), headers=h).status_code == 409


def test_malformed_inputs(client, tokens):
    h = auth(tokens["alder_feed"])
    assert client.post("/events", json={**_ev(), "extra": 1}, headers=h).status_code == 422
    assert client.post("/events", json=_ev(rev=0), headers=h).status_code == 422
    assert client.post("/events", json=_ev(vis="public"), headers=h).status_code == 422
    assert client.post("/events", json={**_ev(op="withdraw"), "supplier": "Kite"}, headers=h).status_code == 422

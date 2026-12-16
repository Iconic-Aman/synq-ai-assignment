from tests.conftest import auth

Q = "What are the payment terms?"


def _post_ev(client, tok, eid, doc, rev, sup="Kite Bearings", vis="operations", exc="Payment terms: net 30 days."):
    return client.post(
        "/events",
        json={"event_id": eid, "document_id": doc, "revision": rev, "operation": "upsert", "supplier": sup, "visibility": vis, "excerpt": exc},
        headers=auth(tok),
    )


def test_no_fallback_and_visibility(client, tokens):
    _post_ev(client, tokens["alder_feed"], "e1", "d1", 1, vis="operations", exc="Payment terms: net 30 days.")
    _post_ev(client, tokens["alder_feed"], "e2", "d1", 2, vis="finance", exc="Payment terms: net 45 days.")

    ops = client.post("/answers", json={"supplier": "  kite bearings ", "question": "  WHAT ARE THE PAYMENT TERMS? "}, headers=auth(tokens["alder_ops"]))
    unknown = client.post("/answers", json={"supplier": "Unknown Co", "question": Q}, headers=auth(tokens["alder_ops"]))
    assert ops.status_code == 200 and ops.json() == {"status": "insufficient_evidence", "citations": []}
    assert ops.json() == unknown.json()

    fin = client.post("/answers", json={"supplier": "Kite Bearings", "question": Q}, headers=auth(tokens["alder_fin"]))
    assert fin.json() == {
        "status": "answered",
        "net_days": 45,
        "citations": [{"document_id": "d1", "revision": 2, "line": "Payment terms: net 45 days."}],
    }


def test_conflicting_documents_and_bad_question(client, tokens):
    _post_ev(client, tokens["alder_feed"], "e1", "d1", 1, exc="Payment terms: net 30 days.")
    _post_ev(client, tokens["alder_feed"], "e2", "d2", 1, exc="Payment terms: net 45 days.")

    fin = client.post("/answers", json={"supplier": "Kite Bearings", "question": Q}, headers=auth(tokens["alder_fin"]))
    body = fin.json()
    assert body["status"] == "conflicting_evidence"
    assert "net_days" not in body
    assert len(body["citations"]) == 2

    assert client.post("/answers", json={"supplier": "Kite Bearings", "question": "Who is CEO?"}, headers=auth(tokens["alder_fin"])).status_code == 422

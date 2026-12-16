from tests.conftest import auth


def test_company_isolation(client, tokens):
    ev = {"event_id": "evt-1", "document_id": "doc-1", "revision": 1, "operation": "upsert", "supplier": "Kite", "visibility": "operations", "excerpt": "Payment terms: net 30 days."}
    assert client.post("/events", json=ev, headers=auth(tokens["alder_feed"])).status_code == 200
    assert client.post("/events", json={**ev, "excerpt": "Payment terms: net 90 days."}, headers=auth(tokens["birch_feed"])).status_code == 200

    alder = client.post("/answers", json={"supplier": "Kite", "question": "What are the payment terms?"}, headers=auth(tokens["alder_ops"])).json()
    birch = client.post("/answers", json={"supplier": "Kite", "question": "What are the payment terms?"}, headers=auth(tokens["birch_ops"])).json()
    assert alder["net_days"] == 30
    assert birch["net_days"] == 90


def test_role_and_token_enforcement(client, tokens):
    ev = {"event_id": "e1", "document_id": "d1", "revision": 1, "operation": "withdraw"}
    assert client.post("/events", json=ev).status_code == 401
    assert client.post("/events", json=ev, headers=auth("invalid")).status_code == 401
    assert client.post("/events", json=ev, headers=auth(tokens["alder_ops"])).status_code == 403
    assert client.post("/answers", json={"supplier": "Kite", "question": "What are the payment terms?"}, headers=auth(tokens["alder_feed"])).status_code == 403

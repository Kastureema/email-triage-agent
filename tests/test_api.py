def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_list_emails_uses_from_alias(client):
    data = client.get("/api/emails").json()
    assert len(data) == 4 and data[0]["from"] == "ceo@startup.com"


def test_triage_endpoint_returns_trace(client):
    email = client.get("/api/emails").json()[0]
    r = client.post("/api/triage", json=email)
    assert r.status_code == 200
    body = r.json()
    assert body["classification"] == "urgent" and body["research_invoked"] is True
    assert body["trace"][0]["tool"] == "lookup_thread_history"


def test_triage_rejects_malformed_email(client):
    assert client.post("/api/triage", json={"id": "x"}).status_code == 422


def test_batch_defaults_to_sample_inbox(client):
    items = client.post("/api/triage/batch", json={}).json()
    assert [i["email_id"] for i in items] == ["e1", "e2", "e3", "e4"]
    assert all(i["result"] and not i["error"] for i in items)

"""Базовые тесты каркаса: фикстуры читаются контрактами, mock-банк и FakeAgent работают."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from agent.fake_agent import FakeAgent
from agent.server import app as agent_app
from contracts.agent import ResponseKind
from contracts.bank import Balance, Client, Counterparty, Document
from mock_bank.app import app

FIX = Path(__file__).resolve().parent.parent / "data" / "fixtures"
bank = TestClient(app, headers={"Authorization": "Bearer demo-token", "X-Request-ID": "test"})


def test_fixtures_match_contracts():
    clients = [Client(**c) for c in json.loads((FIX / "clients.json").read_text(encoding="utf-8"))]
    assert len(clients) == 10
    balances = [Balance(**b) for b in json.loads((FIX / "balances.json").read_text(encoding="utf-8"))]
    assert all("." in b.balance for b in balances)
    for cps in json.loads((FIX / "counterparties.json").read_text(encoding="utf-8")).values():
        [Counterparty(**c) for c in cps]
    docs = json.loads((FIX / "documents.json").read_text(encoding="utf-8"))
    assert sum(len(v) for v in docs.values()) == 30
    for items in docs.values():
        [Document(**d) for d in items]


def test_bank_client_and_404():
    assert bank.get("/api/v1/clients/2000000020").status_code == 200
    r = bank.get("/api/v1/clients/1")
    assert r.status_code == 404
    assert r.json()["status"] == 404


def test_bank_documents():
    r = bank.get("/api/v1/clients/2000000020/documents")
    assert r.status_code == 200
    assert len(r.json()) == 8  # + 2 синтетических (B-18)


def test_fake_agent_confirmation_flow():
    a = FakeAgent()
    r = a.handle("s", 2000000020, "Повтори последний платёж Гамме")
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED and r.draft is not None
    assert a.confirm("s", r.draft.draft_id, approved=False).kind == ResponseKind.ANSWER


def test_fake_agent_clarifies():
    assert FakeAgent().handle("s", 2000000020, "переведи денег").kind == ResponseKind.CLARIFICATION


def test_agent_http_api():
    api = TestClient(agent_app)
    r = api.post(
        "/api/chat", json={"session_id": "s", "client_id": 2000000020, "message": "Повтори последний платёж Гамме"}
    )
    assert r.status_code == 200 and r.json()["kind"] == "confirmation_required"
    draft_id = r.json()["draft"]["draft_id"]
    r = api.post("/api/confirm", json={"session_id": "s", "draft_id": draft_id, "approved": False})
    assert r.json()["kind"] == "answer"
    clients = api.get("/api/clients").json()
    vasin = next(c for c in clients if c["id"] == 2000000020)
    assert [a["balance"] for a in vasin["accounts"]] == ["24950.00", "19830.00"]


def test_agent_documents_endpoint():
    docs = TestClient(agent_app).get("/api/documents", params={"client_id": 2000000020}).json()
    assert len(docs) == 8
    assert docs[0]["date"] == "18.11.2026" and docs[0]["amount"] == "6750.80"


def test_fake_agent_otp_flow(monkeypatch):
    monkeypatch.setenv("OTP_ENABLED", "1")
    a = FakeAgent()
    d = a.handle("s", 2000000020, "Повтори последний платёж Гамме").draft
    first = a.confirm("s", d.draft_id, True)
    assert first.kind == ResponseKind.OTP_REQUIRED and first.otp and first.otp.demo_code
    assert a.confirm("s", d.draft_id, True, "111111").otp.attempts_left == 2
    assert a.confirm("s", d.draft_id, True, first.otp.demo_code).kind == ResponseKind.ANSWER

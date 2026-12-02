"""Экраны сервера агента берут данные из mock-банка (а не из фикстур) + прогрев моделей."""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

import mock_bank.app as mock_app
from agent import server
from agent.bank_client import BankClient

CLIENT = 2000000020
ACCOUNT = "BY02BPSB30121962750139330010"
api = TestClient(server.app)


@pytest.fixture(autouse=True)
def bank(monkeypatch: pytest.MonkeyPatch) -> BankClient:
    mock_app.reset_state()
    http = TestClient(mock_app.app)
    monkeypatch.setattr(server, "bank_factory", lambda cid: BankClient(cid, session_id="ui", http=http))
    return BankClient(CLIENT, session_id="test", http=http)


def _balance(client_id: int = CLIENT, account: str = ACCOUNT) -> Decimal:
    clients = api.get("/api/clients").json()
    accounts = next(c for c in clients if c["id"] == client_id)["accounts"]
    return Decimal(next(a["balance"] for a in accounts if a["accountNumber"] == account))


def test_documents_from_bank() -> None:
    docs = api.get("/api/documents", params={"client_id": CLIENT}).json()
    assert len(docs) == 8  # + 2 синтетических октябрьских (B-18)
    assert docs[0]["date"] == "18.11.2026" and docs[0]["amount"] == "6750.80"


def test_signed_payment_visible_on_screens(bank: BankClient) -> None:
    before = _balance()
    doc_id = bank.create_document()
    bank.patch_document(
        doc_id,
        {
            "COMMON_COLUMNS_CUSTOMER_ACCOUNT": ACCOUNT,
            "COMMON_COLUMNS_AMOUNT": "100.00",
            "PAYMENT_PURPOSE": "Оплата",
            "COMMON_COLUMNS_CONTRAGENT": "ООО АСТРА",
            "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": "200000100",
            "COMMON_COLUMNS_CONTRAGENT_ACCOUNT": "BY02BPSB30121962750139330000",
        },
    )
    bank.sign_document(doc_id)

    docs = api.get("/api/documents", params={"client_id": CLIENT}).json()
    assert len(docs) == 9
    new = next(d for d in docs if d["id"] == doc_id)
    assert new["status_name"] == "Принят банком" and new["amount"] == "100.00"
    assert _balance() == before - Decimal("100.00")


def test_clients_have_names_and_accounts() -> None:
    clients = api.get("/api/clients").json()
    vasin = next(c for c in clients if c["id"] == CLIENT)
    assert [a["balance"] for a in vasin["accounts"]] == ["24950.00", "19830.00"]
    assert all(c["name"] for c in clients)


def _down_factory(client_id: int) -> BankClient:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    http = httpx.Client(base_url="http://bank.invalid", transport=httpx.MockTransport(handler))
    return BankClient(client_id, session_id="ui", http=http)


def test_bank_down_returns_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "bank_factory", _down_factory)
    endpoints = (
        api.get("/api/documents", params={"client_id": CLIENT}),
        api.get("/api/clients"),
        api.get("/api/briefing", params={"client_id": CLIENT}),
    )
    for r in endpoints:
        assert r.status_code == 503
        assert r.json()["detail"].startswith("Банк недоступен: ")


def test_incoming_payments_endpoint_and_access(bank: BankClient) -> None:
    items = bank.get_incoming_payments(date_from="2026-11-24", date_to="2026-11-24")
    assert len(items) == 3
    assert all(item["source"] == "synthetic" for item in items)
    total = sum(Decimal(item["amount"]) for item in items)
    assert total == Decimal("6170.50")
    assert bank.get_incoming_payments(date_from="2026-11-25", date_to="2026-11-25") == []

    http = TestClient(mock_app.app)
    headers = {
        "Authorization": "Bearer demo-token",
        "X-Client-Id": str(CLIENT),
        "X-Request-ID": "req-briefing-test",
    }
    denied = http.get("/api/v1/clients/2000000032/incoming-payments", headers=headers)
    assert denied.status_code == 403
    bad_range = http.get(
        f"/api/v1/clients/{CLIENT}/incoming-payments",
        params={"dateFrom": "2026-11-25", "dateTo": "2026-11-24"},
        headers=headers,
    )
    assert bad_range.status_code == 400


def test_morning_briefing_numbers_and_balance_shift(bank: BankClient) -> None:
    body = api.get("/api/briefing", params={"client_id": CLIENT}).json()
    assert body["today"] == "24.11.2026"
    assert body["incoming_count"] == 3
    assert body["incoming_total"] == "6170.50"
    assert body["scheduled_count"] == 2
    assert body["scheduled_total"] == "4340.30"
    assert body["verdict"] == "enough"
    assert body["currency"] == "BYN"
    before_proj = Decimal(body["projected_end_balance"])
    assert before_proj > Decimal("30000.00")

    doc_id = bank.create_document()
    bank.patch_document(
        doc_id,
        {
            "COMMON_COLUMNS_CUSTOMER_ACCOUNT": ACCOUNT,
            "COMMON_COLUMNS_AMOUNT": "100.00",
            "PAYMENT_PURPOSE": "Оплата",
            "COMMON_COLUMNS_CONTRAGENT": "ООО АСТРА",
            "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": "200000100",
            "COMMON_COLUMNS_CONTRAGENT_ACCOUNT": "BY02BPSB30121962750139330000",
        },
    )
    bank.sign_document(doc_id)

    after = api.get("/api/briefing", params={"client_id": CLIENT}).json()
    # Баланс уменьшился на 100 BYN, и новый ноябрьский платёж учтён в темпе расходов
    assert Decimal(after["projected_end_balance"]) < before_proj


def test_one_failing_client_does_not_break_clients(monkeypatch: pytest.MonkeyPatch, bank: BankClient) -> None:
    good = server.bank_factory

    def factory(client_id: int) -> BankClient:
        return _down_factory(client_id) if client_id == CLIENT else good(client_id)

    monkeypatch.setattr(server, "bank_factory", factory)
    r = api.get("/api/clients")
    assert r.status_code == 200
    assert next(c for c in r.json() if c["id"] == CLIENT)["accounts"] == []


def test_health_has_warmup() -> None:
    body = api.get("/api/health").json()
    assert body["status"] == "ok" and "agent" in body
    assert set(body["warmup"]) == {"llm", "whisper"}
    assert body["warmup"]["llm"] == "off"  # AGENT=fake — LLM не прогреваем


def _fake_llm(monkeypatch: pytest.MonkeyPatch, fail_times: int) -> list[float | None]:
    import agent.llm as llm_mod

    timeouts: list[float | None] = []

    class FakeLLM:
        def __init__(self, timeout: float | None = None) -> None:
            timeouts.append(timeout)

        def extract(self, message: str, names: list[str]) -> None:
            if len(timeouts) <= fail_times:
                raise TimeoutError("ReadTimeout")

    monkeypatch.setattr(llm_mod, "LLMClient", FakeLLM)
    monkeypatch.setattr(server.time, "sleep", lambda _s: None)
    return timeouts


def test_warmup_retry_then_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    timeouts = _fake_llm(monkeypatch, fail_times=1)
    server._warm_llm()
    assert server._warmup["llm"] == "ready"
    assert timeouts == [30.0, 30.0]


def test_warmup_two_failures_error(monkeypatch: pytest.MonkeyPatch) -> None:
    timeouts = _fake_llm(monkeypatch, fail_times=2)
    server._warm_llm()
    assert server._warmup["llm"] == "error"
    assert timeouts == [30.0, 30.0]

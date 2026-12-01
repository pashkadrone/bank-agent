"""L-01: клиент банка против mock-банка (через TestClient, без сети)."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient, BankError
from mock_bank.app import app


@pytest.fixture
def audit_file(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    monkeypatch.setenv("AUDIT_LOG", str(path))
    return path


def make_client(client_id: int = 2000000020) -> BankClient:
    return BankClient(client_id, session_id="test", http=TestClient(app))


def test_get_client_and_documents(audit_file):
    bank = make_client()
    assert bank.get_client().unp == "791006979"
    docs = bank.get_documents()
    assert len(docs) == 8  # 6 ноябрьских + 2 синтетических октябрьских (B-18)
    assert bank.last_call is not None
    assert bank.last_call.status == 200
    assert bank.last_call.source == "GET /api/v1/clients/2000000020/documents"


def test_balance(audit_file):
    bal = make_client().get_balance("BY02BPSB30121962750139330010")
    assert bal.balance == "24950.00"


def test_404_becomes_human_error(audit_file):
    with pytest.raises(BankError) as e:
        make_client(1).get_client()
    assert e.value.status == 404
    assert "не нашёл" in e.value.human_message
    assert not e.value.retryable


def test_audit_written(audit_file):
    bank = make_client()
    bank.get_client()
    with pytest.raises(BankError):
        make_client(1).get_client()
    events = [json.loads(line) for line in audit_file.read_text(encoding="utf-8").splitlines()]
    agent_events = [e for e in events if e["actor"] == "agent"]
    assert [e["event"] for e in agent_events] == ["api_call", "api_error"]
    assert all(e["request_id"] and "duration_ms" in e for e in agent_events)
    # Сквозной аудит: если mock-банк тоже пишет события (B-08), они связаны с агентом одним request_id.
    bank_events = [e for e in events if e["actor"] == "mock_bank"]
    if bank_events:
        assert {e["request_id"] for e in bank_events} == {e["request_id"] for e in agent_events}


def test_bank_down_is_503(audit_file):
    def boom(request):
        raise httpx.ConnectError("refused")

    bank = BankClient(2000000020, http=httpx.Client(base_url="http://x", transport=httpx.MockTransport(boom)))
    with pytest.raises(BankError) as e:
        bank.get_client()
    assert e.value.status == 503 and e.value.retryable


def test_business_reason_is_shown_for_422():
    err = BankError(422, "Недостаточно средств на счёте BY02: остаток 110.00, сумма 500.00", "/sign", "r")
    assert "Недостаточно средств" in err.human_message
    assert "проверьте реквизиты" in BankError(422, "", "/x", "r").human_message

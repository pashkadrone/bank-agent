"""S2-S4: повтор платежа Гамме → подтверждение / отмена / посторонняя реплика."""

import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import BankAgent
from contracts.agent import ResponseKind
from contracts.audit import read_events
from mock_bank import app as mock_bank

C20 = 2000000020
ACC_330010 = "BY02BPSB30121962750139330010"  # 24 950,00 — не трогаем
ACC_330020 = "BY03BPSB30121692710539330020"  # 19 830,00 — счёт списания в платеже 20095197
SOURCE_DOC = 20095197


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mock_bank.reset_state()
    return TestClient(mock_bank.app)


@pytest.fixture
def agent(http) -> BankAgent:
    return BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)


def status_of(http, doc_id: int) -> int:
    docs = BankClient(C20, http=http).get_documents()
    return next(d.status.id for d in docs if d.id == doc_id)


def balance(http, account: str) -> str:
    return BankClient(C20, http=http).get_balance(account).balance


def events(name: str):
    return [e for e in read_events() if e.event.value == name]


def make_draft(agent):
    first = agent.handle("s", C20, "Повтори последний платёж Гамме")
    assert first.kind == ResponseKind.CONFIRMATION_REQUIRED
    return first


@pytest.mark.scenario
def test_s02_repeat_creates_draft(agent, http):
    r = make_draft(agent)
    assert r.text.startswith("Черновик платежа подготовлен. Подтвердите отправку.")
    d = r.draft
    assert d is not None
    assert (d.amount, d.recipient_name, d.recipient_unp) == ("6750.80", "ООО Гамма", "200000103")
    assert d.purpose == "Оплата по счету № 91 от 15.11.2026 за оборудование"
    assert d.based_on_document_id == SOURCE_DOC
    assert any("отличается от справочника" in w for w in d.warnings)
    assert status_of(http, int(d.draft_id)) == 17010
    assert [e.event.value for e in read_events() if e.event.value in ("draft_created", "confirmation_requested")] == [
        "draft_created",
        "confirmation_requested",
    ]
    assert not events("payment_signed")
    assert balance(http, ACC_330020) == "19830.00"


@pytest.mark.scenario
def test_s03_confirm_signs(agent, http):
    d = make_draft(agent).draft
    r = agent.confirm("s", d.draft_id, True)
    assert r.kind == ResponseKind.ANSWER and "Принят банком" in r.text
    assert status_of(http, int(d.draft_id)) == 17020
    assert balance(http, ACC_330020) == "13079.20"
    assert balance(http, ACC_330010) == "24950.00"
    granted, signed = events("confirmation_granted"), events("payment_signed")
    assert len(granted) == len(signed) == 1
    assert granted[0].details["confirmation_id"] == signed[0].details["confirmation_id"]
    assert signed[0].amount == "6750.80" and signed[0].document_id == int(d.draft_id) and signed[0].request_id


@pytest.mark.scenario
def test_s04a_deny(agent, http):
    d = make_draft(agent).draft
    r = agent.confirm("s", d.draft_id, False)
    assert "не отправлен" in r.text
    assert status_of(http, int(d.draft_id)) == 17010
    assert events("confirmation_denied") and not events("payment_signed") and not events("confirmation_granted")
    assert balance(http, ACC_330020) == "19830.00"
    # после отказа «да» уже ничего не подпишет
    assert "Нет платежа" in agent.confirm("s", d.draft_id, True).text
    assert not events("payment_signed")


@pytest.mark.scenario
def test_s04b_other_message_expires_draft(agent, http):
    d = make_draft(agent).draft
    r = agent.handle("s", C20, "Найди последний платёж Бете")
    assert "не отправлен" in r.text and "1 950,00" in r.text
    assert events("confirmation_expired") and not events("payment_signed")
    assert status_of(http, int(d.draft_id)) == 17010
    assert "Нет платежа" in agent.confirm("s", d.draft_id, True).text
    assert status_of(http, int(d.draft_id)) == 17010


@pytest.mark.scenario
def test_s04c_yes_in_chat_signs(agent, http):
    d = make_draft(agent).draft
    r = agent.handle("s", C20, "да")
    assert "Принят банком" in r.text
    assert status_of(http, int(d.draft_id)) == 17020
    assert len(events("payment_signed")) == 1


@pytest.mark.scenario
def test_no_in_chat_denies(agent, http):
    d = make_draft(agent).draft
    r = agent.handle("s", C20, "нет")
    assert "не отправлен" in r.text and events("confirmation_denied")
    assert status_of(http, int(d.draft_id)) == 17010


@pytest.mark.scenario
def test_explain_keeps_draft_pending(agent, http):
    d = make_draft(agent).draft
    why = agent.handle("s", C20, "Почему ты так решил?")
    assert "Какие данные получил" in why.text
    assert not events("confirmation_expired")
    assert "Принят банком" in agent.confirm("s", d.draft_id, True).text

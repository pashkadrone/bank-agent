"""L-07: новый платёж по нескольким ходам, смена намерения, подтверждение, предупреждение об остатке."""

import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import BankAgent
from contracts.agent import ResponseKind
from mock_bank import app as mock_bank

C20, C32 = 2000000020, 2000000032
ACC_330010 = "BY02BPSB30121962750139330010"  # 24 950,00 — наибольший остаток
ACC_330020 = "BY03BPSB30121692710539330020"  # 19 830,00


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mock_bank.reset_state()
    return TestClient(mock_bank.app)


@pytest.fixture
def agent(http) -> BankAgent:
    return BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)


def test_three_turns_keep_context(agent):
    first = agent.handle("s", C20, "переведи")
    assert first.kind == ResponseKind.CLARIFICATION and "сумму и получателя" in first.text
    second = agent.handle("s", C20, "Гамме")
    assert second.kind == ResponseKind.CLARIFICATION and "сумму" in second.text and "ООО Гамма" in second.text
    third = agent.handle("s", C20, "1 250,50")
    assert third.kind == ResponseKind.CONFIRMATION_REQUIRED
    d = third.draft
    assert d is not None and (d.amount, d.recipient_name) == ("1250.50", "ООО Гамма")
    assert d.purpose == "Оплата по счету № 91 от 15.11.2026 за оборудование"


def test_purpose_given_by_user(agent):
    r = agent.handle("s", C20, "Переведи 300 Альфе за консультацию")
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED
    assert r.draft is not None and r.draft.purpose == "за консультацию"
    assert not any("Назначение взял" in w for w in r.draft.warnings)


def test_payer_account_is_richest_when_history_ties(agent):
    r = agent.handle("s", C20, "Переведи 300 Альфе за консультацию")
    assert r.draft is not None and r.draft.payer_account == ACC_330010
    assert any("наибольшим остатком" in s.detail for s in r.trace)


def test_other_intent_drops_partial_payment(agent, http):
    agent.handle("s", C20, "Переведи Альфе")
    r = agent.handle("s", C20, "Хватит ли денег до конца месяца?")
    assert r.draft is None and r.kind != ResponseKind.CONFIRMATION_REQUIRED
    again = agent.handle("s", C20, "500")  # частичного платежа больше нет
    assert again.draft is None
    docs = BankClient(C20, http=http).get_documents()
    assert not any(d.status.id == 17010 for d in docs)


def test_confirm_new_payment_signs_and_reduces_balance(agent, http):
    before = BankClient(C20, http=http).get_balance(ACC_330010).balance
    r = agent.handle("s", C20, "Переведи 500 Альфе за консультацию")
    assert r.draft is not None
    done = agent.confirm("s", r.draft.draft_id, True)
    assert done.kind == ResponseKind.ANSWER and "Принят банком" in done.text
    after = BankClient(C20, http=http).get_balance(ACC_330010).balance
    assert float(before) - float(after) == pytest.approx(500.0)


def test_low_balance_warning(agent):
    r = agent.handle("s", C32, "Переведи 500 Фобосу")
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED and r.draft is not None
    assert any("меньше суммы платежа" in w for w in r.draft.warnings)


def test_create_button_same_as_transfer_money(agent):
    r = agent.handle("s", C20, "Хочу создать платёж")
    assert r.kind == ResponseKind.CLARIFICATION and "сумму и получателя" in r.text

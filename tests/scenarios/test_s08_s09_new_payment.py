"""S8-S9: новый платёж с уточнениями — «Переведи денег», сумма <= 0, неизвестный получатель."""

import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import BankAgent
from contracts.agent import Basis, ResponseKind, StepKind
from mock_bank import app as mock_bank

C20 = 2000000020


@pytest.fixture
def agent(tmp_path, monkeypatch) -> BankAgent:
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mock_bank.reset_state()
    http = TestClient(mock_bank.app)
    return BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)


@pytest.mark.scenario
def test_s08_transfer_money_asks_amount_and_recipient(agent):
    r = agent.handle("s", C20, "Переведи денег")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert "сумму и получателя" in r.text and "не смогу подготовить платёж" in r.text
    assert any("Альфа" in s for s in r.suggestions)
    clarify = [s for s in r.trace if s.kind == StepKind.CLARIFY]
    assert clarify and clarify[0].basis == Basis.GAP and "платёжное поручение" in clarify[0].detail

    why = agent.explain("s")
    assert "платёжное поручение" in why.text and "Почему я задал вопрос" in why.text

    done = agent.handle("s", C20, "500 Альфе")
    assert done.kind == ResponseKind.CONFIRMATION_REQUIRED
    d = done.draft
    assert d is not None
    assert (d.amount, d.recipient_name) == ("500.00", "ООО Альфа")
    assert d.purpose == "Доплата по договору № 12 от 02.11.2026 за товары"  # из последнего платежа Альфе
    assert any("Назначение взял из прошлого платежа" in w for w in d.warnings)
    assert any(s.basis == Basis.ASSUMPTION and "назначение" in s.title.lower() for s in done.trace)
    assert any(s.kind == StepKind.CLARIFY for s in done.trace)  # вопрос остался в цепочке


@pytest.mark.scenario
def test_s09_negative_amount(agent):
    r = agent.handle("s", C20, "Переведи -500 Альфе")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert "Сумма должна быть больше нуля" in r.text
    assert any(s.kind == StepKind.VALIDATION and s.basis == Basis.USER for s in r.trace)
    done = agent.handle("s", C20, "500")
    assert done.kind == ResponseKind.CONFIRMATION_REQUIRED
    assert done.draft is not None and (done.draft.amount, done.draft.recipient_name) == ("500.00", "ООО Альфа")


@pytest.mark.scenario
def test_s09_unknown_recipient(agent):
    r = agent.handle("s", C20, "Переведи 500 Рогам и копытам")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert "Не нашёл получателя" in r.text and "Доступны" in r.text and "ООО Бета" in r.text
    done = agent.handle("s", C20, "Бете")
    assert done.kind == ResponseKind.CONFIRMATION_REQUIRED
    assert done.draft is not None and (done.draft.amount, done.draft.recipient_name) == ("500.00", "ООО Бета")

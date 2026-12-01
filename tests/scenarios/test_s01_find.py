"""S1: «Найди мой последний платёж поставщику» → уточнение → «Гамма» → ответ → «Почему?»."""

import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import BankAgent
from contracts.agent import ResponseKind, StepKind
from mock_bank import app as mock_bank


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    return BankAgent(
        bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=TestClient(mock_bank.app)), llm=None
    )


@pytest.mark.scenario
def test_s01_find_last_payment(agent):
    first = agent.handle("s1", 2000000020, "Найди мой последний платёж поставщику")
    assert first.kind == ResponseKind.CLARIFICATION
    assert "ООО Гамма" in first.suggestions

    second = agent.handle("s1", 2000000020, "Гамма")
    assert second.kind == ResponseKind.ANSWER
    assert "18.11.2026" in second.text
    assert "6 750,80" in second.text
    api = [s for s in second.trace if s.kind == StepKind.API_CALL]
    assert api and api[0].http_status == 200 and "/documents" in (api[0].source or "")

    why = agent.handle("s1", 2000000020, "Почему ты так решил?")
    assert "/documents" in why.text
    assert "Какие данные получил" in why.text

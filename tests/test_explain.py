"""L-10: «Почему ты так решил?» — объяснения по настоящим trace (BankAgent против mock-банка in-process)."""

import re

import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import BankAgent
from agent.explain import explain_response
from contracts.agent import AgentResponse, ResponseKind
from mock_bank import app as mock_bank

C20, C33 = 2000000020, 2000000033
MONEY = re.compile(r"\d[\d ]*,\d\d")


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mock_bank.reset_state()
    return TestClient(mock_bank.app)


@pytest.fixture
def agent(http) -> BankAgent:
    return BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)


def explain(agent: BankAgent, sid: str = "s") -> AgentResponse:
    state = agent._sessions[sid]
    return explain_response(state.last_trace, state.last_response)


def last_text(agent: BankAgent, sid: str = "s") -> str:
    response = agent._sessions[sid].last_response
    assert response is not None
    return response.text


def test_empty_trace():
    r = explain_response([], None)
    assert r.kind == ResponseKind.ANSWER and "Пока нечего объяснять" in r.text


def test_s1_clarify_then_found(agent):
    agent.handle("s", C20, "Найди мой последний платёж поставщику")
    agent.handle("s", C20, "Гамма")
    r = explain(agent)
    assert r.kind == ResponseKind.ANSWER and r.trace
    assert "Почему я задал вопрос" in r.text and "/documents" in r.text
    assert "6 750,80" in r.text and "самый поздний" in r.text and "18.11.2026" in r.text
    assert r.suggestions


def test_s2_draft(agent):
    agent.handle("s", C20, "Повтори последний платёж Гамме")
    r = explain(agent)
    assert "документ № 20095197" in r.text
    assert "Счёт списания" in r.text and "0020" in r.text
    assert "На что обратить внимание" in r.text and "отличается от справочника" in r.text
    assert "Черновик" in r.text and "НЕ отправлен" in r.text
    assert "может быть неверным, если вы хотели платить с другого счёта" in r.text
    assert "может быть неверным, если договор или счёт другой" in r.text
    assert r.suggestions == ["Подтверждаю", "Отмена"]


def test_s3_signed(agent):
    agent.handle("s", C20, "Повтори последний платёж Гамме")
    draft = agent._sessions["s"].pending_draft[0]
    agent.confirm("s", draft.draft_id, True)
    r = explain(agent)
    assert "после вашего подтверждения" in r.text and "Принят банком" in r.text
    assert "/sign" in r.text


def test_s4_denied(agent):
    agent.handle("s", C20, "Повтори последний платёж Гамме")
    draft = agent._sessions["s"].pending_draft[0]
    agent.confirm("s", draft.draft_id, False)
    r = explain(agent)
    assert "ничего не отправлено" in r.text and "отказались" in r.text


def test_s5_forecast(agent):
    agent.handle("s", C20, "Хватит ли мне денег до конца месяца?")
    r = explain(agent)
    for number in ("44 780,00", "4 340,30", "8 150,40", "12 490,70", "32 289,30"):
        assert number in r.text
    assert "может быть неверным" in r.text and "плановые платежи или поступления" in r.text
    assert "Чего не хватило" in r.text and "поступлени" in r.text and "занижен" in r.text
    assert "Итого" in r.text


def test_s7_no_history(agent):
    agent.handle("s", C33, "Хватит ли денег до конца месяца?")
    r = explain(agent)
    assert "нет истории" in r.text and "прогноз невозможен" in r.text
    assert "16 750,00" in r.text


def test_s8_clarify(agent):
    agent.handle("s", C20, "Переведи денег")
    r = explain(agent)
    assert "Почему я задал вопрос" in r.text and "сумм" in r.text and "получател" in r.text
    assert "ничего не отправляю" in r.text


def test_api_error_500(agent, http):
    http.post(
        "/_admin/faults",
        json={"path_contains": "/documents", "method": "GET", "status": 500, "times": 1, "mode": "error"},
    )
    agent.handle("s", C20, "Найди последний платёж Бете")
    r = explain(agent)
    assert "Что пошло не так" in r.text and "500" in r.text and "не смог" in r.text
    assert "Деньги не списаны" in r.text and r.suggestions == ["Повторить"]
    assert "Traceback" not in r.text


@pytest.mark.parametrize(
    ("client", "messages"),
    [
        (C20, ["Найди мой последний платёж поставщику", "Гамма"]),
        (C20, ["Хватит ли мне денег до конца месяца?"]),
        (C20, ["Повтори последний платёж Гамме"]),
    ],
)
def test_no_contradiction_with_main_answer(agent, client, messages):
    for message in messages:
        agent.handle("s", client, message)
    main = last_text(agent)
    why = explain(agent).text
    for amount in MONEY.findall(main):
        assert amount.strip() in why, amount
    for day in re.findall(r"\d\d\.\d\d\.\d{4}", main):
        assert day in why, day

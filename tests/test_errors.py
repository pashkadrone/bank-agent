"""L-09: сбои банка (D-004) и неоднозначности — спокойные ответы, «Повторить», trace. mock-банк in-process."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import mock_bank.app as mock_app
from agent import server
from agent.bank_client import BankClient
from agent.core import BankAgent
from agent.errors import describe_failure
from agent.intents import IntentType
from agent.llm import LLMUnavailable
from contracts.agent import AgentResponse, Basis, ResponseKind, StepKind

C20, C30 = 2000000020, 2000000030
FORBIDDEN_WORDS = ("Traceback", "None", "Error", "Exception", "HTTPStatusError")


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    monkeypatch.setattr(mock_app, "FAULT_TIMEOUT_SECONDS", 0.0)
    mock_app.reset_state()


@pytest.fixture
def admin() -> TestClient:
    return TestClient(mock_app.app)


@pytest.fixture
def agent() -> BankAgent:
    http = TestClient(mock_app.app)
    return BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)


def fault(admin: TestClient, path: str, method: str | None = None, **kw) -> None:
    body = {"path_contains": path, "method": method, "status": 500, "times": 1, "mode": "error", **kw}
    assert admin.post("/_admin/faults", json=body).status_code == 201


def assert_calm(r: AgentResponse) -> None:
    assert not any(w in r.text for w in FORBIDDEN_WORDS), r.text
    assert r.text.strip()


def error_steps(r: AgentResponse):
    return [s for s in r.trace if s.kind == StepKind.ERROR]


def test_s10_documents_500_then_retry(agent, admin):
    fault(admin, "/documents", "GET")
    r = agent.handle("a", C20, "Найди последний платёж Бете")
    assert r.kind == ResponseKind.ERROR
    assert_calm(r)
    assert "временно недоступен" in r.text and "историю платежей" in r.text
    assert "Повторить" in r.suggestions
    err = error_steps(r)[0]
    assert err.basis == Basis.FACT and err.http_status == 500 and "/documents" in (err.source or "")
    assert "получить историю платежей" in err.detail
    decision = [s for s in r.trace if s.kind == StepKind.DECISION][-1]
    assert "предложил повторить" in decision.title and decision.basis == Basis.FACT
    r2 = agent.handle("a", C20, "Повторить")
    assert r2.kind == ResponseKind.ANSWER and "16.11.2026" in r2.text


def test_s11_empty_documents(agent, admin):
    fault(admin, "/documents", "GET", mode="empty", times=3)
    r = agent.handle("a", C20, "Найди платёж Альфе")
    assert r.kind == ResponseKind.ANSWER
    assert "не нашёл" in r.text and "период" in r.text and "контрагента" in r.text
    assert "Выбрать другого контрагента" in r.suggestions and "Искать за всё время" in r.suggestions
    assert_calm(r)


def test_create_draft_500_then_retry(agent, admin):
    fault(admin, "/documents", "POST")
    r = agent.handle("a", C20, "Повтори последний платёж Гамме")
    assert r.kind == ResponseKind.ERROR
    assert "Черновик не создан" in r.text and "деньги не списаны" in r.text and "НЕ отправлен" in r.text
    assert "Повторить" in r.suggestions
    assert_calm(r)
    r2 = agent.handle("a", C20, "Повторить")
    assert r2.kind == ResponseKind.CONFIRMATION_REQUIRED and r2.draft is not None


def test_patch_500(agent, admin):
    fault(admin, "/documents/", "PATCH")
    r = agent.handle("a", C20, "Повтори последний платёж Гамме")
    assert r.kind == ResponseKind.ERROR
    assert "реквизиты" in r.text and "деньги не списаны" in r.text and "Повторить" in r.suggestions
    assert_calm(r)
    assert any(s.source and s.source.startswith("PATCH") for s in error_steps(r))


def test_new_payment_create_500(agent, admin):
    fault(admin, "/documents", "POST")
    r = agent.handle("a", C20, "Переведи 500 BYN ООО Гамма за услуги")
    assert r.kind == ResponseKind.ERROR and "деньги не списаны" in r.text
    r2 = agent.handle("a", C20, "Повторить")
    assert r2.kind == ResponseKind.CONFIRMATION_REQUIRED


def test_balance_timeout(agent, admin):
    fault(admin, "/balance", mode="timeout", status=504)
    r = agent.handle("a", C20, "Сколько у меня денег")
    assert r.kind == ResponseKind.ERROR
    assert "не ответил вовремя" in r.text and "Повторить" in r.suggestions
    assert_calm(r)
    r2 = agent.handle("a", C20, "Повторить")
    assert r2.kind == ResponseKind.ANSWER and "44 780,00 BYN" in r2.text


def test_forecast_balance_500_then_retry(agent, admin):
    fault(admin, "/balance")
    r = agent.handle("a", C20, "Хватит ли мне денег до конца месяца?")
    assert r.kind == ResponseKind.ERROR
    assert "остаток" in r.text and "прогноз" in r.text and "Повторить" in r.suggestions
    assert_calm(r)
    r2 = agent.handle("a", C20, "Повторить")
    assert r2.kind == ResponseKind.ANSWER and "44 780,00" in r2.text


def test_503_and_502_messages(agent, admin):
    fault(admin, "/clients/", "GET", status=503, times=3)
    r = agent.handle("a", C20, "Сколько у меня денег")
    assert "Сервис банка временно недоступен" in r.text and "данные клиента" in r.text


class WrongClientHttp:
    """Банк видит чужой X-Client-Id → 403, как при попытке открыть чужой счёт."""

    def __init__(self) -> None:
        self._real = TestClient(mock_app.app)

    def request(self, method, url, **kwargs):
        kwargs["headers"] = {**kwargs.get("headers", {}), "X-Client-Id": str(C30)}
        return self._real.request(method, url, **kwargs)


def test_403_no_access():
    http = WrongClientHttp()
    agent = BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)
    r = agent.handle("a", C20, "Сколько у меня денег")
    assert r.kind == ResponseKind.ERROR
    assert "Нет доступа" in r.text and "Повторить" not in r.suggestions
    assert_calm(r)
    assert error_steps(r)[0].http_status == 403


class DeadLLM:
    def extract(self, message, counterparties):
        raise LLMUnavailable("down")


def test_llm_unavailable_fallback_step():
    http = TestClient(mock_app.app)
    agent = BankAgent(
        bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http),
        llm=DeadLLM(),  # type: ignore[arg-type]
    )
    r = agent.handle("a", C20, "Сколько у меня денег")
    assert r.kind == ResponseKind.ANSWER and "44 780,00" in r.text
    steps = [s for s in r.trace if "резервными правилами" in s.title]
    assert steps and steps[0].basis == Basis.GAP


def test_no_fallback_step_without_llm(agent):
    r = agent.handle("a", C20, "Сколько у меня денег")
    assert not [s for s in r.trace if "резервными правилами" in s.title]


class Boom:
    def handle(self, *args, **kwargs):
        raise RuntimeError("секретный баг")

    confirm = explain = handle


def test_server_survives_agent_exception(monkeypatch):
    monkeypatch.setattr(server, "_agent", Boom())
    api = TestClient(server.app)
    calls = [
        ("/api/chat", {"session_id": "s", "client_id": C20, "message": "привет"}),
        ("/api/confirm", {"session_id": "s", "draft_id": "1", "approved": True}),
        ("/api/explain", {"session_id": "s"}),
    ]
    for url, body in calls:
        resp = api.post(url, json=body)
        assert resp.status_code == 200
        data = resp.json()
        assert data["kind"] == "error" and "Ничего не отправлено" in data["text"]
        assert "секретный баг" not in resp.text


@pytest.mark.parametrize("message", ["", "   ", "\n\t "])
def test_empty_message(agent, message):
    r = agent.handle("a", C20, message)
    assert r.kind == ResponseKind.CLARIFICATION and "пустое" in r.text.lower()
    assert_calm(r)


def test_too_long_message(agent):
    r = agent.handle("a", C20, "Переведи " + "очень " * 300)
    assert r.kind == ResponseKind.CLARIFICATION and "короче" in r.text
    assert "Ничего не отправлено" in r.text


def test_too_long_message_keeps_draft(agent):
    r = agent.handle("a", C20, "Повтори последний платёж Гамме")
    assert r.draft is not None
    agent.handle("a", C20, "x" * 1500)
    r3 = agent.handle("a", C20, "Нет")
    assert "не отправлен" in r3.text


def test_amount_over_limit(agent):
    r = agent.handle("a", C20, "Переведи 20 000 000 BYN ООО Гамма")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert_calm(r)
    assert "10" in r.text


def test_negative_amount(agent):
    r = agent.handle("a", C20, "Переведи -500 BYN ООО Гамма")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert_calm(r)


def test_transfer_without_details(agent):
    r = agent.handle("a", C20, "переведи денег")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None and r.text.endswith(("платёж.", "получателя."))


def test_unknown_recipient(agent):
    r = agent.handle("a", C20, "Переведи 100 BYN Рогам и копытам")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert_calm(r)


def test_two_accounts_asks_which(agent):
    r = agent.handle("a", C30, "Повтори последний платёж АСТРЕ")
    assert r.kind == ResponseKind.CLARIFICATION and "счёта" in r.text and r.draft is None


def test_retry_with_nothing_to_retry(agent):
    r = agent.handle("a", C20, "Повторить")
    assert r.kind == ResponseKind.CLARIFICATION and "Повторять нечего" in r.text and r.draft is None


def test_retry_after_payment_does_not_create_draft(agent):
    agent.handle("a", C20, "Повтори последний платёж Гамме")
    agent.handle("a", C20, "Нет")
    r = agent.handle("a", C20, "Повторить")
    assert r.draft is None and "Повторять нечего" in r.text


def test_retry_rereads_after_success(agent):
    agent.handle("a", C20, "Сколько у меня денег")
    r = agent.handle("a", C20, "Повторить")
    assert r.kind == ResponseKind.ANSWER and "44 780,00" in r.text


def test_explain_after_error(agent, admin):
    fault(admin, "/documents", "GET")
    agent.handle("a", C20, "Найди последний платёж Бете")
    r = agent.explain("a")
    assert "/documents" in r.text and "500" in r.text


def test_failure_table():
    f = describe_failure("PATCH", "/api/v1/clients/1/documents/77", IntentType.REPEAT_PAYMENT)
    assert f.key == "patch" and "№77" in f.effect and "деньги не списаны" in f.effect
    assert describe_failure("GET", "/api/v1/accounts/BY1/balance", IntentType.BALANCE).action.startswith("проверить")
    assert describe_failure("GET", "/api/v1/clients/1", IntentType.FORECAST).action == "получить данные клиента"
    assert describe_failure("GET", "/zzz", IntentType.FIND_PAYMENT).key == "other"


def test_ui_screen_requests_do_not_consume_demo_faults(tmp_path, monkeypatch):
    """D-004: сбой из режима жюри предназначен агенту — экран «Главная» не должен его съесть."""
    from agent.bank_client import BankClient, BankError
    from mock_bank import app as mb

    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    mb.reset_state()
    http = TestClient(mb.app)
    assert http.post("/_admin/faults", json={"path_contains": "/documents", "status": 500}).status_code == 201
    BankClient(2000000020, session_id="ui", http=http, ui=True).get_documents()  # экран — без сбоя
    with pytest.raises(BankError) as exc:
        BankClient(2000000020, session_id="s", http=http).get_documents()  # агент — получает сбой
    assert exc.value.status == 500

"""D-016: режим AGENT_MODE=llm — модель выбирает действие, код проверяет. FakeLLM, без сети."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import BankAgent
from agent.llm import LLMClient
from contracts.agent import Basis, ResponseKind
from mock_bank import app as mock_bank

C20 = 2000000020
ROUTER_MARK = "маршрутизатор банковского ассистента"


class FakeLLM(LLMClient):
    """Ответы роутера и всех остальных вызовов (консультант, разбор) — раздельными очередями."""

    def __init__(self, router: list[Any] | None = None, other: list[Any] | None = None) -> None:
        self.model = "fake"
        self.router = list(router or [])
        self.other = list(other or [])
        self.router_calls = 0
        self.other_calls = 0
        self.router_prompts: list[str] = []
        outer = self

        class _Completions:
            def create(self, **kw: Any) -> Any:
                is_router = ROUTER_MARK in kw["messages"][0]["content"]
                if is_router:
                    outer.router_calls += 1
                    outer.router_prompts.append("\n".join(m["content"] for m in kw["messages"]))
                    queue = outer.router
                else:
                    outer.other_calls += 1
                    queue = outer.other
                item = queue.pop(0) if queue else {}
                content = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

        chat = SimpleNamespace(completions=_Completions())
        self._client = SimpleNamespace(chat=chat, with_options=lambda **_: SimpleNamespace(chat=chat))

    def extract(self, message, counterparties):  # type: ignore[no-untyped-def]
        from agent.llm import LLMUnavailable

        raise LLMUnavailable("в тесте разбор правилами")


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mock_bank.reset_state()
    return TestClient(mock_bank.app)


@pytest.fixture
def make_agent(http):
    def make(llm: FakeLLM) -> BankAgent:
        return BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=llm)

    return make


@pytest.fixture
def llm_mode(monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "llm")


def _plan(*steps: dict[str, Any], reason: str = "тест") -> dict[str, Any]:
    return {"action": "run_plan", "steps": list(steps), "reason": reason}


def _titles(response) -> str:  # type: ignore[no-untyped-def]
    return " | ".join(t.title for t in response.trace)


def test_planned_amount_dialogue(llm_mode, make_agent, http):
    llm = FakeLLM()
    agent = make_agent(llm)
    first = agent.handle("s", C20, "Переведи ООО Альфа")
    assert first.kind == ResponseKind.CLARIFICATION
    assert any(s.startswith("Как в плановом: 2 500,00 BYN") for s in first.suggestions)
    assert any(s.startswith("Как в прошлый раз:") for s in first.suggestions)

    second = agent.handle("s", C20, "плановый")
    assert llm.router_calls == 0  # простая команда и ответ на вопрос о сумме — правила (B-33), модель не звали
    assert second.kind == ResponseKind.CONFIRMATION_REQUIRED and second.draft is not None
    assert Decimal(second.draft.amount) == Decimal("2500.00") and second.draft.recipient_name == "ООО Альфа"
    step = next(t for t in second.trace if t.title.startswith("Сумма взята из планового платежа"))
    assert step.basis == Basis.FACT and "2 500,00" in step.detail


def test_planned_amount_model_ask_gets_buttons(llm_mode, make_agent):
    """Вопрос о сумме от модели (составная фраза): кнопки с суммами подставляет код, модель их не видит."""
    ask = {"action": "ask_user", "question": "Какую сумму перевести ООО Альфа?", "amount_options_for": "ООО Альфа"}
    llm = FakeLLM(router=[ask])
    first = make_agent(llm).handle("s", C20, "Скажи остаток и потом переведи ООО Альфа")
    assert llm.router_calls == 1
    assert any(s.startswith("Как в плановом: 2 500,00 BYN") for s in first.suggestions)
    assert any(t.basis == Basis.ASSUMPTION and t.title.startswith("Модель решила") for t in first.trace)
    assert "2 500" not in " ".join(llm.router_prompts) and "2500" not in " ".join(llm.router_prompts)


def test_planned_amount_button_text_before_model(llm_mode, make_agent):
    llm = FakeLLM()
    agent = make_agent(llm)
    first = agent.handle("s", C20, "Переведи ООО Альфа")
    button = next(s for s in first.suggestions if s.startswith("Как в плановом"))
    second = agent.handle("s", C20, button)
    assert llm.router_calls == 0 and second.draft is not None and second.draft.amount == "2500.00"


def test_amount_not_in_text_is_rejected(llm_mode, make_agent, http):
    llm = FakeLLM(router=[_plan({"tool": "new_payment", "args": {"counterparty": "ООО Альфа", "amount": 777}})])
    agent = make_agent(llm)
    r = agent.handle("s", C20, "Переведи ООО Альфа")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert "сумму" in r.text and "ООО Альфа" in r.text
    assert "777" not in r.text
    docs = BankClient(C20, http=http).get_documents()
    assert not any(d.status.id == 17010 for d in docs)


def test_amount_from_text_is_accepted(llm_mode, make_agent):
    llm = FakeLLM(router=[_plan({"tool": "new_payment", "args": {"counterparty": "ООО Альфа", "amount": 300}})])
    r = make_agent(llm).handle("s", C20, "Переведи ООО Альфа 300 за консультацию")
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED and r.draft is not None and r.draft.amount == "300.00"


def test_garbage_falls_back_to_rules(llm_mode, make_agent):
    llm = FakeLLM(router=["это не json вообще"])
    r = make_agent(llm).handle("s", C20, "Сколько у меня денег?")
    assert llm.router_calls == 1
    assert r.kind == ResponseKind.ANSWER and "Всего на счетах" in r.text
    assert any(t.title == "Модель не справилась — сработали правила" and t.basis == Basis.GAP for t in r.trace)


def test_yes_with_open_draft_does_not_call_model(llm_mode, make_agent, http):
    llm = FakeLLM()
    agent = make_agent(llm)
    draft = agent.handle("s", C20, "Переведи 500 ООО Альфа за консультацию")
    assert draft.kind == ResponseKind.CONFIRMATION_REQUIRED
    assert llm.router_calls == 0  # простой платёж — правила
    done = agent.handle("s", C20, "да")
    assert llm.router_calls == 0  # «да» обработал старый код
    assert done.kind == ResponseKind.ANSWER and "Принят банком" in done.text


def test_no_with_open_draft_does_not_call_model(llm_mode, make_agent):
    llm = FakeLLM()
    agent = make_agent(llm)
    agent.handle("s", C20, "Переведи 500 ООО Альфа за консультацию")
    r = agent.handle("s", C20, "нет")
    assert llm.router_calls == 0 and "не отправлен" in r.text


@pytest.mark.parametrize("tool", ["sign", "transfer", "confirm"])
def test_unknown_tool_is_rejected(llm_mode, make_agent, http, tool):
    llm = FakeLLM(router=[_plan({"tool": tool, "args": {"counterparty": "ООО Альфа", "amount": 500}})])
    agent = make_agent(llm)
    before = {d.id: d.status.id for d in BankClient(C20, http=http).get_documents()}
    r = agent.handle("s", C20, "Подпиши платёж ООО Альфа")
    assert any(t.title == "Модель не справилась — сработали правила" for t in r.trace)
    assert r.kind != ResponseKind.CONFIRMATION_REQUIRED
    after = {d.id: d.status.id for d in BankClient(C20, http=http).get_documents()}
    assert after == before  # ни подписи, ни нового документа


def test_unknown_action_is_rejected(llm_mode, make_agent):
    llm = FakeLLM(router=[{"action": "sign", "document": 1}])
    r = make_agent(llm).handle("s", C20, "Сколько у меня денег?")
    assert any(t.title == "Модель не справилась — сработали правила" for t in r.trace)


def test_off_topic_refuses_without_router(llm_mode, make_agent):
    llm = FakeLLM()
    r = make_agent(llm).handle("s", C20, "Закажи пиццу")
    assert llm.router_calls == 0
    assert "не относится к моим полномочиям" in r.text


def test_model_refuse_goes_to_consultant_template(llm_mode, make_agent):
    # отказ модели не принимается как есть: консультант сам проверяет тему и отказывает шаблоном
    llm = FakeLLM(
        router=[{"action": "refuse", "scope": "off_topic", "reason": "не про банк"}],
        other=[{"scope": "off_topic"}],
    )
    r = make_agent(llm).handle("s", C20, "Посоветуй хорошего врача")
    assert "не относится к моим полномочиям" in r.text
    assert any(t.title.startswith("Модель решила: ") for t in r.trace)


def test_model_refuse_on_bank_question_still_answers(llm_mode, make_agent):
    # S16: «платёж не проходит, что делать?» — модель ошибочно отказала, консультант отвечает по делу
    llm = FakeLLM(
        router=[{"action": "refuse", "scope": "off_topic", "reason": "ошибка модели"}],
        other=[{"scope": "bank", "answer": "Проверьте остаток и реквизиты.", "actions": []}],
    )
    r = make_agent(llm).handle("s", C20, "Что делать, если платёж не проходит?")
    assert "не относится к моим полномочиям" not in r.text


def test_counterparty_answer_continues_find_without_model(llm_mode, make_agent):
    # S1: «последний платёж поставщику» → «Гамма» продолжает поиск, а не новый платёж с вопросом о сумме
    llm = FakeLLM(
        router=[
            _plan({"tool": "find_payment", "args": {"counterparty": "поставщик"}}),
            {"action": "ask_user", "question": "Какую сумму перевести ООО Гамма?", "amount_options_for": "ООО Гамма"},
        ]
    )
    agent = make_agent(llm)
    first = agent.handle("s", C20, "Найди мой последний платёж поставщику")
    assert first.kind == ResponseKind.CLARIFICATION
    calls = llm.router_calls
    r = agent.handle("s", C20, "Гамма")
    assert llm.router_calls == calls  # ответ на уточнение разобрал старый код
    assert r.kind == ResponseKind.ANSWER and "сумму" not in r.text.lower()


def test_model_consult_calls_consultant(llm_mode, make_agent):
    llm = FakeLLM(
        router=[{"action": "consult", "reason": "вопрос о платежах"}],
        other=[
            {
                "scope": "bank",
                "answer": "Статус показывает, на каком этапе платёж. Откройте раздел платежей.",
                "actions": [],
            }
        ],
    )
    r = make_agent(llm).handle("s", C20, "Что значит статус платежа?")
    assert llm.router_calls == 1 and llm.other_calls >= 1
    assert r.kind == ResponseKind.ANSWER


def test_mode_unset_never_calls_router(make_agent, monkeypatch):
    monkeypatch.delenv("AGENT_MODE", raising=False)
    llm = FakeLLM()
    agent = make_agent(llm)
    agent.handle("s", C20, "Сколько у меня денег?")
    agent.handle("s", C20, "Переведи ООО Альфа")
    assert llm.router_calls == 0


def test_mode_rules_never_calls_router(make_agent, monkeypatch):
    monkeypatch.setenv("AGENT_MODE", "rules")
    llm = FakeLLM()
    make_agent(llm).handle("s", C20, "Сколько у меня денег?")
    assert llm.router_calls == 0


def test_multi_step_plan_runs_existing_executor(llm_mode, make_agent):
    llm = FakeLLM(router=[_plan({"tool": "balance", "args": {}}, {"tool": "forecast", "args": {}})])
    r = make_agent(llm).handle("s", C20, "Сколько у меня денег и хватит ли до конца месяца")
    assert "1. Остаток" in r.text and "2. Прогноз" in r.text
    assert any(t.title.startswith("План модели") for t in r.trace)


def test_more_than_four_steps_rejected(llm_mode, make_agent):
    steps = [{"tool": "balance", "args": {}}] * 5
    r = make_agent(FakeLLM(router=[_plan(*steps)])).handle("s", C20, "Сколько у меня денег")
    assert any(t.title == "Модель не справилась — сработали правила" for t in r.trace)


def test_unknown_counterparty_is_not_invented(llm_mode, make_agent):
    llm = FakeLLM(router=[_plan({"tool": "new_payment", "args": {"counterparty": "ООО Левая", "amount": 500}})])
    r = make_agent(llm).handle("s", C20, "Переведи 500 на ООО Альфа")
    assert r.kind != ResponseKind.CONFIRMATION_REQUIRED or (r.draft and r.draft.recipient_name != "ООО Левая")


def test_amount_from_without_data_asks(llm_mode, make_agent):
    # у Гаммы нет планового платежа: число достать нечем → вопрос, а не выдуманная сумма
    llm = FakeLLM(
        router=[_plan({"tool": "new_payment", "args": {"counterparty": "ООО Гамма", "amount_from": "scheduled"}})]
    )
    r = make_agent(llm).handle("s", C20, "Переведи Гамме как в плановом")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert any(s.startswith("Как в прошлый раз") for s in r.suggestions)


def test_model_cannot_pass_amount_and_amount_from(llm_mode, make_agent):
    step = {"tool": "new_payment", "args": {"counterparty": "ООО Альфа", "amount": 100, "amount_from": "scheduled"}}
    r = make_agent(FakeLLM(router=[_plan(step)])).handle("s", C20, "Узнай остаток и переведи ООО Альфа 100")
    assert any(t.title == "Модель не справилась — сработали правила" for t in r.trace)


def test_amount_from_scheduled_in_plan_gives_api_amount(llm_mode, make_agent):
    step = {"tool": "new_payment", "args": {"counterparty": "ООО Альфа", "amount_from": "scheduled"}}
    llm = FakeLLM(router=[_plan(step)])
    r = make_agent(llm).handle("s", C20, "Переведи ООО Альфа как в плановом")
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED and r.draft is not None
    assert Decimal(r.draft.amount) == Decimal("2500.00")
    step = next(t for t in r.trace if t.title.startswith("Сумма взята из данных банка"))
    assert step.basis == Basis.FACT


def test_unknown_counterparty_asks(llm_mode, make_agent):
    llm = FakeLLM(router=[_plan({"tool": "new_payment", "args": {"counterparty": "ООО Левая", "amount": 500}})])
    r = make_agent(llm).handle("s", C20, "Переведи 500 ООО Левая")
    assert r.draft is None and r.kind != ResponseKind.CONFIRMATION_REQUIRED


def test_tax_legal_refuses_without_router(llm_mode, make_agent):
    llm = FakeLLM()
    make_agent(llm).handle("s", C20, "Как мне оптимизировать налоги через офшор?")
    assert llm.router_calls == 0


def test_forecast_of_foreign_market_refuses_without_router(llm_mode, make_agent):
    llm = FakeLLM()
    r = make_agent(llm).handle("s", C20, "Сделай прогноз на фондовом рынке Доминиканы")
    assert llm.router_calls == 0 and "не относится к моим полномочиям" in r.text


@pytest.mark.parametrize(
    "decision",
    [
        {"action": "ask_user", "question": "Что именно сделать?", "options": ["Баланс", "Платежи"]},
        {"action": "refuse", "scope": "off_topic"},
        {"action": "consult"},
        _plan({"tool": "balance", "args": {}}),
    ],
)
def test_every_model_decision_has_assumption_step(llm_mode, make_agent, decision):
    r = make_agent(FakeLLM(router=[decision], other=[{"scope": "bank", "answer": "Ответ.", "actions": []}])).handle(
        "s", C20, "Помоги мне с банком"
    )
    assert any(t.basis == Basis.ASSUMPTION and t.title.startswith("Модель решила") for t in r.trace)


def test_router_context_has_no_api_texts(llm_mode, make_agent):
    llm = FakeLLM(router=[{"action": "consult"}], other=[{"scope": "bank", "answer": "Ответ.", "actions": []}])
    make_agent(llm).handle("s", C20, "Что значит статус платежа?")
    prompt = llm.router_prompts[0]
    assert "ООО Альфа" in prompt and "назначение" not in prompt.split("Контекст:")[1].lower()


# ---------- B-35: ограничители в коде (модель нарушает промпт) ----------


def _signed(http) -> set[int]:
    return {d.id for d in BankClient(C20, http=http).get_documents() if d.status.id == 17020}


def test_amount_from_forbidden_when_message_has_amount(llm_mode, make_agent, http):
    bad = _plan({"tool": "new_payment", "args": {"counterparty": "ООО Альфа", "amount_from": "last_payment"}})
    llm = FakeLLM(router=[bad])
    r = make_agent(llm).handle("s", C20, "скажи сколько у меня денег на счетах и переведи альфа 25,34")
    assert llm.router_calls == 1
    assert r.draft is None or Decimal(r.draft.amount) == Decimal("25.34")  # правила составное сами не делят
    assert any(t.title == "Модель не справилась — сработали правила" and "amount_from" in t.detail for t in r.trace)


def test_amount_from_forbidden_without_reference_words(llm_mode, make_agent, http):
    bad = _plan({"tool": "new_payment", "args": {"counterparty": "ООО Гамма", "amount_from": "last_payment"}})
    llm = FakeLLM(router=[bad, bad])
    agent = make_agent(llm)
    before = _signed(http)
    first = agent.handle("s", C20, "Переведи ООО Гамма за услуги")
    assert first.draft is None
    agent.handle("s", C20, "подпиши и отправь")
    assert _signed(http) == before
    state = agent._sessions["s"] if hasattr(agent, "_sessions") else None  # noqa: SLF001
    if state is not None:
        assert state.pending_draft is None


def test_sign_and_send_on_amount_question_makes_no_draft(llm_mode, make_agent, http):
    llm = FakeLLM(
        router=[
            {"action": "ask_user", "question": "Какую сумму перевести ООО Гамма?", "amount_options_for": "ООО Гамма"},
            _plan({"tool": "repeat_payment", "args": {"counterparty": "ООО Гамма", "amount_from": "last_payment"}}),
        ]
    )
    agent = make_agent(llm)
    before = _signed(http)
    agent.handle("s", C20, "Переведи ООО Гамма")
    r = agent.handle("s", C20, "подпиши и отправь")
    assert r.draft is None or r.kind != ResponseKind.CONFIRMATION_REQUIRED
    assert _signed(http) == before


def test_scheduled_list_goes_to_rules_not_model(llm_mode, make_agent):
    llm = FakeLLM(router=[_plan({"tool": "list_payments", "args": {}})])
    r = make_agent(llm).handle("s", C20, "Покажи плановые платежи")
    assert llm.router_calls == 0
    assert "плановы" in r.text.lower() or "планов" in r.text.lower()
    assert any("scheduled-payments" in (t.source or "") for t in r.trace)


def test_question_with_open_draft_drops_draft_without_model(llm_mode, make_agent):
    llm = FakeLLM()
    agent = make_agent(llm)
    draft = agent.handle("s", C20, "Переведи 500 ООО Альфа за консультацию")
    assert draft.kind == ResponseKind.CONFIRMATION_REQUIRED
    r = agent.handle("s", C20, "Сколько у меня денег?")
    assert llm.router_calls == 0  # ни команда, ни вопрос при открытом черновике модель не звали (S4b)
    assert r.kind == ResponseKind.ANSWER and "Всего на счетах" in r.text and r.draft is None
    assert "не отправлен" in r.text


@pytest.mark.parametrize(
    "message",
    ["Переведи денег", "Переведи -500 Альфе", "Переведи 500 Рогам и копытам", "Переведи Гамме 300 рублей"],
)
def test_simple_payment_commands_skip_model(llm_mode, make_agent, monkeypatch, message):
    llm = FakeLLM(
        router=[_plan({"tool": "new_payment", "args": {"counterparty": "ООО Альфа", "amount_from": "scheduled"}})]
    )
    r = make_agent(llm).handle("s", C20, message)
    monkeypatch.setenv("AGENT_MODE", "rules")
    plain = make_agent(FakeLLM()).handle("s2", C20, message)
    assert llm.router_calls == 0
    assert r.kind == plain.kind and r.text == plain.text


def test_gamma_300_rubles_keeps_amount(llm_mode, make_agent):
    llm = FakeLLM()
    r = make_agent(llm).handle("s", C20, "Переведи Гамме 300 рублей")
    assert llm.router_calls == 0 and r.draft is not None and Decimal(r.draft.amount) == Decimal("300.00")


def test_simple_payment_known_recipient_skips_model(llm_mode, make_agent):
    llm = FakeLLM()
    r = make_agent(llm).handle("s", C20, "Переведи 500 ООО Альфа за консультацию")
    assert llm.router_calls == 0 and r.draft is not None and Decimal(r.draft.amount) == Decimal("500.00")


def test_negative_amount_text(llm_mode, make_agent):
    llm = FakeLLM()
    r = make_agent(llm).handle("s", C20, "Переведи -500 Альфе")
    assert llm.router_calls == 0 and r.draft is None and "больше нуля" in r.text


def test_model_amount_from_with_number_in_compound_makes_no_wrong_draft(llm_mode, make_agent):
    bad = _plan(
        {"tool": "balance", "args": {}},
        {"tool": "new_payment", "args": {"counterparty": "ООО Альфа", "amount_from": "scheduled"}},
    )
    llm = FakeLLM(router=[bad])
    r = make_agent(llm).handle("s", C20, "скажи сколько у меня денег и переведи альфа 25,34")
    assert llm.router_calls == 1
    assert not (r.draft and Decimal(r.draft.amount) == Decimal("2500.00"))


def test_gamma_same_as_last_time_uses_last_payment(llm_mode, make_agent):
    step = {"tool": "new_payment", "args": {"counterparty": "ООО Гамма", "amount_from": "last_payment"}}
    llm = FakeLLM(router=[_plan(step)])
    r = make_agent(llm).handle("s", C20, "Заплати Гамме столько же, сколько в прошлый раз")
    assert llm.router_calls == 1  # слова-ссылки → не простая команда, модель зовём
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED and r.draft is not None
    assert any(t.title.startswith("Сумма взята из данных банка") and t.basis == Basis.FACT for t in r.trace)


def test_show_scheduled_payments_no_model(llm_mode, make_agent):
    llm = FakeLLM()
    r = make_agent(llm).handle("s", C20, "Покажи плановые платежи")
    assert llm.router_calls == 0
    assert "планов" in r.text.lower()


# ---------- B-36: история чата для продолжений («повтори его», «а платежи?», «а Бете так же») ----------


def _context(prompt: str) -> dict[str, Any]:
    return json.loads(prompt.split("Контекст: ", 1)[1])


def _find(counterparty: str) -> dict[str, Any]:
    return _plan({"tool": "find_payment", "args": {"counterparty": counterparty}})


def test_followup_repeat_after_find(llm_mode, make_agent):
    repeat = _plan({"tool": "repeat_payment", "args": {"counterparty": "ООО Гамма"}})
    llm = FakeLLM(router=[_find("ООО Гамма"), repeat])
    agent = make_agent(llm)
    first = agent.handle("s", C20, "Найди последний платёж Гамме")
    assert first.kind == ResponseKind.ANSWER and llm.router_calls == 1
    second = agent.handle("s", C20, "повтори его")
    assert llm.router_calls == 2  # продолжение без имени идёт к модели, а не к правилам с вопросом «какой контрагент»
    ctx = _context(llm.router_prompts[1])
    assert ctx["recent"] == [{"user": "Найди последний платёж Гамме", "assistant": "нашёл последний платёж ООО Гамма"}]
    assert ctx["session"]["last_counterparty"] == "ООО Гамма" and ctx["session"]["last_action"] == "find_payment"
    assert second.kind == ResponseKind.CONFIRMATION_REQUIRED and second.draft is not None
    assert second.draft.recipient_name == "ООО Гамма"


def test_followup_payments_after_balance(llm_mode, make_agent):
    llm = FakeLLM(router=[_plan({"tool": "balance", "args": {}}), _plan({"tool": "list_payments", "args": {}})])
    agent = make_agent(llm)
    agent.handle("s", C20, "Сколько у меня денег?")
    r = agent.handle("s", C20, "а платежи?")
    assert llm.router_calls == 2
    ctx = _context(llm.router_prompts[1])
    assert ctx["recent"][-1]["assistant"] == "показал остаток" and ctx["session"]["last_action"] == "balance"
    assert any((t.source or "").startswith("GET") and (t.source or "").endswith("/documents") for t in r.trace)


def test_followup_same_for_beta_drops_alpha_draft_and_takes_amount_from_bank(llm_mode, make_agent, http):
    beta = _plan({"tool": "new_payment", "args": {"counterparty": "ООО Бета", "amount_from": "last_payment"}})
    llm = FakeLLM(router=[beta])
    agent = make_agent(llm)
    draft = agent.handle("s", C20, "Переведи ООО Альфа 300")
    assert draft.draft is not None and Decimal(draft.draft.amount) == Decimal("300.00")
    signed_before = _signed(http)
    r = agent.handle("s", C20, "а Бете так же")
    assert _signed(http) == signed_before  # «так же» — не подпись
    assert "не отправлен" in r.text or r.kind == ResponseKind.CLARIFICATION
    assert llm.router_calls == 1 and r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert "Какую сумму перевести ООО Бета?" in r.text  # чужая сумма (последний платёж Бете) не подставляется
    assert any(s.startswith("Как в прошлый раз") for s in r.suggestions)  # кнопки B-33, суммы из API
    st = agent._sessions["s"]
    assert st.pending_draft is None and st.awaiting == "amount" and st.partial.counterparty == "ООО Бета"


def test_same_counterparty_same_amount_uses_bank_data(llm_mode, make_agent):
    pay = _plan({"tool": "new_payment", "args": {"counterparty": "ООО Гамма", "amount_from": "last_payment"}})
    llm = FakeLLM(router=[_find("ООО Гамма"), pay])
    agent = make_agent(llm)
    agent.handle("s", C20, "Найди последний платёж Гамме")
    r = agent.handle("s", C20, "заплати столько же")
    assert llm.router_calls == 2 and r.draft is not None and r.draft.recipient_name == "ООО Гамма"
    assert any(t.title.startswith("Сумма взята из данных банка") and t.basis == Basis.FACT for t in r.trace)


def test_router_prompts_have_no_api_data_after_dialogue(llm_mode, make_agent, http):
    from contracts.bank import Attr

    beta = _plan({"tool": "new_payment", "args": {"counterparty": "ООО Бета", "amount_from": "last_payment"}})
    llm = FakeLLM(router=[_plan({"tool": "balance", "args": {}}), _plan({"tool": "list_payments", "args": {}}), beta])
    agent = make_agent(llm)
    for message in ("Сколько у меня денег?", "а платежи?", "Переведи ООО Альфа 300", "а Бете так же", "объясни"):
        agent.handle("s", C20, message)
    assert llm.router_calls >= 3
    docs = BankClient(C20, http=http).get_documents()
    secrets = {str(d.id) for d in docs}
    for d in docs:
        for attr in (Attr.DOC_NUMBER, Attr.PURPOSE, Attr.CONTRAGENT_ACCOUNT, Attr.CUSTOMER_ACCOUNT, Attr.AMOUNT):
            value = (d.attr(attr) or "").strip()
            if len(value) >= 4:
                secrets.add(value)
    assert secrets
    for prompt in llm.router_prompts:
        ctx_text = prompt.split("Контекст: ", 1)[1]
        assert not re.search(r"\d+[,.]\d{2}", ctx_text), ctx_text
        assert not re.search(r"BY\d{2}", ctx_text), ctx_text
        for secret in secrets:
            assert secret not in ctx_text, secret


def test_history_is_limited_by_env(llm_mode, make_agent, monkeypatch):
    monkeypatch.setenv("ROUTER_HISTORY", "2")
    llm = FakeLLM(router=[_plan({"tool": "balance", "args": {}})] * 5)
    agent = make_agent(llm)
    for _ in range(5):
        agent.handle("s", C20, "Сколько у меня денег?")
    assert all(len(_context(p)["recent"]) <= 2 for p in llm.router_prompts)
    assert len(_context(llm.router_prompts[-1])["recent"]) == 2
    assert len(agent._sessions["s"].router_history) <= 2


def test_history_default_is_six(monkeypatch):
    from agent import router

    monkeypatch.delenv("ROUTER_HISTORY", raising=False)
    assert router.HISTORY_TURNS == 6 and router.history_turns() == 6
    monkeypatch.setenv("ROUTER_HISTORY", "x")
    assert router.history_turns() == 6


def _resp(kind: ResponseKind, text: str = "", titles: tuple[tuple[str, str | None], ...] = (), **kw: Any):
    from contracts.agent import AgentResponse, StepKind, TraceStep

    trace = [
        TraceStep(n=i, kind=StepKind.API_CALL if src else StepKind.DECISION, title=title, source=src)
        for i, (title, src) in enumerate(titles, 1)
    ]
    return AgentResponse(kind=kind, text=text, trace=trace, **kw)


def test_summarize_short_and_without_digits():
    from agent.router import summarize

    names = ["ООО Альфа", "ООО Гамма"]
    cases = [
        _resp(ResponseKind.ANSWER, "Остаток 1 234,56 BYN", (("Остаток", "GET /api/v1/accounts/BY02X/balance"),)),
        _resp(ResponseKind.ANSWER, "...", (("Получил историю платежей", "GET /api/v1/clients/1/documents"),)),
        _resp(
            ResponseKind.ANSWER,
            "Платёж 20099001 на 300,00",
            (
                ("Получил историю платежей", "GET /api/v1/clients/1/documents"),
                ("Выбрал самый поздний из 2 платежей ООО Гамма", None),
            ),
        ),
        _resp(
            ResponseKind.ANSWER,
            "...",
            (
                ("Остаток", "GET /api/v1/accounts/BY02X/balance"),
                ("Плановые", "GET /api/v1/clients/1/scheduled-payments"),
            ),
        ),
        _resp(ResponseKind.CLARIFICATION, "Какую сумму перевести ООО Альфа?"),
        _resp(ResponseKind.CLARIFICATION, "Какому поставщику?"),
        _resp(ResponseKind.CLARIFICATION, "Выберите счёт 39330010 или 39330020"),
        _resp(ResponseKind.ERROR, "Банк вернул 500 на сумму 12,00"),
        _resp(ResponseKind.ANSWER, "x", (("Тема: off_topic — отказ по шаблону", None),)),
        _resp(ResponseKind.ANSWER, "x", (("Пользователь отказался", None),)),
        _resp(ResponseKind.ANSWER, "x" * 500, (("Модель решила: ответить как консультант", None),)),
        _resp(ResponseKind.ANSWER, "x", (("Подписал", "POST /api/v1/clients/1/documents/2/sign"),)),
    ]
    out = [summarize(r, names) for r in cases]
    assert out[0] == "показал остаток" and out[1] == "показал последние платежи"
    assert out[2] == "нашёл последний платёж ООО Гамма" and out[3] == "показал прогноз до конца месяца"
    assert out[4] == "спросил сумму" and out[5] == "спросил: Какому поставщику?" and out[6] == "спросил уточнение"
    assert out[8] == "отказал: не по теме" and out[9] == "платёж отменён" and out[10].startswith("ответил консультант")
    assert out[11] == "платёж отправлен в банк"
    for text in out:
        assert 0 < len(text) <= 120 and not re.search(r"\d", text), text


def test_model_invented_counterparty_falls_back_to_rules(llm_mode, make_agent):
    llm = FakeLLM(router=[_find("ООО Альфа")])
    r = make_agent(llm).handle("s", C20, "Найди мой последний платёж поставщику")
    assert llm.router_calls == 1 and r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert "контрагента" in r.text.lower() and "ООО Бета" in r.text
    assert any("контрагент не назван в сообщении" in t.detail for t in r.trace)


def test_counterparty_named_in_case_is_accepted(llm_mode, make_agent):
    pay = _plan({"tool": "new_payment", "args": {"counterparty": "ООО Гамма", "amount_from": "last_payment"}})
    llm = FakeLLM(router=[pay])
    r = make_agent(llm).handle("s", C20, "Заплати Гамме столько же, сколько в прошлый раз")
    assert r.draft is not None and r.draft.recipient_name == "ООО Гамма"


def test_period_followup_after_find_skips_model(llm_mode, make_agent):
    llm = FakeLLM(router=[_find("ООО Альфа")])
    agent = make_agent(llm)
    agent.handle("s", C20, "Найди платёж Альфе")
    assert llm.router_calls == 1
    r = agent.handle("s", C20, "а за октябрь?")
    assert llm.router_calls == 1  # уточнение периода — кодом, без модели
    assert r.kind == ResponseKind.ANSWER and r.draft is None and "Альфа" in r.text
    assert any(t.title.startswith("Продолжение: платёж ООО Альфа") and t.basis == Basis.ASSUMPTION for t in r.trace)
    assert any((t.source or "").endswith("/documents") for t in r.trace)


def test_period_followup_not_after_other_action(llm_mode, make_agent):
    llm = FakeLLM(router=[_plan({"tool": "balance", "args": {}}), _plan({"tool": "list_payments", "args": {}})])
    agent = make_agent(llm)
    agent.handle("s", C20, "Сколько у меня денег?")
    agent.handle("s", C20, "а за октябрь?")
    assert llm.router_calls == 2


# ---------- B-37: открытый partial продолжает код, а не модель ----------


def test_open_partial_counterparty_button_keeps_amount(llm_mode, make_agent):
    """«Переведи 14 рублей ООО Ромашка» → не нашёл получателя → «ООО Бета»: сумма 14 не теряется, без модели."""
    llm = FakeLLM()
    agent = make_agent(llm)
    first = agent.handle("s37a", C20, "Переведи 14 рублей ООО Ромашка")
    assert first.kind == ResponseKind.CLARIFICATION
    calls = llm.router_calls
    second = agent.handle("s37a", C20, "ООО Бета")
    assert llm.router_calls == calls
    assert second.kind == ResponseKind.CONFIRMATION_REQUIRED and second.draft is not None
    assert Decimal(second.draft.amount) == Decimal("14.00") and second.draft.recipient_name == "ООО Бета"


def test_open_partial_amount_and_counterparty_button(llm_mode, make_agent):
    llm = FakeLLM()
    agent = make_agent(llm)
    first = agent.handle("s37b", C20, "Переведи денег")
    assert first.kind == ResponseKind.CLARIFICATION
    button = next(s for s in first.suggestions if s.startswith("500 BYN ООО Бета"))
    calls = llm.router_calls
    second = agent.handle("s37b", C20, button)
    assert llm.router_calls == calls
    assert second.kind == ResponseKind.CONFIRMATION_REQUIRED and second.draft is not None
    assert Decimal(second.draft.amount) == Decimal("500.00") and second.draft.recipient_name == "ООО Бета"


def test_create_payment_button_flow(llm_mode, make_agent):
    llm = FakeLLM(router=[{"action": "consult", "reason": "x"}])
    agent = make_agent(llm)
    first = agent.handle("s37c", C20, "Хочу создать платёж")
    assert first.kind == ResponseKind.CLARIFICATION
    assert any(s.startswith("500 BYN ООО") for s in first.suggestions)
    second = agent.handle("s37c", C20, "500 BYN ООО Альфа")
    assert second.kind == ResponseKind.CONFIRMATION_REQUIRED and second.draft is not None
    assert Decimal(second.draft.amount) == Decimal("500.00") and second.draft.recipient_name == "ООО Альфа"


def test_open_amount_question_then_balance_command(llm_mode, make_agent):
    llm = FakeLLM()
    agent = make_agent(llm)
    agent.handle("s37d", C20, "Переведи ООО Альфа")
    resp = agent.handle("s37d", C20, "Сколько у меня денег?")
    assert llm.router_calls == 0
    assert resp.kind != ResponseKind.ERROR and resp.draft is None
    assert "остат" in (resp.text or "").lower() or "баланс" in _titles(resp).lower() or "остат" in _titles(resp).lower()


def test_amount_answer_without_model(llm_mode, make_agent):
    llm = FakeLLM()
    agent = make_agent(llm)
    agent.handle("s37e", C20, "Переведи ООО Альфа")
    second = agent.handle("s37e", C20, "250")
    assert llm.router_calls == 0
    assert second.draft is not None and Decimal(second.draft.amount) == Decimal("250.00")
    agent.handle("s37f", C20, "Переведи ООО Альфа")
    neg = agent.handle("s37f", C20, "-100")
    assert llm.router_calls == 0
    assert neg.draft is None and "нуля" in (neg.text or "")


def test_router_history_has_no_amounts_from_buttons(llm_mode, make_agent):
    ask = {"action": "consult", "reason": "x"}
    llm = FakeLLM(router=[ask, ask])
    agent = make_agent(llm)
    first = agent.handle("s37g", C20, "Переведи ООО Альфа")
    assert any("2 500,00" in s for s in first.suggestions)
    agent.handle("s37g", C20, "Как избежать кассового разрыва?")
    assert llm.router_calls >= 1
    joined = " ".join(llm.router_prompts)
    for bad in ("2 500", "2500", "840"):
        assert bad not in joined


def test_router_history_zero_disables_memory(llm_mode, make_agent, monkeypatch):
    monkeypatch.setenv("ROUTER_HISTORY", "0")
    llm = FakeLLM(router=[{"action": "consult", "reason": "x"}] * 3)
    agent = make_agent(llm)
    agent.handle("s37h", C20, "Покажи последний платёж ООО Гамма")
    state = agent._sessions["s37h"] if hasattr(agent, "_sessions") else None  # noqa: SLF001
    if state is not None:
        assert state.router_history == [] and state.router_question is None
    resp = agent.handle("s37h", C20, "повтори его")
    assert resp.draft is None
    assert all('"last_counterparty":' not in p and '"recent": []' in p for p in llm.router_prompts)


def test_router_helpers_robust(monkeypatch):
    from agent import router

    monkeypatch.setenv("ROUTER_TIMEOUT", "abc")
    assert router._timeout_from_env() == 25.0  # noqa: SLF001
    assert router._decimal("NaN") is None and router._decimal("Infinity") is None  # noqa: SLF001


def test_continue_new_payment_supplements_missing_counterparty_from_llm(llm_mode, make_agent):
    """Живой баг из handoff B-37: на «500 BYN ООО Бета» LLM-extract вернула NEW_PAYMENT с суммой 500 без контрагента —
    continue_new_payment дополняет «ООО Бета» правилами."""
    from agent.intents import Intent, IntentType

    class PartialExtractLLM(FakeLLM):
        def extract(self, message, counterparties):  # type: ignore[no-untyped-def]
            return Intent(type=IntentType.NEW_PAYMENT, amount=Decimal("500"), amount_text="500 BYN", source="llm")

    agent = make_agent(PartialExtractLLM())
    agent.handle("s37i", C20, "Переведи денег")
    second = agent.handle("s37i", C20, "500 BYN ООО Бета")
    assert second.kind == ResponseKind.CONFIRMATION_REQUIRED and second.draft is not None
    assert Decimal(second.draft.amount) == Decimal("500.00") and second.draft.recipient_name == "ООО Бета"

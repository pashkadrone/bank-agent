"""B-21: план модели → Intent, склейка ответов, остановка. Без сети."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from agent.intents import IntentType
from agent.plan_executor import NOT_DONE_NOTE, SEPARATOR, merge_responses, plan_to_intents, should_stop
from agent.planner import Plan, PlanStep
from contracts.agent import AgentResponse, Basis, PaymentDraft, ResponseKind, StepKind, TraceStep


def _plan(*steps: tuple[str, dict], reason: str = "тест") -> Plan:
    return Plan(steps=[PlanStep(tool=t, args=a) for t, a in steps], reason=reason)  # type: ignore[arg-type]


def _part(kind: ResponseKind = ResponseKind.ANSWER, text: str = "т", n_trace: int = 2, **kw) -> AgentResponse:
    trace = [TraceStep(n=i, kind=StepKind.API_CALL, title=f"{text}-{i}") for i in range(1, n_trace + 1)]
    return AgentResponse(kind=kind, text=text, trace=trace, **kw)


def _draft() -> PaymentDraft:
    return PaymentDraft(
        draft_id="1", client_id=1, payer_account="A", amount="500.00", recipient_name="Бета",
        recipient_unp="1", recipient_account="B", purpose="за доставку",
    )  # fmt: skip


# ---------- plan_to_intents ----------


def test_find_payment_with_period() -> None:
    (i,) = plan_to_intents(_plan(("find_payment", {"counterparty": "Гамме", "period_text": "за октябрь"})))
    assert i.type == IntentType.FIND_PAYMENT
    assert i.counterparty == "Гамме"
    assert i.period_text == "за октябрь"
    assert i.period_from == date(2026, 10, 1)
    assert i.period_to == date(2026, 10, 31)
    assert i.source == "planner"
    assert not i.wants_list


def test_find_payment_without_period() -> None:
    (i,) = plan_to_intents(_plan(("find_payment", {"counterparty": "Гамме"})))
    assert i.period_from is None and i.period_to is None and i.period_text is None


def test_list_payments_wants_list() -> None:
    (i,) = plan_to_intents(_plan(("list_payments", {"limit": 5})))
    assert i.type == IntentType.FIND_PAYMENT
    assert i.wants_list is True
    assert i.counterparty is None


@pytest.mark.parametrize(("tool", "expected"), [("balance", IntentType.BALANCE), ("forecast", IntentType.FORECAST)])
def test_simple_tools(tool: str, expected: IntentType) -> None:
    (i,) = plan_to_intents(_plan((tool, {})))
    assert i.type == expected
    assert i.source == "planner"


def test_repeat_payment() -> None:
    (i,) = plan_to_intents(_plan(("repeat_payment", {"counterparty": "Альфе"})))
    assert i.type == IntentType.REPEAT_PAYMENT
    assert i.counterparty == "Альфе"


def test_new_payment_amount_decimal() -> None:
    (i,) = plan_to_intents(_plan(("new_payment", {"counterparty": "Бете", "amount": 500, "purpose": "за доставку"})))
    assert i.type == IntentType.NEW_PAYMENT
    assert i.amount == Decimal("500.00") and isinstance(i.amount, Decimal)
    assert i.amount_text == "500"
    assert i.purpose == "за доставку"


def test_new_payment_amount_string_and_float() -> None:
    (a,) = plan_to_intents(_plan(("new_payment", {"counterparty": "Бете", "amount": "1 250,50"})))
    assert a.amount == Decimal("1250.50") and a.amount_text == "1 250,50" and a.purpose is None
    (b,) = plan_to_intents(_plan(("new_payment", {"counterparty": "Бете", "amount": 12.5})))
    assert b.amount == Decimal("12.50")


def test_order_preserved() -> None:
    intents = plan_to_intents(_plan(("balance", {}), ("list_payments", {}), ("forecast", {})))
    assert [i.type for i in intents] == [IntentType.BALANCE, IntentType.FIND_PAYMENT, IntentType.FORECAST]


# ---------- merge_responses ----------


def test_merge_two_parts() -> None:
    plan = _plan(("balance", {}), ("list_payments", {}), reason="остаток и список")
    parts = [
        _part(text="Остаток 100", suggestions=["Прогноз", "Платежи"]),
        _part(text="Платежи: ...", suggestions=["Платежи", "Баланс"]),
    ]
    r = merge_responses(parts, plan)
    assert r.text == f"**1. Остаток**\n\nОстаток 100{SEPARATOR}**2. Последние платежи**\n\nПлатежи: ..."
    assert r.kind == ResponseKind.ANSWER
    assert r.suggestions == ["Прогноз", "Платежи", "Баланс"]  # без дублей, порядок сохранён


def test_merge_trace_numbering_and_plan_step() -> None:
    plan = _plan(("balance", {}), ("find_payment", {"counterparty": "Гамме"}), ("forecast", {}), reason="почему так")
    parts = [_part(text="a", n_trace=2), _part(text="b", n_trace=3), _part(text="c", n_trace=1)]
    r = merge_responses(parts, plan)
    assert [t.n for t in r.trace] == list(range(1, 8))
    first = r.trace[0]
    assert first.kind == StepKind.DECISION and first.basis == Basis.ASSUMPTION
    assert (
        first.title.startswith("План модели: ")
        and "Остаток" in first.title
        and "Прогноз до конца месяца" in first.title
    )
    assert "почему так" in first.detail and "1. Остаток" in first.detail and "counterparty=Гамме" in first.detail
    assert [t.title for t in r.trace[1:3]] == ["a-1", "a-2"]  # порядок шагов сохранён
    assert r.trace[-1].title == "c-1"


def test_merge_kind_draft_otp_from_last() -> None:
    plan = _plan(("balance", {}), ("new_payment", {"counterparty": "Бете", "amount": 500}))
    draft = _draft()
    parts = [_part(text="ост"), _part(ResponseKind.CONFIRMATION_REQUIRED, "черновик", draft=draft, request_id="req-2")]
    r = merge_responses(parts, plan)
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED
    assert r.draft == draft
    assert r.request_id == "req-2"
    assert r.otp is None


def test_merge_early_stop_note() -> None:
    plan = _plan(("find_payment", {"counterparty": "Гамме"}), ("forecast", {}), ("balance", {}))
    r = merge_responses([_part(ResponseKind.CLARIFICATION, "Какому Гамме?")], plan)
    assert r.kind == ResponseKind.CLARIFICATION
    assert "**1. Поиск платежа**" in r.text
    assert "**2." not in r.text and "**3." not in r.text
    assert r.text.endswith(f"{SEPARATOR}{NOT_DONE_NOTE} Осталось: Прогноз до конца месяца, Остаток.")


def test_merge_full_has_no_note() -> None:
    r = merge_responses([_part(text="a")], _plan(("balance", {})))
    assert NOT_DONE_NOTE not in r.text


def test_merge_empty_raises() -> None:
    with pytest.raises(ValueError):
        merge_responses([], _plan(("balance", {})))


# ---------- should_stop ----------


@pytest.mark.parametrize(
    ("kind", "stop"),
    [
        (ResponseKind.ANSWER, False),
        (ResponseKind.ERROR, True),
        (ResponseKind.CLARIFICATION, True),
        (ResponseKind.CONFIRMATION_REQUIRED, True),
        (ResponseKind.OTP_REQUIRED, True),
    ],
)
def test_should_stop(kind: ResponseKind, stop: bool) -> None:
    assert should_stop(_part(kind)) is stop

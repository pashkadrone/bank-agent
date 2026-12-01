"""План модели → шаги агента (D-014, B-21). ВЛАДЕЛЕЦ: backend (по исключению). Подключает lead (L-18) в core.py.

Только чистые функции: без HTTP, без LLM. Шаги выполняет существующий BankAgent._dispatch по очереди.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from agent.intents import Intent, IntentType, normalize_amount, normalize_period
from agent.planner import Plan, PlanStep
from contracts.agent import AgentResponse, Basis, ResponseKind, StepKind, TraceStep

# Человеческие названия шагов (для заголовков ответа и trace).
STEP_TITLES: dict[str, str] = {
    "find_payment": "Поиск платежа",
    "list_payments": "Последние платежи",
    "balance": "Остаток",
    "forecast": "Прогноз до конца месяца",
    "repeat_payment": "Повтор платежа",
    "new_payment": "Новый платёж",
}

_INTENT_TYPES: dict[str, IntentType] = {
    "find_payment": IntentType.FIND_PAYMENT,
    "list_payments": IntentType.FIND_PAYMENT,
    "balance": IntentType.BALANCE,
    "forecast": IntentType.FORECAST,
    "repeat_payment": IntentType.REPEAT_PAYMENT,
    "new_payment": IntentType.NEW_PAYMENT,
}

SEPARATOR = "\n\n---\n\n"
NOT_DONE_NOTE = "Остальные шаги плана не выполнены: нужен ваш ответ."


def _step_title(step: PlanStep) -> str:
    return STEP_TITLES.get(step.tool, step.tool)


def _amount(value: Any) -> tuple[Decimal | None, str | None]:
    """Сумма из аргумента плана → (Decimal, исходный текст). Деньги считает код, не модель."""
    if value is None or isinstance(value, bool):
        return None, None
    if isinstance(value, str):
        return normalize_amount(value), value
    try:
        return Decimal(str(value)).quantize(Decimal("0.01")), str(value)
    except InvalidOperation:
        return None, str(value)


def step_to_intent(step: PlanStep) -> Intent:
    """Один шаг плана → Intent. Получатель передаётся как есть (разбирает lead в core)."""
    args = step.args
    intent = Intent(type=_INTENT_TYPES[step.tool], source="planner")
    if "counterparty" in args:
        intent.counterparty = str(args["counterparty"])
    if step.tool == "find_payment" and args.get("period_text"):
        intent.period_text = str(args["period_text"])
        intent.period_from, intent.period_to = normalize_period(intent.period_text)
    if step.tool == "list_payments":
        intent.wants_list = True  # limit в Intent нет: аргумент limit пока не передаётся
    if step.tool == "new_payment":
        intent.amount, intent.amount_text = _amount(args.get("amount"))
        if args.get("purpose"):
            intent.purpose = str(args["purpose"])
    return intent


def plan_to_intents(plan: Plan) -> list[Intent]:
    """План → список Intent в том же порядке."""
    return [step_to_intent(s) for s in plan.steps]


def should_stop(part: AgentResponse) -> bool:
    """Прервать план после шага? Да, если шаг ждёт человека или упал: error, clarification,
    confirmation_required, otp_required. Платёжный шаг по validate_plan всегда последний, но если нет —
    идти дальше при висящем подтверждении нельзя (второй шаг перезатёр бы черновик)."""
    return part.kind != ResponseKind.ANSWER


def _args_text(args: dict[str, Any]) -> str:
    return ", ".join(f"{k}={v}" for k, v in args.items()) if args else "без аргументов"


def _plan_step(plan: Plan) -> TraceStep:
    titles = " → ".join(_step_title(s) for s in plan.steps)
    lines = [f"Причина: {plan.reason or 'не указана'}"]
    lines += [f"{i}. {_step_title(s)} ({s.tool}: {_args_text(s.args)})" for i, s in enumerate(plan.steps, 1)]
    return TraceStep(
        n=1,
        kind=StepKind.DECISION,
        title=f"План модели: {titles}",
        detail="\n".join(lines),
        basis=Basis.ASSUMPTION,
        data={"steps": [{"tool": s.tool, "args": s.args} for s in plan.steps], "reason": plan.reason},
    )


def merge_responses(parts: list[AgentResponse], plan: Plan) -> AgentResponse:
    """Склейка ответов шагов в один. Пустой parts → ValueError (нечего склеивать — ошибка вызывающего кода).

    parts может быть короче плана (прервали по should_stop): заголовки только у выполненных шагов,
    в конце — пометка с невыполненными. kind/draft/otp/request_id — от последнего ответа: именно он
    определяет, чего ждёт пользователь (подтверждения, кода или ответа на вопрос)."""
    if not parts:
        raise ValueError("merge_responses: нет ответов шагов для склейки")
    blocks = [
        f"**{i}. {_step_title(step)}**\n\n{part.text}"
        for i, (step, part) in enumerate(zip(plan.steps, parts, strict=False), 1)
    ]
    rest = plan.steps[len(parts) :]
    text = SEPARATOR.join(blocks)
    if rest:
        text += f"{SEPARATOR}{NOT_DONE_NOTE} Осталось: {', '.join(_step_title(s) for s in rest)}."

    trace = [_plan_step(plan)]
    for part in parts:
        trace.extend(part.trace)
    trace = [t.model_copy(update={"n": i}) for i, t in enumerate(trace, 1)]

    suggestions = list(dict.fromkeys(s for part in parts for s in part.suggestions))
    last = parts[-1]
    return AgentResponse(
        kind=last.kind,
        text=text,
        trace=trace,
        draft=last.draft,
        otp=last.otp,
        suggestions=suggestions,
        request_id=last.request_id,
    )

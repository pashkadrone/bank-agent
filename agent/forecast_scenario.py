"""L-08/L-15: сценарий «Хватит ли мне денег до конца месяца?» (D-008, D-012 — плановые платежи).

Сценарий только собирает данные из банка, вызывает чистый расчёт agent.forecast.forecast и оформляет ответ:
факты, допущения и пробелы в данных показываются раздельно. Ошибки банка (BankError) не перехватываются —
кроме плановых платежей: без них прогноз строится по истории, а сбой честно указывается как пробел.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from agent.bank_client import BankClient, BankError
from agent.core import Trace, format_money
from agent.forecast import ForecastResult, forecast
from agent.intents import today as demo_today
from contracts.agent import AgentResponse, Basis, ResponseKind, StepKind
from contracts.audit import AuditEvent, EventType, write_event
from contracts.bank import Balance, Document

SUGGESTIONS = ["Почему ты так решил?", "Покажи последние платежи"]
CAVEAT = (
    "Это допущение, а не факт: если будет внеплановый крупный платёж или поступление, реальный результат будет другим."
)


def _verdict_text(r: ForecastResult) -> str:
    total = format_money(r.total_balance)
    if r.verdict == "unknown":
        if not r.facts:
            return (
                "**Не могу дать прогноз** — не нашёл счетов в BYN, поэтому не знаю ваш остаток "
                "и не могу оценить расходы."
            )
        return (
            f"**Не могу дать прогноз** — известно только одно: на счетах {total}. "
            "Оценить будущие расходы не по чему: в банке нет истории исполненных платежей в BYN."
        )
    assert r.expected_outflow is not None and r.projected_end_balance is not None
    base = f"На счетах {total}. "
    if r.scheduled:
        base += f"Известные списания до конца месяца (факт): {format_money(r.known_outflow)}. "
    if r.avg_daily_outflow is not None:
        other = r.expected_outflow - r.known_outflow
        base += (
            f"{'Прочие расходы' if r.scheduled else 'По истории платежей вы тратите'} в среднем "
            f"{format_money(r.avg_daily_outflow)} в день; до конца месяца {r.days_left} дн. → "
            f"{'ещё ' if r.scheduled else 'ожидаемые списания '}≈ {format_money(other)} (оценка). "
        )
    if r.scheduled:
        base += f"Всего ожидаемые списания ≈ {format_money(r.expected_outflow)}. "
    if r.verdict == "enough":
        return f"**Хватит.** {base}Останется ≈ {format_money(r.projected_end_balance)}."
    lack = format_money(-r.projected_end_balance)
    return (
        f"**Не хватит.** {base}Не хватит примерно {lack}. "
        "Можно пополнить счёт или перенести часть платежей на следующий месяц."
    )


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def _scheduled_block(r: ForecastResult) -> str:
    lines = []
    for rec in r.scheduled:
        due = date.fromisoformat(rec["due_date"]).strftime("%d.%m")
        amount = format_money(Decimal(str(rec["amount"])))
        lines.append(f"{due} — {rec.get('counterparty', '—')}, {amount}: {rec.get('purpose', '')}")
    return "**Плановые платежи до конца месяца (факт):**\n" + _bullets(lines)


def _text(r: ForecastResult) -> str:
    assumptions = list(r.assumptions)
    if r.verdict != "unknown":
        assumptions.append(CAVEAT)
    parts = [_verdict_text(r)]
    if r.scheduled:
        parts.append(_scheduled_block(r))
    parts.append(
        "**Допущения:**\n" + (_bullets(assumptions) if assumptions else "- Допущений нет: прогноз не строился.")
    )
    parts.append("**Чего не хватает в данных:**\n" + _bullets(r.gaps))
    return "\n\n".join(parts)


def forecast_answer(
    bank: BankClient, client_id: int, session_id: str, trace: Trace, today: date | None = None
) -> AgentResponse:
    today = today or demo_today()

    client = bank.get_client()
    trace.add(
        StepKind.API_CALL,
        "Получил данные клиента и список счетов",
        f"Счетов: {len(client.accounts)}.",
        Basis.FACT,
        call=bank.last_call,
    )
    balances: list[Balance] = []
    for account in client.accounts:
        balance = bank.get_balance(account)
        balances.append(balance)
        trace.add(
            StepKind.API_CALL,
            f"Получил остаток по счёту {account}",
            f"Остаток: {format_money(Decimal(balance.balance), balance.currency.alphaCode)}.",
            Basis.FACT,
            call=bank.last_call,
        )
    documents: list[Document] = bank.get_documents(limit=100)
    trace.add(
        StepKind.API_CALL,
        "Получил историю платежей",
        f"Документов: {len(documents)}.",
        Basis.FACT,
        call=bank.last_call,
    )

    scheduled: list[dict] = []
    scheduled_gap = None
    try:
        scheduled = bank.get_scheduled_payments(date_from=today.isoformat())
        trace.add(
            StepKind.API_CALL,
            "Получил плановые платежи",
            f"Записей с {today.strftime('%d.%m.%Y')}: {len(scheduled)}.",
            Basis.FACT,
            call=bank.last_call,
        )
    except BankError as err:
        scheduled_gap = f"не удалось получить плановые платежи ({err.human_message}) — прогноз только по истории"
        trace.add(StepKind.ERROR, "Не получил плановые платежи", scheduled_gap, Basis.GAP, call=bank.last_call)

    result = forecast(balances, documents, today, scheduled)
    if scheduled_gap:
        result.gaps.insert(0, scheduled_gap)
    if not client.accounts:
        result.gaps.insert(0, "у клиента нет счетов — остаток неизвестен")
    for fact in result.facts:
        trace.add(StepKind.CALCULATION, "Факт из данных банка", fact, Basis.FACT)
    for assumption in result.assumptions:
        trace.add(StepKind.CALCULATION, "Допущение расчёта", assumption, Basis.ASSUMPTION)
    for gap in result.gaps:
        trace.add(StepKind.CALCULATION, "Пробел в данных", gap, Basis.GAP)
    verdict_title = {
        "enough": "Денег хватает",
        "not_enough": "Денег не хватает",
        "unknown": "Прогноз невозможен",
    }[result.verdict]
    trace.add(
        StepKind.DECISION,
        f"Вывод: {verdict_title}",
        f"Остаток {format_money(result.total_balance)}; ожидаемые списания "
        f"{format_money(result.expected_outflow) if result.expected_outflow is not None else 'не оценены'}; "
        f"прогноз остатка на конец месяца "
        f"{format_money(result.projected_end_balance) if result.projected_end_balance is not None else 'неизвестен'}.",
        Basis.ASSUMPTION if result.verdict != "unknown" else Basis.GAP,
    )

    write_event(
        AuditEvent(
            event=EventType.FORECAST,
            actor="agent",
            session_id=session_id,
            client_id=client_id,
            details={
                "verdict": result.verdict,
                "total_balance": str(result.total_balance),
                "expected_outflow": str(result.expected_outflow),
                "projected_end_balance": str(result.projected_end_balance),
                "known_outflow": str(result.known_outflow),
                "scheduled_ids": [r.get("id") for r in result.scheduled],
            },
        )
    )
    return AgentResponse(
        kind=ResponseKind.ANSWER,
        text=_text(result),
        trace=trace.steps,
        suggestions=list(SUGGESTIONS),
    )

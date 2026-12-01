"""Прогноз «хватит ли денег до конца месяца» (D-008). Чистая функция: без HTTP, LLM и окружения.

Правила расчёта (всё на Decimal, float нигде не используется):
1. total_balance — сумма остатков всех счетов в BYN. Счета в других валютах не суммируются (это пробел).
2. Учитываются платежи: статус 17020 «Принят банком» или 17041 «Исполнен», валюта BYN (код 933 или «BYN»;
   если валюты в документе нет — считаем BYN, это допущение), есть сумма и дата документа <= today.
   Все документы в данных исходящие.
3. avg_daily_outflow = сумма учтённых платежей / число дней от даты самого раннего платежа до today включительно.
4. days_left — число дней ПОСЛЕ today до конца месяца (today=24.11.2026 -> 6: 25..30 ноября).
5. expected_outflow = avg_daily_outflow * days_left; projected_end_balance = total_balance - expected_outflow.
   enough, если projected >= 0, иначе not_enough.
6. Нет учтённых платежей или нет BYN-счетов -> unknown (expected/projected/avg = None).
7. Поступления в данных не представлены — это пробел, он указывается в gaps всегда.
Округление до 0.01 (ROUND_HALF_UP) делается только на выходе; внутри расчёт точный.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, Field

from contracts.bank import Attr, Balance, Document, StatusId

CENT = Decimal("0.01")
COUNTED_STATUSES = {StatusId.ACCEPTED.value, StatusId.EXECUTED.value}
BYN_CODES = {"933", "BYN"}
NO_INCOME_GAP = "нет данных о поступлениях"


class ForecastResult(BaseModel):
    verdict: Literal["enough", "not_enough", "unknown"]
    total_balance: Decimal
    expected_outflow: Decimal | None = None
    projected_end_balance: Decimal | None = None
    days_left: int
    avg_daily_outflow: Decimal | None = None
    facts: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)


def money(value: Decimal) -> Decimal:
    """Округление до копеек (только для выдачи)."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value: Decimal) -> str:
    """Для текста пользователю: 18391.3 → «18 391,30»."""
    whole, frac = f"{money(value):.2f}".split(".")
    sign = "-" if whole.startswith("-") else ""
    return f"{sign}{int(whole.lstrip('-')):,}".replace(",", " ") + f",{frac}"


def fmt_date(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def parse_amount(doc: Document) -> Decimal | None:
    value = doc.attr(Attr.AMOUNT)
    if not value:
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount > 0 else None


def parse_doc_date(doc: Document) -> date | None:
    value = doc.attr(Attr.DOC_DATE)
    if not value:
        return None
    try:
        return datetime.strptime(value, "%d.%m.%Y").date()
    except ValueError:
        return None


def is_byn(doc: Document) -> bool | None:
    """True/False по коду валюты; None — валюты в документе нет."""
    code = doc.attr(Attr.CURRENCY_CODE)
    return None if not code else code in BYN_CODES


def days_left_in_month(today: date) -> int:
    return calendar.monthrange(today.year, today.month)[1] - today.day


def select_payments(documents: list[Document], today: date) -> tuple[list[tuple[date, Decimal]], list[str], list[str]]:
    """Учитываемые платежи (дата, сумма), а также допущения и пробелы, найденные при отборе."""
    payments: list[tuple[date, Decimal]] = []
    no_currency = 0
    skipped_foreign = 0
    skipped_broken = 0
    for doc in documents:
        if doc.status.id not in COUNTED_STATUSES:
            continue
        doc_date, amount, byn = parse_doc_date(doc), parse_amount(doc), is_byn(doc)
        if byn is False:
            skipped_foreign += 1
        elif doc_date is None or amount is None:
            skipped_broken += 1
        elif doc_date <= today:
            no_currency += byn is None
            payments.append((doc_date, amount))
    assumptions, gaps = [], []
    if no_currency:
        assumptions.append(f"У {no_currency} платежей не указана валюта — считаем, что это BYN.")
    if skipped_foreign:
        gaps.append(f"{skipped_foreign} платежей не в BYN не учтены в прогнозе.")
    if skipped_broken:
        gaps.append(f"{skipped_broken} платежей без суммы или даты не учтены в прогнозе.")
    return payments, assumptions, gaps


def forecast(balances: list[Balance], documents: list[Document], today: date) -> ForecastResult:
    """Прогноз остатка на конец месяца по истории платежей (правила — в docstring модуля)."""
    facts: list[str] = []
    assumptions: list[str] = []
    gaps: list[str] = []

    byn = [b for b in balances if b.currency.alphaCode == "BYN"]
    other = [b for b in balances if b.currency.alphaCode != "BYN"]
    total = sum((Decimal(b.balance) for b in byn), Decimal(0))
    facts += [f"Остаток на счёте {b.accountNumber}: {fmt(Decimal(b.balance))} BYN." for b in byn]
    if other:
        gaps.append(f"{len(other)} счетов не в BYN не учтены в остатке.")
    if not byn:
        gaps.append("нет данных об остатке: у клиента нет счетов в BYN")

    payments, pay_assumptions, pay_gaps = select_payments(documents, today)
    assumptions += pay_assumptions
    gaps += pay_gaps
    days_left = days_left_in_month(today)
    gaps.append(NO_INCOME_GAP)

    if not payments:
        gaps.append("нет истории платежей: прогноз невозможен")
    if not payments or not byn:
        return ForecastResult(
            verdict="unknown",
            total_balance=money(total),
            days_left=days_left,
            facts=facts,
            assumptions=assumptions,
            gaps=gaps,
        )

    spent = sum((amount for _, amount in payments), Decimal(0))
    first = min(d for d, _ in payments)
    days_history = (today - first).days + 1
    avg = spent / days_history
    expected = avg * days_left
    projected = total - expected
    facts.append(f"Платежей за период: {len(payments)} на сумму {fmt(spent)} BYN.")
    facts.append(f"История: с {fmt_date(first)} по {fmt_date(today)} ({days_history} дн.).")
    assumptions.append(
        f"Средний расход в день = {fmt(spent)} / {days_history} = {fmt(avg)} BYN; "
        f"до конца месяца {days_left} дн., ожидаемые списания = {fmt(expected)} BYN."
    )
    assumptions.append("Будущие расходы оцениваем по среднему за историю; запланированных платежей в данных нет.")
    return ForecastResult(
        verdict="enough" if projected >= 0 else "not_enough",
        total_balance=money(total),
        expected_outflow=money(expected),
        projected_end_balance=money(projected),
        days_left=days_left,
        avg_daily_outflow=money(avg),
        facts=facts,
        assumptions=assumptions,
        gaps=gaps,
    )

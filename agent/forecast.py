"""Прогноз «хватит ли денег до конца месяца» (D-008, D-012). Чистая функция: без HTTP, LLM и окружения.

Правила расчёта (всё на Decimal, float нигде не используется):
1. total_balance — сумма остатков всех счетов в BYN. Счета в других валютах не суммируются (это пробел).
2. Учитываются платежи: статус 17020 «Принят банком» или 17041 «Исполнен», валюта BYN (код 933 или «BYN»;
   если валюты в документе нет — считаем BYN, это допущение), есть сумма и дата документа <= today.
   Все документы в данных исходящие.
3. avg_daily_outflow = сумма учтённых платежей ТЕКУЩЕГО МЕСЯЦА (с 1-го числа месяца today по today) / число дней от даты
   самого раннего из них до today включительно. Платежи прошлых месяцев в средний расход не входят (так синтетические
   октябрьские платежи из data/fixtures/synthetic_documents.json не меняют цифры ноября).
4. days_left — число дней ПОСЛЕ today до конца месяца (today=24.11.2026 -> 6: 25..30 ноября).
5. expected_outflow = avg_daily_outflow * days_left; projected_end_balance = total_balance - expected_outflow.
   enough, если projected >= 0, иначе not_enough.
6. Нет учтённых платежей или нет BYN-счетов -> unknown (expected/projected/avg = None).
7. Поступления в данных не представлены — это пробел, он указывается в gaps всегда.
8. Плановые платежи (D-012, параметр scheduled): учитываются записи в BYN со сроком today < due_date <= конец месяца
   (платежи «сегодня» уже в документах и остатке — это допущение). Их сумма — известные списания (ФАКТ, known_outflow).
   Прошлые платежи тем же получателям (по УНП, иначе по названию) в средний расход не входят — чтобы не считать дважды.
   expected_outflow = known_outflow + средний расход по прочим платежам * days_left. Если прочей истории нет, а плановые
   есть, вывод строится только по известным списаниям (avg_daily_outflow = None). Без scheduled — расчёт как в п. 1–6.
Округление до 0.01 (ROUND_HALF_UP) делается только на выходе; внутри расчёт точный.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal, NamedTuple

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
    known_outflow: Decimal = Decimal("0.00")  # сумма учтённых плановых платежей (ФАКТ, D-012)
    scheduled: list[dict] = Field(default_factory=list)  # какие плановые платежи учтены
    facts: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)


class Payment(NamedTuple):
    date: date
    amount: Decimal
    name: str  # получатель (может быть пустым)
    unp: str  # УНП получателя (может быть пустым)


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


def select_payments(documents: list[Document], today: date) -> tuple[list[Payment], list[str], list[str]]:
    """Учитываемые платежи (с получателем), а также допущения и пробелы, найденные при отборе."""
    payments: list[Payment] = []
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
            name = (doc.attr(Attr.CONTRAGENT) or "").strip()
            unp = (doc.attr(Attr.CONTRAGENT_UNP) or "").strip()
            payments.append(Payment(doc_date, amount, name, unp))
    assumptions, gaps = [], []
    if no_currency:
        assumptions.append(f"У {no_currency} платежей не указана валюта — считаем, что это BYN.")
    if skipped_foreign:
        gaps.append(f"{skipped_foreign} платежей не в BYN не учтены в прогнозе.")
    if skipped_broken:
        gaps.append(f"{skipped_broken} платежей без суммы или даты не учтены в прогнозе.")
    return payments, assumptions, gaps


def select_scheduled(scheduled: list[dict], today: date) -> tuple[list[dict], list[str]]:
    """Плановые платежи для прогноза: BYN, today < due_date <= конец месяца. Возвращает (записи, пробелы)."""
    month_end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    counted: list[dict] = []
    foreign = broken = 0
    for rec in scheduled:
        try:
            due = date.fromisoformat(str(rec["due_date"]))
            amount = Decimal(str(rec["amount"]))
        except (KeyError, ValueError, InvalidOperation):
            broken += 1
            continue
        if not today < due <= month_end:
            continue  # вне окна — молча: поздние даты не относятся к этому месяцу
        if str(rec.get("currency", "")).upper() not in BYN_CODES:
            foreign += 1
        elif not amount.is_finite() or amount <= 0:
            broken += 1
        else:
            counted.append(dict(rec))
    counted.sort(key=lambda r: (r["due_date"], str(r.get("id", ""))))
    gaps = []
    if foreign:
        gaps.append(f"{foreign} плановых платежей не в BYN не учтены в прогнозе.")
    if broken:
        gaps.append(f"{broken} плановых платежей без суммы или даты не учтены в прогнозе.")
    return counted, gaps


def same_recipient(payment: Payment, rec: dict) -> bool:
    """Получатель платежа совпадает с получателем плановой записи: по УНП, иначе по названию."""
    unp = str(rec.get("unp") or "").strip()
    if unp and payment.unp:
        return unp == payment.unp
    name = str(rec.get("counterparty") or "").strip().casefold()
    return bool(name) and name == payment.name.casefold()


def split_by_recipients(payments: list[Payment], counted: list[dict]) -> tuple[list[Payment], list[Payment]]:
    """(прочие платежи, платежи тем же получателям, что и в плановых)."""
    other: list[Payment] = []
    same: list[Payment] = []
    for p in payments:
        (same if any(same_recipient(p, rec) for rec in counted) else other).append(p)
    return other, same


def excluded_text(same: list[Payment]) -> str:
    by_name: dict[str, list[Decimal]] = {}
    for p in same:
        by_name.setdefault(p.name or p.unp, []).append(p.amount)
    parts = [f"{name} — {len(a)} шт. на {fmt(sum(a, Decimal(0)))} BYN" for name, a in by_name.items()]
    return (
        "Прошлые платежи тем же получателям, что и в плановых, не входят в средний расход "
        "(чтобы не посчитать дважды): " + "; ".join(parts) + "."
    )


def forecast(
    balances: list[Balance], documents: list[Document], today: date, scheduled: list[dict] | None = None
) -> ForecastResult:
    """Прогноз остатка на конец месяца по истории платежей и плановым платежам (правила — в docstring модуля)."""
    facts: list[str] = []
    assumptions: list[str] = []
    gaps: list[str] = []

    byn = [b for b in balances if b.currency.alphaCode == "BYN"]
    other_accounts = [b for b in balances if b.currency.alphaCode != "BYN"]
    total = sum((Decimal(b.balance) for b in byn), Decimal(0))
    facts += [f"Остаток на счёте {b.accountNumber}: {fmt(Decimal(b.balance))} BYN." for b in byn]
    if other_accounts:
        gaps.append(f"{len(other_accounts)} счетов не в BYN не учтены в остатке.")
    if not byn:
        gaps.append("нет данных об остатке: у клиента нет счетов в BYN")

    payments, pay_assumptions, pay_gaps = select_payments(documents, today)
    month_start = today.replace(day=1)
    payments = [p for p in payments if p.date >= month_start]  # средний расход — только по текущему месяцу
    assumptions += pay_assumptions
    gaps += pay_gaps
    days_left = days_left_in_month(today)
    gaps.append(NO_INCOME_GAP)

    counted: list[dict] = []
    if scheduled:
        counted, sched_gaps = select_scheduled(scheduled, today)
        gaps += sched_gaps
        assumptions.append(
            "Плановые платежи со сроком сегодня и раньше не учитываются: "
            "сегодняшние уже отражены в документах и остатке."
        )
    known = sum((Decimal(str(r["amount"])) for r in counted), Decimal(0))
    for r in counted:
        due = fmt_date(date.fromisoformat(r["due_date"]))
        facts.append(
            f"Плановый платёж {due}: {r.get('counterparty', '—')}, {fmt(Decimal(str(r['amount'])))} BYN, "
            f"{r.get('purpose', 'назначение не указано')}."
        )
    if counted:
        facts.append(f"Известные списания до конца месяца: {len(counted)} на сумму {fmt(known)} BYN.")

    history, same = split_by_recipients(payments, counted)
    if same:
        assumptions.append(excluded_text(same))

    if not byn or (not history and not counted):
        if not history and not counted:
            gaps.append("нет истории платежей: прогноз невозможен")
        return ForecastResult(
            verdict="unknown",
            total_balance=money(total),
            days_left=days_left,
            known_outflow=money(known),
            scheduled=counted,
            facts=facts,
            assumptions=assumptions,
            gaps=gaps,
        )

    if not history:  # есть только известные списания: другие расходы оценить не по чему
        gaps.append("нет истории прочих платежей: другие расходы оценить не по чему")
        projected = total - known
        facts.append(f"Остаток после известных списаний: {fmt(total)} - {fmt(known)} = {fmt(projected)} BYN.")
        return ForecastResult(
            verdict="enough" if projected >= 0 else "not_enough",
            total_balance=money(total),
            expected_outflow=money(known),
            projected_end_balance=money(projected),
            days_left=days_left,
            known_outflow=money(known),
            scheduled=counted,
            facts=facts,
            assumptions=assumptions,
            gaps=gaps,
        )

    spent = sum((p.amount for p in history), Decimal(0))
    first = min(p.date for p in history)
    days_history = (today - first).days + 1
    avg = spent / days_history
    other_outflow = avg * days_left
    expected = known + other_outflow
    projected = total - expected
    facts.append(f"Платежей за период: {len(history)} на сумму {fmt(spent)} BYN.")
    facts.append(f"История: с {fmt_date(first)} по {fmt_date(today)} ({days_history} дн.).")
    assumptions.append(f"Средний расход считаем по платежам текущего месяца (с {fmt_date(month_start)}).")
    assumptions.append(
        f"Средний расход в день = {fmt(spent)} / {days_history} = {fmt(avg)} BYN; "
        f"до конца месяца {days_left} дн., ожидаемые списания = {fmt(other_outflow)} BYN."
    )
    if counted:
        assumptions.append(
            f"Всего ожидаемые списания = известные {fmt(known)} + по среднему {fmt(other_outflow)} "
            f"= {fmt(expected)} BYN; прочие расходы оцениваем по среднему за историю."
        )
    else:
        assumptions.append("Будущие расходы оцениваем по среднему за историю; запланированных платежей в данных нет.")
    return ForecastResult(
        verdict="enough" if projected >= 0 else "not_enough",
        total_balance=money(total),
        expected_outflow=money(expected),
        projected_end_balance=money(projected),
        days_left=days_left,
        avg_daily_outflow=money(avg),
        known_outflow=money(known),
        scheduled=counted,
        facts=facts,
        assumptions=assumptions,
        gaps=gaps,
    )

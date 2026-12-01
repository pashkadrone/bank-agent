"""Намерение пользователя и нормализация значений (L-02). ВЛАДЕЛЕЦ: lead.

LLM и правила извлекают СЫРЫЕ куски текста (amount_text, period_text, counterparty).
Превращение в числа и даты — только здесь, кодом.
"""

from __future__ import annotations

import calendar
import os
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from pydantic import BaseModel


class IntentType(StrEnum):
    FIND_PAYMENT = "find_payment"  # найти платёж / операцию
    REPEAT_PAYMENT = "repeat_payment"  # повторить прошлый платёж
    NEW_PAYMENT = "new_payment"  # перевести / оплатить / создать платёж
    FORECAST = "forecast"  # хватит ли денег до конца месяца
    BALANCE = "balance"  # сколько денег / остаток
    EXPLAIN = "explain"  # почему ты так решил
    CONFIRM_YES = "confirm_yes"  # да, подтверждаю
    CONFIRM_NO = "confirm_no"  # нет, отмена
    UNKNOWN = "unknown"


class Intent(BaseModel):
    type: IntentType
    counterparty: str | None = None  # как сказал пользователь: «Гамме», «Рогам и копытам»
    amount: Decimal | None = None  # уже нормализовано кодом; может быть отрицательным — валидация в L-03
    amount_text: str | None = None  # исходный кусок текста суммы
    purpose: str | None = None  # «за доставку»
    period_from: date | None = None
    period_to: date | None = None
    period_text: str | None = None
    source: str = "rules"  # "rules" | "llm" — для trace
    wants_list: bool = False  # «покажи последние платежи» — список, а не один платёж


# ---------- «Сегодня» для демо ----------


def today() -> date:
    return date.fromisoformat(os.environ.get("DEMO_TODAY", "2026-11-24"))


# ---------- Сумма ----------

_WORD_NUMBERS = {
    "ноль": 0, "один": 1, "одна": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6,
    "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "двадцать": 20, "тридцать": 30, "сорок": 40,
    "пятьдесят": 50, "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80, "девяносто": 90, "сто": 100,
    "двести": 200, "триста": 300, "четыреста": 400, "пятьсот": 500, "шестьсот": 600, "семьсот": 700,
    "восемьсот": 800, "девятьсот": 900,
}  # fmt: skip
_MULTIPLIERS = {"тысяч": 1000, "тысяча": 1000, "тысячи": 1000, "тыс": 1000, "к": 1000, "k": 1000}

AMOUNT_RE = re.compile(
    r"(?<![\w.])(?P<sign>[-−–])?\s*(?P<num>\d{1,3}(?:[  ]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
    r"\s*(?P<mult>тыс(?:яч[аи]?)?\.?|к|k)?(?![\w])",
    re.IGNORECASE,
)


def normalize_amount(text: str | None) -> Decimal | None:
    """«1 250,50» → 1250.50; «1.5к» → 1500; «пятьсот» → 500; «-500» → -500. Не нашли — None."""
    if not text:
        return None
    m = AMOUNT_RE.search(text)
    if m:
        raw = m.group("num").replace(" ", "").replace(" ", "").replace(",", ".")
        try:
            value = Decimal(raw)
        except InvalidOperation:
            return None
        if m.group("mult"):
            value *= 1000
        if m.group("sign"):
            value = -value
        return value.quantize(Decimal("0.01"))
    # прописью: «пятьсот», «две тысячи триста», «полторы тысячи»
    total, current, found = Decimal(0), Decimal(0), False
    for word in re.findall(r"[а-яё]+", text.lower()):
        if word in ("полтора", "полторы"):
            current += Decimal("1.5")
            found = True
        elif word in _WORD_NUMBERS:
            current += _WORD_NUMBERS[word]
            found = True
        elif word in _MULTIPLIERS and found:
            total += max(current, 1) * _MULTIPLIERS[word]
            current = 0
    if not found:
        return None
    return (total + current).quantize(Decimal("0.01"))


# ---------- Период ----------

_MONTHS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}  # fmt: skip
_MONTH_RE = re.compile(
    r"\b(январ[ьяе]|феврал[ьяе]|март[ае]?|апрел[ьяе]|ма[йяе]|июн[ьяе]|июл[ьяе]|август[ае]?|"
    r"сентябр[ьяе]|октябр[ьяе]|ноябр[ьяе]|декабр[ьяе])\b"
)
_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\b")


def _month_range(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def normalize_period(text: str | None) -> tuple[date | None, date | None]:
    """«за октябрь», «в прошлом месяце», «за неделю», «с 01.11 по 15.11», «сегодня» → (от, до)."""
    if not text:
        return None, None
    t = text.lower()
    now = today()
    if "прошл" in t and "месяц" in t:
        first = now.replace(day=1) - timedelta(days=1)
        return _month_range(first.year, first.month)
    if ("этом" in t or "текущ" in t) and "месяц" in t:
        return now.replace(day=1), now
    if "недел" in t:
        return now - timedelta(days=7), now
    if "вчера" in t:
        d = now - timedelta(days=1)
        return d, d
    if "сегодня" in t:
        return now, now
    dates = _DATE_RE.findall(t)
    if dates:
        parsed = []
        for d, m, y in dates[:2]:
            year = int(y) + (2000 if y and len(y) == 2 else 0) if y else now.year
            try:
                parsed.append(date(year, int(m), int(d)))
            except ValueError:
                continue
        if len(parsed) == 2:
            return min(parsed), max(parsed)
        if len(parsed) == 1:
            return (parsed[0], now) if re.search(r"\b(с|после)\b", t) else (parsed[0], parsed[0])
    m = _MONTH_RE.search(t)
    if m:
        word = m.group(1)
        month = next(v for k, v in _MONTHS.items() if word.startswith(k))
        year = now.year if month <= now.month else now.year - 1
        return _month_range(year, month)
    return None, None

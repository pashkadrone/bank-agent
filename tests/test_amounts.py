"""B-30: копейки в суммах — normalize_amount, разбор правилами, проверка чисел в ответе."""

from __future__ import annotations

from decimal import Decimal

import pytest

from agent.answer_guard import money_numbers
from agent.intents import IntentType, find_amount_span, normalize_amount
from agent.rules import parse_rules

D = Decimal
COUNTERPARTIES = ["ООО Альфа", "ООО Бета", "ООО Гамма"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # таблица из задачи B-30
        ("150 рублей 50 копеек", D("150.50")),
        ("150 руб 50 коп", D("150.50")),
        ("150 р. 50 к.", D("150.50")),
        ("150р 50к", D("150.50")),
        ("сто пятьдесят рублей пятьдесят копеек", D("150.50")),
        ("50 копеек", D("0.50")),
        ("2 тыс 300 руб 15 коп", D("2300.15")),
        ("150,50", D("150.50")),
        ("150.50", D("150.50")),
        ("1 234,56", D("1234.56")),
        ("0,99", D("0.99")),
        ("1.5к", D("1500.00")),
        ("пятьсот", D("500.00")),
        ("-500", D("-500.00")),
        # свои
        ("2к", D("2000.00")),
        ("150 р. 50 коп.", D("150.50")),
        ("150 BYN 5 копеек", D("150.05")),
        ("150 бел. руб. 20 коп", D("150.20")),
        ("пятьдесят копеек", D("0.50")),
        ("одна копейка", D("0.01")),
        ("две тысячи триста", D("2300.00")),
        ("полторы тысячи", D("1500.00")),
        ("две тысячи триста рублей пять копеек", D("2300.05")),
        ("1 234 рубля 56 копеек", D("1234.56")),
        ("1 копейка", D("0.01")),
        ("0 рублей 99 копеек", D("0.99")),
        ("-150 рублей 50 копеек", D("-150.50")),
        # некорректные копейки — не округляем молча
        ("150 руб 150 коп", None),
        ("50,5 коп", None),
        ("150 руб 50,5 коп", None),
        ("150 копеек", None),
        ("сто копеек", None),
        ("без суммы", None),
    ],
)
def test_normalize_amount_kopecks(text: str, expected: Decimal | None) -> None:
    assert normalize_amount(text) == expected


def test_k_is_kopecks_only_after_rubles() -> None:
    assert normalize_amount("2к") == D("2000.00")
    assert normalize_amount("150р 50к") == D("150.50")
    assert normalize_amount("150 р. 50 к.") == D("150.50")


def test_amount_span_covers_whole_sum() -> None:
    text = "Переведи Гамме 150 рублей 50 копеек за поставку"
    start, end = find_amount_span(text) or (0, 0)
    assert text[start:end].strip() == "150 рублей 50 копеек"
    text = "Переведи Гамме сто пятьдесят рублей пятьдесят копеек за поставку"
    start, end = find_amount_span(text) or (0, 0)
    assert text[start:end].strip() == "сто пятьдесят рублей пятьдесят копеек"
    assert find_amount_span("покажи остаток") is None


@pytest.mark.parametrize(
    "message",
    [
        "Переведи Гамме 150 рублей 50 копеек за поставку",
        "Переведи Гамме 150 р. 50 коп. за поставку",
        "Переведи Гамме 150р 50к за поставку",
        "Переведи Гамме сто пятьдесят рублей пятьдесят копеек за поставку",
    ],
)
def test_rules_payment_with_kopecks(message: str) -> None:
    intent = parse_rules(message, counterparties=COUNTERPARTIES)
    assert intent is not None
    assert intent.type is IntentType.NEW_PAYMENT
    assert intent.amount == D("150.50")
    assert intent.counterparty == "ООО Гамма"
    assert intent.purpose == "за поставку"


def test_rules_only_kopecks_not_leaking_to_purpose() -> None:
    intent = parse_rules("Переведи Бете 50 копеек за доставку", counterparties=COUNTERPARTIES)
    assert intent is not None
    assert intent.amount == D("0.50")
    assert intent.counterparty == "ООО Бета"
    assert intent.purpose == "за доставку"


def test_rules_invalid_kopecks_give_no_amount() -> None:
    intent = parse_rules("Переведи Гамме 150 руб 150 коп", counterparties=COUNTERPARTIES)
    assert intent is not None
    assert intent.amount is None
    assert intent.counterparty == "ООО Гамма"


def test_rules_plain_amount_unchanged() -> None:
    intent = parse_rules("Переведи Гамме 1 250,50 за доставку", counterparties=COUNTERPARTIES)
    assert intent is not None
    assert intent.amount == D("1250.50")
    assert intent.purpose == "за доставку"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Платёж 150 рублей 50 копеек отправлен", {D("150.50")}),
        ("Платёж 150 р. 50 коп. отправлен", {D("150.50")}),
        ("Комиссия 50 копеек", {D("0.50")}),
        ("сто пятьдесят рублей пятьдесят копеек", {D("150.50")}),
        ("1 234 руб. 56 коп.", {D("1234.56")}),
        ("Остаток 13 079,20 BYN", {D("13079.20")}),
    ],
)
def test_money_numbers_kopecks(text: str, expected: set[Decimal]) -> None:
    assert money_numbers(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("на 1 234,56 к оплате", D("1234.56")),
        ("500 к оплате", D("500.00")),
        ("пятьсот к оплате", D("500.00")),
        ("2к", D("2000.00")),
        ("1.5к", D("1500.00")),
        ("5k", D("5000.00")),
        ("2 тыс", D("2000.00")),
    ],
)
def test_k_multiplier_only_glued(text: str, expected: Decimal) -> None:
    assert normalize_amount(text) == expected


def test_rules_preposition_k_not_thousands() -> None:
    intent = parse_rules("Повтори платёж Гамме на 1 234,56 к оплате", counterparties=COUNTERPARTIES)
    assert intent is not None
    assert intent.amount == D("1234.56")

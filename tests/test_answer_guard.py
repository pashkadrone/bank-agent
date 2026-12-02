"""B-24: проверка чисел в ответе консультанта."""

from decimal import Decimal

import pytest

from agent.answer_guard import money_numbers, unknown_numbers

D = Decimal


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Остаток 13 079,20 BYN", {D("13079.20")}),
        ("Остаток 13079.20", {D("13079.20")}),
        ("Сумма 19 830 руб.", {D("19830")}),
        ("Сумма 19 830", {D("19830")}),
        ("Сумма 19 830,5", {D("19830.50")}),
        ("Комиссия 6 750,80 BYN", {D("6750.80")}),
        ("Переведите 500", {D("500")}),
        ("Переведите пятьсот рублей", {D("500")}),
        ("Лимит две тысячи триста", {D("2300")}),
        ("Ставка 15%", {D("15")}),
        ("Ставка 15 %", {D("15")}),
        ("19830.00 и 19 830 и 19830", {D("19830")}),
        ("Лимит 2 тыс", {D("2000")}),
    ],
)
def test_money_formats(text: str, expected: set[Decimal]) -> None:
    assert money_numbers(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Платёж пройдёт 28.11",
        "Платёж пройдёт 28.11.2026",
        "Срок до 24 ноября",
        "С 1 декабря 2026 года",
        "В 2026 году",
        "Встреча в 10:30",
        "Встреча в 9:05",
        "УНП 190000001",
        "Счёт BY20ALFA30120000000000000000",
        "Ответ в 3–6 предложениях: 3–6 предложений",
        "1. Откройте раздел\n2) Выберите платёж\n- 3. Подтвердите",
        "   10. Готово",
        "Один раз в один день",
        "Платёж № 42",
        "Платёж №20090001",
        "Заявка # 3",
        "Заявка #3",
        "",
    ],
)
def test_not_numbers(text: str) -> None:
    assert money_numbers(text) == set()


def test_list_marker_vs_decimal() -> None:
    assert money_numbers("1.5 BYN") == {D("1.50")}
    assert money_numbers("1. Сумма 1.5 BYN") == {D("1.50")}
    assert money_numbers("Платёж 12.10 BYN") == {D("12.10")}


def test_numbers_around_dates_kept() -> None:
    assert money_numbers("28.11.2026 списано 13 079,20 BYN в 10:30") == {D("13079.20")}


def test_unknown_invented_amount_caught() -> None:
    assert unknown_numbers("Остаток 6 000 BYN", ["Остаток 19830.00"]) == ["6 000"]


@pytest.mark.parametrize(
    ("answer", "sources"),
    [
        ("Остаток 19 830 BYN", ["баланс: 19830.00"]),
        ("Остаток 19 830,00", ["19830"]),
        ("Переведите пятьсот", ["amount: 500.00"]),
        ("Ставка 15%", ["ставка 15"]),
    ],
)
def test_known_not_caught(answer: str, sources: list[str]) -> None:
    assert unknown_numbers(answer, sources) == []


def test_unknown_order_and_dedup() -> None:
    answer = "Сначала 7 000, потом 100, снова 7 000 и 7000,00"
    assert unknown_numbers(answer, ["100.00"]) == ["7 000", "7000,00"]


def test_unknown_uses_any_source() -> None:
    assert unknown_numbers("1 250,50 и 40", ["a 1250.50", "b 40.00"]) == []


@pytest.mark.parametrize(("answer", "sources"), [("", []), ("", ["100"]), ("Нет чисел", []), ("Сумма 5", [])])
def test_empty_inputs(answer: str, sources: list[str]) -> None:
    result = unknown_numbers(answer, sources)
    assert isinstance(result, list)
    assert result == (["5"] if answer == "Сумма 5" else [])

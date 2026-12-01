"""B-09: прогноз на конец месяца (agent/forecast.py) на реальных фикстурах."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from agent.forecast import forecast
from contracts.bank import Balance, Document

FIX = Path(__file__).resolve().parent.parent / "data" / "fixtures"
TODAY = date(2026, 11, 24)
NO_INCOME = "нет данных о поступлениях"


def load(client_id: int) -> tuple[list[Balance], list[Document]]:
    balances = json.loads((FIX / "balances.json").read_text(encoding="utf-8"))
    documents = json.loads((FIX / "documents.json").read_text(encoding="utf-8"))
    return (
        [Balance(**b) for b in balances if b["clientId"] == client_id],
        [Document(**d) for d in documents.get(str(client_id), [])],
    )


def run(client_id: int, today: date = TODAY):
    return forecast(*load(client_id), today)


def has_gap(result, text: str) -> bool:
    return any(text in gap for gap in result.gaps)


def test_client_20_enough():
    # Ручной расчёт. Остаток: 24950.00 + 19830.00 = 44780.00.
    # Платежи (6): 1250.00 + 840.50 + 3400.00 + 1950.00 + 4200.00 + 6750.80 = 18391.30.
    # Первый платёж 11.11.2026, today 24.11.2026 -> 14 дней включительно (11..24).
    # Среднее в день = 18391.30 / 14 = 1313.664285... (1313.66).
    # До конца месяца 6 дней (25..30): 1313.664285... * 6 = 7881.985714... -> 7881.99.
    # Итог = 44780.00 - 7881.985714... = 36898.014285... -> 36898.01 >= 0 -> enough.
    r = run(2000000020)
    assert r.verdict == "enough"
    assert r.total_balance == Decimal("44780.00")
    assert r.days_left == 6
    assert r.avg_daily_outflow == Decimal("1313.66")
    assert r.expected_outflow == Decimal("7881.99")
    assert r.projected_end_balance == Decimal("36898.01")
    assert any("18 391,30" in a for a in r.assumptions) and any("14" in a for a in r.assumptions)
    assert has_gap(r, NO_INCOME)


def test_client_32_not_enough():
    # Ручной расчёт. Остаток: 110.00 + 95.00 = 205.00.
    # Платежи (4): 24600.00 + 11850.40 + 19400.00 + 7620.85 = 63471.25.
    # Первый платёж 16.11.2026, today 24.11.2026 -> 9 дней включительно (16..24).
    # Среднее в день = 63471.25 / 9 = 7052.361111... (7052.36).
    # За 6 оставшихся дней: 7052.361111... * 6 = 42314.166666... -> 42314.17.
    # Итог = 205.00 - 42314.166666... = -42109.166666... -> -42109.17 < 0 -> not_enough.
    r = run(2000000032)
    assert r.verdict == "not_enough"
    assert r.total_balance == Decimal("205.00")
    assert r.avg_daily_outflow == Decimal("7052.36")
    assert r.expected_outflow == Decimal("42314.17")
    assert r.projected_end_balance == Decimal("-42109.17")
    assert has_gap(r, NO_INCOME)


def test_client_33_no_history_is_unknown():
    r = run(2000000033)
    assert r.verdict == "unknown"
    assert r.total_balance == Decimal("16750.00")
    assert r.expected_outflow is None and r.projected_end_balance is None and r.avg_daily_outflow is None
    assert has_gap(r, "нет истории платежей") and has_gap(r, NO_INCOME)


def test_client_24_without_accounts_is_unknown():
    r = run(2000000024)
    assert r.verdict == "unknown"
    assert r.total_balance == Decimal("0.00")
    assert has_gap(r, "нет данных об остатке") and has_gap(r, NO_INCOME)


def test_gap_about_income_everywhere():
    for client_id in (2000000020, 2000000021, 2000000022, 2000000030, 2000000031, 2000000032, 2000000033, 2000000024):
        assert has_gap(run(client_id), NO_INCOME), client_id


def test_all_money_are_decimal():
    r = run(2000000020)
    for value in (r.total_balance, r.expected_outflow, r.projected_end_balance, r.avg_daily_outflow):
        assert isinstance(value, Decimal)
    assert not any(isinstance(v, float) for v in r.model_dump().values())


def test_documents_after_today_are_ignored():
    # На 15.11 учитываются платежи от 11, 12 и 13 ноября (16.11 и позже — нет):
    # 1250.00 + 840.50 + 3400.00 = 5490.50
    # за 5 дней (11..15) -> 1098.10 в день; осталось 15 дней (16..30) -> 16471.50.
    r = run(2000000020, date(2026, 11, 15))
    assert r.days_left == 15
    assert r.avg_daily_outflow == Decimal("1098.10")
    assert r.expected_outflow == Decimal("16471.50")


def test_non_byn_account_is_not_summed():
    balances, documents = load(2000000020)
    usd = Balance(
        accountNumber="BY00BPSB00000000000000000001",
        clientId=2000000020,
        currency={"code": "840", "alphaCode": "USD"},
        balance="1000.00",
    )
    r = forecast([*balances, usd], documents, TODAY)
    assert r.total_balance == Decimal("44780.00")
    assert has_gap(r, "не в BYN")


def test_non_byn_payment_is_skipped_and_reported():
    balances, documents = load(2000000020)
    for attr in documents[0].attributes:
        if attr.enumName == "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE":
            attr.value = "840"
    r = forecast(balances, documents, TODAY)
    assert has_gap(r, "не в BYN")
    assert "17 141,30" in " ".join(r.facts)  # 18391.30 - 1250.00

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


# ---------- B-14: плановые платежи (D-012) ----------


def load_scheduled(client_id: int) -> list[dict]:
    data = json.loads((FIX / "scheduled_payments.json").read_text(encoding="utf-8"))
    return data.get(str(client_id), [])


def run_sched(client_id: int, today: date = TODAY):
    return forecast(*load(client_id), today, load_scheduled(client_id))


def test_client_20_with_scheduled():
    # Ручной расчёт. Остаток 44780.00. Плановые: SP-001 ООО Альфа 2500.00 (28.11), SP-002 ФСЗН 1840.30 (30.11);
    # SP-003 (ИМНС, 15.12) после конца месяца — игнорируется. Известные = 2500.00 + 1840.30 = 4340.30.
    # Из истории исключаем платежи ООО Альфа (УНП 200000101): 1250.00 + 840.50 = 2090.50.
    # Остаётся 18391.30 - 2090.50 = 16300.80; первый прочий платёж 13.11 -> 12 дней (13..24).
    # Среднее = 16300.80 / 12 = 1358.40; на 6 дней = 8150.40.
    # expected = 4340.30 + 8150.40 = 12490.70; итог = 44780.00 - 12490.70 = 32289.30 -> enough.
    r = run_sched(2000000020)
    assert [s["id"] for s in r.scheduled] == ["SP-001", "SP-002"]
    assert r.known_outflow == Decimal("4340.30")
    assert r.avg_daily_outflow == Decimal("1358.40")
    assert r.expected_outflow == r.known_outflow + Decimal("1358.40") * 6 == Decimal("12490.70")
    assert r.projected_end_balance == Decimal("32289.30")
    assert r.verdict == "enough"
    text = " ".join(r.facts + r.assumptions)
    assert "28.11.2026: ООО Альфа, 2 500,00 BYN" in text and "4 340,30" in text
    assert "ООО Альфа — 2 шт. на 2 090,50 BYN" in text  # допущение об исключении названо
    assert "15.12" not in text and "ИМНС" not in text  # декабрьский платёж не учтён
    assert has_gap(r, NO_INCOME)


def test_client_32_with_scheduled_not_enough():
    # Остаток 205.00. Плановый SP-004 (аренда, 27.11) 3100.00; его получатель ООО Аренда-Центр в истории не встречается.
    # Прочие платежи — все: 63471.25 / 9 дней = 7052.3611...; на 6 дней = 42314.1666...
    # expected = 3100.00 + 42314.1666... = 45414.1666... -> 45414.17; итог = 205.00 - 45414.1666... = -45209.17.
    r = run_sched(2000000032)
    assert r.known_outflow == Decimal("3100.00")
    assert r.avg_daily_outflow == Decimal("7052.36")
    assert r.expected_outflow == Decimal("45414.17")
    assert r.projected_end_balance == Decimal("-45209.17")
    assert r.verdict == "not_enough"


def test_client_33_known_outflow_only_is_enough():
    # Остаток 16750.00, истории платежей нет. Известный налог SP-005 = 4380.00 (26.11).
    # Итог = 16750.00 - 4380.00 = 12370.00 >= 0 -> enough (не unknown); среднего нет.
    r = run_sched(2000000033)
    assert r.verdict == "enough"
    assert r.known_outflow == Decimal("4380.00") and r.expected_outflow == Decimal("4380.00")
    assert r.projected_end_balance == Decimal("12370.00")
    assert r.avg_daily_outflow is None
    assert has_gap(r, "нет истории прочих платежей") and has_gap(r, NO_INCOME)
    assert not has_gap(r, "прогноз невозможен")


def test_client_33_known_outflow_exceeds_balance():
    # Налог 20000.00 > остатка 16750.00 -> 16750.00 - 20000.00 = -3250.00 -> not_enough
    rec = {**load_scheduled(2000000033)[0], "amount": "20000.00"}
    r = forecast(*load(2000000033), TODAY, [rec])
    assert r.verdict == "not_enough" and r.projected_end_balance == Decimal("-3250.00")


def test_without_scheduled_result_is_unchanged():
    for client_id in (2000000020, 2000000032, 2000000033):
        old = run(client_id)
        for empty in (None, []):
            new = forecast(*load(client_id), TODAY, empty)
            assert new == old, client_id
        assert old.known_outflow == Decimal("0.00") and old.scheduled == []


def test_scheduled_edge_cases():
    balances, documents = load(2000000020)
    base = load_scheduled(2000000020)[0]
    # срок сегодня и раньше не учитывается; не BYN — пробел; вне месяца — молча; без суммы — пробел
    recs = [
        {**base, "id": "A", "due_date": "2026-11-24"},
        {**base, "id": "B", "due_date": "2026-11-26", "currency": "USD"},
        {**base, "id": "C", "due_date": "2027-01-10"},
        {**base, "id": "D", "due_date": "2026-11-26", "amount": "abc"},
    ]
    r = forecast(balances, documents, TODAY, recs)
    assert r.scheduled == [] and r.known_outflow == Decimal("0.00")
    assert has_gap(r, "1 плановых платежей не в BYN") and has_gap(r, "1 плановых платежей без суммы")
    assert r.avg_daily_outflow == Decimal("1313.66")  # история целиком, как раньше
    last_day = forecast(balances, documents, TODAY, [{**base, "due_date": "2026-11-30"}])
    assert last_day.known_outflow == Decimal("2500.00")


def test_recipient_matched_by_name_without_unp():
    balances, documents = load(2000000020)
    rec = {**load_scheduled(2000000020)[0], "unp": ""}
    r = forecast(balances, documents, TODAY, [rec])
    assert r.avg_daily_outflow == Decimal("1358.40")  # ООО Альфа исключена по названию


def test_october_payment_does_not_affect_average():
    # B-18: средний расход считается только по платежам текущего месяца; октябрьские (в т.ч. синтетические) не влияют.
    balances, documents = load(2000000020)
    synthetic = json.loads((FIX / "synthetic_documents.json").read_text(encoding="utf-8"))["2000000020"]
    with_october = documents + [Document(**d) for d in synthetic]
    base = forecast(balances, documents, TODAY)
    r = forecast(balances, with_october, TODAY)
    assert (r.avg_daily_outflow, r.expected_outflow, r.projected_end_balance) == (
        base.avg_daily_outflow,
        base.expected_outflow,
        base.projected_end_balance,
    )
    assert any("текущего месяца (с 01.11.2026)" in a for a in r.assumptions)

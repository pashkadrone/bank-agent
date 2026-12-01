"""L-08: сценарий «Хватит ли мне денег до конца месяца?» против mock-банка (TestClient, без сети и LLM)."""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import Trace
from agent.forecast_scenario import forecast_answer
from contracts.agent import Basis, ResponseKind, StepKind
from contracts.audit import read_events
from contracts.bank import Attr
from mock_bank import app as mock_bank

C20, C32, C33, C24, C34 = 2000000020, 2000000032, 2000000033, 2000000024, 2000000034
TODAY = date(2026, 11, 24)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mock_bank.reset_state()


def run(client_id: int):
    bank = BankClient(client_id, session_id="s", http=TestClient(mock_bank.app))
    trace = Trace()
    return forecast_answer(bank, client_id, "s", trace, TODAY), bank


def test_s5_enough():
    # Клиент 20 (L-15, D-012): остаток 44780.00 BYN. Плановые до 30.11: Альфа 2500.00 (28.11) + ФСЗН 1840.30 (30.11)
    # = 4340.30 (факт). Прошлые платежи Альфе исключены из среднего; прочие 16300.80 за 12 дн. = 1358.40/дн.,
    # * 6 дн. = 8150.40 (оценка). Всего 12490.70; прогноз 44780.00 - 12490.70 = 32289.30 > 0.
    # Налог 15.12 — не в этом месяце.
    r, _ = run(C20)
    assert r.kind == ResponseKind.ANSWER
    assert "**Хватит.**" in r.text and "44 780,00" in r.text
    assert "4 340,30" in r.text and "8 150,40" in r.text and "12 490,70" in r.text and "32 289,30" in r.text
    assert "**Плановые платежи до конца месяца (факт):**" in r.text
    assert "28.11 — ООО Альфа, 2 500,00 BYN" in r.text and "30.11 — ФСЗН" in r.text
    assert "ИМНС" not in r.text  # срок 15.12 — за пределами месяца
    assert "**Допущения:**" in r.text and "**Чего не хватает в данных:**" in r.text
    assert "внеплановый крупный платёж" in r.text
    bases = {s.basis for s in r.trace}
    assert {Basis.FACT, Basis.ASSUMPTION, Basis.GAP} <= bases
    sources = " ".join(s.source or "" for s in r.trace)
    assert "/balance" in sources and "/documents" in sources and "/scheduled-payments" in sources
    assert all(s.http_status == 200 for s in r.trace if s.source)
    assert r.suggestions == ["Почему ты так решил?", "Покажи последние платежи"]


def test_s6_not_enough():
    r, _ = run(C32)
    assert "**Не хватит.**" in r.text and "205,00" in r.text
    assert "пополнить" in r.text and "**Допущения:**" in r.text


def test_s7_no_history_only_known_payments():
    # Клиент 33: истории нет, но есть плановый налог 4380.00 на 26.11 -> вывод только по известным списаниям.
    r, _ = run(C33)
    balance = next(
        b["balance"] for b in json.load(open("data/fixtures/balances.json", encoding="utf-8")) if b["clientId"] == C33
    )
    assert balance == "16750.00"
    assert "**Хватит.**" in r.text and "16 750,00" in r.text and "4 380,00" in r.text and "12 370,00" in r.text
    assert "в среднем" not in r.text  # среднего нет — оценивать не по чему
    assert "нет истории прочих платежей" in r.text and "нет данных о поступлениях" in r.text
    assert any(s.basis == Basis.GAP for s in r.trace)


def test_scheduled_failure_is_a_gap_not_an_error():
    admin = TestClient(mock_bank.app)
    admin.post("/_admin/faults", json={"path_contains": "/scheduled-payments", "status": 503})
    r, _ = run(C20)
    assert r.kind == ResponseKind.ANSWER and "**Хватит.**" in r.text
    assert "не удалось получить плановые платежи" in r.text
    assert "36 898,01" in r.text  # расчёт по истории целиком, как без плановых
    assert any(s.kind == StepKind.ERROR and s.http_status == 503 for s in r.trace)


@pytest.mark.parametrize("client_id", [C24, C34])
def test_client_without_accounts(client_id):
    r, _ = run(client_id)
    assert r.kind == ResponseKind.ANSWER
    assert "**Не могу дать прогноз**" in r.text and "счетов" in r.text
    assert "**Чего не хватает в данных:**" in r.text


def test_signed_payment_reduces_forecast_balance():
    before, bank = run(C20)
    doc_id = bank.create_document()
    bank.patch_document(
        doc_id,
        {
            Attr.DOC_NUMBER: str(doc_id),
            Attr.CURRENCY_CODE: "933",
            Attr.CUSTOMER_ACCOUNT: "BY02BPSB30121962750139330010",
            Attr.AMOUNT: "1000.00",
            Attr.PURPOSE: "Оплата по договору",
            Attr.CONTRAGENT: "ООО Бета",
            Attr.CONTRAGENT_UNP: "100000001",
            Attr.CONTRAGENT_ACCOUNT: "BY02BPSB30121962750139330099",
            Attr.CONTRAGENT_BANK_NAME: "ОАО Банк",
            Attr.CONTRAGENT_BIC: "BPSBBY2X",
            Attr.CONTRAGENT_COUNTRY: "112",
        },
    )
    bank.sign_document(doc_id, amount="1000.00")
    after, _ = run(C20)
    assert "44 780,00" in before.text
    assert "43 780,00" in after.text


def test_audit_forecast_event():
    run(C32)
    events = [e for e in read_events() if e.event == "forecast"]
    assert len(events) == 1
    e = events[0]
    assert e.client_id == C32 and e.session_id == "s"
    assert e.details["verdict"] == "not_enough" and e.details["total_balance"] == "205.00"
    assert {"expected_outflow", "projected_end_balance"} <= set(e.details)

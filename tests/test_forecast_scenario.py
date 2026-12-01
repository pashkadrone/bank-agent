"""L-08: сценарий «Хватит ли мне денег до конца месяца?» против mock-банка (TestClient, без сети и LLM)."""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import Trace
from agent.forecast_scenario import forecast_answer
from contracts.agent import Basis, ResponseKind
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
    # Клиент 20: остаток 24950.00 + 19830.00 = 44780.00 BYN. Учтённые платежи (17020/17041, BYN, <= 24.11.2026)
    # суммарно 18391.30 BYN, история 14 дн. (с 11.11 по 24.11 включительно) -> 18391.30 / 14 = 1313.66 BYN/дн.
    # До конца месяца 6 дн. (25..30.11): списания = 1313.66 * 6 = 7881.99; прогноз = 44780.00 - 7881.99 = 36898.01 > 0.
    r, _ = run(C20)
    assert r.kind == ResponseKind.ANSWER
    assert "**Хватит.**" in r.text and "44 780,00" in r.text
    assert "36 898,01" in r.text and "7 881,99" in r.text
    assert "**Допущения:**" in r.text and "**Чего не хватает в данных:**" in r.text
    assert "крупный плановый платёж" in r.text
    bases = {s.basis for s in r.trace}
    assert {Basis.FACT, Basis.ASSUMPTION, Basis.GAP} <= bases
    sources = " ".join(s.source or "" for s in r.trace)
    assert "/balance" in sources and "/documents" in sources
    assert all(s.http_status == 200 for s in r.trace if s.source)
    assert r.suggestions == ["Почему ты так решил?", "Покажи последние платежи"]


def test_s6_not_enough():
    r, _ = run(C32)
    assert "**Не хватит.**" in r.text and "205,00" in r.text
    assert "пополнить" in r.text and "**Допущения:**" in r.text


def test_s7_unknown_no_history():
    r, _ = run(C33)
    balance = next(
        b["balance"] for b in json.load(open("data/fixtures/balances.json", encoding="utf-8")) if b["clientId"] == C33
    )
    assert balance == "16750.00"
    assert "**Не могу дать прогноз**" in r.text and "16 750,00" in r.text
    assert "истории" in r.text
    assert "нет данных о поступлениях" in r.text
    assert any(s.basis == Basis.GAP for s in r.trace)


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

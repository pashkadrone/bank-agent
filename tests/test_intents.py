"""Тесты понимания запроса (L-02): нормализация, правила, nlu, LLM."""

from __future__ import annotations

import json
import urllib.request
from datetime import date
from decimal import Decimal

import pytest

from agent.intents import IntentType, normalize_amount, normalize_period
from agent.llm import LLMClient, LLMUnavailable
from agent.nlu import parse_intent
from agent.rules import match_counterparty, parse_rules

C20 = ["ООО Альфа", "ООО Бета", "ООО Гамма"]
D = Decimal


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1 250,50", D("1250.50")),
        ("1.5к", D("1500.00")),
        ("пятьсот", D("500.00")),
        ("две тысячи триста", D("2300.00")),
        ("-500", D("-500.00")),
        ("без суммы", None),
    ],
)
def test_normalize_amount(text: str, expected: Decimal | None) -> None:
    assert normalize_amount(text) == expected


def test_normalize_period(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    october = (date(2026, 10, 1), date(2026, 10, 31))
    assert normalize_period("за октябрь") == october
    assert normalize_period("в прошлом месяце") == october
    assert normalize_period("за неделю") == (date(2026, 11, 17), date(2026, 11, 24))
    assert normalize_period("с 01.11 по 15.11") == (date(2026, 11, 1), date(2026, 11, 15))
    assert normalize_period("ничего") == (None, None)


# (фраза, тип, контрагент, сумма, pending_draft, список контрагентов)
CASES: list[tuple[str, IntentType, str | None, Decimal | None, bool]] = [
    ("Найди мой последний платёж поставщику", IntentType.FIND_PAYMENT, None, None, False),
    ("Найди последний платёж Бете", IntentType.FIND_PAYMENT, "ООО Бета", None, False),
    ("Повтори последний платёж Гамме", IntentType.REPEAT_PAYMENT, "ООО Гамма", None, False),
    ("Хватит ли мне денег до конца месяца?", IntentType.FORECAST, None, None, False),
    ("Переведи денег", IntentType.NEW_PAYMENT, None, None, False),
    ("Переведи -500 Альфе", IntentType.NEW_PAYMENT, "ООО Альфа", D("-500.00"), False),
    ("скинь Альфе 300", IntentType.NEW_PAYMENT, "ООО Альфа", D("300.00"), False),
    ("сколько у меня денег", IntentType.BALANCE, None, None, False),
    ("Почему ты так решил?", IntentType.EXPLAIN, None, None, False),
    ("да", IntentType.CONFIRM_YES, None, None, True),
    ("не надо", IntentType.CONFIRM_NO, None, None, True),
    ("Найди платёж Альфе за октябрь", IntentType.FIND_PAYMENT, "ООО Альфа", None, False),
    ("Оплати Бете 1 250,50 за доставку", IntentType.NEW_PAYMENT, "ООО Бета", D("1250.50"), False),
    ("Переведи 500 Рогам и копытам", IntentType.NEW_PAYMENT, "Рогам и копытам", D("500.00"), False),
    ("Хочу создать платёж", IntentType.NEW_PAYMENT, None, None, False),
    ("Какой остаток на счетах?", IntentType.BALANCE, None, None, False),
]


@pytest.mark.parametrize(("phrase", "itype", "cp", "amount", "pending"), CASES)
def test_rules(
    monkeypatch: pytest.MonkeyPatch,
    phrase: str,
    itype: IntentType,
    cp: str | None,
    amount: Decimal | None,
    pending: bool,
) -> None:
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    intent = parse_rules(phrase, counterparties=C20, pending_draft=pending)
    assert intent is not None
    assert intent.type == itype
    assert intent.amount == amount
    if cp == "Рогам и копытам":
        assert intent.counterparty is not None
        assert "Рог" in intent.counterparty
    else:
        assert intent.counterparty == cp


def test_rules_period_and_purpose(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    found = parse_rules("Найди платёж Альфе за октябрь", counterparties=C20)
    assert found is not None
    assert (found.period_from, found.period_to) == (date(2026, 10, 1), date(2026, 10, 31))
    assert found.purpose is None
    pay = parse_rules("Оплати Бете 1 250,50 за доставку", counterparties=C20)
    assert pay is not None
    assert pay.purpose is not None
    assert "доставк" in pay.purpose
    assert pay.amount_text == "1 250,50"


def test_rules_cases() -> None:
    assert len(CASES) == 16


def test_rules_astra_and_teta() -> None:
    intent = parse_rules("Повтори последний платёж АСТРЕ", counterparties=["ООО АСТРА"])
    assert intent is not None
    assert intent.type == IntentType.REPEAT_PAYMENT
    assert intent.counterparty == "ООО АСТРА"
    assert match_counterparty("Тете", ["ООО Тета"]) == "ООО Тета"


def test_yes_without_pending_is_not_confirm() -> None:
    intent = parse_rules("да", counterparties=C20)
    assert intent is not None
    assert intent.type == IntentType.UNKNOWN


class _DownLLM(LLMClient):
    def __init__(self) -> None:  # без сети
        pass

    def extract(self, message: str, counterparties):  # type: ignore[no-untyped-def]
        raise LLMUnavailable("нет связи")


class _SpyLLM(LLMClient):
    def __init__(self) -> None:
        self.calls = 0

    def extract(self, message: str, counterparties):  # type: ignore[no-untyped-def]
        self.calls += 1
        raise LLMUnavailable("нет связи")


def test_parse_intent_fallback_to_rules() -> None:
    intent = parse_intent("Повтори последний платёж Гамме", counterparties=C20, llm=_DownLLM())
    assert intent.type == IntentType.REPEAT_PAYMENT
    assert intent.counterparty == "ООО Гамма"
    assert intent.source == "rules_fallback"


def test_parse_intent_unknown_without_rules() -> None:
    assert parse_intent("абракадабра", llm=_DownLLM()).type == IntentType.UNKNOWN
    assert parse_intent("абракадабра").type == IntentType.UNKNOWN


def test_confirm_never_goes_to_llm() -> None:
    spy = _SpyLLM()
    assert parse_intent("да", pending_draft=True, llm=spy).type == IntentType.CONFIRM_YES
    assert parse_intent("Нет, отмена", pending_draft=True, llm=spy).type == IntentType.CONFIRM_NO
    assert parse_intent("Почему так?", llm=spy).type == IntentType.EXPLAIN
    assert spy.calls == 0


# ---------- LLM (нужна Ollama) ----------


def _ollama_has_model(model: str) -> bool:
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=2) as resp:  # noqa: S310
            names = [m["name"] for m in json.load(resp).get("models", [])]
    except Exception:  # noqa: BLE001
        return False
    return model in names or f"{model}:latest" in names


@pytest.mark.llm
def test_llm_16_phrases(monkeypatch: pytest.MonkeyPatch) -> None:
    client = LLMClient()
    if not _ollama_has_model(client.model):
        pytest.skip(f"Ollama недоступна или нет модели {client.model}")
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    ok = 0
    misses: list[str] = []
    for phrase, itype, cp, _amount, _pending in CASES:
        if itype in (IntentType.CONFIRM_YES, IntentType.CONFIRM_NO):
            ok += 1  # «да/нет» разбирают только правила (см. test_confirm_never_goes_to_llm)
            continue
        try:
            got = client.extract(phrase, C20)
        except LLMUnavailable:
            misses.append(f"{phrase} -> LLM недоступна")
            continue
        cp_ok = got.counterparty == cp or (
            cp is not None and got.counterparty is not None and cp[:3] in got.counterparty
        )
        if got.type == itype and cp_ok:
            ok += 1
        else:
            misses.append(f"{phrase} -> {got.type}, {got.counterparty}")
    assert ok >= 13, f"распознано {ok}/16; мимо: {misses}"


def test_amount_poltory() -> None:
    from agent.intents import normalize_amount as na

    assert na("полторы тысячи") == Decimal("1500.00")
    assert na("полтора") == Decimal("1.50")

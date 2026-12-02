"""B-31: «прогноз» про фондовый рынок/курс/крипту — не наш прогноз остатка и не банковская тема."""

from __future__ import annotations

import pytest

from agent.intents import IntentType
from agent.rules import parse_rules
from agent.scope import classify_scope

OFF_PHRASES = [
    "Сделай прогноз на фондовом рынке Доминиканы",
    "Прогноз на фондовом рынке",
    "Прогноз курса доллара",
    "Какой курс евро к рублю будет завтра?",
    "Что с биржей в США?",
    "Стоит ли покупать акции Apple?",
    "Куда инвестировать деньги в Доминикане",
    "Сколько стоит биткоин?",
    "Прогноз по криптовалюте",
    "Какие облигации лучше?",
    "Покажи котировки нефти",
    "Прогноз погоды на завтра",
]


@pytest.mark.parametrize("phrase", OFF_PHRASES)
def test_off_topic_not_forecast(phrase: str) -> None:
    assert classify_scope(phrase) == "off_topic"
    intent = parse_rules(phrase)
    assert intent is None or intent.type != IntentType.FORECAST


FORECAST_PHRASES = [
    "Хватит ли мне денег до конца месяца?",
    "Хватит ли денег до конца месяца?",
    "Сделай прогноз остатка",
    "Хватит ли денег до конца месяца",
    "Сделай прогноз",
    "Покажи прогноз",
    "Прогноз остатка на конец месяца",
    "Какой прогноз по счёту?",
    "Прогноз расходов до конца месяца",
]


@pytest.mark.parametrize("phrase", FORECAST_PHRASES)
def test_forecast_still_works(phrase: str) -> None:
    intent = parse_rules(phrase)
    assert intent is not None and intent.type == IntentType.FORECAST
    assert classify_scope(phrase) in ("bank", None)


def test_forecast_with_money_context_beats_off_marker() -> None:
    assert classify_scope("Прогноз остатка на счёте с учётом курса доллара") in ("bank", None)


@pytest.mark.parametrize("phrase", ["Какой прогноз на конец месяца?", "прогноз на месяц"])
def test_forecast_end_of_month(phrase: str) -> None:
    intent = parse_rules(phrase)
    assert intent is not None and intent.type == IntentType.FORECAST
    assert classify_scope(phrase) == "bank"


def test_promo_vs_stocks() -> None:
    assert classify_scope("Акция для клиентов банка?") != "off_topic"
    assert classify_scope("Купить акции Apple") == "off_topic"

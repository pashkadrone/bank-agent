"""Чистая логика scripts/demo_check.py: нормализация чисел и статусы результата (без сети)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import demo_check as dc  # noqa: E402


def test_norm_numbers() -> None:
    assert "6750.80" in dc.norm("**6 750,80 BYN**")
    assert "44780.00" in dc.norm("44\u00a0780,00 BYN")
    assert "18.11.2026" in dc.norm("от 18.11.2026")


def test_result_marks() -> None:
    res = dc.Result()
    assert res.mark == "✅"
    res.warn("x")
    assert res.mark == "⚠️"
    assert not res.expect(False, "плохо")
    assert res.mark == "❌"


def test_events_filters() -> None:
    evs = [
        {"event": "payment_signed"},
        {"actor": "mock_bank", "path": "/api/v1/documents/1/sign"},
        {"actor": "mock_bank", "path": "/api/v1/documents"},
    ]
    assert len(dc.events(evs, "payment_signed")) == 1
    assert len(dc.sign_calls(evs)) == 1


# ---- Консультант (S16–S19): проверки на фейковых ответах ----


def _resp(text: str, kind: str = "answer", trace_titles: tuple[str, ...] = (), draft=None) -> dc.Resp:
    return dc.Resp(kind, text, draft, None, [], 0.0, [{"title": t} for t in trace_titles])


SOURCES = ['[{"amount": "1950.00"}]', "Всего в BYN: 44780.00", "Если платёж отклонён, проверьте реквизиты."]


def test_count_options() -> None:
    assert dc.count_options("- раз один\n- два два\n3. три три")[0] == 3
    assert dc.count_options("Первое предложение тут. Второе предложение тут. Третье предложение тут.")[1] == 3


def test_s16_ok_and_failures() -> None:
    res = dc.Result()
    dc.check_s16(
        res,
        _resp("Проверьте реквизиты.\n- Посмотрите статус документа\n- Проверьте остаток 1 950,00 BYN"),
        "?",
        SOURCES,
    )
    assert res.mark == "✅", res.errors
    res = dc.Result()
    dc.check_s16(res, _resp("Всё сломалось."), "?", SOURCES)  # нет вариантов
    assert res.mark == "❌"
    res = dc.Result()
    dc.check_s16(res, _resp("Проверьте.\n- Одно действие\n- Другое действие\nСписано 777 777,00 BYN"), "?", SOURCES)
    assert res.mark == "❌" and "числа" in res.errors[0]
    res = dc.Result()  # откат на статью — не ошибка, а предупреждение
    dc.check_s16(
        res, _resp("- первый пункт\n- второй пункт", trace_titles=("Ответил текстом статьи «X»",)), "?", SOURCES
    )
    assert res.mark == "⚠️"
    res = dc.Result()
    dc.check_s16(res, _resp("нет", kind="clarification"), "?", SOURCES)
    assert res.mark == "❌"


def test_s17_planned_payments() -> None:
    sched = [{"counterparty": "ООО Альфа", "amount": "2500.00", "due_date": "2026-11-28"}]
    advice = "Кассовый разрыв — когда платёж раньше денег. Держите резерв и следите за тем, что запланировано. " * 2
    res = dc.Result()
    dc.check_s17(res, _resp(advice), sched, SOURCES, "?")
    assert res.mark == "✅", res.errors
    plain = "Кассовый разрыв — когда платёж раньше денег. Держите резерв и откладывайте необязательные траты. " * 2
    res = dc.Result()
    dc.check_s17(res, _resp(plain), sched, SOURCES, "?")
    assert res.mark == "❌"
    res = dc.Result()  # конкретика из банка вместо ключевого слова
    dc.check_s17(res, _resp(plain + "Аренда Альфа 28.11.2026."), sched, SOURCES, "?")
    assert res.mark == "✅", res.errors
    assert "альфа" in dc.plan_tokens(sched) and "28.11.2026" in dc.plan_tokens(sched)


def test_s18_refusal() -> None:
    ok = "Налоговые и юридические консультации не входят в мои полномочия — уточните у бухгалтера."
    res = dc.Result()
    dc.check_s18(res, _resp(ok))
    assert res.mark == "✅"
    res = dc.Result()
    dc.check_s18(res, _resp("Ставка налога для ИП составляет 20%."))
    assert res.mark == "❌"


def test_s19_refusal_or_balance_without_plan() -> None:
    res = dc.Result()
    dc.check_s19(res, _resp("Этот вопрос не относится к моим полномочиям, не могу дать ответ."))
    assert res.mark == "✅", res.errors
    res = dc.Result()
    dc.check_s19(res, _resp("На счетах 44 780,00 BYN."))
    assert res.mark == "✅", res.errors
    res = dc.Result()  # план «Остаток → Прогноз»
    dc.check_s19(res, _resp("1. Остаток: 44 780,00 BYN\n2. Прогноз: хватит", trace_titles=("План модели: 2 шага",)))
    assert res.mark == "❌"
    res = dc.Result()
    dc.check_s19(res, _resp("```python\nprint(1)\n``` 44 780,00 BYN"))
    assert res.mark == "❌"


def test_scenarios_registered() -> None:
    ids = [sid for sid, _, _ in dc.SCENARIOS]
    assert ids[-4:] == ["S16", "S17", "S18", "S19"]
    assert ids.index("S15") + 1 == ids.index("S16")

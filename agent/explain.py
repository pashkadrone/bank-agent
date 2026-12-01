"""L-10: «Почему ты так решил?» — полное объяснение последнего сценария по trace. ВЛАДЕЛЕЦ: lead.

Без LLM: только шаблоны по данным trace (цифры, источники) и по последнему ответу агента.
Объяснение не должно противоречить основному ответу, поэтому суммы и даты берутся из тех же шагов trace.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from contracts.agent import AgentResponse, Basis, ResponseKind, StepKind, TraceStep

NOTHING = "Пока нечего объяснять — задайте вопрос."
SHORT_LIMIT = 450

# Подсказки по умолчанию для разных ситуаций.
SUGGEST_FIND = ["Повтори этот платёж", "Сколько у меня денег?"]
SUGGEST_DRAFT = ["Подтверждаю", "Отмена"]
SUGGEST_AFTER_PAYMENT = ["Покажи последние платежи", "Сколько у меня денег?"]
SUGGEST_FORECAST = ["Покажи последние платежи", "Сколько у меня денег?"]
SUGGEST_DENIED = ["Повтори этот платёж", "Покажи последние платежи"]
SUGGEST_DEFAULT = ["Сколько у меня денег?", "Покажи последние платежи"]


# ---------- Мелкие помощники ----------


def _money(value: Decimal | str, currency: str = "BYN") -> str:
    """Локальный форматтер (не импортируем agent.core, чтобы не было циклов): 18391.3 -> '18 391,30 BYN'."""
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return f"{value} {currency}"
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",") + f" {currency}"


def _tail(account: str) -> str:
    return f"…{account[-4:]}" if account else ""


def _first_line(text: str) -> str:
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    first = lines[0] if lines else ""
    if len(first) > SHORT_LIMIT:
        first = first[:SHORT_LIMIT].rsplit(" ", 1)[0] + "…"
    return first


def _title(step: TraceStep, prefix: str) -> bool:
    return step.title.startswith(prefix)


def _find_step(trace: list[TraceStep], *prefixes: str) -> TraceStep | None:
    return next((s for s in trace if any(s.title.startswith(p) for p in prefixes)), None)


def _line(step: TraceStep) -> str:
    return f"{step.title}: {step.detail}" if step.detail else step.title


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {i}" for i in items)


def _is_error_step(step: TraceStep) -> bool:
    return step.kind == StepKind.ERROR or (step.http_status is not None and step.http_status >= 400)


# ---------- Определение сценария ----------


def _scenario(trace: list[TraceStep], last: AgentResponse) -> str:
    """error | signed | denied | draft | forecast | balance | find | clarify | other."""
    if last.kind == ResponseKind.ERROR or any(_is_error_step(s) for s in trace):
        return "error"
    confirmations = [s for s in trace if s.kind == StepKind.CONFIRMATION]
    if any("подтвердил" in s.title.lower() for s in confirmations):
        return "signed"
    if any("отказался" in s.title.lower() for s in confirmations):
        return "denied"
    if last.draft is not None or last.kind == ResponseKind.CONFIRMATION_REQUIRED:
        return "draft"
    if any(_title(s, "Вывод:") or _title(s, "Допущение расчёта") for s in trace):
        return "forecast"
    if _find_step(trace, "Сложил остатки", "У клиента нет счетов"):
        return "balance"
    if last.kind == ResponseKind.CLARIFICATION:
        return "clarify"
    if any(s.kind == StepKind.INTENT and "найти платёж" in s.title for s in trace):
        return "find"
    if any(s.kind == StepKind.CLARIFY for s in trace):
        return "clarify"
    return "other"


# ---------- Разделы ----------


def _short(scenario: str, trace: list[TraceStep], last: AgentResponse) -> str:
    first = _first_line(last.text)
    if scenario == "draft" and last.draft is not None:
        d = last.draft
        return (
            f"Подготовил черновик платежа **{_money(d.amount, d.currency)}** → **{d.recipient_name}**. "
            "Он **ещё не отправлен**: деньги уйдут только после вашего подтверждения."
        )
    if scenario == "clarify" and last.kind == ResponseKind.CLARIFICATION:
        return f"Я не стал действовать наугад, а уточнил у вас: {first}"
    if scenario == "find":
        return f"Нашёл платёж по вашему запросу. Мой ответ: {first}"
    if scenario == "forecast":
        return f"Сделал прогноз остатка до конца месяца. Мой вывод: {first}"
    if scenario == "balance":
        return f"Посчитал ваш остаток. Мой ответ: {first}"
    if scenario == "error":
        return f"Не смог выполнить запрос до конца. Мой ответ: {first}"
    return f"Мой ответ был: {first}" if first else "Ответил по данным банка."


def _data_section(trace: list[TraceStep]) -> str:
    rows = [
        f"`{s.source}`" + (f" (HTTP {s.http_status})" if s.http_status else "") + f" — {_line(s)}"
        for s in trace
        if s.basis == Basis.FACT and s.source and not _is_error_step(s)
    ]
    return "**Какие данные получил**\n" + _bullets(rows) if rows else ""


def _steps_section(trace: list[TraceStep]) -> str:
    return "**Что сделал по шагам**\n" + "\n".join(f"{s.n}. {_line(s)}" for s in trace)


def _find_reasoning(trace: list[TraceStep]) -> list[str]:
    step = _find_step(trace, "Выбрал самый поздний", "Нашёл единственный")
    if step is None:
        return []
    candidates = step.data.get("candidates") or []
    lines = [f"{step.title}. {step.detail}".strip()]
    if candidates:
        listing = "; ".join(
            f"{c.get('date')} — {_money(c.get('amount') or '0')}"
            + (" (выбран)" if c.get("id") == step.data.get("selected_id") else "")
            for c in candidates[:6]
        )
        lines.append(f"Сравнивал по дате платежа: {listing}.")
    return lines


def _forecast_reasoning(trace: list[TraceStep]) -> list[str]:
    lines: list[str] = []
    for s in trace:
        if s.kind == StepKind.CALCULATION and s.basis == Basis.ASSUMPTION and "=" in s.detail:
            lines.append(s.detail)
    decision = _find_step(trace, "Вывод:")
    if decision is not None:
        lines.append(f"{decision.title}. {decision.detail}")
        m = re.match(
            r"Остаток (.+?); ожидаемые списания (.+?); прогноз остатка на конец месяца (.+?)\.$", decision.detail
        )
        if m and "не оценены" not in m.group(2):
            lines.append(f"Итого: остаток {m.group(1)} − ожидаемые списания {m.group(2)} = {m.group(3)}.")
        elif m:
            lines.append(
                f"Итого: известен только остаток {m.group(1)}; без оценки расходов прогноз невозможен, "
                "поэтому цифр «хватит/не хватит» я не называл."
            )
    return lines


def _payment_reasoning(trace: list[TraceStep], last: AgentResponse, scenario: str) -> list[str]:
    lines: list[str] = []
    base = _find_step(trace, "Взял за основу")
    recipient = _find_step(trace, "Определил получателя")
    if recipient is not None:
        lines.append(f"{recipient.title}. {recipient.detail}")
    if base is not None:
        source = base.detail.replace("документ ", "документ № ")
        lines.append(
            f"Реквизиты получателя, сумма и счёт получателя взяты из прошлого платежа ({source}) — "
            "я ничего не придумывал, все реквизиты из ответов банка."
        )
    else:
        lines.append("Реквизиты получателя взяты из ответов банка (справочник и история), я их не придумывал.")
    payer = _find_step(trace, "Выбрал счёт списания", "Счёт списания")
    if payer is not None:
        lines.append(f"Счёт списания: {payer.title.lower()} — {payer.detail}")
    elif base is not None:
        balance = _find_step(trace, "Проверил остаток счёта")
        tail = f" Остаток на нём: {balance.detail}." if balance is not None else ""
        lines.append(f"Счёт списания — тот же, с которого был оплачен прошлый платёж.{tail}")
    purpose = _find_step(trace, "Предложил назначение", "Назначение указано")
    if purpose is not None:
        lines.append(f"Назначение платежа: {purpose.title.lower()} — {purpose.detail}")
    elif base is not None:
        text = f": «{last.draft.purpose}»" if last.draft is not None and last.draft.purpose else ""
        lines.append(f"Назначение платежа скопировано из прошлого платежа{text}.")
    created = _find_step(trace, "Создал черновик")
    if created is not None:
        lines.append(
            f"Создал в банке черновик ({created.detail}) и заполнил его: он имеет статус «готов к подписанию»."
        )
    return lines


def _outcome_lines(trace: list[TraceStep], last: AgentResponse, scenario: str) -> list[str]:
    if scenario == "draft":
        return [
            "Это только **Черновик**: платёж ещё НЕ отправлен и деньги не списаны. "
            "Подпись выполняется только после вашего явного «да»; любое другое сообщение отменяет черновик."
        ]
    if scenario == "signed":
        confirm = next(s for s in trace if s.kind == StepKind.CONFIRMATION and "подтвердил" in s.title.lower())
        sign = _find_step(trace, "Подписал платёж")
        status = f" Банк ответил: {sign.detail}." if sign is not None else ""
        return [
            f"Подписал платёж только после вашего подтверждения (шаг {confirm.n}: «{confirm.title}»). "
            f"Без него подпись не выполняется.{status} "
            "Ваше «да» и подпись записаны в журнал аудита (confirmation_granted и payment_signed)."
        ]
    if scenario == "denied":
        return [
            "Вы отказались от платежа, поэтому ничего не отправлено: подпись не выполнялась, деньги не списаны. "
            "Черновик остался в документах банка, его можно удалить."
        ]
    return []


def _generic_reasoning(trace: list[TraceStep]) -> list[str]:
    kinds = (StepKind.DECISION, StepKind.CALCULATION, StepKind.VALIDATION)
    return [_line(s) for s in trace if s.kind in kinds and s.basis != Basis.GAP]


def _reasoning_section(trace: list[TraceStep], last: AgentResponse, scenario: str) -> str:
    if scenario == "error":
        return ""
    lines: list[str]
    if scenario == "find":
        lines = _find_reasoning(trace)
    elif scenario == "forecast":
        lines = _forecast_reasoning(trace)
    elif scenario in ("draft", "signed", "denied"):
        lines = _payment_reasoning(trace, last, scenario) + _outcome_lines(trace, last, scenario)
    else:
        lines = _generic_reasoning(trace)
    return "**Почему такой вывод**\n" + _bullets(lines) if lines else ""


def _assumption_risk(step: TraceStep) -> str:
    text = f"{step.title} {step.detail}".lower()
    if step.kind in (StepKind.CALCULATION, StepKind.DECISION) and ("расход" in text or "вывод" in text):
        return "если будут крупные плановые платежи или поступления"
    if "назначение" in text:
        return "если договор или счёт, по которому платим, другой"
    if "счёт списания" in text:
        return "если вы хотели платить с другого счёта"
    if "валют" in text:
        return "если у этих платежей была другая валюта"
    return "если исходные данные изменились или я понял запрос не так"


def _facts_and_assumptions(trace: list[TraceStep], last: AgentResponse, scenario: str) -> str:
    facts = [
        _line(s)
        for s in trace
        if s.basis in (Basis.FACT, Basis.USER)
        and not s.source
        and s.kind not in (StepKind.CONFIRMATION, StepKind.ERROR, StepKind.CLARIFY)
        and not _title(s, "Выбрал самый поздний")
    ]
    assumptions = [
        f"{_line(s)} — ⚠️ может быть неверным, {_assumption_risk(s)}."
        for s in trace
        if s.basis == Basis.ASSUMPTION and not _title(s, "Сверил реквизиты") and not _title(s, "Вывод:")
    ]
    if scenario in ("draft", "signed", "denied") and _find_step(trace, "Взял за основу"):
        if not _find_step(trace, "Выбрал счёт списания", "Счёт списания"):
            assumptions.append(
                "Счёт списания взят из прошлого платежа — ⚠️ может быть неверным, "
                "если вы хотели платить с другого счёта."
            )
        if not _find_step(trace, "Предложил назначение", "Назначение указано"):
            assumptions.append(
                "Назначение платежа скопировано из прошлого платежа — ⚠️ может быть неверным, "
                "если договор или счёт другой."
            )
    parts: list[str] = []
    if facts:
        parts.append("*Факты (из банка или от вас):*\n" + _bullets(facts))
    if assumptions:
        parts.append("*Допущения (это мои предположения, не факты):*\n" + _bullets(assumptions))
    return "**Факты и допущения**\n" + "\n".join(parts) if parts else ""


def _gap_impact(step: TraceStep) -> str:
    text = f"{step.title} {step.detail}".lower()
    if "поступлен" in text:
        return (
            "прогноз учитывает только расходы, поэтому он может быть занижен (пессимистичен): "
            "реальный остаток окажется выше, если ожидаются поступления"
        )
    if "истории" in text:
        return "без истории платежей нельзя оценить будущие расходы, поэтому прогноз невозможен — назвал только остаток"
    if "не в byn" in text:
        return "эти суммы не вошли в расчёт, поэтому итог может быть неточным"
    if "справочник" in text:
        return "реквизиты взяты из прошлого платежа, а не из справочника — проверьте их перед подтверждением"
    if "нет счетов" in text or "нет счёта" in text:
        return "без счетов нет остатка, поэтому считать не из чего"
    if "остаток" in text:
        return "я не знаю точно, хватит ли денег на счёте, и банк может отклонить платёж"
    if step.kind == StepKind.DECISION:
        return "поэтому я ничего не нашёл — можно изменить период или контрагента"
    if step.kind == StepKind.VALIDATION:
        return "платёж нельзя повторить: сначала нужны недостающие данные"
    return "вывод может быть неполным"


def _gaps_section(trace: list[TraceStep]) -> str:
    gaps = [s for s in trace if s.basis == Basis.GAP and s.kind != StepKind.CLARIFY and not _is_error_step(s)]
    rows = [f"{_line(s)}. **Как это влияет:** {_gap_impact(s)}." for s in gaps]
    return "**Чего не хватило и как это повлияло**\n" + _bullets(rows) if rows else ""


def _warnings_section(trace: list[TraceStep], last: AgentResponse) -> str:
    if last.draft is not None:
        warnings = list(last.draft.warnings)
    else:
        step = _find_step(trace, "Сверил реквизиты")
        warnings = [step.detail] if step is not None and step.basis != Basis.FACT else []
    if not warnings:
        return ""
    rows = [f"⚠️ {w} Проверьте это до подтверждения." if not w.endswith("?") else f"⚠️ {w}" for w in warnings]
    return "**На что обратить внимание**\n" + _bullets(rows)


def _clarify_section(trace: list[TraceStep], last: AgentResponse) -> str:
    steps = [s for s in trace if s.kind == StepKind.CLARIFY]
    if not steps:
        return ""
    lines: list[str] = []
    for s in steps:
        lines.append(f"Уточняющий вопрос: {s.title.lower()}. Почему: {s.detail or 'без этого нельзя выполнить запрос'}")
        later = next((i for i in trace if i.n > s.n and i.kind == StepKind.INTENT and i.basis == Basis.USER), None)
        if later is not None and last.kind != ResponseKind.CLARIFICATION:
            lines.append(f"Вы ответили ({later.detail}), и я продолжил с этого места.")
    if last.kind == ResponseKind.CLARIFICATION:
        lines.append(f"Мой вопрос: {_first_line(last.text)}")
        if last.suggestions:
            lines.append(f"Вариантов для выбора: {len(last.suggestions)} ({', '.join(last.suggestions[:6])}).")
        lines.append("Пока вы не ответите, я ничего не ищу и ничего не отправляю — гадать здесь нельзя.")
    return "**Почему я задал вопрос**\n" + _bullets(lines)


def _error_section(trace: list[TraceStep], last: AgentResponse) -> str:
    errors = [s for s in trace if _is_error_step(s)]
    if not errors and last.kind != ResponseKind.ERROR:
        return ""
    lines: list[str] = []
    for s in errors:
        where = f"Запрос `{s.source}` " if s.source else "Запрос к банку "
        code = f"вернул ошибку HTTP {s.http_status}" if s.http_status else "не удался"
        lines.append(f"{where}{code}. {s.detail}".strip())
    sentences = re.findall(r"[^.!?]*(?:не смог|НЕ отправлен|не отправлен|не прошла)[^.!?]*[.!?]", last.text)
    cleaned = [x.strip() for x in sentences if x.strip()]
    if not any("не смог" in x for x in cleaned):
        cleaned.insert(0, "Я не смог завершить действие, потому что банк не дал нужных данных.")
    lines.extend(cleaned)
    if not _find_step(trace, "Подписал платёж"):
        lines.append("Деньги не списаны и ничего не отправлено.")
    if "Повторить" in last.suggestions:
        lines.append("Что можно сделать: нажмите «Повторить» — сбои банка обычно временные.")
    else:
        lines.append("Что можно сделать: проверьте данные запроса или попробуйте позже.")
    return "**Что пошло не так**\n" + _bullets(lines)


def _suggestions(scenario: str, last: AgentResponse) -> list[str]:
    if scenario == "error":
        return ["Повторить"] if "Повторить" in last.suggestions else list(SUGGEST_DEFAULT[:1])
    if scenario == "clarify" and last.kind == ResponseKind.CLARIFICATION and last.suggestions:
        return list(last.suggestions[:2])
    return list(
        {
            "find": SUGGEST_FIND,
            "draft": SUGGEST_DRAFT,
            "signed": SUGGEST_AFTER_PAYMENT,
            "denied": SUGGEST_DENIED,
            "forecast": SUGGEST_FORECAST,
        }.get(scenario, SUGGEST_DEFAULT)
    )


# ---------- Публичная функция ----------


def explain_response(trace: list[TraceStep], last: AgentResponse | None) -> AgentResponse:
    """Собрать объяснение последнего сценария. Пустые разделы не выводятся."""
    if not trace or last is None:
        return AgentResponse(kind=ResponseKind.ANSWER, text=NOTHING)
    scenario = _scenario(trace, last)
    sections = [
        f"**Коротко:** {_short(scenario, trace, last)}",
        _data_section(trace),
        _steps_section(trace),
        _reasoning_section(trace, last, scenario),
        _facts_and_assumptions(trace, last, scenario),
        _gaps_section(trace),
        _warnings_section(trace, last),
        _clarify_section(trace, last),
        _error_section(trace, last),
    ]
    text = "\n\n".join(s for s in sections if s)
    return AgentResponse(
        kind=ResponseKind.ANSWER, text=text, trace=list(trace), suggestions=_suggestions(scenario, last)
    )

"""Разбор запроса без LLM: регулярки и ключевые слова (L-02, L-11). ВЛАДЕЛЕЦ: lead.

Используется как резервный парсер и для «денежных» фраз (да/нет), которые LLM не доверяем.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from agent.intents import (
    Intent,
    IntentType,
    find_amount_span,
    normalize_amount,
    normalize_period,
)
from agent.scope import has_money_context, has_off_marker

# ---------- Контрагент ----------

_LEGAL_FORMS = {"ооо", "оао", "зао", "уп", "ип", "оо", "чуп", "пао", "ао"}
_WORD_RE = re.compile(r"[a-zа-яё0-9\-]+", re.IGNORECASE)
GENERIC_COUNTERPARTIES = {
    "поставщику", "поставщика", "поставщик", "контрагенту", "контрагента", "контрагент",
    "получателю", "получателя", "получатель", "кому-нибудь", "кому-то", "кому", "кому-либо",
    "партнёру", "партнеру", "клиенту",
}  # fmt: skip


def _norm(text: str) -> str:
    return text.lower().replace("ё", "е")


def _core_words(name: str) -> list[str]:
    """«ООО «Гамма»» → ['гамма'] (без правовой формы и кавычек)."""
    words = _WORD_RE.findall(_norm(name))
    return [w for w in words if w not in _LEGAL_FORMS]


def _common_prefix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        n += 1
    return n


def _word_matches(word: str, core: str) -> bool:
    """Слово из фразы подходит к основе имени с учётом падежа."""
    if abs(len(word) - len(core)) > 3:
        return False
    return _common_prefix(word, core) >= max(3, len(core) - 2)


def match_counterparty(text: str | None, names: Sequence[str]) -> str | None:
    """Сопоставить кусок текста с каноническим именем контрагента («Гамме» → «ООО Гамма»)."""
    if not text:
        return None
    words = _WORD_RE.findall(_norm(text))
    for name in names:
        core = _core_words(name)
        if not core:
            continue
        size = len(core)
        for i in range(len(words) - size + 1):
            if all(_word_matches(words[i + j], core[j]) for j in range(size)):
                return name
    return None


def resolve_counterparty_text(text: str | None, names: Sequence[str]) -> str | None:
    """Каноническое имя из справочника, иначе текст как есть; обобщённые слова → None."""
    if not text or not text.strip():
        return None
    matched = match_counterparty(text, names)
    if matched:
        return matched
    cleaned = text.strip()
    if _norm(cleaned) in GENERIC_COUNTERPARTIES:
        return None
    stop = {_norm(s) for s in _STOPWORDS}
    if all(_norm(w) in stop for w in _WORD_RE.findall(cleaned)):  # «этот», «последние» — не получатель
        return None
    return cleaned


# ---------- Подтверждение ----------

_YES_WORDS = {
    "да", "подтверждаю", "подтвердить", "подтверди", "ок", "окей", "ok", "отправляй", "отправь", "давай",
    "конечно", "верно", "угу", "ага", "согласен", "согласна",
}  # fmt: skip
_NO_WORDS = {"нет", "отмена", "отмени", "отменить", "не", "стоп", "отбой", "надо", "нужно", "отправляй", "отправь"}
_NO_TRIGGERS = {"нет", "отмена", "отмени", "отменить", "не", "стоп", "отбой"}


def explain_request(message: str) -> bool:
    """Просьба объяснить решение помощника («почему ты так решил?»), а не вопрос о продукте."""
    return bool(_EXPLAIN_RE.search(_norm(message)))


def _confirmation(message: str) -> IntentType | None:
    words = _WORD_RE.findall(_norm(message))
    if not words or len(words) > 4:
        return None
    allowed = _YES_WORDS | _NO_WORDS
    if not all(w in allowed for w in words):
        return None
    if any(w in _NO_TRIGGERS for w in words):
        return IntentType.CONFIRM_NO
    if any(w in _YES_WORDS for w in words):
        return IntentType.CONFIRM_YES
    return None


# ---------- Ключевые слова намерений ----------

# D-015: «объясни решение» — только вопрос к самому помощнику; «Почему платёж не проходит?» — вопрос консультанту.
_EXPLAIN_RE = re.compile(
    r"почему ты|почему так|почему это|^\W*почему\W*$|объясни(?:\s+(?:почему|свое|своё|решение|это|ответ))?\W*$"
    r"|как ты решил|на каком основании|зачем ты"
)
_FORECAST_RE = re.compile(r"хватит|до конца месяца|в минус")
_FORECAST_WORD_RE = re.compile(r"прогноз")


def _is_forecast(low: str) -> bool:
    """B-31: «прогноз» — наш, если есть денежный контекст или фраза короткая и без чужих тем (рынок, курс, погода)."""
    if _FORECAST_RE.search(low):
        return True
    if not _FORECAST_WORD_RE.search(low):
        return False
    if has_money_context(low):
        return True
    return not has_off_marker(low) and len(low.split()) <= 4  # «Сделай прогноз», «Покажи прогноз»


_BALANCE_RE = re.compile(
    r"сколько (?:у меня )?денег(?! (?:нужно|надо|держать))|остат(?:ок|ки|ка)|баланс|сколько на счет"
)
_REPEAT_RE = re.compile(r"повтор|еще раз такой же|ещё раз такой же")
_NEW_VERB_RE = re.compile(
    r"\b(?:переведи|перевести|переведите|оплати|оплатить|скинь|отправь|заплати|заплатить|"
    r"создать|создай|создайте|хочу создать)\b"
)
_FIND_RE = re.compile(r"найди|найти|покажи|когда я платил|последн\w+ платеж")

# Слова, которые убираем при выделении «остатка» (имени контрагента).
_VERB_RE = re.compile(
    r"\b(?:найди|найти|покажи|повтори|повторить|переведи|перевести|оплати|оплатить|скинь|отправь|заплати|"
    r"заплатить|создать|создай|хочу|когда|я|платил)\b",
    re.IGNORECASE,
)
_STOPWORDS = {
    "мой", "моя", "мою", "мне", "мои", "последний", "последнюю", "последнего", "платёж", "платеж", "платежа",
    "платежу", "платежи", "денег", "деньги", "пожалуйста", "такой", "же", "ещё", "еще", "раз", "на", "в", "по",
    "для", "от", "с", "со", "то", "ли", "-",
    "этот", "эту", "это", "этого", "этому", "тот", "его", "её", "ее", "последние", "последних", "все", "всё",
    "платежей", "операции", "операций", "список", "недавние", "крайний", "крайние",
} | GENERIC_COUNTERPARTIES  # fmt: skip

_MONTHS_RE = (
    r"(?:январ[ьяе]|феврал[ьяе]|март[ае]?|апрел[ьяе]|ма[йяе]|июн[ьяе]|июл[ьяе]|август[ае]?|"
    r"сентябр[ьяе]|октябр[ьяе]|ноябр[ьяе]|декабр[ьяе])"
)
_DATE = r"\d{1,2}\.\d{1,2}(?:\.\d{2,4})?"
_PERIOD_RE = re.compile(
    rf"(?:с\s+{_DATE}\s+по\s+{_DATE})"
    r"|(?:(?:за|в)\s+(?:прошлом|этом|текущем)\s+месяце)"
    r"|(?:за\s+(?:последнюю\s+)?неделю)"
    rf"|(?:(?:за|в)\s+{_MONTHS_RE})"
    rf"|(?:(?:за|с|после)\s+{_DATE})"
    r"|\b(?:вчера|сегодня)\b",
    re.IGNORECASE,
)
_PURPOSE_RE = re.compile(r"\bза\s+(?P<what>[^,.;!?]+)", re.IGNORECASE)


def _extract_period(message: str) -> tuple[str | None, str | None]:
    """Найти фразу периода, которая действительно превращается в даты. Возвращает (текст, остаток сообщения)."""
    for m in _PERIOD_RE.finditer(_norm(message)):
        text = message[m.start() : m.end()]
        if normalize_period(text)[0] is not None:
            return text, message[: m.start()] + " " + message[m.end() :]
    return None, None


def _extract_amount(message: str) -> tuple[str | None, str | None]:
    """Вернуть (amount_text, сообщение без суммы). Сумма вырезается целиком: с рублями и копейками."""
    span = find_amount_span(message)
    if span is None:
        return None, None
    start, end = span
    return message[start:end].strip(), message[:start] + " " + message[end:]


def _leftover_counterparty(rest: str) -> str | None:
    rest = _VERB_RE.sub(" ", rest)
    words = [w for w in _WORD_RE.findall(rest) if w.lower().replace("ё", "е") not in {_norm(s) for s in _STOPWORDS}]
    # сохраняем исходный регистр; союзы внутри имени («Рогам и копытам») остаются
    return " ".join(words) or None


def _detect_type(low: str) -> IntentType | None:
    if _EXPLAIN_RE.search(low):
        return IntentType.EXPLAIN
    if _is_forecast(low):
        return IntentType.FORECAST
    if _BALANCE_RE.search(low):
        return IntentType.BALANCE
    if _REPEAT_RE.search(low):
        return IntentType.REPEAT_PAYMENT
    if _NEW_VERB_RE.search(low):
        return IntentType.NEW_PAYMENT
    if _FIND_RE.search(low):
        return IntentType.FIND_PAYMENT
    return None


_PAYMENT_TYPES = {IntentType.FIND_PAYMENT, IntentType.REPEAT_PAYMENT, IntentType.NEW_PAYMENT}

# ---------- B-32: «покажи плановые платежи» ----------
# Нового типа интента в contracts/ нет: это FIND_PAYMENT + wants_list + метка в purpose (см. is_scheduled_list);
# counterparty — необязательный фильтр по получателю («плановые платежи в ФСЗН»).
SCHEDULED_MARK = "@плановые"
_SCHEDULED_RE = re.compile(
    r"планов\w*\s+(?:платеж|списан|оплат|расход)|запланирован\w*|предстоящ\w+|будущ\w+\s+платеж"
    r"|предстоит\s+(?:заплатить|оплатить|платить)|ближайш\w+\s+платеж|график платежей"
)
# вопросы о самой функции и прогноз «хватит ли» — не команда показать список
_SCHEDULED_NOT_RE = re.compile(
    r"что такое|что значит|как (?:сделать|создать|настроить|добавить|отменить|работа|план)|можно ли|почему|зачем"
    r"|хватит|в минус"
)
_WILL_PAY_RE = re.compile(r"предстоит\s+(?:заплатить|оплатить|платить)")
_SCHEDULED_WORD_RE = re.compile(r"планов|запланир|предстоящ|будущ|ближайш|график")
_SCHEDULED_FILLER = {
    "покажи", "показать", "покажите", "выведи", "открой", "какие", "какой", "что", "у", "меня", "мне", "мои", "мой",
    "предстоит", "заплатить", "оплатить", "платить", "ближайшие", "будущие", "до", "конца", "месяца", "месяц",
    "есть", "список", "график", "платежей", "платежи", "платёж", "платеж", "расходы", "списания", "оплаты",
    "пожалуйста", "и", "все", "всё", "же", "ли", "в", "на", "по", "для", "к", "за", "от", "с", "со",
}  # fmt: skip


_BARE_LIST_RE = re.compile(r"^(?:мои\s+|все\s+)?платежи\s+(?:в|для|по|на|к)\s+(?P<who>[^?!.,]{2,60})$")


def scheduled_filter_text(message: str) -> str | None:
    """«Платежи в ИМНС» без глагола и слова «плановые»: кусок с получателем (проверяет core по плановым клиента)."""
    m = _BARE_LIST_RE.match(_norm(message).strip(" ."))
    if not m:
        return None
    start = message.lower().replace("ё", "е").find(m.group("who"))
    return message[start : start + len(m.group("who"))].strip() if start >= 0 else None


def is_scheduled_list(intent: Intent) -> bool:
    """B-32: это просьба показать плановые платежи (флаг в FIND_PAYMENT, т.к. нового типа интента нет)."""
    return intent.type == IntentType.FIND_PAYMENT and intent.purpose == SCHEDULED_MARK


def _parse_scheduled(low: str, message: str) -> Intent | None:
    if not _SCHEDULED_RE.search(low) or _SCHEDULED_NOT_RE.search(low):
        return None
    if _NEW_VERB_RE.search(_WILL_PAY_RE.sub(" ", low)) or _REPEAT_RE.search(
        low
    ):  # «повтори плановый платёж» — это про оплату
        return None
    words = [
        w for w in _WORD_RE.findall(message)
        if _norm(w) not in _SCHEDULED_FILLER and not _SCHEDULED_WORD_RE.match(_norm(w))
    ]  # fmt: skip
    return Intent(
        type=IntentType.FIND_PAYMENT,
        counterparty=" ".join(words) or None,
        purpose=SCHEDULED_MARK,
        wants_list=True,
        source="rules",
    )


def parse_rules(message: str, *, counterparties: Sequence[str] = (), pending_draft: bool = False) -> Intent | None:
    """Разобрать фразу правилами. None — если правила не уверены."""
    confirm = _confirmation(message)
    if confirm is not None:
        # «да/нет» значимы только при готовом черновике; иначе это просто непонятная фраза
        return Intent(type=confirm) if pending_draft else Intent(type=IntentType.UNKNOWN)

    scheduled = _parse_scheduled(_norm(message), message)
    if scheduled is not None:
        return scheduled

    intent_type = _detect_type(_norm(message))
    if intent_type is None:
        return None
    if intent_type not in _PAYMENT_TYPES:
        return Intent(type=intent_type)

    period_text, rest = _extract_period(message)
    rest = rest if rest is not None else message
    period_from, period_to = normalize_period(period_text)

    amount_text, rest2 = _extract_amount(rest)
    rest = rest2 if rest2 is not None else rest
    amount = normalize_amount(amount_text)

    counterparty = match_counterparty(message, counterparties)

    purpose = None
    pm = _PURPOSE_RE.search(rest)
    if pm:
        purpose = pm.group(0).strip()
        rest = rest[: pm.start()] + " " + rest[pm.end() :]

    if counterparty is None:
        counterparty = resolve_counterparty_text(_leftover_counterparty(rest), counterparties)

    return Intent(
        type=intent_type,
        counterparty=counterparty,
        amount=amount,
        amount_text=amount_text,
        purpose=purpose,
        period_from=period_from,
        period_to=period_to,
        period_text=period_text,
        source="rules",
    )

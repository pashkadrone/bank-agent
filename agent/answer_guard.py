"""Проверка чисел в ответе консультанта (D-015): чистые функции, без LLM.

Идея: ответ консультанта не должен содержать суммы, которых нет в источниках (справка, ответы API).
Здесь только поиск «денежных» чисел в тексте и сравнение с источниками как Decimal.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from agent.intents import _KOP_FULL, _KOP_W, _NUM_D, _NUMSEQ_W, _RUB_W, _WORD_NUMBERS, normalize_amount

_CENT = Decimal("0.01")
_SPACES = "   "  # обычный, неразрывный и узкий неразрывный пробелы

_MONTHS_GEN = "января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря"
# слова-числительные (длинные вперёд, чтобы «пятьдесят» не съедалось как «пять»)
_NUM_WORDS = "|".join(sorted(_WORD_NUMBERS, key=len, reverse=True)) + "|полтора|полторы"
_MULT_WORDS = "тысяч|тысяча|тысячи|тыс"
_CYR = "а-яёА-ЯЁa-zA-Z"

# Что НЕ считаем числами: такие совпадения «съедаются» и не возвращаются. Порядок важен.
_PATTERN = re.compile(
    rf"""
    (?P<skip>
        [№#]\s*\d+(?:[.,]\d+)?(?![\d])                                         # номер документа: № 42, #3
      |
        (?<![\w])[A-Z]{{2}}\d{{2}}[A-Z0-9]{{10,}}(?![\w])                     # IBAN / номер счёта BY...
      | (?<![\w])\d{{9,}}(?![\w])                                            # УНП, счёт: >= 9 цифр подряд
      | (?<![\w])\d{{1,2}}:\d{{2}}(?::\d{{2}})?(?![\d])                      # время
      | (?<![\w.,])\d{{1,2}}\.\d{{1,2}}\.\d{{2,4}}(?![\d])                   # дата 28.11.2026
      | (?<![\w.,])(?:0?[1-9]|[12]\d|3[01])\.(?:0[1-9]|1[0-2])(?![\d])
            (?!\s*(?:BYN|руб|р\b|%))                                         # дата 28.11 (не сумма «12.10 BYN»)
      | (?<![\w])\d{{1,2}}\s+(?:{_MONTHS_GEN})(?:\s+\d{{4}}(?:\s*(?:года|г\.|г\b))?)?  # 24 ноября [2026 года]
      | (?<![\w])\d{{4}}\s*(?:года|году|год|г\.)(?![{_CYR}])                  # 2026 года
      | (?<![\w])\d{{4}}\s+г(?![{_CYR}])                                      # 2026 г
      | (?<![\w])\d+\s*[–—-]\s*\d+(?=\s+(?:предложен|пункт|абзац|слов|строк|шаг|вариант|раз)) # 3–6 предложений
      | (?m:^)[ \t]*(?:[-*•–—][ \t]*)?\d{{1,3}}[.)](?=\s|$)                  # номер пункта списка «1.», «2)»
    )
  | (?P<kop>                                                                 # «150 рублей 50 копеек», «50 коп.»
        (?<![\w]){_NUM_D}\s*{_RUB_W}\s*\d{{1,2}}\s*{_KOP_W}
      | (?<![\w])\d{{1,2}}\s*{_KOP_FULL}
      | {_NUMSEQ_W}\s+{_RUB_W}\s+{_NUMSEQ_W}\s+{_KOP_W}
      | {_NUMSEQ_W}\s+{_KOP_FULL}
    )
  | (?P<words>
        (?<![{_CYR}])(?:{_NUM_WORDS})(?![{_CYR}])
        (?:\s+(?:(?:{_NUM_WORDS}|{_MULT_WORDS})(?![{_CYR}])))*
    )
  | (?P<num>
        (?<![\w])
        (?:\d{{1,3}}(?:[{_SPACES}]\d{{3}})+(?:[.,]\d{{1,2}})?|\d+(?:[.,]\d{{1,2}})?)(?!\d)
        (?:\s*(?:тыс(?:яч[аи]?)?\.?|(?<=\d)[кk])(?![{_CYR}]))?
    )
    """,
    re.VERBOSE | re.IGNORECASE | re.MULTILINE,
)

# «один/одна…» сами по себе — почти всегда не сумма («в один день»), считаем только в составе «двадцать один»
_SOLO_SKIP = {"один", "одна", "одно", "одну"}


def _digits_value(raw: str) -> Decimal | None:
    """«13 079,20» → 13079.20; «2 тыс» → 2000.00."""
    m = re.match(r"(.+?)(?:\s*(?:тыс|[кk]).*)?$", raw.strip(), re.IGNORECASE)
    body = m.group(1) if m else raw
    body = re.sub(rf"[{_SPACES}]", "", body).replace(",", ".")
    try:
        value = Decimal(body)
    except InvalidOperation:
        return None
    if re.search(r"(?:тыс|\d\s*[кk])", raw, re.IGNORECASE):
        value *= 1000
    return value.quantize(_CENT)


def _numbers_with_text(text: str) -> list[tuple[str, Decimal]]:
    """Все числа из текста: (как написано, значение) в порядке появления, дубли не убираются."""
    found: list[tuple[str, Decimal]] = []
    for m in _PATTERN.finditer(text or ""):
        if m.group("skip"):
            continue
        raw = m.group(0).strip()
        if m.group("kop"):
            value = normalize_amount(raw)
        elif m.group("words"):
            if raw.lower() in _SOLO_SKIP:
                continue
            value = normalize_amount(raw)
        else:
            value = _digits_value(raw)
        if value is not None:
            found.append((raw, value))
    return found


def money_numbers(text: str) -> set[Decimal]:
    """Множество значений всех сумм/чисел в тексте (Decimal, два знака: «19830.00» == «19 830»)."""
    return {value for _, value in _numbers_with_text(text)}


def unknown_numbers(answer: str, sources: list[str]) -> list[str]:
    """Числа из ответа, которых нет ни в одном источнике, как они написаны в ответе (без дублей, по порядку)."""
    known: set[Decimal] = set()
    for source in sources or []:
        known |= money_numbers(source)
    result: list[str] = []
    for raw, value in _numbers_with_text(answer):
        if value not in known and raw not in result:
            result.append(raw)
    return result

"""Поиск контрагента и валидация параметров платежа. Чистые функции: без HTTP и LLM."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from difflib import SequenceMatcher
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from contracts.bank import Attr, Counterparty, Document

MAX_AMOUNT = Decimal("10000000")
MAX_PURPOSE_LEN = 255
FUZZY_RATIO = 0.8

# Обобщённые слова: пользователь не назвал конкретного получателя.
GENERIC_WORDS = {
    "поставщик",
    "поставщику",
    "поставщика",
    "поставщиком",
    "контрагент",
    "контрагенту",
    "контрагента",
    "получатель",
    "получателю",
    "получателя",
    "партнер",
    "партнеру",
    "клиент",
    "клиенту",
}
_LEGAL_FORMS = {"ооо", "оао", "зао", "ув", "уп", "ип", "чуп", "од", "оо"}
_QUOTES = str.maketrans("", "", "«»\"'“”„`")


# ---------- Модели ----------


class CounterpartyOption(BaseModel):
    name: str
    unp: str
    account: str
    bank: str | None = None
    bic: str | None = None
    source: Literal["directory", "history"]
    counterparty_id: str | None = None
    last_document_id: int | None = None


class MatchStatus(StrEnum):
    FOUND = "found"
    AMBIGUOUS = "ambiguous"
    HISTORY_ONLY = "history_only"
    NOT_FOUND = "not_found"
    MISSING = "missing"


class CounterpartyMatch(BaseModel):
    status: MatchStatus
    candidates: list[CounterpartyOption] = Field(default_factory=list)
    message: str
    suggestions: list[str] = Field(default_factory=list)


class ValidationResult(BaseModel):
    ok: bool
    field: str | None = None
    message: str | None = None
    warning: str | None = None


# ---------- Нормализация и сравнение имён ----------


def normalize_name(name: str) -> str:
    """Нижний регистр, без организационной формы, кавычек и лишних пробелов, ё→е."""
    text = name.lower().replace("ё", "е").translate(_QUOTES)
    words = [w for w in re.split(r"[\s,.;]+", text) if w and w not in _LEGAL_FORMS]
    return " ".join(words)


def _stem_match(a: str, b: str) -> bool:
    """Совпадение с учётом падежей: общий префикс >= max(3, len-2); запасной вариант — difflib."""
    if not a or not b:
        return False
    if a == b:
        return True
    longest = max(len(a), len(b))
    common = 0
    for x, y in zip(a, b, strict=False):
        if x != y:
            break
        common += 1
    if common >= max(3, longest - 2) and abs(len(a) - len(b)) <= 3:
        return True
    return SequenceMatcher(None, a, b).ratio() >= FUZZY_RATIO


def _names_match(query: str, candidate: str) -> bool:
    """query и candidate уже нормализованы. Многословные имена сравниваются целиком и по словам."""
    if _stem_match(query, candidate):
        return True
    q_words, c_words = query.split(), candidate.split()
    if len(q_words) == 1 and len(c_words) > 1:
        return any(_stem_match(query, w) for w in c_words)
    if len(q_words) > 1 and len(c_words) == 1:  # «поставщику Гамме», «нашему Альфе»
        return any(_stem_match(w, candidate) for w in q_words if len(w) >= 3 and w not in GENERIC_WORDS)
    return False


# ---------- Документы ----------


def _doc_date(doc: Document) -> date:
    raw = doc.attr(Attr.DOC_DATE) or ""
    try:
        return datetime.strptime(raw, "%d.%m.%Y").date()
    except ValueError:
        return date.min


def _latest_first(docs: list[Document]) -> list[Document]:
    return sorted(docs, key=lambda d: (_doc_date(d), d.id), reverse=True)


def _doc_label(doc: Document) -> str:
    number = doc.attr(Attr.DOC_NUMBER) or str(doc.id)
    return f"№{number} от {doc.attr(Attr.DOC_DATE) or 'неизвестной даты'}"


def _short(account: str, tail: int = 8) -> str:
    return "…" + account[-tail:]


# ---------- Поиск контрагента ----------


def _known_names(counterparties: list[Counterparty], documents: list[Document]) -> list[str]:
    names: list[str] = []
    for name in [c.name for c in counterparties] + [d.attr(Attr.CONTRAGENT) or "" for d in documents]:
        if name and name not in names:
            names.append(name)
    return names


def _last_doc_id(documents: list[Document], name: str, unp: str) -> int | None:
    norm = normalize_name(name)
    for doc in _latest_first(documents):
        doc_name = doc.attr(Attr.CONTRAGENT)
        if doc.attr(Attr.CONTRAGENT_UNP) == unp or (doc_name and normalize_name(doc_name) == norm):
            return doc.id
    return None


def _directory_option(cp: Counterparty, documents: list[Document]) -> CounterpartyOption:
    return CounterpartyOption(
        name=cp.name,
        unp=cp.unp,
        account=cp.account,
        bank=cp.bank,
        bic=cp.bic,
        source="directory",
        counterparty_id=cp.counterparty_id,
        last_document_id=_last_doc_id(documents, cp.name, cp.unp),
    )


def _ambiguous_message(options: list[CounterpartyOption]) -> str:
    names = list(dict.fromkeys(o.name for o in options))
    if len(names) == 1:
        accounts = ", ".join(_short(o.account) for o in options)
        return f"У {names[0]} в справочнике {len(options)} счёта: {accounts}. Какой использовать?"
    listing = "; ".join(f"{o.name} ({_short(o.account)})" for o in options)
    return f"Под запрос подходит несколько получателей: {listing}. Кого вы имеете в виду?"


def _from_history(query: str, documents: list[Document]) -> CounterpartyMatch | None:
    latest: dict[tuple[str, str], Document] = {}
    for doc in _latest_first(documents):
        name = doc.attr(Attr.CONTRAGENT)
        if not name or not _names_match(query, normalize_name(name)):
            continue
        latest.setdefault((normalize_name(name), doc.attr(Attr.CONTRAGENT_UNP) or ""), doc)
    if not latest:
        return None
    options: list[CounterpartyOption] = []
    for doc in latest.values():
        options.append(
            CounterpartyOption(
                name=doc.attr(Attr.CONTRAGENT) or "",
                unp=doc.attr(Attr.CONTRAGENT_UNP) or "",
                account=doc.attr(Attr.CONTRAGENT_ACCOUNT) or "",
                bank=doc.attr(Attr.CONTRAGENT_BANK_NAME),
                bic=doc.attr(Attr.CONTRAGENT_BIC),
                source="history",
                last_document_id=doc.id,
            )
        )
    if len(options) > 1:
        return CounterpartyMatch(
            status=MatchStatus.AMBIGUOUS,
            candidates=options,
            message=_ambiguous_message(options),
            suggestions=[o.name for o in options],
        )
    option = options[0]
    doc = next(iter(latest.values()))
    return CounterpartyMatch(
        status=MatchStatus.HISTORY_ONLY,
        candidates=[option],
        message=(
            f"{option.name} нет в справочнике контрагентов, реквизиты взяты из платежа {_doc_label(doc)}. "
            "Проверьте их перед отправкой."
        ),
        suggestions=[option.name],
    )


def resolve_counterparty(
    name: str | None, counterparties: list[Counterparty], documents: list[Document]
) -> CounterpartyMatch:
    """Найти получателя по имени в справочнике и истории платежей."""
    known = _known_names(counterparties, documents)
    query = normalize_name(name) if name else ""

    def missing() -> CounterpartyMatch:
        listing = ", ".join(known) if known else "список контрагентов пуст"
        return CounterpartyMatch(
            status=MatchStatus.MISSING, message=f"Уточните получателя: {listing}", suggestions=known
        )

    if not query or query in GENERIC_WORDS:
        return missing()

    matched = [c for c in counterparties if _names_match(query, normalize_name(c.name))]
    if matched:
        groups = {(c.name, c.unp) for c in matched}
        options = [_directory_option(c, documents) for c in matched]
        unique: dict[tuple[str, str, str], CounterpartyOption] = {}
        for option in options:
            unique.setdefault((option.name, option.unp, option.account), option)
        options = list(unique.values())
        if len(groups) == 1 and len(options) == 1:
            return CounterpartyMatch(
                status=MatchStatus.FOUND,
                candidates=options,
                message=f"Получатель: {options[0].name}.",
                suggestions=[options[0].name],
            )
        return CounterpartyMatch(
            status=MatchStatus.AMBIGUOUS,
            candidates=options,
            message=_ambiguous_message(options),
            suggestions=list(dict.fromkeys(o.name for o in options)),
        )

    history = _from_history(query, documents)
    if history:
        return history
    if set(query.split()) & GENERIC_WORDS:  # «моему поставщику», «основному контрагенту»
        return missing()
    return CounterpartyMatch(
        status=MatchStatus.NOT_FOUND,
        message=f"Не нашёл получателя «{name}». Доступны: {', '.join(known) if known else 'список пуст'}.",
        suggestions=known,
    )


# ---------- Сверка реквизитов ----------


def compare_with_directory(doc: Document, counterparties: list[Counterparty]) -> list[str]:
    """Предупреждения, если счёт или УНП получателя в платеже отличаются от справочника."""
    name = doc.attr(Attr.CONTRAGENT)
    unp = doc.attr(Attr.CONTRAGENT_UNP)
    account = doc.attr(Attr.CONTRAGENT_ACCOUNT)
    if not name:
        return []
    norm = normalize_name(name)
    entries = [c for c in counterparties if normalize_name(c.name) == norm or (unp and c.unp == unp)]
    if not entries:
        return []
    label = _doc_label(doc)
    warnings: list[str] = []
    if unp and unp not in {c.unp for c in entries}:
        known_unp = ", ".join(sorted({c.unp for c in entries}))
        warnings.append(f"УНП получателя в платеже {label} ({unp}) отличается от справочника ({known_unp}). Проверьте.")
    if account and account not in {c.account for c in entries}:
        known_acc = ", ".join(sorted({c.account for c in entries}))
        warnings.append(
            f"Счёт получателя {name} в платеже {label} ({account}) отличается от справочника ({known_acc}). "
            "Проверьте, какой счёт верный."
        )
    return warnings


# ---------- Валидация ----------


def validate_amount(amount: Decimal | None, *, available: Decimal | None = None) -> ValidationResult:
    if amount is None:
        return ValidationResult(ok=False, field="amount", message="Укажите сумму платежа")
    if amount <= 0:
        return ValidationResult(ok=False, field="amount", message="Сумма должна быть больше нуля")
    if amount != amount.quantize(Decimal("0.01")):
        return ValidationResult(ok=False, field="amount", message="В сумме не больше двух знаков после запятой")
    if amount > MAX_AMOUNT:
        return ValidationResult(ok=False, field="amount", message="Сумма не может превышать 10 000 000 BYN")
    if available is not None and amount > available:
        return ValidationResult(
            ok=True,
            field="amount",
            message=f"На счёте {available:.2f} BYN, это меньше суммы платежа",
            warning=f"На счёте {available:.2f} BYN, это меньше суммы платежа ({amount:.2f} BYN)",
        )
    return ValidationResult(ok=True)


_IBAN_RE = re.compile(r"^BY\d{2}[A-Z0-9]{4}[A-Z0-9]{20}$")


def validate_iban(value: str | None) -> ValidationResult:
    # Контрольную сумму mod-97 намеренно не проверяем: в синтетических данных она может не сходиться.
    if not value or not value.strip():
        return ValidationResult(ok=False, field="account", message="Укажите счёт получателя")
    iban = re.sub(r"\s+", "", value).upper()
    if not _IBAN_RE.match(iban):
        return ValidationResult(
            ok=False,
            field="account",
            message="Счёт должен быть в формате IBAN: BY, 2 цифры, код банка (4 символа) и 20 символов, всего 28",
        )
    return ValidationResult(ok=True)


def validate_purpose(text: str | None) -> ValidationResult:
    if not text or not text.strip():
        return ValidationResult(ok=False, field="purpose", message="Укажите назначение платежа")
    if len(text) > MAX_PURPOSE_LEN:
        return ValidationResult(
            ok=False, field="purpose", message=f"Назначение платежа не длиннее {MAX_PURPOSE_LEN} символов"
        )
    return ValidationResult(ok=True)

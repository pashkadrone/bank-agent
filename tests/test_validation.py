"""Тесты поиска контрагента и валидации на реальных фикстурах."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from agent.validation import (
    MatchStatus,
    compare_with_directory,
    resolve_counterparty,
    validate_amount,
    validate_iban,
    validate_purpose,
)
from contracts.bank import Counterparty, Document

FIXTURES = Path(__file__).resolve().parent.parent / "data" / "fixtures"


def _load(client_id: str) -> tuple[list[Counterparty], list[Document]]:
    cps = json.loads((FIXTURES / "counterparties.json").read_text(encoding="utf-8"))
    docs = json.loads((FIXTURES / "documents.json").read_text(encoding="utf-8"))
    return [Counterparty(**c) for c in cps[client_id]], [Document(**d) for d in docs[client_id]]


@pytest.mark.parametrize("query", ["Гамме", "гамма", "ГАММА", "Гаммой", "ООО «Гамма»"])
def test_gamma_found(query: str) -> None:
    cps, docs = _load("2000000020")
    match = resolve_counterparty(query, cps, docs)
    assert match.status == MatchStatus.FOUND
    assert match.candidates[0].name == "ООО Гамма"
    assert match.candidates[0].source == "directory"
    assert match.candidates[0].last_document_id == 20095197


def test_beta_found() -> None:
    cps, docs = _load("2000000020")
    assert resolve_counterparty("Бете", cps, docs).status == MatchStatus.FOUND


def test_astra_ambiguous() -> None:
    cps, docs = _load("2000000030")
    match = resolve_counterparty("АСТРЕ", cps, docs)
    assert match.status == MatchStatus.AMBIGUOUS
    assert len(match.candidates) == 2
    assert len({c.account for c in match.candidates}) == 2
    assert "АСТРА" in match.message


def test_omikron_ambiguous() -> None:
    cps, docs = _load("2000000030")
    match = resolve_counterparty("Омикрон", cps, docs)
    assert match.status == MatchStatus.AMBIGUOUS
    assert len(match.candidates) == 2


def test_teta_history_only() -> None:
    cps, docs = _load("2000000030")
    match = resolve_counterparty("Тете", cps, docs)
    assert match.status == MatchStatus.HISTORY_ONLY
    option = match.candidates[0]
    assert option.source == "history"
    assert option.unp == "200000108"
    assert option.last_document_id == 20095207  # самый поздний платёж Теты (18.11)
    assert option.account == "BY02BPSB30121962750139330000"
    assert "нет в справочнике" in match.message


def test_sigma_history_only() -> None:
    cps, docs = _load("2000000031")
    match = resolve_counterparty("Сигме", cps, docs)
    assert match.status == MatchStatus.HISTORY_ONLY
    assert match.candidates[0].unp == "200000111"


def test_not_found() -> None:
    cps, docs = _load("2000000020")
    match = resolve_counterparty("Рога и копыта", cps, docs)
    assert match.status == MatchStatus.NOT_FOUND
    assert match.suggestions
    assert "ООО Гамма" in match.suggestions


@pytest.mark.parametrize("query", [None, "", "поставщику", "Контрагенту"])
def test_missing(query: str | None) -> None:
    cps, docs = _load("2000000020")
    match = resolve_counterparty(query, cps, docs)
    assert match.status == MatchStatus.MISSING
    assert match.suggestions
    assert match.message.startswith("Уточните получателя")


def test_compare_with_directory_account_differs() -> None:
    cps, docs = _load("2000000020")
    doc = next(d for d in docs if d.id == 20095197)
    warnings = compare_with_directory(doc, cps)
    assert warnings
    assert any("Счёт" in w for w in warnings)


def test_compare_with_directory_unknown_counterparty() -> None:
    cps, docs = _load("2000000030")
    doc = next(d for d in docs if d.id == 20095207)  # Тета, нет в справочнике
    assert compare_with_directory(doc, cps) == []


@pytest.mark.parametrize("amount", [Decimal("-500"), Decimal("0"), Decimal("1.234"), Decimal("10000000.01"), None])
def test_amount_invalid(amount: Decimal | None) -> None:
    result = validate_amount(amount)
    assert not result.ok
    assert result.message


def test_amount_ok() -> None:
    result = validate_amount(Decimal("500"))
    assert result.ok
    assert result.warning is None


def test_amount_exceeds_available_is_warning() -> None:
    result = validate_amount(Decimal("500"), available=Decimal("205"))
    assert result.ok
    assert result.warning
    assert "205.00" in result.warning


@pytest.mark.parametrize("value", ["BY02BPSB30121962750139330010", "BY02 BPSB 3012 1962 7501 3933 0010"])
def test_iban_ok(value: str) -> None:
    assert validate_iban(value).ok


@pytest.mark.parametrize("value", ["BY123", None, "", "RU02BPSB30121962750139330010"])
def test_iban_invalid(value: str | None) -> None:
    assert not validate_iban(value).ok


def test_purpose() -> None:
    assert validate_purpose("Оплата по счёту 5").ok
    assert not validate_purpose(None).ok
    assert not validate_purpose("   ").ok
    assert not validate_purpose("а" * 256).ok


def test_generic_phrase_is_missing_not_not_found():
    import json
    from pathlib import Path

    from agent.validation import MatchStatus, resolve_counterparty
    from contracts.bank import Counterparty, Document

    fix = Path(__file__).resolve().parent.parent / "data" / "fixtures"
    cps = [
        Counterparty(**c) for c in json.loads((fix / "counterparties.json").read_text(encoding="utf-8"))["2000000020"]
    ]
    docs = [Document(**d) for d in json.loads((fix / "documents.json").read_text(encoding="utf-8"))["2000000020"]]
    assert resolve_counterparty("моему поставщику", cps, docs).status == MatchStatus.MISSING
    assert resolve_counterparty("поставщику Гамме", cps, docs).status == MatchStatus.FOUND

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

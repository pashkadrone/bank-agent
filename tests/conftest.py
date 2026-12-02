"""Общие фикстуры: экраны сервера агента по умолчанию ходят в mock-банк in-process, а не в сеть."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import mock_bank.app as mock_app
from agent import server
from agent.bank_client import BankClient


@pytest.fixture(autouse=True)
def _ui_bank_in_process(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("LLM_LOG", "0")  # тесты не пишут в настоящий logs/llm.jsonl (B-28)
    monkeypatch.delenv("AGENT_MODE", raising=False)  # AGENT_MODE из .env не влияет на тесты (D-016)
    # Тесты не зависят от локального .env: SMS-код выключен (тесты D-011 включают его сами), «сегодня» фиксировано.
    monkeypatch.setenv("OTP_ENABLED", "0")
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mock_app.reset_state()
    http = TestClient(mock_app.app)
    monkeypatch.setattr(server, "bank_factory", lambda cid: BankClient(cid, session_id="ui", http=http))

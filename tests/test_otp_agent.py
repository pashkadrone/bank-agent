"""L-14 (D-011): подтверждение платежа SMS-кодом. Флаг OTP_ENABLED=1, mock-банк in-process."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import BankAgent
from contracts.agent import ResponseKind
from contracts.audit import read_events
from mock_bank import app as mock_bank

C20 = 2000000020
GAMMA = "Повтори последний платёж Гамме"


@pytest.fixture
def agent(tmp_path, monkeypatch) -> BankAgent:
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    monkeypatch.setenv("OTP_ENABLED", "1")
    mock_bank.reset_state()
    http = TestClient(mock_bank.app)
    return BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)


def doc_status(doc_id: str) -> int:
    return next(d for d in mock_bank.DOCUMENTS[str(C20)] if d["id"] == int(doc_id))["status"]["id"]


def balance_0020() -> str:
    return next(b for b in mock_bank.BALANCES if b["clientId"] == C20 and b["accountNumber"].endswith("0020"))[
        "balance"
    ]


def events(name: str) -> list:
    return [e for e in read_events() if e.event == name]


def start(agent: BankAgent):
    draft = agent.handle("s", C20, GAMMA).draft
    assert draft is not None
    first = agent.confirm("s", draft.draft_id, True)
    assert first.kind == ResponseKind.OTP_REQUIRED and first.otp and first.otp.demo_code
    return draft, first


def test_yes_sends_code_and_does_not_sign(agent):
    draft, first = start(agent)
    assert first.otp.phone_masked == "+375 33 ***-**-52" and first.otp.attempts_left == 3
    assert doc_status(draft.draft_id) == 17010  # «Готов к подписанию» — не подписан
    assert balance_0020() == "19830.00"
    assert not events("payment_signed") and len(events("otp_sent")) == 1


def test_correct_code_signs_once_and_audit_links(agent, tmp_path):
    draft, first = start(agent)
    done = agent.confirm("s", draft.draft_id, True, first.otp.demo_code)
    assert done.kind == ResponseKind.ANSWER and "Принят банком" in done.text
    assert doc_status(draft.draft_id) == 17020 and balance_0020() == "13079.20"
    granted, sent, signed = events("confirmation_granted"), events("otp_sent"), events("payment_signed")
    assert len(granted) == len(sent) == len(signed) == 1
    cid = granted[0].details["confirmation_id"]
    assert sent[0].details["confirmation_id"] == cid == signed[0].details["confirmation_id"]
    log = Path(tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert first.otp.demo_code not in log  # сам код в аудит не попадает


def test_wrong_code_then_right(agent):
    draft, first = start(agent)
    wrong = "000001" if first.otp.demo_code != "000001" else "000002"
    bad = agent.confirm("s", draft.draft_id, True, wrong)
    assert bad.kind == ResponseKind.OTP_REQUIRED and bad.otp.attempts_left == 2 and "Неверный код" in bad.text
    assert doc_status(draft.draft_id) == 17010 and len(events("otp_failed")) == 1
    ok = agent.confirm("s", draft.draft_id, True, first.otp.demo_code)
    assert ok.kind == ResponseKind.ANSWER and doc_status(draft.draft_id) == 17020


def test_three_wrong_blocks_code_until_resend(agent):
    draft, first = start(agent)
    wrong = "000001" if first.otp.demo_code != "000001" else "000002"
    for _ in range(3):
        last = agent.confirm("s", draft.draft_id, True, wrong)
    assert last.otp.attempts_left == 0 and "закончились" in last.text
    still = agent.confirm("s", draft.draft_id, True, first.otp.demo_code)  # даже верный старый код — нет
    assert still.kind == ResponseKind.OTP_REQUIRED and doc_status(draft.draft_id) == 17010
    again = agent.handle("s", C20, "Отправь код ещё раз")
    assert again.kind == ResponseKind.OTP_REQUIRED and again.otp.attempts_left == 3
    ok = agent.confirm("s", draft.draft_id, True, again.otp.demo_code)
    assert ok.kind == ResponseKind.ANSWER and balance_0020() == "13079.20"


def test_chat_yes_then_code_typed_in_chat(agent):
    draft = agent.handle("s", C20, GAMMA).draft
    sent = agent.handle("s", C20, "да")
    assert sent.kind == ResponseKind.OTP_REQUIRED
    reminder = agent.handle("s", C20, "да")  # повторное «да» не шлёт новый SMS
    assert reminder.kind == ResponseKind.OTP_REQUIRED and len(events("otp_sent")) == 1
    code = sent.otp.demo_code
    done = agent.handle("s", C20, f"{code[:3]} {code[3:]}")  # с пробелом — тоже код
    assert done.kind == ResponseKind.ANSWER and doc_status(draft.draft_id) == 17020


def test_resend_limit_cancels_payment(agent):
    draft, _ = start(agent)
    agent.confirm("s", draft.draft_id, True)
    agent.confirm("s", draft.draft_id, True)  # третий код
    cancelled = agent.confirm("s", draft.draft_id, True)  # четвёртый — отмена
    assert cancelled.kind == ResponseKind.ERROR and "НЕ отправлен" in cancelled.text
    assert doc_status(draft.draft_id) == 17010 and not events("payment_signed")
    assert agent.confirm("s", draft.draft_id, True).kind == ResponseKind.ANSWER  # «нет платежа» (PAYMENT_BLOCKED)


def test_no_and_other_message_during_code(agent):
    draft, _ = start(agent)
    denied = agent.handle("s", C20, "нет")
    assert "не отправлен" in denied.text and doc_status(draft.draft_id) == 17010
    draft2, _ = start(agent)
    other = agent.handle("s", C20, "Найди последний платёж Бете")
    assert "не отправлен" in other.text.lower() and doc_status(draft2.draft_id) == 17010
    assert events("confirmation_expired")


def test_code_without_requesting_sends_sms_instead_of_signing(agent):
    draft = agent.handle("s", C20, GAMMA).draft
    r = agent.confirm("s", draft.draft_id, True, "123456")  # код «из воздуха» до отправки SMS
    assert r.kind == ResponseKind.OTP_REQUIRED and doc_status(draft.draft_id) == 17010

"""Заполняет журнал аудита (logs/audit.jsonl) синтетическими событиями всех типов для демо (F-07).

Запуск из корня репозитория:
    uv run python scripts/demo_audit.py
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from contracts.audit import AuditEvent, EventType, log_path, write_event  # noqa: E402

DEMO_CLIENT_ID = 2000000020
DEMO_SESSION_ID = "demo-session-01"
DEMO_ACCOUNT = "BY02BPSB30121962750139330010"


def build_demo_events() -> list[AuditEvent]:
    """Возвращает по одному реалистичному синтетическому событию для каждого EventType."""
    now = datetime.now(UTC)

    def ts(offset_seconds: int) -> str:
        return (now - timedelta(seconds=offset_seconds)).isoformat(timespec="milliseconds")

    events: list[AuditEvent] = [
        AuditEvent(
            ts=ts(140),
            event=EventType.USER_MESSAGE,
            actor="user",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-001",
            client_id=DEMO_CLIENT_ID,
            details={"intent_hint": "repeat_payment", "text_length": 31},
        ),
        AuditEvent(
            ts=ts(132),
            event=EventType.INTENT,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-001",
            client_id=DEMO_CLIENT_ID,
            details={"intent": "repeat_payment", "counterparty": "ООО Гамма"},
        ),
        AuditEvent(
            ts=ts(124),
            event=EventType.API_CALL,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-001",
            client_id=DEMO_CLIENT_ID,
            http_method="GET",
            path=f"/api/v1/clients/{DEMO_CLIENT_ID}/documents",
            http_status=200,
            duration_ms=42,
            details={"records": 6},
        ),
        AuditEvent(
            ts=ts(112),
            event=EventType.DRAFT_CREATED,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-002",
            client_id=DEMO_CLIENT_ID,
            document_id=20095901,
            http_method="POST",
            path=f"/api/v1/clients/{DEMO_CLIENT_ID}/documents",
            http_status=201,
            duration_ms=58,
            amount="6750.80 BYN",
            details={"recipient": "ООО Гамма", "based_on_document_id": 20095197},
        ),
        AuditEvent(
            ts=ts(104),
            event=EventType.CONFIRMATION_REQUESTED,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-002",
            client_id=DEMO_CLIENT_ID,
            document_id=20095901,
            amount="6750.80 BYN",
            details={"recipient": "ООО Гамма", "channel": "draft_sheet"},
        ),
        AuditEvent(
            ts=ts(92),
            event=EventType.CONFIRMATION_GRANTED,
            actor="user",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-003",
            client_id=DEMO_CLIENT_ID,
            document_id=20095901,
            amount="6750.80 BYN",
            details={"decision": "approved"},
        ),
        AuditEvent(
            ts=ts(86),
            event=EventType.PAYMENT_SIGNED,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-003",
            client_id=DEMO_CLIENT_ID,
            document_id=20095901,
            http_method="POST",
            path=f"/api/v1/clients/{DEMO_CLIENT_ID}/documents/20095901/sign",
            http_status=200,
            duration_ms=64,
            amount="6750.80 BYN",
            details={"status": "Принят банком", "recipient": "ООО Гамма"},
        ),
        AuditEvent(
            ts=ts(74),
            event=EventType.VALIDATION_FAILED,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-004",
            client_id=DEMO_CLIENT_ID,
            amount="-500.00 BYN",
            details={"field": "amount", "reason": "Сумма должна быть больше нуля"},
        ),
        AuditEvent(
            ts=ts(62),
            event=EventType.CONFIRMATION_DENIED,
            actor="user",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-005",
            client_id=DEMO_CLIENT_ID,
            document_id=20095902,
            amount="12400.00 BYN",
            details={"decision": "denied", "recipient": "ООО Альфа"},
        ),
        AuditEvent(
            ts=ts(50),
            event=EventType.CONFIRMATION_EXPIRED,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-006",
            client_id=DEMO_CLIENT_ID,
            document_id=20095903,
            amount="3100.00 BYN",
            details={"timeout_sec": 120, "reason": "Пользователь не ответил вовремя"},
        ),
        AuditEvent(
            ts=ts(38),
            event=EventType.PAYMENT_BLOCKED,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-007",
            client_id=DEMO_CLIENT_ID,
            document_id=20095903,
            http_method="POST",
            path=f"/api/v1/clients/{DEMO_CLIENT_ID}/documents/20095903/sign",
            http_status=403,
            amount="3100.00 BYN",
            details={"reason": "Попытка подписи без явного подтверждения пользователя"},
        ),
        AuditEvent(
            ts=ts(28),
            event=EventType.FORECAST,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-008",
            client_id=DEMO_CLIENT_ID,
            http_method="GET",
            path=f"/api/v1/accounts/{DEMO_ACCOUNT}/balance",
            http_status=200,
            duration_ms=31,
            amount="44780.00 BYN",
            details={"horizon_days": 14, "projected_balance": "31279.20 BYN", "gaps": ["будущие поступления"]},
        ),
        AuditEvent(
            ts=ts(16),
            event=EventType.FAULT_INJECTED,
            actor="mock_bank",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-009",
            client_id=DEMO_CLIENT_ID,
            http_method="GET",
            path=f"/api/v1/clients/{DEMO_CLIENT_ID}/documents",
            http_status=500,
            duration_ms=12,
            details={"mode": "error", "times": 1, "source": "jury_mode"},
        ),
        AuditEvent(
            ts=ts(10),
            event=EventType.API_ERROR,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-009",
            client_id=DEMO_CLIENT_ID,
            http_method="GET",
            path=f"/api/v1/clients/{DEMO_CLIENT_ID}/documents",
            http_status=500,
            duration_ms=19,
            details={"error": "Internal Server Error", "retry_suggested": True},
        ),
        AuditEvent(
            ts=ts(7),
            event=EventType.OTP_SENT,
            actor="agent",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-010",
            client_id=DEMO_CLIENT_ID,
            document_id=20095901,
            http_method="POST",
            path=f"/api/v1/clients/{DEMO_CLIENT_ID}/documents/20095901/otp",
            http_status=200,
            amount="6750.80 BYN",
            details={"phone_masked": "+375 33 ***-**-52"},
        ),
        AuditEvent(
            ts=ts(5),
            event=EventType.OTP_FAILED,
            actor="user",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-011",
            client_id=DEMO_CLIENT_ID,
            document_id=20095901,
            amount="6750.80 BYN",
            details={"attempts_left": 2},
        ),
        AuditEvent(
            ts=ts(2),
            event=EventType.VOICE_TRANSCRIBED,
            actor="user",
            session_id=DEMO_SESSION_ID,
            request_id="req-demo-012",
            client_id=DEMO_CLIENT_ID,
            http_method="POST",
            path="/api/transcribe",
            http_status=200,
            duration_ms=840,
            details={"duration_s": 3.2, "chars": 31, "model": "small"},
        ),
    ]

    covered = {item.event for item in events}
    missing = set(EventType) - covered
    if missing:
        raise RuntimeError(f"Не покрыты типы событий: {sorted(missing)}")
    return events


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    events = build_demo_events()
    for event in events:
        write_event(event)

    target = log_path()
    print(f"Записано событий: {len(events)} -> {target}")


if __name__ == "__main__":
    main()

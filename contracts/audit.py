"""Структурированный аудит-лог. Одна строка JSON = одно событие, файл logs/audit.jsonl.

ВЛАДЕЛЕЦ: lead. Писать события — через audit.write_event(), не руками.
Это НЕ транскрипт диалога, а запись операций (критерий «Структурированное логирование», 8 баллов).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field


class EventType(StrEnum):
    USER_MESSAGE = "user_message"  # пришёл запрос (текст не храним целиком — только intent)
    INTENT = "intent"  # распознано намерение + параметры
    API_CALL = "api_call"  # агент вызвал API (метод, путь, статус, время)
    API_ERROR = "api_error"  # API вернул ошибку
    VALIDATION_FAILED = "validation_failed"  # параметры не прошли проверку
    DRAFT_CREATED = "draft_created"  # создан черновик платежа
    CONFIRMATION_REQUESTED = "confirmation_requested"
    CONFIRMATION_GRANTED = "confirmation_granted"  # пользователь сказал «да»
    CONFIRMATION_DENIED = "confirmation_denied"  # «нет»
    CONFIRMATION_EXPIRED = "confirmation_expired"  # молчание / тайм-аут
    OTP_SENT = "otp_sent"  # отправлен SMS-код (D-011); сам код в аудит НЕ пишется
    OTP_FAILED = "otp_failed"  # введён неверный код
    PAYMENT_SIGNED = "payment_signed"  # /sign вызван после подтверждения
    PAYMENT_BLOCKED = "payment_blocked"  # попытка подписи без подтверждения — заблокирована
    FORECAST = "forecast"  # выдан прогноз
    FAULT_INJECTED = "fault_injected"  # mock-банк намеренно вернул ошибку (демо)
    VOICE_TRANSCRIBED = "voice_transcribed"  # голос распознан (D-010): только длительность и число символов


class AuditEvent(BaseModel):
    ts: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="milliseconds"))
    event: EventType
    actor: str  # "agent" | "user" | "mock_bank"
    session_id: str | None = None
    request_id: str | None = None  # X-Request-ID — сквозной для агента и mock-банка
    client_id: int | None = None
    document_id: int | None = None
    http_method: str | None = None
    path: str | None = None
    http_status: int | None = None
    duration_ms: int | None = None
    amount: str | None = None
    details: dict = Field(default_factory=dict)


def log_path() -> Path:
    return Path(os.environ.get("AUDIT_LOG", "logs/audit.jsonl"))


def write_event(event: AuditEvent) -> None:
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(event.model_dump_json(exclude_none=True) + "\n")


def read_events(limit: int | None = None) -> list[AuditEvent]:
    path = log_path()
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    if limit:
        lines = lines[-limit:]
    return [AuditEvent(**json.loads(line)) for line in lines if line.strip()]

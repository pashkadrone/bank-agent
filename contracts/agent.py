"""Контракт между агентом (agent/) и веб-интерфейсом (web/ через agent/server.py).

ВЛАДЕЛЕЦ: lead. Меняется только через PR с пометкой [contracts] и записью в docs/decisions.md.

Интерфейс НИЧЕГО не знает про LLM и банк: он вызывает только методы AgentProtocol
и рисует то, что лежит в AgentResponse.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, Field


class StepKind(StrEnum):
    """Тип шага в цепочке рассуждений агента (для «Почему ты так решил?»)."""

    INTENT = "intent"  # распознано намерение
    CLARIFY = "clarify"  # задан уточняющий вопрос (и почему)
    API_CALL = "api_call"  # вызов банковского API
    VALIDATION = "validation"  # проверка параметров кодом
    CALCULATION = "calculation"  # расчёт (только кодом, не LLM)
    DECISION = "decision"  # вывод на основании предыдущих шагов
    CONFIRMATION = "confirmation"  # запрос / получение подтверждения
    ERROR = "error"  # ошибка и что с ней сделали


class Basis(StrEnum):
    """На чём основано утверждение в шаге. UI красит по-разному."""

    FACT = "fact"  # получено из API
    ASSUMPTION = "assumption"  # допущение агента — может быть неверным
    GAP = "gap"  # данных не хватает
    USER = "user"  # сказал пользователь


class TraceStep(BaseModel):
    n: int  # порядковый номер в цепочке
    kind: StepKind
    title: str  # коротко, по-русски: «Получил историю платежей»
    detail: str = ""  # подробно, по-русски, с цифрами
    basis: Basis = Basis.FACT
    source: str | None = None  # напр. "GET /api/v1/clients/2000000020/documents"
    http_status: int | None = None
    data: dict = Field(default_factory=dict)  # сырые данные шага (для раскрытия в UI)


class PaymentDraft(BaseModel):
    """Черновик платежа, который показывается пользователю ДО подписи."""

    draft_id: str  # id документа в mock-банке (строкой)
    client_id: int
    payer_account: str
    amount: str  # decimal-строка
    currency: str = "BYN"
    recipient_name: str
    recipient_unp: str
    recipient_account: str
    recipient_bank: str | None = None
    purpose: str
    based_on_document_id: int | None = None  # из какого прошлого платежа взяты реквизиты
    warnings: list[str] = Field(default_factory=list)  # напр. «счёт отличается от справочника»


class OtpChallenge(BaseModel):
    """SMS-код для подписи платежа (D-011). Сейчас заглушка: код показывается фейковым push-уведомлением."""

    draft_id: str
    phone_masked: str  # «+375 33 ***-**-52»
    expires_in: int  # секунд
    attempts_left: int
    demo_code: str | None = None  # ТОЛЬКО для демо (имитация SMS на экране); в реальной SMS — None


class ResponseKind(StrEnum):
    ANSWER = "answer"  # обычный ответ / результат
    CLARIFICATION = "clarification"  # агенту не хватает параметров, задан вопрос
    CONFIRMATION_REQUIRED = "confirmation_required"  # показан черновик, ждём «да/нет»
    OTP_REQUIRED = "otp_required"  # «да» получено, отправлен SMS-код — ждём код (D-011)
    ERROR = "error"  # что-то пошло не так, объяснено человеческим языком


class AgentResponse(BaseModel):
    kind: ResponseKind
    text: str  # что показать в чате (markdown)
    trace: list[TraceStep] = Field(default_factory=list)
    draft: PaymentDraft | None = None  # заполнено, если kind == CONFIRMATION_REQUIRED
    otp: OtpChallenge | None = None  # заполнено, если kind == OTP_REQUIRED
    suggestions: list[str] = Field(default_factory=list)  # кнопки-подсказки: «Изменить период» и т.п.
    request_id: str | None = None  # id для поиска в audit.jsonl


class AgentProtocol(Protocol):
    """То, что реализует agent/ (и FakeAgent для UI)."""

    def handle(self, session_id: str, client_id: int, message: str) -> AgentResponse:
        """Обработать сообщение пользователя."""
        ...

    def confirm(self, session_id: str, draft_id: str, approved: bool, otp: str | None = None) -> AgentResponse:
        """Пользователь нажал «Подтвердить» (approved=True) или «Отмена» (False).
        D-011: approved=True без otp → отправка SMS-кода, ответ OTP_REQUIRED; approved=True с otp → подпись.
        Подпись в банк уходит ТОЛЬКО отсюда и только при approved=True с кодом."""
        ...

    def explain(self, session_id: str) -> AgentResponse:
        """«Почему ты так решил?» — объяснение последнего сценария по trace."""
        ...

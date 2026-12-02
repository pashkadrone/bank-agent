"""Клиент банковского API для агента (задача L-01). ВЛАДЕЛЕЦ: lead.

Каждый вызов:
- ставит заголовки по D-003 (Authorization, X-Client-Id, новый X-Request-ID; для POST — X-Idempotency-Key);
- пишет событие в аудит (API_CALL / API_ERROR) с длительностью;
- запоминает CallInfo в `last_call` — агент кладёт его в TraceStep (source, http_status);
- ошибки превращает в BankError с понятным русским текстом `human_message`.
"""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass

import httpx
from pydantic import BaseModel

from contracts.audit import AuditEvent, EventType, write_event
from contracts.bank import (
    Balance,
    Client,
    Counterparty,
    CreateDocumentRequest,
    CreateDocumentResponse,
    DocAttribute,
    Document,
    PatchDocumentRequest,
    SignRequest,
)

DEFAULT_BANK_URL = "http://127.0.0.1:8000"
DEMO_TOKEN = "demo-token"
DEMO_SIGNER_ID = 30700047
DEMO_OTP = "000000"  # D-005
TIMEOUT_S = 5.0

# Что сказать пользователю по коду ответа (без технических деталей).
HUMAN_MESSAGES: dict[int, str] = {
    400: "Банк не принял запрос: параметры в неверном формате.",
    401: "Сессия в банке истекла — нужно войти заново.",
    403: "Нет доступа к этому счёту или документу.",
    404: "Банк не нашёл запрошенные данные.",
    409: "Документ сейчас нельзя изменить или подписать — он в неподходящем статусе.",
    422: "Банк отклонил данные: проверьте реквизиты.",
    500: "Сервис банка временно недоступен.",
    502: "Сервис банка временно недоступен (банковская система вернула некорректный ответ).",
    503: "Сервис банка временно недоступен.",
    504: "Банк не ответил вовремя.",
}

RETRYABLE = {500, 502, 503, 504}


class OtpIssued(BaseModel):
    """Ответ банка на «отправить SMS-код» (D-011). demo_code есть только в симуляции."""

    phone_masked: str
    expires_in: int
    attempts_left: int
    demo_code: str | None = None


@dataclass
class CallInfo:
    method: str
    path: str
    status: int
    request_id: str
    duration_ms: int

    @property
    def source(self) -> str:
        return f"{self.method} {self.path}"


class BankError(Exception):
    def __init__(self, status: int, message: str, path: str, request_id: str, method: str = "GET") -> None:
        super().__init__(f"{status} {path}: {message}")
        self.method = method
        self.status = status
        self.message = message  # текст от банка (может быть техническим)
        self.path = path
        self.request_id = request_id

    @property
    def human_message(self) -> str:
        # На 409/422 банк объясняет бизнес-причину по-русски («Недостаточно средств…») — она полезнее общего текста.
        if self.status in (409, 422) and self.message and self.message != HUMAN_MESSAGES.get(self.status):
            return f"Банк отклонил операцию: {self.message.rstrip('.')}."
        return HUMAN_MESSAGES.get(self.status, f"Банк вернул ошибку {self.status}.")

    @property
    def retryable(self) -> bool:
        """Имеет ли смысл предложить пользователю «Повторить»."""
        return self.status in RETRYABLE


UI_SOURCE_HEADER = "X-Demo-Source"  # D-004: запросы экранов не расходуют демо-сбои — они предназначены агенту


class BankClient:
    def __init__(
        self,
        client_id: int,
        *,
        session_id: str | None = None,
        base_url: str | None = None,
        http: httpx.Client | None = None,
        ui: bool = False,
    ) -> None:
        self.client_id = client_id
        self.session_id = session_id
        self.ui = ui  # запрос от экрана интерфейса, не от агента: демо-сбои mock-банка его не трогают (D-004)
        self._http = http or httpx.Client(
            base_url=base_url or os.environ.get("BANK_URL", DEFAULT_BANK_URL), timeout=TIMEOUT_S
        )
        self.last_call: CallInfo | None = None

    # ---------- низкоуровневый запрос ----------

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: dict | None = None,
        idempotent: bool = False,
        idempotency_key: str | None = None,
        document_id: int | None = None,
        amount: str | None = None,
    ) -> httpx.Response:
        request_id = str(uuid.uuid4())
        headers = {
            "Authorization": f"Bearer {DEMO_TOKEN}",
            "X-Client-Id": str(self.client_id),
            "X-Request-ID": request_id,
        }
        if self.ui:
            headers[UI_SOURCE_HEADER] = "ui"
        if idempotent:
            headers["X-Idempotency-Key"] = idempotency_key or str(uuid.uuid4())
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}

        started = time.perf_counter()
        try:
            resp = self._http.request(method, path, params=clean_params, json=json, headers=headers)
            status = resp.status_code
        except httpx.TimeoutException:
            resp, status = None, 504
        except httpx.TransportError:
            resp, status = None, 503
        duration_ms = int((time.perf_counter() - started) * 1000)

        self.last_call = CallInfo(method, path, status, request_id, duration_ms)
        ok = resp is not None and status < 400
        write_event(
            AuditEvent(
                event=EventType.API_CALL if ok else EventType.API_ERROR,
                actor="agent",
                session_id=self.session_id,
                request_id=request_id,
                client_id=self.client_id,
                document_id=document_id,
                http_method=method,
                path=path,
                http_status=status,
                duration_ms=duration_ms,
                amount=amount,
            )
        )
        if not ok:
            message = HUMAN_MESSAGES.get(status, "")
            if resp is not None:
                try:
                    message = resp.json().get("message", message)
                except ValueError:
                    pass
            raise BankError(status, message, path, request_id, method)
        return resp

    # ---------- методы API ----------

    def get_client(self) -> Client:
        return Client(**self._request("GET", f"/api/v1/clients/{self.client_id}").json())

    def get_balance(self, account_number: str) -> Balance:
        return Balance(**self._request("GET", f"/api/v1/accounts/{account_number}/balance").json())

    def get_counterparties(self) -> list[Counterparty]:
        data = self._request("GET", f"/api/v1/clients/{self.client_id}/counterparties").json()
        return [Counterparty(**c) for c in data]

    def get_documents(
        self,
        *,
        doc_type: str | None = "PAYDOCBY",
        status_id: int | None = None,
        date_from: str | None = None,  # YYYY-MM-DD
        date_to: str | None = None,
        is_favorite: bool | None = None,
        limit: int | None = 100,
        offset: int | None = None,
    ) -> list[Document]:
        params = {
            "docType": doc_type,
            "statusId": status_id,
            "dateFrom": date_from,
            "dateTo": date_to,
            "isFavorite": None if is_favorite is None else str(is_favorite).lower(),
            "limit": limit,
            "offset": offset,
        }
        data = self._request("GET", f"/api/v1/clients/{self.client_id}/documents", params=params).json()
        return [Document(**d) for d in data]

    def get_scheduled_payments(self, date_from: str | None = None, date_to: str | None = None) -> list[dict]:
        """Запланированные платежи клиента (D-012, расширение API mock-банка). Даты — YYYY-MM-DD, включительно."""
        params = {"dateFrom": date_from, "dateTo": date_to}
        data = self._request("GET", f"/api/v1/clients/{self.client_id}/scheduled-payments", params=params).json()
        return [dict(r) for r in data]

    def get_incoming_payments(self, date_from: str | None = None, date_to: str | None = None) -> list[dict]:
        """Входящие поступления клиента (синтетическое расширение API mock-банка). Даты — YYYY-MM-DD, включительно."""
        params = {"dateFrom": date_from, "dateTo": date_to}
        data = self._request("GET", f"/api/v1/clients/{self.client_id}/incoming-payments", params=params).json()
        return [dict(r) for r in data]

    def create_document(self, creator_id: int = DEMO_SIGNER_ID) -> int:
        body = CreateDocumentRequest(customerCreatorId=creator_id).model_dump()
        resp = self._request("POST", f"/api/v1/clients/{self.client_id}/documents", json=body, idempotent=True)
        return CreateDocumentResponse(**resp.json()).id

    def patch_document(self, document_id: int, attributes: dict[str, str | None]) -> Document:
        body = PatchDocumentRequest(attributes=[DocAttribute(enumName=k, value=v) for k, v in attributes.items()])
        resp = self._request(
            "PATCH",
            f"/api/v1/clients/{self.client_id}/documents/{document_id}",
            json=body.model_dump(exclude_none=True),
            document_id=document_id,
        )
        return Document(**resp.json())

    def request_otp(self, document_id: int) -> OtpIssued:
        """D-011: банк генерирует SMS-код для подписи. Сам код в аудит не попадает (логируется только путь)."""
        resp = self._request(
            "POST", f"/api/v1/clients/{self.client_id}/documents/{document_id}/otp", document_id=document_id
        )
        return OtpIssued(**resp.json())

    def sign_document(
        self,
        document_id: int,
        amount: str | None = None,
        idempotency_key: str | None = None,
        signature: str | None = None,
    ) -> Document:
        """ВНИМАНИЕ: вызывается ТОЛЬКО из BankAgent.confirm(approved=True) — правило №1 в AGENTS.md.
        signature — SMS-код (D-011); без него — демо-код D-005 (когда SMS-шаг выключен)."""
        body = SignRequest(signerId=DEMO_SIGNER_ID, signType="OTP_SMS", signature=signature or DEMO_OTP)
        resp = self._request(
            "POST",
            f"/api/v1/clients/{self.client_id}/documents/{document_id}/sign",
            json=body.model_dump(exclude_none=True),
            idempotent=True,
            idempotency_key=idempotency_key,
            document_id=document_id,
            amount=amount,
        )
        return Document(**resp.json())

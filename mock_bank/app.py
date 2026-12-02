"""Mock-банк: имитация API ДБО по docs/spec/api-*.md на данных data/fixtures/.

ВЛАДЕЛЕЦ: backend. Запуск: uv run tasks.py bank  (http://localhost:8000/docs)

СЕЙЧАС ЭТО КАРКАС: GET-эндпоинты отдают фикстуры без фильтров и ошибок.
Всё остальное (фильтры, POST/PATCH/sign, коды ошибок, внедрение сбоев, аудит) —
задачи из docs/tasks/backend.md.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import secrets
import time
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from contracts.audit import AuditEvent, EventType, write_event
from contracts.bank import (
    READ_ONLY_ATTRS,
    REQUIRED_FOR_SIGN,
    STATUS_NAMES,
    Attr,
    CreateDocumentRequest,
    CreateDocumentResponse,
    DocAttribute,
    PatchDocumentRequest,
    SignRequest,
    StatusId,
)

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "data" / "fixtures"

logger = logging.getLogger("mock_bank")

app = FastAPI(title="Mock Bank API", version="0.1.0")


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _load_merged(name: str, synthetic_name: str) -> dict[str, list[dict]]:
    """Фикстура организаторов + наложение синтетических записей (B-18, source=synthetic).

    Файлы-наложения лежат отдельно, чтобы `tasks.py fixtures` не стирал добавленное.
    """
    data: dict[str, list[dict]] = _load(name)
    for client_id, records in _load(synthetic_name).items():
        data.setdefault(client_id, []).extend(records)
    return data


CLIENTS = {c["id"]: c for c in _load("clients.json")}
COUNTERPARTIES: dict[str, list[dict]] = _load_merged("counterparties.json", "synthetic_counterparties.json")
_BALANCES_INITIAL: list[dict] = _load("balances.json")  # исходные данные, не мутируются
BALANCES: list[dict] = copy.deepcopy(_BALANCES_INITIAL)  # изменяемое состояние (списания в B-06)
_DOCUMENTS_INITIAL: dict[str, list[dict]] = _load_merged(  # исходные данные, не мутируются
    "documents.json", "synthetic_documents.json"
)
DOCUMENTS: dict[str, list[dict]] = copy.deepcopy(_DOCUMENTS_INITIAL)  # изменяемая копия (B-04..B-06)
FIRST_DOC_ID = 20099001
NEXT_DOC_ID = [FIRST_DOC_ID]  # счётчик id новых документов (список — чтобы менять без global)
IDEMPOTENCY: dict[tuple[int, str], tuple[dict, int]] = {}  # (клиент, ключ) -> (тело запроса, id документа)
SIGN_IDEMPOTENCY: dict[tuple[int, int, str], tuple[dict, dict]] = {}  # (клиент, документ, ключ) -> (тело, ответ)
FAULTS: list[dict] = []  # активные демо-сбои (D-004); reset_state() их тоже убирает
NEXT_FAULT_ID = [1]
FAULT_TIMEOUT_SECONDS = float(os.environ.get("MOCK_FAULT_TIMEOUT", "10"))  # тесты ставят 0 через monkeypatch
SIGN_CODE = "000000"  # D-005: код подтверждения OTP_SMS в симуляции, если код для документа не запрашивали
OTP_TTL_SECONDS = 120  # D-011: срок жизни SMS-кода (тесты меняют через monkeypatch)
OTP_ATTEMPTS = 3
# (клиент, документ) -> {code, expires_at, attempts_left}; код в аудит не пишем
OTP_CODES: dict[tuple[int, int], dict] = {}
DOC_TYPES = {"PAYDOCBY"}
SERVICE_TYPES = {"MOBILE_CLIENT", "INTERNET_CLIENT"}


def reset_state() -> None:
    """Сбрасывает изменяемое состояние к исходным фикстурам (для /_admin/reset в B-07 и тестов)."""
    BALANCES[:] = copy.deepcopy(_BALANCES_INITIAL)
    DOCUMENTS.clear()
    DOCUMENTS.update(copy.deepcopy(_DOCUMENTS_INITIAL))
    NEXT_DOC_ID[0] = FIRST_DOC_ID
    IDEMPOTENCY.clear()
    SIGN_IDEMPOTENCY.clear()
    OTP_CODES.clear()
    FAULTS.clear()
    NEXT_FAULT_ID[0] = 1


def api_error(request: Request, status: int, error: str, message: str) -> JSONResponse:
    """Ошибка в едином формате contracts.bank.ApiError."""
    body = {
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": status,
        "error": error,
        "message": message,
        "path": request.url.path,
    }
    return JSONResponse(status_code=status, content=body)


ERROR_NAMES = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    409: "Conflict",
    422: "Unprocessable Entity",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Gateway Timeout",
}


def _check_headers(request: Request) -> JSONResponse | None:
    """Проверка обязательных заголовков для /api/v1/*: X-Request-ID, Authorization, X-Client-Id (D-003)."""
    if not request.headers.get("X-Request-ID", "").strip():
        return api_error(request, 400, "Bad Request", "Не передан обязательный заголовок X-Request-ID")
    scheme, _, token = request.headers.get("Authorization", "").strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return api_error(request, 401, "Unauthorized", "Требуется заголовок Authorization: Bearer <токен>")
    client_id = request.headers.get("X-Client-Id")
    if client_id is not None and not client_id.strip().isdecimal():
        return api_error(request, 400, "Bad Request", "Заголовок X-Client-Id должен быть целым числом")
    return None


class FaultSpec(BaseModel):
    """Тело POST /_admin/faults (D-004). Это админ-API mock-банка, не контракт для других."""

    path_contains: str = Field(min_length=1)
    method: str | None = None  # None — любой метод
    status: int = Field(500, ge=400, le=599)
    times: int = Field(1, ge=1)
    mode: Literal["error", "empty", "timeout"] = "error"


def find_fault(request: Request) -> dict | None:
    """Первый активный сбой, подходящий под метод и путь запроса.
    Запросы экранов интерфейса (X-Demo-Source: ui) сбои не получают: иначе «Главная» съест сбой, назначенный агенту."""
    if request.headers.get("X-Demo-Source") == "ui":
        return None
    for fault in FAULTS:
        method_ok = fault["method"] is None or fault["method"] == request.method
        if method_ok and fault["path_contains"] in request.url.path:
            return fault
    return None


def audit_fault(request: Request, fault: dict, http_status: int) -> None:
    client = request.headers.get("X-Client-Id")
    event = AuditEvent(
        event=EventType.FAULT_INJECTED,
        actor="mock_bank",
        request_id=request.headers.get("X-Request-ID"),
        client_id=int(client) if client else None,
        http_method=request.method,
        path=request.url.path,
        http_status=http_status,
        details={"mode": fault["mode"], "fault_id": fault["id"]},
    )
    write_event(event)


async def apply_fault(request: Request) -> JSONResponse | None:
    """Если есть подходящий сбой — расходует одно срабатывание и возвращает «сломанный» ответ."""
    fault = find_fault(request)
    if fault is None:
        return None
    fault["times"] -= 1
    if fault["times"] <= 0:
        FAULTS.remove(fault)
    if fault["mode"] == "empty":
        audit_fault(request, fault, 200)
        return JSONResponse(status_code=200, content=[])
    status = fault["status"]
    if fault["mode"] == "timeout":
        await asyncio.sleep(FAULT_TIMEOUT_SECONDS)
        status = 504
    audit_fault(request, fault, status)
    return api_error(request, status, ERROR_NAMES.get(status, "Error"), "Демо-сбой: банк временно недоступен")


def audited(path: str) -> bool:
    """В аудит пишем /api/v1/* и админ-вызовы /_admin/* (полезно для демо); /health и /docs — нет."""
    return path.startswith(("/api/v1/", "/_admin/"))


def audit_client_id(request: Request) -> int | None:
    """Кто вызывает: сначала X-Client-Id (идентичность вызывающего, D-003), иначе id из пути /clients/{id}."""
    header = request.headers.get("X-Client-Id", "")
    if header.strip().isdecimal():
        return int(header)
    match = re.match(r"/api/v1/clients/(\d+)", request.url.path)
    return int(match.group(1)) if match else None


def audit_call(request: Request, response, started: float) -> None:
    """Пишет API_CALL (<400) или API_ERROR; сбой записи не должен ронять запрос."""
    extra = getattr(request.state, "audit", None) or {}  # document_id и amount ставит sign (B-06)
    event = AuditEvent(
        event=EventType.API_CALL if response.status_code < 400 else EventType.API_ERROR,
        actor="mock_bank",
        request_id=request.headers.get("X-Request-ID") or None,
        client_id=audit_client_id(request),
        document_id=extra.get("document_id"),
        http_method=request.method,
        path=request.url.path,
        http_status=response.status_code,
        duration_ms=int((time.perf_counter() - started) * 1000),
        amount=extra.get("amount"),
    )
    try:
        write_event(event)
    except OSError:
        logger.exception("Не удалось записать событие аудита")


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """Проверяет заголовки на /api/v1/*, пишет аудит и возвращает X-Request-ID в любом ответе."""
    started = time.perf_counter()
    response = None
    if request.url.path.startswith("/api/v1/"):
        response = _check_headers(request) or await apply_fault(request)
    if response is None:
        response = await call_next(request)
    request_id = request.headers.get("X-Request-ID")
    if request_id:
        response.headers["X-Request-ID"] = request_id
    if audited(request.url.path):
        audit_call(request, response, started)
    return response


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Ошибки валидации FastAPI (422) отдаём как 400 в формате ApiError."""
    fields = ", ".join(".".join(str(p) for p in e["loc"]) for e in exc.errors())
    return api_error(request, 400, "Bad Request", f"Некорректные параметры запроса: {fields}")


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """404 для неизвестных маршрутов, 405 и прочие HTTP-ошибки — в формате ApiError."""
    messages = {404: "Ресурс не найден", 405: "Метод не поддерживается"}
    message = messages.get(exc.status_code, str(exc.detail))
    return api_error(request, exc.status_code, ERROR_NAMES.get(exc.status_code, "Error"), message)


def caller_id(request: Request) -> int | None:
    """id клиента из X-Client-Id (имитация JWT-субъекта) или None, если заголовка нет."""
    value = request.headers.get("X-Client-Id")
    return int(value) if value is not None else None


def forbidden(request: Request, what: str) -> JSONResponse:
    return api_error(request, 403, "Forbidden", f"Нет доступа: {what} принадлежит другому клиенту")


def check_client_access(request: Request, client_id: int) -> JSONResponse | None:
    """Клиент должен существовать (404) и совпадать с X-Client-Id, если он передан (403)."""
    if client_id not in CLIENTS:
        return api_error(request, 404, "Not Found", f"Клиент с id={client_id} не найден")
    caller = caller_id(request)
    if caller is not None and caller != client_id:
        return forbidden(request, f"клиент {client_id}")
    return None


IBAN_RE = re.compile(r"BY\d{2}[A-Z0-9]{24}")  # контрольную сумму mod-97 не проверяем: счета в фикстурах синтетические


def find_balance(request: Request, account_number: str) -> dict | JSONResponse:
    """Строка баланса счёта с учётом владельца (один счёт может быть у разных клиентов).

    Нет X-Client-Id — первая подходящая строка. Счёта нет вообще — 404, есть, но не у вызывающего — 403.
    """
    if not IBAN_RE.fullmatch(account_number):
        message = "Некорректный IBAN: нужно 28 символов (BY, 2 цифры, 24 символа A-Z и 0-9)"
        return api_error(request, 400, "Bad Request", message)
    rows = [b for b in BALANCES if b["accountNumber"] == account_number]
    if not rows:
        return api_error(request, 404, "Not Found", f"Счёт {account_number} не найден")
    caller = caller_id(request)
    if caller is None:
        return rows[0]
    for row in rows:
        if row["clientId"] == caller:
            return row
    return forbidden(request, f"счёт {account_number}")


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/v1/clients/{client_id}")
def get_client(client_id: int, request: Request):
    return check_client_access(request, client_id) or CLIENTS[client_id]


@app.get("/api/v1/clients/{client_id}/counterparties")
def get_counterparties(client_id: int, request: Request):
    return check_client_access(request, client_id) or COUNTERPARTIES.get(str(client_id), [])


@app.get("/api/v1/accounts/{account_number}/balance")
def get_balance(account_number: str, request: Request):
    # Владелец определяется заголовком X-Client-Id (D-003), см. docs/data-issues.md.
    return find_balance(request, account_number)


def client_documents(client_id: int) -> list[dict]:
    """Все документы клиента: фикстуры и созданные в памяти (изменяемое состояние)."""
    return list(DOCUMENTS.get(str(client_id), []))


def doc_date(doc: dict) -> date | None:
    """Дата документа из атрибута COMMON_COLUMNS_DOC_DATE (DD.MM.YYYY) или None."""
    for attr in doc.get("attributes", []):
        if attr["enumName"] == Attr.DOC_DATE and attr.get("value"):
            try:
                return datetime.strptime(attr["value"], "%d.%m.%Y").date()
            except ValueError:
                return None
    return None


def parse_query_date(value: str | None, name: str) -> date | None:
    """Дата из query в формате YYYY-MM-DD; неверная → ValueError с русским сообщением."""
    if value is None:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"Параметр {name} должен быть датой в формате YYYY-MM-DD, получено: {value}") from None


def filter_by_period(docs: list[dict], date_from: date | None, date_to: date | None) -> list[dict]:
    """Оставляет документы с датой в периоде (границы включительно). Без даты — отбрасываются, если период задан."""
    if date_from is None and date_to is None:
        return docs
    result = []
    for doc in docs:
        d = doc_date(doc)
        if d is None or (date_from and d < date_from) or (date_to and d > date_to):
            continue
        result.append(doc)
    return result


def sort_newest_first(docs: list[dict]) -> list[dict]:
    """Новые сначала по дате документа, при равной дате — по id по убыванию; без даты — в конец."""
    return sorted(docs, key=lambda d: (doc_date(d) or date.min, d["id"]), reverse=True)


@app.get("/api/v1/clients/{client_id}/documents")
def get_documents(
    client_id: int,
    request: Request,
    docType: str | None = None,
    statusId: int | None = None,
    dateFrom: str | None = None,
    dateTo: str | None = None,
    isFavorite: bool | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    denied = check_client_access(request, client_id)
    if denied:
        return denied
    try:
        date_from = parse_query_date(dateFrom, "dateFrom")
        date_to = parse_query_date(dateTo, "dateTo")
    except ValueError as e:
        return api_error(request, 400, "Bad Request", str(e))
    if date_from and date_to and date_from > date_to:
        return api_error(request, 400, "Bad Request", "Дата dateFrom не может быть позже dateTo")
    docs = client_documents(client_id)
    if docType is not None:
        docs = [d for d in docs if d.get("docType") == docType]
    if statusId is not None:
        docs = [d for d in docs if d["status"]["id"] == statusId]
    if isFavorite is not None:
        docs = [d for d in docs if d.get("isFavorite", False) == isFavorite]
    docs = sort_newest_first(filter_by_period(docs, date_from, date_to))
    return docs[offset : offset + limit]


# ---------- B-14: плановые платежи (D-012, наше расширение API) ----------

SCHEDULED: dict[str, list[dict]] = _load("scheduled_payments.json")  # синтетика; не мутируется
INCOMING: dict[str, list[dict]] = _load("incoming_payments.json")  # синтетика входящих поступлений для брифинга


@app.get("/api/v1/clients/{client_id}/scheduled-payments")
def get_scheduled_payments(client_id: int, request: Request, dateFrom: str | None = None, dateTo: str | None = None):
    """Запланированные платежи клиента (D-012): фильтр по due_date включительно, сортировка по дате, затем id."""
    denied = check_client_access(request, client_id)
    if denied:
        return denied
    try:
        date_from = parse_query_date(dateFrom, "dateFrom")
        date_to = parse_query_date(dateTo, "dateTo")
    except ValueError as e:
        return api_error(request, 400, "Bad Request", str(e))
    if date_from and date_to and date_from > date_to:
        return api_error(request, 400, "Bad Request", "Дата dateFrom не может быть позже dateTo")
    result = []
    for rec in SCHEDULED.get(str(client_id), []):
        due = date.fromisoformat(rec["due_date"])
        if (date_from and due < date_from) or (date_to and due > date_to):
            continue
        result.append(copy.deepcopy(rec))  # копия: вызывающий не должен менять фикстуры
    return sorted(result, key=lambda r: (r["due_date"], r["id"]))


@app.get("/api/v1/clients/{client_id}/incoming-payments")
def get_incoming_payments(client_id: int, request: Request, dateFrom: str | None = None, dateTo: str | None = None):
    """Входящие поступления клиента (синтетика для «Утреннего брифинга»): фильтр по date включительно."""
    denied = check_client_access(request, client_id)
    if denied:
        return denied
    try:
        date_from = parse_query_date(dateFrom, "dateFrom")
        date_to = parse_query_date(dateTo, "dateTo")
    except ValueError as e:
        return api_error(request, 400, "Bad Request", str(e))
    if date_from and date_to and date_from > date_to:
        return api_error(request, 400, "Bad Request", "Дата dateFrom не может быть позже dateTo")
    result = []
    for rec in INCOMING.get(str(client_id), []):
        rec_date = date.fromisoformat(rec["date"])
        if (date_from and rec_date < date_from) or (date_to and rec_date > date_to):
            continue
        result.append(copy.deepcopy(rec))
    return sorted(result, key=lambda r: (r["date"], r["id"]))


def today() -> date:
    """«Сегодня» для демо: DEMO_TODAY из окружения (YYYY-MM-DD), по умолчанию 2026-11-24 (D-008)."""
    try:
        return date.fromisoformat(os.environ.get("DEMO_TODAY", "2026-11-24"))
    except ValueError:
        return date(2026, 11, 24)


def new_draft(doc_id: int, body: CreateDocumentRequest) -> dict:
    """Пустой черновик: только дата документа (сегодня), статус 17001."""
    return {
        "id": doc_id,
        "docType": body.docType,
        "attributes": [{"enumName": Attr.DOC_DATE, "value": today().strftime("%d.%m.%Y")}],
        "status": {
            "id": StatusId.DRAFT.value,
            "name": STATUS_NAMES[StatusId.DRAFT],
            "businessDescription": None,
            "iconName": "InProgress",
            "statusColor": None,
        },
        "customerCreatorId": body.customerCreatorId,
        "postClientCreatorId": None,
        "serviceType": body.serviceType,
        "isFavorite": False,
    }


def validate_create_body(request: Request, body: CreateDocumentRequest) -> JSONResponse | None:
    if body.docType not in DOC_TYPES:
        return api_error(request, 400, "Bad Request", f"Неизвестный тип документа docType={body.docType}")
    if body.serviceType not in SERVICE_TYPES:
        return api_error(request, 400, "Bad Request", f"Неизвестный канал serviceType={body.serviceType}")
    return None


def created_response(client_id: int, doc_id: int) -> JSONResponse:
    return JSONResponse(
        status_code=201,
        content=CreateDocumentResponse(id=doc_id).model_dump(),
        headers={"Location": f"/api/v1/clients/{client_id}/documents/{doc_id}"},
    )


@app.post("/api/v1/clients/{client_id}/documents")
def create_document(
    client_id: int,
    body: CreateDocumentRequest,
    request: Request,
    idempotency_key: str | None = Header(None, alias="X-Idempotency-Key"),
):
    denied = check_client_access(request, client_id) or validate_create_body(request, body)
    if denied:
        return denied
    payload = body.model_dump()
    if idempotency_key and (client_id, idempotency_key) in IDEMPOTENCY:
        saved_payload, doc_id = IDEMPOTENCY[(client_id, idempotency_key)]
        if saved_payload != payload:
            return api_error(request, 409, "Conflict", "Ключ X-Idempotency-Key уже использован с другим телом запроса")
        return created_response(client_id, doc_id)
    doc_id = NEXT_DOC_ID[0]
    NEXT_DOC_ID[0] += 1
    DOCUMENTS.setdefault(str(client_id), []).append(new_draft(doc_id, body))
    if idempotency_key:
        IDEMPOTENCY[(client_id, idempotency_key)] = (payload, doc_id)
    return created_response(client_id, doc_id)


# ---------- B-05: заполнение черновика (PATCH) ----------

KNOWN_ATTRS = {v for k, v in vars(Attr).items() if not k.startswith("_")}
IBAN_ATTRS = {Attr.CUSTOMER_ACCOUNT, Attr.CONTRAGENT_ACCOUNT}
EDITABLE_STATUSES = {StatusId.DRAFT.value, StatusId.READY_TO_SIGN.value}
ATTR_TITLES = {
    Attr.CUSTOMER_ACCOUNT: "счёт списания",
    Attr.AMOUNT: "сумма",
    Attr.PURPOSE: "назначение платежа",
    Attr.CONTRAGENT: "получатель",
    Attr.CONTRAGENT_UNP: "УНП получателя",
    Attr.CONTRAGENT_ACCOUNT: "счёт получателя",
}


def find_document(client_id: int, doc_id: int) -> dict | None:
    return next((d for d in client_documents(client_id) if d["id"] == doc_id), None)


def check_amount(value: str) -> str | None:
    """Текст ошибки для суммы: должна быть числом > 0 не более чем с 2 знаками после точки."""
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return f"Сумма должна быть числом, получено: {value}"
    if not amount.is_finite() or amount <= 0:
        return "Сумма должна быть больше нуля"
    if amount.as_tuple().exponent < -2:
        return "Сумма может иметь не более 2 знаков после точки"
    return None


def check_attr_value(client_id: int, attr: DocAttribute) -> str | None:
    """Текст ошибки (422) для значения реквизита или None. Пустые значения (очистка) не проверяются."""
    if not attr.value:
        return None
    if attr.enumName == Attr.AMOUNT:
        return check_amount(attr.value)
    if attr.enumName in IBAN_ATTRS and not IBAN_RE.fullmatch(attr.value):
        return f"Некорректный IBAN в реквизите {attr.enumName}: {attr.value}"
    if attr.enumName == Attr.CUSTOMER_ACCOUNT and not any(
        b["accountNumber"] == attr.value and b["clientId"] == client_id for b in BALANCES
    ):
        return f"Счёт списания {attr.value} не принадлежит клиенту {client_id}"
    return None


def check_patch_body(request: Request, client_id: int, body: PatchDocumentRequest) -> JSONResponse | None:
    """400 — дубли, read-only и неизвестные реквизиты; 422 — неверные значения."""
    names = [a.enumName for a in body.attributes]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        return api_error(request, 400, "Bad Request", f"Реквизиты повторяются в запросе: {', '.join(duplicates)}")
    readonly = [n for n in names if n in READ_ONLY_ATTRS]
    if readonly:
        return api_error(request, 400, "Bad Request", f"Реквизиты только для чтения: {', '.join(readonly)}")
    unknown = [n for n in names if n not in KNOWN_ATTRS]
    if unknown:
        return api_error(request, 400, "Bad Request", f"Неизвестные реквизиты: {', '.join(unknown)}")
    for attr in body.attributes:
        problem = check_attr_value(client_id, attr)
        if problem:
            return api_error(request, 422, "Unprocessable Entity", problem)
    return None


def merge_attributes(doc: dict, changes: list[DocAttribute]) -> None:
    """Обновляет существующие реквизиты на месте, новые добавляет в конец, пустые значения удаляют реквизит."""
    attrs: list[dict] = doc["attributes"]
    for change in changes:
        value = change.value or None
        existing = next((a for a in attrs if a["enumName"] == change.enumName), None)
        if value is None:
            if existing is not None:
                attrs.remove(existing)
        elif existing is not None:
            existing["value"] = value
        else:
            attrs.append({"enumName": change.enumName, "value": value})


def set_status(doc: dict) -> None:
    """17010, если заполнены все REQUIRED_FOR_SIGN, иначе 17001 со списком незаполненных полей."""
    filled = {a["enumName"] for a in doc["attributes"] if a.get("value")}
    missing = [n for n in REQUIRED_FOR_SIGN if n not in filled]
    if missing:
        sid, icon, color = StatusId.DRAFT, "InProgress", "#F5A623"
        text = "Не заполнены обязательные поля: " + ", ".join(f"{ATTR_TITLES[n]} ({n})" for n in missing)
    else:
        sid, icon, color, text = StatusId.READY_TO_SIGN, "Success", "#21A19A", None
    doc["status"] = {
        "id": sid.value,
        "name": STATUS_NAMES[sid],
        "businessDescription": text,
        "iconName": icon,
        "statusColor": color,
    }


@app.patch("/api/v1/clients/{client_id}/documents/{doc_id}")
def patch_document(client_id: int, doc_id: int, body: PatchDocumentRequest, request: Request):
    denied = check_client_access(request, client_id)
    if denied:
        return denied
    doc = find_document(client_id, doc_id)
    if doc is None:
        return api_error(request, 404, "Not Found", f"Документ {doc_id} клиента {client_id} не найден")
    if doc["status"]["id"] not in EDITABLE_STATUSES:
        name = doc["status"]["name"]
        return api_error(request, 409, "Conflict", f"Документ в статусе «{name}» нельзя редактировать")
    invalid = check_patch_body(request, client_id, body)
    if invalid:
        return invalid
    changes = [DocAttribute(enumName=a.enumName, value=a.value) for a in body.attributes]
    for change in changes:
        if change.enumName == Attr.AMOUNT and change.value:
            change.value = f"{Decimal(change.value):.2f}"
    changes.append(DocAttribute(enumName=Attr.CUSTOMER_UNP, value=CLIENTS[client_id]["unp"]))
    merge_attributes(doc, changes)
    if body.isFavorite is not None:
        doc["isFavorite"] = body.isFavorite
    set_status(doc)
    return doc


# ---------- B-06: подпись документа ----------

SIGNED_STATUSES = {StatusId.ACCEPTED.value, StatusId.EXECUTED.value}


def doc_attr(doc: dict, name: str) -> str | None:
    return next((a["value"] for a in doc["attributes"] if a["enumName"] == name), None)


def unsigned_problem(request: Request, doc: dict) -> JSONResponse | None:
    """409, если документ уже подписан или не готов к подписанию (с причиной)."""
    status = doc["status"]
    if status["id"] in SIGNED_STATUSES:
        return api_error(request, 409, "Conflict", f"Документ уже подписан (статус «{status['name']}»)")
    if status["id"] != StatusId.READY_TO_SIGN.value:
        reason = status.get("businessDescription") or f"статус «{status['name']}»"
        return api_error(request, 409, "Conflict", f"Документ не готов к подписанию: {reason}")
    return None


OTP_EXPIRED = "Код истёк, запросите новый"


def check_otp(request: Request, client_id: int, doc_id: int, signature: str) -> JSONResponse | None:
    """D-011: сверка с выданным кодом. Текст ошибок не содержит сам код."""
    key = (client_id, doc_id)
    otp = OTP_CODES.get(key)
    if otp is None:
        return None
    if time.monotonic() >= otp["expires_at"] or otp["attempts_left"] <= 0:
        # запись не удаляем: иначе документ снова примет 000000 (D-005) без SMS; оживляет её только новый /otp
        otp["attempts_left"] = 0
        return api_error(request, 422, "Unprocessable Entity", OTP_EXPIRED)
    if not secrets.compare_digest(signature.encode(), otp["code"].encode()):
        otp["attempts_left"] -= 1
        left = otp["attempts_left"]
        return api_error(
            request, 422, "Unprocessable Entity", f"Неверный код подтверждения, осталось {left} {attempts_word(left)}"
        )
    return None


def attempts_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "попытка"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "попытки"
    return "попыток"


def check_signature(request: Request, client_id: int, doc_id: int, body: SignRequest) -> JSONResponse | None:
    if body.signType != "OTP_SMS":
        message = f"Тип подписи {body.signType} в симуляции не поддерживается, используйте OTP_SMS"
        return api_error(request, 422, "Unprocessable Entity", message)
    if (client_id, doc_id) in OTP_CODES:
        return check_otp(request, client_id, doc_id, body.signature)
    if body.signature != SIGN_CODE:
        return api_error(request, 422, "Unprocessable Entity", "Неверный код подтверждения")
    return None


def find_debit_row(client_id: int, account: str | None) -> dict | None:
    return next((b for b in BALANCES if b["accountNumber"] == account and b["clientId"] == client_id), None)


def withdraw(request: Request, client_id: int, doc: dict) -> JSONResponse | None:
    """Списывает сумму документа с баланса счёта клиента; при ошибке (422) ничего не меняет."""
    row = find_debit_row(client_id, doc_attr(doc, Attr.CUSTOMER_ACCOUNT))
    if row is None:
        return api_error(request, 422, "Unprocessable Entity", "Счёт списания не найден у клиента")
    amount = Decimal(doc_attr(doc, Attr.AMOUNT) or "0")
    rest = Decimal(row["balance"]) - amount
    if rest < 0:
        message = f"Недостаточно средств на счёте {row['accountNumber']}: остаток {row['balance']}, сумма {amount:.2f}"
        return api_error(request, 422, "Unprocessable Entity", message)
    row["balance"] = f"{rest:.2f}"
    return None


def accept_document(doc: dict) -> None:
    """Статус «Принят банком» + дата приёма и референс АБС."""
    sid = StatusId.ACCEPTED
    doc["status"] = {
        "id": sid.value,
        "name": STATUS_NAMES[sid],
        "businessDescription": None,
        "iconName": "InProgress",
        "statusColor": "#2B7DE9",
    }
    received = datetime.combine(today(), datetime.now().time()).strftime("%d.%m.%Y %H:%M:%S")
    doc["attributes"] += [
        {"enumName": Attr.DATE_RECEIVED, "value": received},
        {"enumName": Attr.DOC_REFERENCE, "value": f"IFT00000{doc['id']}"},
    ]


@app.post("/api/v1/clients/{client_id}/documents/{doc_id}/sign")
def sign_document(
    client_id: int,
    doc_id: int,
    body: SignRequest,
    request: Request,
    idempotency_key: str | None = Header(None, alias="X-Idempotency-Key"),
):
    denied = check_client_access(request, client_id)
    if denied:
        return denied
    doc = find_document(client_id, doc_id)
    if doc is None:
        return api_error(request, 404, "Not Found", f"Документ {doc_id} клиента {client_id} не найден")
    request.state.audit = {"document_id": doc_id, "amount": doc_attr(doc, Attr.AMOUNT)}  # для аудита (B-08)
    payload = body.model_dump()
    saved = SIGN_IDEMPOTENCY.get((client_id, doc_id, idempotency_key or ""))
    if idempotency_key and saved:
        if saved[0] != payload:
            return api_error(request, 409, "Conflict", "Ключ X-Idempotency-Key уже использован с другим телом запроса")
        return copy.deepcopy(saved[1])
    failed = (
        unsigned_problem(request, doc)
        or check_signature(request, client_id, doc_id, body)
        or withdraw(request, client_id, doc)
    )
    if failed:
        return failed
    accept_document(doc)
    OTP_CODES.pop((client_id, doc_id), None)  # код сгорает только после успешной подписи
    if idempotency_key:
        SIGN_IDEMPOTENCY[(client_id, doc_id, idempotency_key)] = (payload, copy.deepcopy(doc))
    return doc


def mask_phone(phone: str | None) -> str:
    """«375331214152» -> «+375 33 ***-**-52»; нет номера или формат другой -> общая маска."""
    digits = phone if phone and phone.isdigit() and len(phone) == 12 else None
    if digits is None:
        return "+375 ** ***-**-**"
    return f"+{digits[:3]} {digits[3:5]} ***-**-{digits[-2:]}"


@app.post("/api/v1/clients/{client_id}/documents/{doc_id}/otp")
def request_otp(client_id: int, doc_id: int, request: Request):
    """D-011: «отправить SMS» с кодом подтверждения. Повторный вызов выдаёт новый код, старый недействителен."""
    denied = check_client_access(request, client_id)
    if denied:
        return denied
    doc = find_document(client_id, doc_id)
    if doc is None:
        return api_error(request, 404, "Not Found", f"Документ {doc_id} клиента {client_id} не найден")
    request.state.audit = {"document_id": doc_id, "amount": doc_attr(doc, Attr.AMOUNT)}
    if doc["status"]["id"] != StatusId.READY_TO_SIGN.value:
        ready = STATUS_NAMES[StatusId.READY_TO_SIGN]
        return api_error(request, 409, "Conflict", f"Код можно запросить только для документа в статусе «{ready}»")
    code = f"{secrets.randbelow(10**6):06d}"
    OTP_CODES[(client_id, doc_id)] = {
        "code": code,
        "expires_at": time.monotonic() + OTP_TTL_SECONDS,
        "attempts_left": OTP_ATTEMPTS,
    }
    phone = (CLIENTS[client_id].get("contacts") or {}).get("chiefPhone")
    return {
        "phone_masked": mask_phone(phone),
        "expires_in": OTP_TTL_SECONDS,
        "attempts_left": OTP_ATTEMPTS,
        "demo_code": code,  # только в симуляции (D-011)
    }


# ---------- B-07: админ-эндпоинты (D-004), заголовки не требуются ----------


@app.post("/_admin/faults", status_code=201)
def add_fault(spec: FaultSpec) -> dict:
    fault = {**spec.model_dump(), "id": NEXT_FAULT_ID[0]}
    if fault["method"]:
        fault["method"] = fault["method"].upper()
    NEXT_FAULT_ID[0] += 1
    FAULTS.append(fault)
    return fault


@app.get("/_admin/faults")
def list_faults() -> list[dict]:
    return FAULTS


@app.post("/_admin/reset")
def admin_reset() -> dict:
    reset_state()
    return {"status": "ok"}

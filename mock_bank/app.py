"""Mock-банк: имитация API ДБО по docs/spec/api-*.md на данных data/fixtures/.

ВЛАДЕЛЕЦ: backend. Запуск: uv run tasks.py bank  (http://localhost:8000/docs)

СЕЙЧАС ЭТО КАРКАС: GET-эндпоинты отдают фикстуры без фильтров и ошибок.
Всё остальное (фильтры, POST/PATCH/sign, коды ошибок, внедрение сбоев, аудит) —
задачи из docs/tasks/backend.md.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "data" / "fixtures"

app = FastAPI(title="Mock Bank API", version="0.1.0")


def _load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


CLIENTS = {c["id"]: c for c in _load("clients.json")}
COUNTERPARTIES: dict[str, list[dict]] = _load("counterparties.json")
BALANCES: list[dict] = _load("balances.json")
DOCUMENTS: dict[str, list[dict]] = _load("documents.json")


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


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """Проверяет заголовки на /api/v1/* и возвращает X-Request-ID в любом ответе."""
    response = None
    if request.url.path.startswith("/api/v1/"):
        response = _check_headers(request)
    if response is None:
        response = await call_next(request)
    request_id = request.headers.get("X-Request-ID")
    if request_id:
        response.headers["X-Request-ID"] = request_id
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


def find_balance(request: Request, account_number: str) -> dict | JSONResponse:
    """Строка баланса счёта с учётом владельца (один счёт может быть у разных клиентов).

    Нет X-Client-Id — первая подходящая строка. Счёта нет вообще — 404, есть, но не у вызывающего — 403.
    """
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


@app.get("/api/v1/clients/{client_id}/documents")
def get_documents(client_id: int, request: Request):
    return check_client_access(request, client_id) or DOCUMENTS.get(str(client_id), [])

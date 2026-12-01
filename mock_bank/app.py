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
from fastapi.responses import JSONResponse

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


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/v1/clients/{client_id}")
def get_client(client_id: int, request: Request):
    client = CLIENTS.get(client_id)
    if client is None:
        return api_error(request, 404, "Not Found", f"Клиент с id={client_id} не найден")
    return client


@app.get("/api/v1/clients/{client_id}/counterparties")
def get_counterparties(client_id: int, request: Request):
    if client_id not in CLIENTS:
        return api_error(request, 404, "Not Found", f"Клиент с id={client_id} не найден")
    return COUNTERPARTIES.get(str(client_id), [])


@app.get("/api/v1/accounts/{account_number}/balance")
def get_balance(account_number: str, request: Request):
    # Внимание: один и тот же счёт есть у разных клиентов (см. docs/data-issues.md).
    # Владелец определяется заголовком X-Client-Id (имитация JWT), решение D-003.
    client_id = request.headers.get("X-Client-Id")
    for b in BALANCES:
        if b["accountNumber"] == account_number and (client_id is None or str(b["clientId"]) == client_id):
            return b
    return api_error(request, 404, "Not Found", f"Счёт {account_number} не найден")


@app.get("/api/v1/clients/{client_id}/documents")
def get_documents(client_id: int, request: Request):
    if client_id not in CLIENTS:
        return api_error(request, 404, "Not Found", f"Клиент с id={client_id} не найден")
    return DOCUMENTS.get(str(client_id), [])

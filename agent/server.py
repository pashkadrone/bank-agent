"""HTTP API агента для веб-интерфейса (web/). ВЛАДЕЛЕЦ: lead.

Запуск: make agent  (http://localhost:8001/docs). Реализация агента — get_agent() (AGENT=fake|real).
Фронт ходит сюда через прокси Vite: /api/* → :8001, /bank/* → mock-банк :8000.
Типы для TypeScript генерируются из /openapi.json (npm run gen:types в web/).
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel

from agent import get_agent
from contracts.agent import AgentResponse
from contracts.audit import AuditEvent, read_events

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "data" / "fixtures"

app = FastAPI(title="Agent API", version="0.1.0")
_agent = get_agent()


class ChatRequest(BaseModel):
    session_id: str
    client_id: int
    message: str


class ConfirmRequest(BaseModel):
    session_id: str
    draft_id: str
    approved: bool


class ExplainRequest(BaseModel):
    session_id: str


class AccountInfo(BaseModel):
    accountNumber: str
    balance: str
    currency: str


class ClientInfo(BaseModel):
    id: int
    name: str
    accounts: list[AccountInfo]


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "agent": type(_agent).__name__}


@app.post("/api/chat")
def chat(req: ChatRequest) -> AgentResponse:
    return _agent.handle(req.session_id, req.client_id, req.message)


@app.post("/api/confirm")
def confirm(req: ConfirmRequest) -> AgentResponse:
    return _agent.confirm(req.session_id, req.draft_id, req.approved)


@app.post("/api/explain")
def explain(req: ExplainRequest) -> AgentResponse:
    return _agent.explain(req.session_id)


@app.get("/api/clients")
def clients() -> list[ClientInfo]:
    """Список демо-клиентов со счетами и остатками — для выбора клиента в интерфейсе."""
    raw_clients = json.loads((FIX / "clients.json").read_text(encoding="utf-8"))
    balances = json.loads((FIX / "balances.json").read_text(encoding="utf-8"))
    result = []
    for c in raw_clients:
        accs = [
            AccountInfo(accountNumber=b["accountNumber"], balance=b["balance"], currency=b["currency"]["alphaCode"])
            for b in balances
            if b["clientId"] == c["id"]
        ]
        result.append(ClientInfo(id=c["id"], name=c["name"], accounts=accs))
    return result


@app.get("/api/audit")
def audit(limit: int = 200) -> list[AuditEvent]:
    return read_events(limit=limit)

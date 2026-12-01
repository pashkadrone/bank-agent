"""HTTP API агента для веб-интерфейса (web/). ВЛАДЕЛЕЦ: lead.

Запуск: uv run tasks.py agent  (http://localhost:8001/docs). Реализация агента — get_agent() (AGENT=fake|real).
Фронт ходит сюда через прокси Vite: /api/* → :8001, /bank/* → mock-банк :8000.
Типы для TypeScript генерируются из /openapi.json (npm run gen:types в web/).
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel

from agent import get_agent, speech
from contracts.agent import AgentResponse
from contracts.audit import AuditEvent, EventType, read_events, write_event
from contracts.bank import Attr, Document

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


class DocumentSummary(BaseModel):
    """Плоская карточка платёжки для экранов «Главная» и «Документы»."""

    id: int
    date: str | None  # ДД.ММ.ГГГГ
    amount: str | None
    currency: str
    counterparty: str | None
    purpose: str | None
    payer_account: str | None
    status_id: int
    status_name: str
    is_favorite: bool


@app.get("/api/documents")
def documents(client_id: int) -> list[DocumentSummary]:
    """История платежей клиента для экранов (из фикстур). Новые сначала.
    TODO lead: после B-04 брать из mock-банка, чтобы были видны и черновики, созданные агентом."""
    raw = json.loads((FIX / "documents.json").read_text(encoding="utf-8")).get(str(client_id), [])
    result = []
    for d in (Document(**x) for x in raw):
        result.append(
            DocumentSummary(
                id=d.id,
                date=d.attr(Attr.DOC_DATE),
                amount=d.attr(Attr.AMOUNT),
                currency="BYN" if d.attr(Attr.CURRENCY_CODE) in (None, "933") else str(d.attr(Attr.CURRENCY_CODE)),
                counterparty=d.attr(Attr.CONTRAGENT),
                purpose=d.attr(Attr.PURPOSE),
                payer_account=d.attr(Attr.CUSTOMER_ACCOUNT),
                status_id=d.status.id,
                status_name=d.status.name,
                is_favorite=d.isFavorite,
            )
        )
    result.sort(key=lambda x: tuple(reversed((x.date or "00.00.0000").split("."))), reverse=True)
    return result


@app.get("/api/audit")
def audit(limit: int = 200) -> list[AuditEvent]:
    return read_events(limit=limit)


@app.post("/api/transcribe")
def transcribe(file: UploadFile = File(...)) -> speech.TranscriptionResult:  # noqa: B008
    """Голос → текст (локальный Whisper, D-010). Обычный def: тяжёлая работа идёт в пуле потоков.
    Текст только подставляется в поле ввода на фронте; в аудит пишем метаданные без текста и аудио."""
    try:
        result = speech.transcribe(file.file.read(speech.MAX_BYTES + 1), file.filename)
    except speech.SpeechError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Распознавание временно недоступно") from exc
    write_event(
        AuditEvent(
            event=EventType.VOICE_TRANSCRIBED,
            actor="user",
            details={
                "duration_s": result.duration_s,
                "chars": len(result.text),
                "model": result.model,
            },
        )
    )
    return result

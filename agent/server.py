"""HTTP API агента для веб-интерфейса (web/). ВЛАДЕЛЕЦ: lead.

Запуск: uv run tasks.py agent  (http://localhost:8001/docs). Реализация агента — get_agent() (AGENT=fake|real).
Фронт ходит сюда через прокси Vite: /api/* → :8001, /bank/* → mock-банк :8000.
Типы для TypeScript генерируются из /openapi.json (npm run gen:types в web/).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel

from agent import get_agent, speech
from agent.bank_client import BankClient, BankError
from contracts.agent import AgentResponse, ResponseKind
from contracts.audit import AuditEvent, EventType, read_events, write_event
from contracts.bank import Attr

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "data" / "fixtures"

log = logging.getLogger(__name__)

UI_SESSION = "ui"  # session_id для вызовов банка от экранов (не от агента) — по нему журнал можно отфильтровать


def _ui_bank(client_id: int) -> BankClient:
    return BankClient(client_id, session_id=UI_SESSION, ui=True)


# Фабрика клиента банка: тесты подменяют её на BankClient(..., http=TestClient(mock_bank.app.app)).
bank_factory: Callable[[int], BankClient] = _ui_bank

# Состояние прогрева моделей: off | warming | ready | error. Показывается в /api/health.
_warmup: dict[str, str] = {"llm": "off", "whisper": "off"}


WARMUP_TIMEOUT_S = 30.0  # первый запрос после перезагрузки бывает долгим; рабочий таймаут (8 с) не трогаем
WARMUP_RETRY_PAUSE_S = 3.0


def _warm_llm(retry_pause: float = WARMUP_RETRY_PAUSE_S) -> None:
    from agent.llm import LLMClient

    _warmup["llm"] = "warming"
    for attempt in (1, 2):
        try:
            LLMClient(timeout=WARMUP_TIMEOUT_S).extract("привет", [])
            _warmup["llm"] = "ready"
            return
        except Exception:  # noqa: BLE001 — прогрев не должен ронять сервер
            log.exception("Прогрев LLM не удался (попытка %d из 2)", attempt)
            if attempt == 1:
                time.sleep(retry_pause)
    _warmup["llm"] = "error"


def _warm_whisper() -> None:
    _warmup["whisper"] = "warming"
    try:
        speech.preload()
        _warmup["whisper"] = "ready"
    except Exception:  # noqa: BLE001
        log.exception("Прогрев Whisper не удался")
        _warmup["whisper"] = "error"


def _warm_up() -> None:
    if os.environ.get("AGENT", "fake") == "real" and os.environ.get("AGENT_LLM", "") != "off":
        _warm_llm()
    if os.environ.get("WHISPER_PRELOAD", "") != "0":
        _warm_whisper()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Прогрев моделей в фоне: сервер стартует сразу, первое сообщение в демо не ждёт загрузки."""
    if os.environ.get("AGENT", "fake") == "real" and os.environ.get("AGENT_LLM", "") != "off":
        _warmup["llm"] = "warming"
    if os.environ.get("WHISPER_PRELOAD", "") != "0":
        _warmup["whisper"] = "warming"
    threading.Thread(target=_warm_up, name="warmup", daemon=True).start()
    yield


app = FastAPI(title="Agent API", version="0.1.0", lifespan=lifespan)
_agent = get_agent()


def _bank_unavailable(exc: BankError) -> HTTPException:
    return HTTPException(status_code=503, detail=f"Банк недоступен: {exc.human_message}")


class ChatRequest(BaseModel):
    session_id: str
    client_id: int
    message: str


class ConfirmRequest(BaseModel):
    session_id: str
    draft_id: str
    approved: bool
    otp: str | None = None  # D-011: SMS-код (второй шаг подтверждения)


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
    return {"status": "ok", "agent": type(_agent).__name__, "warmup": dict(_warmup)}


INTERNAL_ERROR_TEXT = (
    "Что-то пошло не так на моей стороне. Ничего не отправлено, деньги не списаны. "
    "Попробуйте ещё раз или переформулируйте запрос."
)


def _safe(action: str, call: Callable[[], AgentResponse]) -> AgentResponse:
    """Баг внутри агента не должен ронять HTTP: трейсбек — в консоль, пользователю — спокойный ответ."""
    try:
        return call()
    except Exception:  # noqa: BLE001 — намеренно ловим всё
        log.exception("Необработанная ошибка агента (%s)", action)
        return AgentResponse(kind=ResponseKind.ERROR, text=INTERNAL_ERROR_TEXT)


@app.post("/api/chat")
def chat(req: ChatRequest) -> AgentResponse:
    return _safe("chat", lambda: _agent.handle(req.session_id, req.client_id, req.message))


@app.post("/api/confirm")
def confirm(req: ConfirmRequest) -> AgentResponse:
    return _safe("confirm", lambda: _agent.confirm(req.session_id, req.draft_id, req.approved, req.otp))


@app.post("/api/explain")
def explain(req: ExplainRequest) -> AgentResponse:
    return _safe("explain", lambda: _agent.explain(req.session_id))


@app.get("/api/clients")
def clients() -> list[ClientInfo]:
    """Список демо-клиентов со счетами и актуальными остатками из mock-банка — для выбора клиента в интерфейсе."""
    raw_clients = json.loads((FIX / "clients.json").read_text(encoding="utf-8"))
    result: list[ClientInfo] = []
    failed: BankError | None = None
    ok = 0
    for c in raw_clients:
        name, accounts = c["name"], []
        try:
            bank = bank_factory(c["id"])
            info = bank.get_client()
            name = info.name
            for number in info.accounts:
                bal = bank.get_balance(number)
                accounts.append(
                    AccountInfo(accountNumber=bal.accountNumber, balance=bal.balance, currency=bal.currency.alphaCode)
                )
            ok += 1
        except BankError as exc:
            failed = exc
            log.warning("Остатки клиента %s недоступны: %s", c["id"], exc)
        result.append(ClientInfo(id=c["id"], name=name, accounts=accounts))
    if ok == 0 and failed is not None:  # банк недоступен целиком — показываем понятную ошибку, а не пустые счета
        raise _bank_unavailable(failed)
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
    """История платежей клиента для экранов — из mock-банка (видны и черновики агента). Новые сначала."""
    try:
        docs = bank_factory(client_id).get_documents(limit=100)
    except BankError as exc:
        raise _bank_unavailable(exc) from exc
    result = [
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
        for d in docs
    ]
    result.sort(key=lambda x: (tuple(reversed((x.date or "00.00.0000").split("."))), x.id), reverse=True)
    return result


class MorningBriefing(BaseModel):
    """Утренний брифинг на стартовом экране Помощника: только факты API и расчёт на Decimal (без LLM)."""

    today: str  # ДД.ММ.ГГГГ
    incoming_count: int
    incoming_total: str
    scheduled_count: int
    scheduled_total: str
    verdict: str  # enough | not_enough | unknown
    projected_end_balance: str | None
    currency: str = "BYN"


@app.get("/api/briefing")
def briefing(client_id: int) -> MorningBriefing:
    """Сводка дня для клиента: поступления за сегодня, плановые до конца месяца и прогноз остатка."""
    from decimal import Decimal, InvalidOperation

    from agent.forecast import forecast, money
    from agent.intents import today as demo_today

    day = demo_today()
    iso = day.isoformat()
    try:
        bank = bank_factory(client_id)
        info = bank.get_client()
        balances = [bank.get_balance(acc) for acc in info.accounts]
        docs = bank.get_documents(limit=100)
        scheduled = bank.get_scheduled_payments(date_from=iso)
        incoming = bank.get_incoming_payments(date_from=iso, date_to=iso)
    except BankError as exc:
        raise _bank_unavailable(exc) from exc

    inc_byn = []
    inc_sum = Decimal("0.00")
    for row in incoming:
        if str(row.get("currency") or "BYN") != "BYN":
            continue
        try:
            amt = Decimal(str(row.get("amount", "0")))
        except InvalidOperation:
            continue
        if amt.is_finite() and amt > 0:
            inc_byn.append(row)
            inc_sum += amt

    res = forecast(balances, docs, day, scheduled)
    projected = f"{money(res.projected_end_balance):.2f}" if res.projected_end_balance is not None else None
    return MorningBriefing(
        today=day.strftime("%d.%m.%Y"),
        incoming_count=len(inc_byn),
        incoming_total=f"{money(inc_sum):.2f}",
        scheduled_count=len(res.scheduled),
        scheduled_total=f"{money(res.known_outflow):.2f}",
        verdict=res.verdict,
        projected_end_balance=projected,
    )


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

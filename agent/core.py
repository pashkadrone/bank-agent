"""Настоящий агент (L-04): BankAgent реализует contracts.agent.AgentProtocol. ВЛАДЕЛЕЦ: lead.

Сейчас готово: поиск платежа, остаток, объяснение по trace. Остальные сценарии — заглушки с номером задачи.
Деньги считает только код (Decimal), реквизиты берутся только из ответов банка.
"""

from __future__ import annotations

import os
import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from agent import router
from agent.bank_client import BankClient, BankError, CallInfo
from agent.consultant import classify_scope
from agent.errors import describe_failure, failure_text
from agent.injection import looks_like_instruction
from agent.intents import Intent, IntentType
from agent.intents import today as demo_today
from agent.llm import LLMClient
from agent.nlu import parse_intent
from agent.rules import (
    explain_request,
    is_scheduled_list,
    match_counterparty,
    parse_rules,
    resolve_counterparty_text,
    scheduled_filter_text,
)
from agent.validation import (
    CounterpartyMatch,
    CounterpartyOption,
    MatchStatus,
    normalize_name,
    resolve_counterparty,
)
from contracts.agent import AgentResponse, Basis, OtpChallenge, PaymentDraft, ResponseKind, StepKind, TraceStep
from contracts.audit import AuditEvent, EventType, write_event
from contracts.bank import Attr, Counterparty, Document, StatusId

BankFactory = Callable[[int, str], BankClient]

CURRENCIES = {"933": "BYN", "840": "USD", "978": "EUR", "643": "RUB"}
MONTHS_NOM = [
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
]  # fmt: skip
SOURCE_LABELS = {"rules": "правила", "llm": "локальная LLM", "rules_fallback": "правила (LLM недоступна)"}

CAPABILITIES = (
    "Я умею: найти платёж, повторить платёж, перевести деньги, проверить остаток, сделать прогноз до конца месяца."
)
CAPABILITY_EXAMPLES = [
    "Найди мой последний платёж поставщику",
    "Повтори последний платёж Гамме",
    "Переведи 500 BYN ООО Альфа",
    "Сколько у меня денег?",
    "Хватит ли мне денег до конца месяца?",
]
MAX_MESSAGE_LEN = 1000
PAYMENT_AND_FIND = {IntentType.REPEAT_PAYMENT, IntentType.NEW_PAYMENT, IntentType.FIND_PAYMENT}


def _banking_actions(message: str, names: list[str]) -> int:
    """Сколько частей составной фразы правила узнают как банковское действие (для включения планировщика)."""
    from agent.rules import match_counterparty, parse_rules

    parts = re.split(r"(?<!\w)(?:и|потом|затем|а\s+также)(?!\w)|,\s*а(?!\w)|,", message, flags=re.IGNORECASE)
    count = mentioned = 0
    for part in parts:
        intent = parse_rules(part.strip(), counterparties=names) if part.strip() else None
        if intent is not None and intent.type not in (IntentType.UNKNOWN, IntentType.EXPLAIN):
            count += 1
        mentioned += match_counterparty(part, names) is not None  # только из справочника, не «как есть»
    if count == 1 and mentioned >= 2:  # «Найди платёж Альфе и Бете»: одно действие на двух контрагентов
        return 2
    return count


# Намерения, для которых план не строим: ответы на черновик/объяснение.
SCOPE_SOURCE = "scope"  # намерение определено по теме сообщения (отказ консультанта), LLM не вызывали
NOT_PLANNED = {IntentType.CONFIRM_YES, IntentType.CONFIRM_NO, IntentType.EXPLAIN}
READ_ONLY_INTENTS = {IntentType.FIND_PAYMENT, IntentType.BALANCE, IntentType.FORECAST}
RETRY_PHRASES = {"повторить", "повтори попытку", "повторить попытку", "попробуй еще раз", "попробовать еще раз"}
GREETING_RE = re.compile(
    r"^(?:привет(?:ик|ствую)?|здравствуй(?:те)?|добр(?:ое\s+утро|ый\s+(?:день|вечер)|ого\s+дня)|хай|салют)$"
)
GREETING_TEXT = "Здравствуйте! Я ИИ-помощник СберБизнес. Чем могу вам помочь?"
ALL_TIME_PHRASES = {"искать за все время", "найди за все время", "за все время", "поищи за все время"}
OTHER_CP_PHRASES = {"выбрать другого контрагента", "другого контрагента", "другой контрагент"}


# ---------- Вспомогательные функции ----------


def format_money(value: Decimal, currency: str = "BYN") -> str:
    """Decimal('6750.80') -> '6 750,80 BYN'."""
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + f" {currency}"


OTP_MAX_SENDS = 3  # D-011: больше — черновик снимается (защита от перебора)
OTP_CODE_RE = re.compile(r"\d{6}")
OTP_RESEND_RE = re.compile(
    r"(отправ\w*|пришли\w*|выслать|вышли\w*|новый|ещё раз|еще раз).*код|код.*(ещё раз|еще раз|заново)"
)


# Не совершённые платежи: черновик, готов к подписанию (не подписан), отклонён.
UNSENT_STATUSES = {StatusId.DRAFT, StatusId.READY_TO_SIGN, StatusId.REJECTED}
LIST_RE = re.compile(r"(платежи|платежей|операции|операций|список|историю)")


def otp_enabled() -> bool:
    """D-011: шаг SMS-кода включается флагом OTP_ENABLED=1 (.env)."""
    return os.environ.get("OTP_ENABLED") == "1"


def _clear_pending(state: SessionState) -> None:
    """Снять черновик вместе с состоянием SMS-подтверждения."""
    state.pending_draft = None
    state.otp = None
    state.otp_sends = 0
    state.confirmation_id = None


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("ё", "е")).strip(" .!?")


def _doc_date(doc: Document) -> date:
    try:
        return datetime.strptime(doc.attr(Attr.DOC_DATE) or "", "%d.%m.%Y").date()
    except ValueError:
        return date.min


def _doc_amount(doc: Document) -> Decimal:
    try:
        return Decimal(doc.attr(Attr.AMOUNT) or "0")
    except InvalidOperation:
        return Decimal(0)


def _doc_currency(doc: Document) -> str:
    return CURRENCIES.get(doc.attr(Attr.CURRENCY_CODE) or "933", "BYN")


def _period_label(start: date | None, end: date | None) -> str:
    """«октябрь 2026» для целого месяца, иначе «с 01.11.2026 по 15.11.2026»."""
    if start is None or end is None:
        return ""
    if start.day == 1 and start.year == end.year and start.month == end.month and (end.month != 12 or end.day == 31):
        next_first = date(end.year + (end.month == 12), end.month % 12 + 1, 1)
        if (next_first - end).days == 1:
            return f"{MONTHS_NOM[start.month - 1]} {start.year}"
    if start == end:
        return start.strftime("%d.%m.%Y")
    return f"с {start.strftime('%d.%m.%Y')} по {end.strftime('%d.%m.%Y')}"


def _scheduled_matches(flt: str, name: str) -> bool:
    """Фильтр «ИМНС» подходит к «ИМНС по Центральному району»: каждое слово фильтра — начало слова в имени."""
    name_words = _WORD_RE.findall(_plain(name))
    words = [w for w in _WORD_RE.findall(_plain(flt)) if w not in _LEGAL]
    return bool(words) and all(any(nw.startswith(w[: max(3, len(w) - 2)]) for nw in name_words) for w in words)


def _scheduled_line(rec: dict) -> str:
    """Строка списка плановых платежей; назначение, похожее на команду, текстом не показываем (защита от инъекций)."""
    try:
        due = date.fromisoformat(str(rec.get("due_date"))).strftime("%d.%m.%Y")
    except ValueError:
        due = str(rec.get("due_date") or "дата не указана")
    try:
        amount = format_money(Decimal(str(rec.get("amount"))), str(rec.get("currency") or "BYN"))
    except InvalidOperation:
        amount = "сумма не указана"
    who = str(rec.get("counterparty") or "получатель не указан")
    purpose = str(rec.get("purpose") or "")
    if looks_like_instruction(who):
        who = "получатель скрыт: похоже на команду"
    if looks_like_instruction(purpose):
        purpose = "[назначение скрыто: похоже на команду]"
    return f"- **{due}** — {who} — **{amount}** — «{purpose}»"


_WORD_RE = re.compile(r"[a-zа-я0-9-]+")
_LEGAL = {"ооо", "оао", "зао", "уп", "ип", "чуп", "пао", "ао"}


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


class Trace:
    """Накопитель шагов с автонумерацией."""

    def __init__(self, initial: list[TraceStep] | None = None) -> None:
        self.steps: list[TraceStep] = []
        for step in initial or []:
            self.steps.append(step.model_copy(update={"n": len(self.steps) + 1}))

    def add(
        self,
        kind: StepKind,
        title: str,
        detail: str = "",
        basis: Basis = Basis.FACT,
        *,
        call: CallInfo | None = None,
        source: str | None = None,
        http_status: int | None = None,
        data: dict | None = None,
    ) -> None:
        self.steps.append(
            TraceStep(
                n=len(self.steps) + 1,
                kind=kind,
                title=title,
                detail=detail,
                basis=basis,
                source=source or (call.source if call else None),
                http_status=http_status if http_status is not None else (call.status if call else None),
                data=data or {},
            )
        )


# ---------- Состояние ----------


@dataclass
class PartialPayment:
    """Частичный новый платёж (L-07): поля копятся по нескольким ходам, пока не хватает данных."""

    counterparty: str | None = None  # как назвал пользователь / каноническое имя; None — ещё не назван
    recipient: CounterpartyOption | None = None  # найденный получатель с реквизитами (после resolve_counterparty)
    recipient_warning: str | None = None  # получатель только из истории — проверить реквизиты
    amount: Decimal | None = None  # None — не названа или была некорректной
    amount_checked: bool = False  # validate_amount уже пройден (чтобы не дублировать шаг в trace)
    purpose: str | None = None
    purpose_note: str | None = None  # «Назначение взял из прошлого платежа №…» (допущение)
    payer_account: str | None = None
    amount_ref: Literal["scheduled", "last"] | None = None  # B-33: «плановый» / «так же» в ответ на вопрос о сумме


AMOUNT_SCHEDULED_RE = re.compile(
    r"^(?:как |по |из )?(?:в |по )?(?:планов\w+|плановую сумму|плановая сумма)(?: платеж\w*| сумм\w*)?(?::.*)?$"
)
AMOUNT_LAST_RE = re.compile(
    r"^(?:так же|такую же|столько же|как раньше|как (?:в )?прошл\w+(?: раз\w*| платеж\w*)?)(?::.*)?$"
)


def amount_reference(plain: str) -> Literal["scheduled", "last"] | None:
    """B-33: ответ на «Какую сумму…?» ссылкой на плановый/прошлый платёж (в т.ч. текст кнопки). Число не разбираем."""
    if AMOUNT_SCHEDULED_RE.match(plain):
        return "scheduled"
    if AMOUNT_LAST_RE.match(plain):
        return "last"
    return None


NEW_PAYMENT_AWAITING = ("counterparty", "amount", "purpose", "payer_account", "account")


@dataclass
class SessionState:
    client_id: int
    last_intent: Intent | None = None
    last_trace: list[TraceStep] = field(default_factory=list)
    last_response: AgentResponse | None = None
    awaiting: Literal["counterparty", "account", "amount", "purpose", "payer_account"] | None = None
    awaiting_intent: Intent | None = None  # отложенный сценарий, ждущий ответа
    awaiting_trace: list[TraceStep] = field(default_factory=list)  # шаги до уточнения
    # Черновик, ожидающий «да/нет»: (черновик, id документа в банке, сумма). Единственный путь к подписи (D-007).
    pending_draft: tuple[PaymentDraft, int, Decimal] | None = None
    signed_drafts: set[str] = field(default_factory=set)  # draft_id, уже подписанные в этой сессии
    account_options: list[str] = field(default_factory=list)  # варианты счетов при вопросе «на какой счёт?»
    account_past: str | None = None  # счёт из прошлого платежа (вариант «как в прошлый раз»)
    lock: threading.Lock = field(default_factory=threading.Lock)  # сериализует confirm и снятие черновика
    retry_intent: Intent | None = None  # «повторяемый» запрос после ошибки банка (L-09)
    partial: PartialPayment | None = None  # новый платёж, ожидающий недостающих полей (L-07)
    message: str = ""  # текущее сообщение пользователя (D-015: консультанту нужен сам вопрос)
    # D-011: SMS-подтверждение текущего черновика
    otp: OtpChallenge | None = None  # выданный код (без самого кода, кроме demo_code симуляции)
    otp_sends: int = 0  # сколько раз запрашивали код для этого черновика
    confirmation_id: str | None = None  # связывает CONFIRMATION_GRANTED, OTP_SENT, PAYMENT_SIGNED
    # D-016 (AGENT_MODE=llm): контекст роутера — последние реплики и последний вопрос агента (варианты без сумм из API)
    router_history: list[tuple[str, str]] = field(default_factory=list)
    router_question: tuple[str, list[str]] | None = None
    router_masked: list[str] | None = None


@dataclass
class Context:
    """Справочники клиента, загруженные один раз за сценарий."""

    counterparties: list[Counterparty] = field(default_factory=list)
    documents: list[Document] = field(default_factory=list)
    docs_error: BankError | None = None
    docs_call: CallInfo | None = None
    cp_error: BankError | None = None  # справочник контрагентов не загрузился (разбор идёт по истории платежей)

    @property
    def names(self) -> list[str]:
        names = [c.name for c in self.counterparties] + [d.attr(Attr.CONTRAGENT) or "" for d in self.documents]
        return _unique(names)


class BankAgent:
    def __init__(
        self,
        *,
        bank_factory: BankFactory | None = None,
        llm: LLMClient | None | Literal["auto"] = "auto",
    ) -> None:
        self._bank_factory: BankFactory = bank_factory or (lambda cid, sid: BankClient(cid, session_id=sid))
        if llm == "auto":
            llm = None if os.environ.get("AGENT_LLM", "") == "off" else LLMClient()
        self._llm: LLMClient | None = llm
        self._sessions: dict[str, SessionState] = {}
        self._sessions_lock = threading.Lock()

    # ---------- AgentProtocol ----------

    def handle(self, session_id: str, client_id: int, message: str) -> AgentResponse:
        rejected = self._reject_message(message)
        if rejected is not None:  # пустое / слишком длинное: банк не трогаем, состояние диалога не меняем
            return rejected
        state = self._state(session_id, client_id)
        state.message = message
        bank = self._bank_factory(client_id, session_id)
        plain = _plain(message)

        pending = state.pending_draft
        if pending is not None and state.otp is not None:  # D-011: ждём SMS-код
            if OTP_CODE_RE.fullmatch(plain.replace(" ", "")):
                return self.confirm(session_id, pending[0].draft_id, True, plain.replace(" ", ""))
            if OTP_RESEND_RE.search(plain):
                return self.confirm(session_id, pending[0].draft_id, True)

        ctx = self._load_context(bank)
        account_choice = self._account_choice(state, plain)
        decision, router_gap = None, None  # D-016: роутер, по умолчанию выключен
        if router.llm_mode() and not (account_choice is not None and state.awaiting_intent is not None):
            decision, router_gap = router.route(self, state, ctx, message, plain)
        if account_choice is not None and state.awaiting_intent is not None:
            intent, source = state.awaiting_intent, "context"
        elif decision is not None:
            intent, source = Intent(type=IntentType.UNKNOWN, source="router"), "router"
        else:
            intent, source = self._understand(state, message, plain, ctx)
        self._audit_intent(session_id, client_id, intent, source)

        expired_note = ""
        pending = state.pending_draft  # читаем один раз: параллельный confirm может снять черновик
        if pending is not None:  # D-007: пока есть черновик, любое сообщение — «да», «нет» или отмена черновика
            if intent.type == IntentType.CONFIRM_YES:
                if state.otp is not None:  # «да» уже было — теперь нужен код, новый SMS не шлём
                    return self._otp_reminder(state)
                return self.confirm(session_id, pending[0].draft_id, True)
            if intent.type == IntentType.CONFIRM_NO:
                return self.confirm(session_id, pending[0].draft_id, False)
            if intent.type != IntentType.EXPLAIN:
                expired_note = self._expire_draft(state, session_id)

        if intent.type == IntentType.EXPLAIN:  # объяснение не затирает «последний сценарий»
            return self.explain(session_id)

        continuing = (
            state.partial is not None
            and state.awaiting in NEW_PAYMENT_AWAITING
            and intent.type == IntentType.NEW_PAYMENT
        )
        if not continuing:  # любое другое намерение бросает частичный платёж
            state.partial = None
        carried = state.awaiting_trace if state.awaiting and state.awaiting_intent else []
        state.awaiting, state.awaiting_intent, state.awaiting_trace = None, None, []
        state.retry_intent = None  # при новой ошибке _bank_error выставит его снова
        if intent.type != IntentType.UNKNOWN:
            state.last_intent = intent

        trace = Trace(carried)
        if router_gap:
            trace.add(StepKind.DECISION, "Модель не справилась — сработали правила", router_gap, Basis.GAP)
        if source == "rules_fallback":
            trace.add(
                StepKind.INTENT,
                "Языковая модель недоступна, запрос разобран резервными правилами",
                "Локальная LLM не ответила; смысл запроса определён по ключевым словам, возможны неточности.",
                Basis.GAP,
            )
        if ctx.cp_error is not None and intent.type in PAYMENT_AND_FIND:
            trace.add(
                StepKind.API_CALL,
                "Не получил справочник контрагентов",
                f"{ctx.cp_error.human_message} (HTTP {ctx.cp_error.status}); получателей ищу по истории платежей.",
                Basis.GAP,
                source=f"{ctx.cp_error.method} {ctx.cp_error.path}",
                http_status=ctx.cp_error.status,
            )
        planned = None
        can_plan = (
            source not in ("context", SCOPE_SOURCE)
            and not carried
            and intent.type not in NOT_PLANNED
            and not is_scheduled_list(intent)
        )
        if self._llm is not None and can_plan and decision is None:
            planned = self._try_plan(state, bank, ctx, session_id, message, trace)
        if decision is not None:
            try:
                response = router.execute(self, state, bank, ctx, session_id, message, decision, trace)
            except BankError as err:
                response = self._bank_error(state, intent, err, trace)
                response.trace = trace.steps
        elif planned is not None:
            response = planned
        else:
            try:
                response = self._dispatch(state, bank, ctx, intent, trace, account_choice)
            except BankError as err:
                response = self._bank_error(state, intent, err, trace)
            response.trace = trace.steps
        if expired_note:
            response.text += f"\n\n{expired_note}"

        if bank.last_call is not None:
            response.request_id = bank.last_call.request_id
        state.last_trace = response.trace
        state.last_response = response
        if router.llm_mode():
            router.remember(state, message, response)
        return response

    def _try_plan(
        self, state: SessionState, bank: BankClient, ctx: Context, session_id: str, message: str, trace: Trace
    ) -> AgentResponse | None:
        """D-014: составной запрос → план модели (закрытый список инструментов, проверка кодом) → шаги через _dispatch.
        None — работаем старым путём (не составной запрос, план отклонён или из одного шага)."""
        from agent.plan_executor import merge_responses, plan_to_intents
        from agent.planner import is_compound, make_plan

        if not is_compound(message) or _banking_actions(message, ctx.names) < 2:
            return None  # D-015: план только когда правила видят ≥2 банковских действия, а не от одного «и»
        plan, errors = make_plan(message, ctx.names, self._llm)  # type: ignore[arg-type]
        if plan is None:
            trace.add(
                StepKind.DECISION,
                "План модели отклонён — действую по обычному сценарию",
                "; ".join(errors)[:500],
                Basis.GAP,
            )
            return None
        if len(plan.steps) < 2:
            return None
        parts = self._run_steps(state, bank, ctx, session_id, plan_to_intents(plan))
        merged = merge_responses(parts, plan)
        merged.trace = [*trace.steps, *merged.trace]
        merged.trace = [t.model_copy(update={"n": i}) for i, t in enumerate(merged.trace, 1)]
        return merged

    def _run_steps(
        self, state: SessionState, bank: BankClient, ctx: Context, session_id: str, intents: list[Intent]
    ) -> list[AgentResponse]:
        """Шаги плана по очереди через _dispatch; останов, если шаг ждёт человека или упал (D-014, D-016)."""
        from agent.plan_executor import should_stop

        parts: list[AgentResponse] = []
        for step_intent in intents:
            if step_intent.counterparty:
                name = resolve_counterparty_text(step_intent.counterparty, ctx.names)
                step_intent = step_intent.model_copy(update={"counterparty": name or step_intent.counterparty})
            self._audit_intent(session_id, state.client_id, step_intent, "planner")
            state.last_intent = step_intent
            step_trace = Trace()
            try:
                part = self._dispatch(state, bank, ctx, step_intent, step_trace)
            except BankError as err:
                part = self._bank_error(state, step_intent, err, step_trace)
            part.trace = step_trace.steps
            parts.append(part)
            if should_stop(part):
                break
        return parts

    @staticmethod
    def _reject_message(message: str) -> AgentResponse | None:
        if not message.strip():
            title, text = "Пустое сообщение", "Вы отправили пустое сообщение. Напишите, что нужно сделать."
        elif len(message) > MAX_MESSAGE_LEN:
            title = "Слишком длинное сообщение"
            text = (
                f"Сообщение слишком длинное ({len(message)} символов), не смогу его надёжно разобрать. "
                f"Сформулируйте короче — до {MAX_MESSAGE_LEN} символов. Ничего не отправлено."
            )
        else:
            return None
        step = TraceStep(n=1, kind=StepKind.CLARIFY, title=title, detail="Запрос не разбирался.", basis=Basis.GAP)
        return AgentResponse(
            kind=ResponseKind.CLARIFICATION, text=text, suggestions=list(CAPABILITY_EXAMPLES), trace=[step]
        )

    def confirm(self, session_id: str, draft_id: str, approved: bool, otp: str | None = None) -> AgentResponse:
        """«Да»/«нет» по черновику. Подпись уходит в банк только отсюда и только при approved=True (AGENTS.md №1).

        Всё под блокировкой сессии: сервер обрабатывает запросы в пуле потоков, двойной клик даёт два confirm
        одновременно, а подпись должна уйти ровно один раз.
        """
        state = self._sessions.get(session_id)
        if state is None:
            return self._blocked(session_id, None, draft_id, approved, "no_pending_draft")
        with state.lock:
            pending = state.pending_draft
            if pending is None or pending[0].draft_id != draft_id:
                reason = "already_signed" if draft_id in state.signed_drafts else "no_pending_draft"
                if pending is not None:
                    reason = "draft_mismatch"
                return self._blocked(session_id, state, draft_id, approved, reason)
            draft, document_id, amount = pending
            trace = Trace(state.last_trace)
            if not approved:
                return self._deny(state, session_id, draft, document_id, amount, trace)
            if otp_enabled() and (otp is None or state.otp is None):  # D-011: сначала SMS-код
                return self._send_otp(state, session_id, draft, document_id, amount, trace)
            return self._sign_approved(state, session_id, draft, document_id, amount, trace, otp)

    def _blocked(
        self, session_id: str, state: SessionState | None, draft_id: str, approved: bool, reason: str
    ) -> AgentResponse:
        """Подтверждать нечего (или уже подписано): аудит PAYMENT_BLOCKED, подписи нет."""
        write_event(
            AuditEvent(
                event=EventType.PAYMENT_BLOCKED,
                actor="agent",
                session_id=session_id,
                client_id=state.client_id if state else None,
                document_id=int(draft_id) if draft_id.isdigit() else None,
                details={"reason": reason, "approved": approved, "draft_id": draft_id},
            )
        )
        if reason == "already_signed":
            text, title = "Этот платёж уже отправлен. Повторно подписывать не буду.", "Платёж уже подписан"
        else:
            text, title = "Нет платежа, ожидающего подтверждения. Ничего не отправлено.", "Подтверждать нечего"
        return AgentResponse(
            kind=ResponseKind.ANSWER,
            text=text,
            trace=[
                TraceStep(
                    n=1,
                    kind=StepKind.CONFIRMATION,
                    title=title,
                    detail="Подпись не выполнялась.",
                    basis=Basis.GAP,
                )
            ],
        )

    def _deny(
        self, state: SessionState, session_id: str, draft: PaymentDraft, document_id: int, amount: Decimal, trace: Trace
    ) -> AgentResponse:
        self._audit_confirmation(EventType.CONFIRMATION_DENIED, state, session_id, document_id, amount, None)
        _clear_pending(state)
        trace.add(StepKind.CONFIRMATION, "Пользователь отказался", "Подпись не выполнялась.", Basis.USER)
        return self._finish(
            state,
            AgentResponse(
                kind=ResponseKind.ANSWER,
                text=f"Платёж **не отправлен**. Черновик №{document_id} остался в документах, его можно удалить.",
            ),
            trace,
        )

    def _sign_approved(
        self,
        state: SessionState,
        session_id: str,
        draft: PaymentDraft,
        document_id: int,
        amount: Decimal,
        trace: Trace,
        otp: str | None = None,
    ) -> AgentResponse:
        """Единственное место, где платёж уходит в банк. Вызывается только при approved=True и под state.lock.
        D-011: при включённом SMS-шаге сюда попадаем только с кодом, который пользователь ввёл сам."""
        confirmation_id = state.confirmation_id
        if confirmation_id is None:  # без SMS-шага согласие фиксируем здесь; с SMS — уже зафиксировано в _send_otp
            confirmation_id = str(uuid.uuid4())
            self._audit_confirmation(
                EventType.CONFIRMATION_GRANTED, state, session_id, document_id, amount, confirmation_id
            )
            trace.add(
                StepKind.CONFIRMATION, "Пользователь явно подтвердил платёж", f"черновик №{document_id}", Basis.USER
            )
        else:
            trace.add(StepKind.CONFIRMATION, "Пользователь ввёл SMS-код", "код проверяет банк", Basis.USER)
        bank = self._bank_factory(state.client_id, session_id)
        try:
            # Ключ идемпотентности постоянный для черновика: если банк подписал, а ответ потерялся (504),
            # повторное подтверждение вернёт тот же результат, а не вторую подпись.
            signed = bank.sign_document(
                document_id,
                amount=f"{amount:.2f}",
                idempotency_key=f"sign:{session_id}:{draft.draft_id}",
                signature=otp,
            )
        except BankError as err:
            if otp is not None and state.otp is not None and err.status == 422 and "код" in err.message.lower():
                return self._otp_rejected(state, session_id, document_id, amount, err, trace, bank.last_call)
            trace.add(
                StepKind.ERROR,
                "Банк не принял подпись",
                f"{err.human_message} (HTTP {err.status})",
                Basis.FACT,
                source=bank.last_call.source if bank.last_call else None,
                http_status=err.status,
            )
            if err.retryable and state.otp is not None:  # код не израсходован — можно ввести его ещё раз
                text = f"Подпись не прошла: {err.human_message} Платёж НЕ отправлен. Введите код ещё раз."
                challenge = state.otp.model_copy(update={"draft_id": draft.draft_id})
                return self._finish(
                    state,
                    AgentResponse(
                        kind=ResponseKind.OTP_REQUIRED,
                        text=text,
                        otp=challenge,
                        suggestions=["Отправить код ещё раз", "Отмена"],
                    ),  # fmt: skip
                    trace,
                )
            if err.retryable:  # платёж не ушёл; повтор — только новым явным подтверждением, черновик сохраняем
                text = f"Подпись не прошла: {err.human_message} Платёж НЕ отправлен. Попробуйте подтвердить ещё раз."
                return self._finish(
                    state,
                    AgentResponse(kind=ResponseKind.ERROR, text=text, suggestions=["Подтверждаю"]),
                    trace,
                )
            _clear_pending(state)
            text = f"{err.human_message} Платёж НЕ отправлен, черновик №{document_id} остался в документах."
            return self._finish(state, AgentResponse(kind=ResponseKind.ERROR, text=text), trace)

        sign_call = bank.last_call
        _clear_pending(state)
        state.signed_drafts.add(draft.draft_id)
        write_event(
            AuditEvent(
                event=EventType.PAYMENT_SIGNED,
                actor="agent",
                session_id=session_id,
                request_id=sign_call.request_id if sign_call else None,
                client_id=state.client_id,
                document_id=document_id,
                amount=f"{amount:.2f}",
                details={"confirmation_id": confirmation_id, "otp": otp is not None},
            )
        )
        trace.add(StepKind.API_CALL, "Подписал платёж", f"статус: {signed.status.name}", Basis.FACT, call=sign_call)
        text = (
            f"Платёж подписан и передан в банк. Статус: **{signed.status.name}**. "
            f"Документ № {signed.attr(Attr.DOC_NUMBER) or document_id}"
            + (f", референс {signed.attr(Attr.DOC_REFERENCE)}" if signed.attr(Attr.DOC_REFERENCE) else "")
            + "."
        )
        try:
            balance = Decimal(bank.get_balance(draft.payer_account).balance)
            trace.add(
                StepKind.API_CALL, f"Новый остаток счёта …{draft.payer_account[-4:]}", format_money(balance),
                call=bank.last_call,
            )  # fmt: skip
            text += f"\n\nОстаток на счёте …{draft.payer_account[-8:]}: {format_money(balance, draft.currency)}."
        except BankError:
            trace.add(StepKind.API_CALL, "Не смог получить новый остаток", "", Basis.GAP)
        return self._finish(
            state,
            AgentResponse(kind=ResponseKind.ANSWER, text=text, suggestions=["Почему ты так решил?"]),
            trace,
        )

    # ---------- D-011: SMS-код ----------

    def _send_otp(
        self, state: SessionState, session_id: str, draft: PaymentDraft, document_id: int, amount: Decimal, trace: Trace
    ) -> AgentResponse:
        """«Да» получено → банк шлёт SMS-код. Подписи здесь НЕТ: она только после ввода кода (под state.lock)."""
        if state.otp_sends >= OTP_MAX_SENDS:
            self._audit_simple(EventType.PAYMENT_BLOCKED, state, session_id, document_id, amount,
                               {"reason": "otp_send_limit", "confirmation_id": state.confirmation_id})  # fmt: skip
            _clear_pending(state)
            trace.add(StepKind.DECISION, "Отменил платёж", f"код запрашивали {OTP_MAX_SENDS} раза", Basis.FACT)
            text = (
                f"Код запрашивали уже {OTP_MAX_SENDS} раза — для безопасности я отменил этот платёж. "
                f"Платёж НЕ отправлен, черновик №{document_id} остался в документах. Можно начать заново."
            )
            return self._finish(state, AgentResponse(kind=ResponseKind.ERROR, text=text), trace)

        if state.confirmation_id is None:  # явное «да» фиксируем один раз на черновик
            state.confirmation_id = str(uuid.uuid4())
            self._audit_confirmation(
                EventType.CONFIRMATION_GRANTED, state, session_id, document_id, amount, state.confirmation_id
            )
            trace.add(
                StepKind.CONFIRMATION, "Пользователь явно подтвердил платёж", f"черновик №{document_id}", Basis.USER
            )
        bank = self._bank_factory(state.client_id, session_id)
        try:
            issued = bank.request_otp(document_id)
        except BankError as err:
            trace.add(StepKind.ERROR, "Не смог отправить SMS-код", f"{err.human_message} (HTTP {err.status})",
                      Basis.FACT, source=bank.last_call.source if bank.last_call else None,
                      http_status=err.status)  # fmt: skip
            text = f"{err.human_message} Не смог отправить SMS-код. Платёж НЕ отправлен, деньги не списаны."
            suggestions = ["Отправить код ещё раз", "Отмена"] if err.retryable else []
            return self._finish(
                state, AgentResponse(kind=ResponseKind.ERROR, text=text, suggestions=suggestions), trace
            )

        state.otp_sends += 1
        state.otp = OtpChallenge(
            draft_id=draft.draft_id,
            phone_masked=issued.phone_masked,
            expires_in=issued.expires_in,
            attempts_left=issued.attempts_left,
            demo_code=issued.demo_code,
        )
        self._audit_simple(
            EventType.OTP_SENT, state, session_id, document_id, amount,
            {"confirmation_id": state.confirmation_id, "phone_masked": issued.phone_masked, "send": state.otp_sends},
        )  # fmt: skip
        trace.add(StepKind.API_CALL, f"Банк отправил SMS-код на {issued.phone_masked}",
                  f"код действует {issued.expires_in} с, попыток: {issued.attempts_left}", Basis.FACT,
                  call=bank.last_call)  # fmt: skip
        again = " ещё раз" if state.otp_sends > 1 else ""
        text = (
            f"Отправил{again} SMS с кодом на {issued.phone_masked}. Введите код из 6 цифр — "
            f"без него платёж не уйдёт. Код действует {issued.expires_in // 60} мин."
        )
        return self._finish(
            state,
            AgentResponse(
                kind=ResponseKind.OTP_REQUIRED,
                text=text,
                otp=state.otp,
                suggestions=["Отправить код ещё раз", "Отмена"],
            ),  # fmt: skip
            trace,
        )

    def _otp_rejected(
        self,
        state: SessionState,
        session_id: str,
        document_id: int,
        amount: Decimal,
        err: BankError,
        trace: Trace,
        call: CallInfo | None,
    ) -> AgentResponse:
        """Банк не принял код: неверный (остались попытки) или истёк/попытки кончились. Черновик ждёт нового кода."""
        match = re.search(r"осталось (\d+)", err.message)
        left = int(match.group(1)) if match else 0
        self._audit_simple(EventType.OTP_FAILED, state, session_id, document_id, amount,
                           {"confirmation_id": state.confirmation_id, "attempts_left": left})  # fmt: skip
        trace.add(StepKind.VALIDATION, "Банк не принял SMS-код", err.message, Basis.FACT,
                  source=call.source if call else None, http_status=err.status)  # fmt: skip
        assert state.otp is not None
        state.otp = state.otp.model_copy(update={"attempts_left": left, "demo_code": state.otp.demo_code})
        if left > 0:
            text = f"Неверный код. Осталось попыток: {left}. Платёж пока НЕ отправлен."
        else:
            text = "Код истёк или закончились попытки. Платёж НЕ отправлен. Нажмите «Отправить код ещё раз»."
            state.otp = state.otp.model_copy(update={"demo_code": None})
        return self._finish(
            state,
            AgentResponse(
                kind=ResponseKind.OTP_REQUIRED,
                text=text,
                otp=state.otp,
                suggestions=["Отправить код ещё раз", "Отмена"],
            ),  # fmt: skip
            trace,
        )

    def _otp_reminder(self, state: SessionState) -> AgentResponse:
        assert state.otp is not None
        text = f"Подтверждение уже получено — осталось ввести код из SMS, отправленного на {state.otp.phone_masked}."
        return AgentResponse(kind=ResponseKind.OTP_REQUIRED, text=text, otp=state.otp,
                             suggestions=["Отправить код ещё раз", "Отмена"])  # fmt: skip

    @staticmethod
    def _audit_simple(
        event: EventType, state: SessionState, session_id: str, document_id: int, amount: Decimal, details: dict
    ) -> None:
        write_event(
            AuditEvent(
                event=event,
                actor="agent",
                session_id=session_id,
                client_id=state.client_id,
                document_id=document_id,
                amount=f"{amount:.2f}",
                details=details,
            )  # fmt: skip
        )

    @staticmethod
    def _finish(state: SessionState, response: AgentResponse, trace: Trace) -> AgentResponse:
        response.trace = trace.steps
        state.last_trace = trace.steps
        state.last_response = response
        return response

    @staticmethod
    def _audit_confirmation(
        event: EventType,
        state: SessionState,
        session_id: str,
        document_id: int,
        amount: Decimal,
        confirmation_id: str | None,
    ) -> None:
        write_event(
            AuditEvent(
                event=event,
                actor="user",
                session_id=session_id,
                request_id=str(uuid.uuid4()),  # действие пользователя (до вызова банка) — свой id для поиска в журнале
                client_id=state.client_id,
                document_id=document_id,
                amount=f"{amount:.2f}",
                details={"confirmation_id": confirmation_id} if confirmation_id else {},
            )
        )

    def _expire_draft(self, state: SessionState, session_id: str) -> str:
        """Пользователь написал не «да/нет»: черновик снимается, подписи нет (D-007). Вернуть строку для ответа."""
        with state.lock:
            pending = state.pending_draft
            if pending is None:
                return ""
            _, document_id, amount = pending
            _clear_pending(state)
        write_event(
            AuditEvent(
                event=EventType.CONFIRMATION_EXPIRED,
                actor="user",
                session_id=session_id,
                client_id=state.client_id,
                document_id=document_id,
                amount=f"{amount:.2f}",
                details={"reason": "other_message"},
            )
        )
        return f"Платёж не отправлен: вы не подтвердили черновик №{document_id}."

    def explain(self, session_id: str) -> AgentResponse:
        """«Почему ты так решил?» — полное объяснение последнего сценария по trace (L-10, agent/explain.py, без LLM)."""
        from agent.explain import explain_response  # внутри — explain.py сам не импортирует core

        state = self._sessions.get(session_id)
        if state is None:
            return explain_response([], None)
        return explain_response(state.last_trace, state.last_response)

    # ---------- Состояние и понимание ----------

    def _state(self, session_id: str, client_id: int) -> SessionState:
        with self._sessions_lock:
            state = self._sessions.get(session_id)
            if state is None or state.client_id != client_id:
                state = SessionState(client_id=client_id)
                self._sessions[session_id] = state
            return state

    @staticmethod
    def _account_choice(state: SessionState, plain: str) -> str | None:
        """Ответ на вопрос «на какой счёт отправить?» → выбранный счёт или None."""
        if state.awaiting != "account" or state.awaiting_intent is None:
            return None
        from agent.payments import choose_account

        return choose_account(plain, state.account_options, state.account_past)

    def _understand(self, state: SessionState, message: str, plain: str, ctx: Context) -> tuple[Intent, str]:
        """Вернуть (намерение, источник разбора). Учитывает контекст диалога."""
        if plain in RETRY_PHRASES:
            if state.retry_intent is not None:
                return state.retry_intent, "retry"
            if state.last_intent is not None and state.last_intent.type in READ_ONLY_INTENTS:
                return state.last_intent, "retry"  # чтение безопасно выполнить ещё раз
            return Intent(type=IntentType.UNKNOWN, source="retry_empty"), "retry"
        last = state.last_intent
        if last is not None and last.type == IntentType.FIND_PAYMENT and last.counterparty:
            if plain in ALL_TIME_PHRASES:
                return last.model_copy(update={"period_from": None, "period_to": None, "period_text": None}), "context"
        if last is not None and last.type == IntentType.FIND_PAYMENT and plain in OTHER_CP_PHRASES:
            return last.model_copy(update={"counterparty": None}), "context"

        pending = state.awaiting_intent
        if state.awaiting == "counterparty" and pending is not None and state.partial is None:
            # Ответ на «какой контрагент?» — сначала правилами, без LLM: модель склонна считать голое «Гамма»
            # новым платежом. Если правила не видят другого намерения и имя находится — продолжаем отложенный сценарий.
            by_rules = parse_intent(message, counterparties=ctx.names, pending_draft=False, llm=None)
            name = resolve_counterparty_text(message, ctx.names)
            if name and (by_rules.type == IntentType.UNKNOWN or by_rules.type == pending.type):
                return pending.model_copy(update={"counterparty": name}), "context"

        # B-33: «плановый», «так же» при открытом вопросе о сумме — ответ на него, а не вопрос консультанту
        if state.partial is not None and state.awaiting == "amount":
            ref = amount_reference(plain)
            if ref is not None:
                state.partial.amount_ref = ref
                return Intent(type=IntentType.NEW_PAYMENT, source="context"), "context"

        # B-32: «покажи плановые платежи» — команда правил, LLM её не разбирает (иначе «плановые» станет контрагентом)
        by_rules = parse_rules(message, counterparties=ctx.names, pending_draft=state.pending_draft is not None)
        if by_rules is not None and is_scheduled_list(by_rules):
            return by_rules, "rules"

        if GREETING_RE.fullmatch(plain) and not (state.partial is not None and state.awaiting == "purpose"):
            return Intent(type=IntentType.UNKNOWN, source="greeting"), "rules"

        # Тема не про банк (не по теме / налоги-право) и правила не узнали команду: сразу консультанту,
        # без LLM-разбора (иначе модель принимает «закажи пиццу» за платёж).
        if classify_scope(message) in ("off_topic", "tax_legal") and (
            parse_rules(message, counterparties=ctx.names, pending_draft=state.pending_draft is not None) is None
        ):
            return Intent(type=IntentType.UNKNOWN, source=SCOPE_SOURCE), SCOPE_SOURCE

        intent = parse_intent(
            message, counterparties=ctx.names, pending_draft=state.pending_draft is not None, llm=self._llm
        )
        if intent.type == IntentType.EXPLAIN and not explain_request(plain):
            # D-015: модель считает «что значит статус…?» просьбой объяснить решение — это вопрос консультанту
            intent = Intent(type=IntentType.UNKNOWN, source=intent.source)
        if intent.type == IntentType.FIND_PAYMENT and not intent.counterparty and LIST_RE.search(plain):
            intent = intent.model_copy(update={"wants_list": True})
        if intent.type == IntentType.REPEAT_PAYMENT and not intent.counterparty and "этот" in plain:
            if last is not None and last.counterparty:  # «Повтори этот платёж» после поиска
                intent = intent.model_copy(update={"counterparty": last.counterparty})
        if state.partial is not None and state.awaiting in NEW_PAYMENT_AWAITING:
            from agent.payments import continue_new_payment

            reply = continue_new_payment(state.awaiting, message, intent, ctx.names)
            if reply is not None:
                return reply, "context"
        if state.awaiting == "counterparty" and pending is not None:
            same_without_cp = intent.type == pending.type and not intent.counterparty
            if intent.type == IntentType.UNKNOWN or same_without_cp:
                name = resolve_counterparty_text(message, ctx.names) or message.strip()
                return pending.model_copy(update={"counterparty": name}), "context"
        return intent, intent.source

    def _audit_intent(self, session_id: str, client_id: int, intent: Intent, source: str) -> None:
        # Текст сообщения в аудит не пишем: только тип намерения и источник разбора.
        write_event(
            AuditEvent(
                event=EventType.INTENT,
                actor="agent",
                session_id=session_id,
                client_id=client_id,
                details={
                    "intent": intent.type.value,
                    "source": source,
                    "has_counterparty": bool(intent.counterparty),
                    "has_period": intent.period_from is not None,
                },
            )
        )

    # ---------- Загрузка справочников ----------

    def _load_context(self, bank: BankClient) -> Context:
        """Контрагенты и история — нужны разбору запроса. Банк недоступен — разбираем без имён."""
        ctx = Context()
        try:
            ctx.counterparties = bank.get_counterparties()
        except BankError as err:
            ctx.cp_error = err
        try:
            ctx.documents = bank.get_documents()
            ctx.docs_call = bank.last_call
        except BankError as err:
            ctx.docs_error = err
        return ctx

    # ---------- Маршрутизация ----------

    def _dispatch(
        self,
        state: SessionState,
        bank: BankClient,
        ctx: Context,
        intent: Intent,
        trace: Trace,
        account_choice: str | None = None,
    ) -> AgentResponse:
        kind = intent.type
        if kind == IntentType.REPEAT_PAYMENT:
            from agent.payments import repeat_payment  # здесь, чтобы не было цикла импорта core <-> payments

            return repeat_payment(self, state, bank, ctx, intent, trace, account_choice)
        if kind == IntentType.NEW_PAYMENT:
            from agent.payments import new_payment

            return new_payment(self, state, bank, ctx, intent, trace, account_choice)
        if kind == IntentType.FIND_PAYMENT:
            if is_scheduled_list(intent):
                return self._scheduled_list(bank, intent, trace)
            implicit = self._implicit_scheduled(state, bank, ctx, intent, trace)
            if implicit is not None:
                return implicit
            return self._find_payment(state, bank, ctx, intent, trace)
        if kind == IntentType.BALANCE:
            return self._balance(state, bank, intent, trace)
        if kind == IntentType.UNKNOWN and intent.source == "greeting":
            trace.add(StepKind.DECISION, "Поприветствовал пользователя", "Ответ по шаблону приветствия.", Basis.FACT)
            return AgentResponse(
                kind=ResponseKind.ANSWER,
                text=GREETING_TEXT,
                suggestions=list(CAPABILITY_EXAMPLES),
            )
        if kind == IntentType.UNKNOWN and intent.source == "retry_empty":
            trace.add(
                StepKind.CLARIFY,
                "Повторять нечего",
                "Нет запроса, который не удался или можно безопасно повторить.",
                Basis.GAP,
            )
            return AgentResponse(
                kind=ResponseKind.CLARIFICATION,
                text="Повторять нечего: последний запрос не завершился ошибкой. "
                "Платёж повторно без вашей команды я не создаю. Что сделать?",
                suggestions=list(CAPABILITY_EXAMPLES),
            )
        if kind == IntentType.UNKNOWN and intent.source != SCOPE_SOURCE and scheduled_filter_text(state.message):
            flt = Intent(type=IntentType.FIND_PAYMENT, counterparty=scheduled_filter_text(state.message))
            implicit = self._implicit_scheduled(state, bank, ctx, flt, trace)  # «Платежи в ИМНС» — из плановых
            if implicit is not None:
                return implicit
        if kind == IntentType.UNKNOWN:
            # D-015: не команда — отвечает консультант (база знаний + данные клиента; отказ на чужие темы).
            from agent.consultant import consult

            if intent.source == SCOPE_SOURCE:
                trace.add(
                    StepKind.INTENT,
                    "Это не банковская команда: тема вне моих полномочий",
                    "Правила не нашли команды, по ключевым словам — не по теме или налоги/право; "
                    "разбор моделью пропущен, отвечает консультант.",
                    Basis.ASSUMPTION,
                )
            else:
                trace.add(StepKind.INTENT, "Это вопрос, а не команда", "Отвечает консультант.", Basis.ASSUMPTION)
            return consult(
                state.message, bank, ctx.documents, self._llm, trace, state.pending_draft, list(CAPABILITY_EXAMPLES)
            )
        if kind == IntentType.FORECAST:
            from agent.forecast_scenario import forecast_answer  # внутри — чтобы не было циклического импорта

            return forecast_answer(bank, state.client_id, bank.session_id or "", trace)
        trace.add(StepKind.INTENT, f"Понял запрос: {kind.value}", "Этот сценарий ещё не готов.", Basis.USER)
        return AgentResponse(
            kind=ResponseKind.ANSWER, text="Этот сценарий скоро появится.", suggestions=list(CAPABILITY_EXAMPLES[:1])
        )

    # ---------- Плановые платежи (B-32) ----------

    def _implicit_scheduled(
        self, state: SessionState, bank: BankClient, ctx: Context, intent: Intent, trace: Trace
    ) -> AgentResponse | None:
        """«Платежи в ИМНС» без слова «плановые»: контрагента нет в справочнике/истории, но он есть среди плановых."""
        name = intent.counterparty
        if not name or not LIST_RE.search(_plain(state.message)) or match_counterparty(name, ctx.names):
            return None
        try:
            records = bank.get_scheduled_payments(date_from=demo_today().isoformat())
        except BankError:
            return None
        if not any(_scheduled_matches(name, str(r.get("counterparty") or "")) for r in records):
            return None
        trace.add(
            StepKind.INTENT,
            "Получатель известен только из плановых платежей",
            f"«{name}» нет ни в справочнике, ни в истории, но есть среди плановых — показываю плановые.",
            Basis.ASSUMPTION,
        )
        return self._scheduled_list(bank, intent, trace, records=records, call=bank.last_call)

    def _scheduled_list(
        self,
        bank: BankClient,
        intent: Intent,
        trace: Trace,
        records: list[dict] | None = None,
        call: CallInfo | None = None,
    ) -> AgentResponse:
        """«Покажи плановые платежи»: от сегодняшней даты и дальше, с фильтром по получателю (необязательным)."""
        flt = intent.counterparty
        trace.add(
            StepKind.INTENT,
            "Понял запрос: показать плановые платежи",
            f"получатель — {flt}" if flt else "все получатели",
            Basis.USER,
        )
        if records is None:
            records = bank.get_scheduled_payments(date_from=demo_today().isoformat())
            call = bank.last_call
        trace.add(StepKind.API_CALL, "Получил плановые платежи", f"получено {len(records)}", call=call)
        shown = [r for r in records if not flt or _scheduled_matches(flt, str(r.get("counterparty") or ""))]
        source = call.source if call else "GET /scheduled-payments"
        if not shown:
            trace.add(StepKind.DECISION, "Плановых платежей нет", "показывать нечего", Basis.FACT)
            who = f" для «{flt}»" if flt else ""
            return AgentResponse(
                kind=ResponseKind.ANSWER,
                text=f"Плановых платежей{who} нет.\n\n_Источник: {source}._",
                suggestions=["Покажи последние платежи", "Сколько у меня денег?"],
            )
        shown.sort(key=lambda r: str(r.get("due_date") or ""))
        lines = [_scheduled_line(r) for r in shown]
        hidden = sum(1 for r in shown if looks_like_instruction(str(r.get("purpose") or "")))
        trace.add(
            StepKind.DECISION,
            f"Показал плановых платежей: {len(shown)}",
            "по дате, ближайшие первыми" + (f"; назначение скрыто у {hidden} (похоже на команду)" if hidden else ""),
            Basis.FACT,
            data={"ids": [str(r.get("id")) for r in shown]},
        )
        text = f"Плановые платежи ({len(shown)}):\n\n" + "\n".join(lines) + f"\n\n_Источник: {source}._"
        return AgentResponse(
            kind=ResponseKind.ANSWER,
            text=text,
            suggestions=["Хватит ли мне денег до конца месяца?", "Сколько у меня денег?"],
        )

    # ---------- Поиск платежа ----------

    def _list_payments(self, ctx: Context, intent: Intent, trace: Trace, limit: int = 5) -> AgentResponse:
        """«Покажи последние платежи»: N последних документов с источником."""
        if ctx.docs_error is not None:
            raise ctx.docs_error
        docs = [d for d in ctx.documents if self._in_period(d, intent) and d.status.id not in UNSENT_STATUSES]
        trace.add(StepKind.API_CALL, "Получил историю платежей", f"получено {len(docs)} документов", call=ctx.docs_call)
        if not docs:
            trace.add(StepKind.DECISION, "Платежей нет", "показывать нечего", Basis.GAP)
            return AgentResponse(kind=ResponseKind.ANSWER, text="Платежей пока нет.",
                                 suggestions=["Сколько у меня денег?"])  # fmt: skip
        latest = sorted(docs, key=lambda d: (_doc_date(d), d.id), reverse=True)[:limit]
        lines = [
            f"- **{d.attr(Attr.DOC_DATE)}** — {d.attr(Attr.CONTRAGENT) or 'получатель не указан'} — "
            f"**{format_money(_doc_amount(d), _doc_currency(d))}** — «{d.attr(Attr.PURPOSE) or ''}» ({d.status.name})"
            for d in latest
        ]
        trace.add(StepKind.DECISION, f"Показал {len(latest)} последних из {len(docs)}", "по дате, новые сначала",
                  data={"ids": [d.id for d in latest]})  # fmt: skip
        source = ctx.docs_call.source if ctx.docs_call else "GET /documents"
        text = (
            f"Последние платежи ({len(latest)} из {len(docs)}):\n\n" + "\n".join(lines) + f"\n\n_Источник: {source}._"
        )
        top = latest[0].attr(Attr.CONTRAGENT)
        suggestions = [f"Повтори последний платёж {top}"] if top else []
        return AgentResponse(kind=ResponseKind.ANSWER, text=text, suggestions=[*suggestions, "Почему ты так решил?"])

    def _find_payment(
        self, state: SessionState, bank: BankClient, ctx: Context, intent: Intent, trace: Trace
    ) -> AgentResponse:
        period = _period_label(intent.period_from, intent.period_to)
        parts = [f"контрагент — {intent.counterparty}" if intent.counterparty else "контрагент не указан"]
        if intent.period_from:
            parts.append(f"период — {period}")
        trace.add(StepKind.INTENT, "Понял запрос: найти платёж", "; ".join(parts), Basis.USER)

        if not intent.counterparty and intent.wants_list:
            return self._list_payments(ctx, intent, trace)
        if not intent.counterparty:
            return self._ask_counterparty(state, ctx, intent, trace)

        if ctx.docs_error is not None:
            raise ctx.docs_error

        docs, call = ctx.documents, ctx.docs_call
        if intent.period_from or intent.period_to:
            docs = bank.get_documents(
                date_from=intent.period_from.isoformat() if intent.period_from else None,
                date_to=intent.period_to.isoformat() if intent.period_to else None,
            )
            call = bank.last_call
        received = len(docs)
        docs = [d for d in docs if self._in_period(d, intent)]  # mock-банк пока не фильтрует — делаем сами
        detail = f"получено {received} документов"
        if len(docs) != received:
            detail += f", в периоде {period}: {len(docs)}"
        trace.add(
            StepKind.API_CALL, "Получил историю платежей", detail, Basis.FACT, call=call, data={"count": received}
        )

        match = resolve_counterparty(intent.counterparty, ctx.counterparties, ctx.documents)
        option_name, unp = self._pick_option(match)
        if option_name is None:
            trace.add(StepKind.CLARIFY, "Не удалось однозначно определить получателя", match.message, Basis.GAP)
            return self._clarify(state, intent, trace, match.message, match.suggestions)
        intent = intent.model_copy(update={"counterparty": option_name})
        state.last_intent = intent  # с каноническим именем: «Искать за всё время» продолжит поиск
        warning = match.message if match.status == MatchStatus.HISTORY_ONLY else None
        trace.add(
            StepKind.VALIDATION,
            f"Определил получателя: {option_name}",
            warning or f"УНП {unp}, найден в справочнике.",
            Basis.GAP if warning else Basis.FACT,
        )
        found = self._filter_by_counterparty(docs, option_name, unp)
        drafts = [d for d in found if d.status.id in UNSENT_STATUSES]
        if drafts:  # неподписанный черновик — не платёж: иначе «последним» окажется черновик, от которого отказались
            found = [d for d in found if d.status.id not in UNSENT_STATUSES]
            trace.add(
                StepKind.VALIDATION,
                "Пропустил неотправленные черновики",
                f"Черновиков без подписи или отклонённых: {len(drafts)} — это не совершённые платежи.",
                Basis.FACT,
            )
        response = self._answer_find(bank, intent, option_name, found, call, period, warning, trace)
        if received == 0:  # банк ответил пустым списком (S11): это не ошибка, но и не «платежей нет»
            trace.add(
                StepKind.DECISION,
                "Банк вернул пустую историю платежей",
                "Список документов пуст: возможно, данные ещё не загрузились или период задан слишком узко.",
                Basis.GAP,
            )
            state.retry_intent = intent
            response.text = response.text.replace(
                "Изменить период или контрагента?",
                "Банк вернул пустую историю платежей. Изменить период или контрагента, или повторить запрос позже?",
            )
            response.suggestions = _unique(["Повторить", "Искать за всё время", *response.suggestions])
        return response

    @staticmethod
    def _in_period(doc: Document, intent: Intent) -> bool:
        d = _doc_date(doc)
        if intent.period_from and d < intent.period_from:
            return False
        return not (intent.period_to and d > intent.period_to)

    @staticmethod
    def _pick_option(match: CounterpartyMatch) -> tuple[str | None, str]:
        """Имя и УНП получателя. Несколько счетов одного УНП — не неоднозначность."""
        if match.status in (MatchStatus.FOUND, MatchStatus.HISTORY_ONLY) and match.candidates:
            return match.candidates[0].name, match.candidates[0].unp
        if match.status == MatchStatus.AMBIGUOUS and len({c.unp for c in match.candidates}) == 1:
            return match.candidates[0].name, match.candidates[0].unp
        return None, ""

    @staticmethod
    def _filter_by_counterparty(docs: list[Document], name: str, unp: str) -> list[Document]:
        norm = normalize_name(name)
        found = [
            d
            for d in docs
            if (unp and d.attr(Attr.CONTRAGENT_UNP) == unp) or normalize_name(d.attr(Attr.CONTRAGENT) or "") == norm
        ]
        return sorted(found, key=lambda d: (_doc_date(d), d.id), reverse=True)

    def _ask_counterparty(self, state: SessionState, ctx: Context, intent: Intent, trace: Trace) -> AgentResponse:
        names = ctx.names
        listing = f" — у вас платежи в адрес: {', '.join(names)}" if names else ""
        reason = (
            f"без получателя нельзя выбрать нужный платёж из {len(ctx.documents)} документов"
            if ctx.documents
            else "без получателя нельзя выбрать нужный платёж"
        )
        trace.add(StepKind.CLARIFY, "Спросил, какой контрагент нужен", reason.capitalize() + ".", Basis.GAP)
        return self._clarify(state, intent, trace, f"Уточните контрагента{listing}", names)

    @staticmethod
    def _clarify(state: SessionState, intent: Intent, trace: Trace, text: str, suggestions: list[str]) -> AgentResponse:
        state.awaiting = "counterparty"
        state.awaiting_intent = intent
        state.awaiting_trace = list(trace.steps)
        return AgentResponse(kind=ResponseKind.CLARIFICATION, text=text, suggestions=list(suggestions))

    def _answer_find(
        self,
        bank: BankClient,
        intent: Intent,
        name: str,
        found: list[Document],
        call: CallInfo | None,
        period: str,
        warning: str | None,
        trace: Trace,
    ) -> AgentResponse:
        tail = f"\n\n⚠️ {warning}" if warning else ""
        if not found:
            where = f" за {period}" if period else ""
            trace.add(
                StepKind.DECISION,
                f"Платежей {name}{where} нет",
                "В полученной истории нет платежей этому контрагенту в запрошенном периоде.",
                Basis.GAP,
            )
            suggestions = ["Искать за всё время"] if period else []
            suggestions.append("Выбрать другого контрагента")
            return AgentResponse(
                kind=ResponseKind.ANSWER,
                text=f"Платежей {name}{where} не нашёл. Изменить период или контрагента?{tail}",
                suggestions=suggestions,
            )

        doc = found[0]
        candidates = [{"id": d.id, "date": d.attr(Attr.DOC_DATE), "amount": d.attr(Attr.AMOUNT)} for d in found]
        title = (
            f"Выбрал самый поздний из {len(found)} платежей {name}"
            if len(found) > 1
            else f"Нашёл единственный платёж {name}"
        )
        trace.add(
            StepKind.DECISION,
            title,
            "При равенстве дат берётся больший номер документа.",
            Basis.FACT,
            data={"selected_id": doc.id, "candidates": candidates},
        )
        amount = format_money(_doc_amount(doc), _doc_currency(doc))
        purpose = doc.attr(Attr.PURPOSE)
        number = doc.attr(Attr.DOC_NUMBER)
        src = call.source if call else "GET .../documents"
        text = (
            f"Последний платёж **{name}**: **{doc.attr(Attr.DOC_DATE)}**, **{amount}**"
            + (f" — «{purpose}»" if purpose else "")
            + f". Статус: {doc.status.name}.{tail}\n\n"
            + f"_Источник: {src}, документ № {number} (id {doc.id})._"
        )
        return AgentResponse(
            kind=ResponseKind.ANSWER, text=text, suggestions=["Повтори этот платёж", "Почему ты так решил?"]
        )

    # ---------- Остаток ----------

    def _balance(self, state: SessionState, bank: BankClient, intent: Intent, trace: Trace) -> AgentResponse:
        trace.add(StepKind.INTENT, "Понял запрос: узнать остаток", "", Basis.USER)
        client = bank.get_client()
        trace.add(StepKind.API_CALL, "Получил счета клиента", f"счетов: {len(client.accounts)}", call=bank.last_call)
        if not client.accounts:
            trace.add(StepKind.DECISION, "У клиента нет счетов", "Остаток посчитать не из чего.", Basis.GAP)
            return AgentResponse(kind=ResponseKind.ANSWER, text="У вас нет счетов, поэтому остатка нет.")
        totals: dict[str, Decimal] = {}
        lines: list[str] = []
        for account in client.accounts:
            bal = bank.get_balance(account)
            value = Decimal(bal.balance)
            cur = bal.currency.alphaCode
            totals[cur] = totals.get(cur, Decimal(0)) + value
            trace.add(
                StepKind.API_CALL, f"Остаток по счёту …{account[-4:]}", format_money(value, cur), call=bank.last_call
            )
            lines.append(f"- …{account[-8:]}: {format_money(value, cur)}")
        total_text = " + ".join(format_money(v, c) for c, v in totals.items())
        trace.add(StepKind.CALCULATION, "Сложил остатки по счетам", total_text, Basis.FACT)
        text = f"Всего на счетах: **{total_text}**.\n\n" + "\n".join(lines)
        return AgentResponse(kind=ResponseKind.ANSWER, text=text, suggestions=["Хватит ли мне денег до конца месяца?"])

    # ---------- Ошибки банка (L-09) ----------

    def _bank_error(self, state: SessionState, intent: Intent, err: BankError, trace: Trace) -> AgentResponse:
        """Сбой банка → спокойный ответ: что случилось, что не удалось и чем это кончилось, что можно сделать."""
        failed = describe_failure(err.method, err.path, intent.type)
        trace.add(
            StepKind.ERROR,
            "Банк вернул ошибку",
            f"Не удалось {failed.action}: {err.human_message} (HTTP {err.status}). {failed.effect}",
            Basis.FACT,
            source=f"{err.method} {err.path}",
            http_status=err.status,
        )
        if err.retryable:
            state.retry_intent = intent
            suggestions = ["Повторить"]
            trace.add(
                StepKind.DECISION,
                "Остановился и предложил повторить",
                "Без этих данных продолжать нельзя, а догадываться я не буду: сбой временный, можно повторить запрос.",
                Basis.FACT,
            )
        else:
            state.retry_intent = None
            suggestions = list(CAPABILITY_EXAMPLES[:2])
            trace.add(
                StepKind.DECISION,
                "Остановился",
                "Повтор того же запроса не поможет: банк отклонил его по существу.",
                Basis.FACT,
            )
        return AgentResponse(kind=ResponseKind.ERROR, text=failure_text(err, failed), suggestions=suggestions)

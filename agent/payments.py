"""Повтор платежа (L-05): последний платёж контрагенту → черновик в банке → «подтвердите». ВЛАДЕЛЕЦ: lead.

Здесь платёж только ГОТОВИТСЯ (create + patch). Подпись — исключительно в BankAgent.confirm (core.py).
Реквизиты берутся только из ответов банка (прошлый платёж и справочник), суммы считает код на Decimal.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation

from agent.bank_client import BankClient, BankError
from agent.core import (
    BankAgent,
    Context,
    PartialPayment,
    SessionState,
    Trace,
    _doc_amount,
    _doc_currency,
    _doc_date,
    format_money,
)
from agent.intents import Intent, IntentType
from agent.intents import today as demo_today
from agent.rules import match_counterparty, parse_rules
from agent.validation import (
    CounterpartyOption,
    MatchStatus,
    compare_with_directory,
    normalize_name,
    resolve_counterparty,
    validate_amount,
    validate_purpose,
)
from contracts.agent import AgentResponse, Basis, PaymentDraft, ResponseKind, StepKind
from contracts.audit import AuditEvent, EventType, write_event
from contracts.bank import REQUIRED_FOR_SIGN, Attr, Counterparty, Document, StatusId

DRAFT_TITLE = "Черновик платежа подготовлен. Подтвердите отправку."
# Документы в этих статусах платежом не считаются: деньги по ним не уходили.
NOT_A_PAYMENT = {StatusId.DRAFT, StatusId.READY_TO_SIGN, StatusId.REJECTED}
FIELD_TITLES = {
    Attr.CUSTOMER_ACCOUNT: "счёта списания",
    Attr.AMOUNT: "суммы",
    Attr.PURPOSE: "назначения",
    Attr.CONTRAGENT: "получателя",
    Attr.CONTRAGENT_UNP: "УНП получателя",
    Attr.CONTRAGENT_ACCOUNT: "счёта получателя",
}


def tail(account: str) -> str:
    return "…" + account[-8:]


def choose_account(plain: str, options: list[str], past: str | None) -> str | None:
    """Сопоставить ответ пользователя со счетами: «как в прошлый раз», «второй», хвост номера счёта."""
    if past and ("прошл" in plain or "как раньше" in plain or "как было" in plain):
        return past
    for digits in re.findall(r"\d{4,}", plain):
        found = [a for a in [*options, *([past] if past else [])] if a.endswith(digits)]
        if len(set(found)) == 1:
            return found[0]
    ordinals = (("перв", "1"), ("втор", "2"), ("трет", "3"))
    for index, (stem, digit) in enumerate(ordinals):
        if index < len(options) and (stem in plain or plain in (digit, f"{digit}й", f"{digit}-й")):
            return options[index]
    upper = plain.upper()
    for account in options:
        if account in upper:
            return account
    return None


def _with_attr(doc: Document, name: str, value: str) -> Document:
    """Копия документа с другим значением реквизита (для сверки со справочником выбранного счёта)."""
    probe = doc.model_copy(deep=True)
    for attr in probe.attributes:
        if attr.enumName == name:
            attr.value = value
    return probe


def _directory_entries(counterparties: list[Counterparty], name: str, unp: str) -> list[Counterparty]:
    norm = normalize_name(name)
    return [c for c in counterparties if (unp and c.unp == unp) or normalize_name(c.name) == norm]


def repeat_payment(
    agent: BankAgent,
    state: SessionState,
    bank: BankClient,
    ctx: Context,
    intent: Intent,
    trace: Trace,
    chosen_account: str | None = None,
) -> AgentResponse:
    trace.add(
        StepKind.INTENT,
        "Понял запрос: повторить платёж",
        f"контрагент — {intent.counterparty}" if intent.counterparty else "контрагент не указан",
        Basis.USER,
    )
    if not intent.counterparty:
        return agent._ask_counterparty(state, ctx, intent, trace)
    if ctx.docs_error is not None:
        raise ctx.docs_error
    trace.add(
        StepKind.API_CALL,
        "Получил историю платежей",
        f"получено {len(ctx.documents)} документов",
        Basis.FACT,
        call=ctx.docs_call,
        data={"count": len(ctx.documents)},
    )

    match = resolve_counterparty(intent.counterparty, ctx.counterparties, ctx.documents)
    name, unp = agent._pick_option(match)
    if name is None:
        trace.add(StepKind.CLARIFY, "Не удалось однозначно определить получателя", match.message, Basis.GAP)
        return agent._clarify(state, intent, trace, match.message, match.suggestions)
    intent = intent.model_copy(update={"counterparty": name})
    state.last_intent = intent
    history_only = match.status == MatchStatus.HISTORY_ONLY
    trace.add(
        StepKind.VALIDATION,
        f"Определил получателя: {name}",
        match.message if history_only else f"УНП {unp}, найден в справочнике.",
        Basis.GAP if history_only else Basis.FACT,
    )

    found = [d for d in agent._filter_by_counterparty(ctx.documents, name, unp) if d.status.id not in NOT_A_PAYMENT]
    if not found:
        trace.add(
            StepKind.DECISION,
            f"Платежей {name} нет",
            "В истории нет проведённых платежей этому контрагенту, повторять нечего.",
            Basis.GAP,
        )
        return AgentResponse(
            kind=ResponseKind.ANSWER,
            text=f"Платежей {name} не нашёл, повторять нечего. Можно сделать новый платёж.",
            suggestions=[f"Переведи {name} "],
        )
    last = found[0]
    trace.add(
        StepKind.DECISION,
        f"Взял за основу последний платёж {name}",
        f"документ {last.id} от {last.attr(Attr.DOC_DATE)}; при равенстве дат берётся больший номер.",
        Basis.FACT,
        data={"based_on_document_id": last.id},
    )

    missing = [FIELD_TITLES[a] for a in REQUIRED_FOR_SIGN if not last.attr(a)]
    try:
        amount = Decimal(last.attr(Attr.AMOUNT) or "")
    except InvalidOperation:
        amount = Decimal(0)
    check = validate_amount(amount) if not missing else None
    if missing or (check is not None and not check.ok):
        reason = f"нет {', '.join(missing)}" if missing else (check.message if check else "")
        trace.add(StepKind.VALIDATION, "Прошлый платёж нельзя повторить", reason, Basis.GAP)
        return AgentResponse(
            kind=ResponseKind.ANSWER,
            text=f"В прошлом платеже {name} недостаточно данных ({reason}), поэтому повторить его не могу.",
            suggestions=[f"Переведи {name} "],
        )

    payer = last.attr(Attr.CUSTOMER_ACCOUNT) or ""
    recipient_account = last.attr(Attr.CONTRAGENT_ACCOUNT) or ""
    entries = _directory_entries(ctx.counterparties, name, unp)
    directory_accounts = list(dict.fromkeys(c.account for c in entries))
    if chosen_account:
        recipient_account = chosen_account
        trace.add(StepKind.DECISION, "Счёт получателя выбран пользователем", tail(chosen_account), Basis.USER)
    elif len(directory_accounts) > 1:
        return _ask_account(agent, state, intent, trace, name, directory_accounts, recipient_account)

    warnings = compare_with_directory(_with_attr(last, Attr.CONTRAGENT_ACCOUNT, recipient_account), ctx.counterparties)
    if history_only:
        warnings.append(match.message)
    trace.add(
        StepKind.VALIDATION,
        "Сверил реквизиты со справочником",
        "; ".join(warnings) if warnings else "Реквизиты совпадают со справочником.",
        Basis.ASSUMPTION if warnings else Basis.FACT,
    )
    warnings.extend(_balance_warnings(bank, trace, payer, amount))

    bank_name = last.attr(Attr.CONTRAGENT_BANK_NAME) or (entries[0].bank if entries else None)
    bic = last.attr(Attr.CONTRAGENT_BIC) or (entries[0].bic if entries else None)
    return _create_draft(
        state,
        bank,
        trace,
        payer=payer,
        amount=amount,
        currency_code=last.attr(Attr.CURRENCY_CODE) or "933",
        currency=_doc_currency(last),
        purpose=last.attr(Attr.PURPOSE) or "",
        recipient_name=last.attr(Attr.CONTRAGENT) or name,
        recipient_unp=last.attr(Attr.CONTRAGENT_UNP) or unp,
        recipient_account=recipient_account,
        bank_name=bank_name,
        bic=bic,
        based_on=last.id,
        warnings=warnings,
        fill_title="Заполнил реквизиты из прошлого платежа",
    )


def _create_draft(
    state: SessionState,
    bank: BankClient,
    trace: Trace,
    *,
    payer: str,
    amount: Decimal,
    currency_code: str,
    currency: str,
    purpose: str,
    recipient_name: str,
    recipient_unp: str,
    recipient_account: str,
    bank_name: str | None,
    bic: str | None,
    based_on: int | None,
    warnings: list[str],
    fill_title: str,
) -> AgentResponse:
    """Общий хвост repeat и new_payment: create → patch → PaymentDraft → «подтвердите». Подписи здесь нет."""
    from agent.injection import instruction_reason

    for label, text in (("Назначение платежа", purpose), ("Название получателя", recipient_name)):
        reason = instruction_reason(text)
        if reason:  # D-014/B-22: текст из банка похож на команду для ИИ — показываем, но не выполняем
            note = f"{label} похоже на команду ({reason}) — агент его не выполняет, проверьте реквизиты."
            warnings = [*warnings, note]
            trace.add(StepKind.VALIDATION, f"{label} похоже на команду", f"{reason}: «{text[:120]}»", Basis.GAP)
    document_id = bank.create_document()
    trace.add(StepKind.API_CALL, "Создал черновик платежа", f"документ {document_id}", call=bank.last_call)
    attrs: dict[str, str | None] = {
        Attr.PAYMENT_TYPE: "1",
        Attr.PAYMENT_URGENCY: "21",
        Attr.CHARGES_TYPE: "1",
        Attr.DOC_NUMBER: str(document_id),
        Attr.CURRENCY_CODE: currency_code,
        Attr.CUSTOMER_ACCOUNT: payer,
        Attr.AMOUNT: f"{amount:.2f}",
        Attr.PURPOSE: purpose,
        Attr.CONTRAGENT: recipient_name,
        Attr.CONTRAGENT_UNP: recipient_unp,
        Attr.CONTRAGENT_ACCOUNT: recipient_account,
        Attr.CONTRAGENT_BANK_NAME: bank_name,
        Attr.CONTRAGENT_BIC: bic,
        Attr.CONTRAGENT_COUNTRY: "112",
    }
    patched = bank.patch_document(document_id, {k: v for k, v in attrs.items() if v})
    trace.add(StepKind.API_CALL, fill_title, patched.status.name, call=bank.last_call)
    if patched.status.id != StatusId.READY_TO_SIGN:
        reason = patched.status.businessDescription or f"статус «{patched.status.name}»"
        trace.add(StepKind.ERROR, "Банк не считает черновик готовым к подписанию", reason, Basis.FACT)
        return AgentResponse(
            kind=ResponseKind.ERROR,
            text=f"Черновик №{document_id} создан, но банк не считает его готовым к подписанию: {reason}. "
            "Платёж не отправлен.",
        )

    draft = PaymentDraft(
        draft_id=str(document_id),
        client_id=state.client_id,
        payer_account=payer,
        amount=f"{amount:.2f}",
        currency=currency,
        recipient_name=recipient_name,
        recipient_unp=recipient_unp,
        recipient_account=recipient_account,
        recipient_bank=bank_name,
        purpose=purpose,
        based_on_document_id=based_on,
        warnings=warnings,
    )
    _reset_otp(state)  # новый черновик — новое подтверждение (D-011)
    state.pending_draft = (draft, document_id, amount)
    trace.add(
        StepKind.CONFIRMATION,
        "Жду явного подтверждения",
        f"Черновик №{document_id} готов к подписанию; без «да» подпись не выполняется.",
        Basis.FACT,
    )
    _audit_draft(state, bank.session_id, document_id, amount)
    return AgentResponse(
        kind=ResponseKind.CONFIRMATION_REQUIRED,
        text=_draft_text(draft, amount),
        draft=draft,
        suggestions=["Почему ты так решил?"],
    )


def _ask_account(
    agent: BankAgent,
    state: SessionState,
    intent: Intent,
    trace: Trace,
    name: str,
    directory_accounts: list[str],
    past_account: str,
) -> AgentResponse:
    listing = ", ".join(tail(a) for a in directory_accounts)
    text = f"У {name} в справочнике {len(directory_accounts)} счёта: {listing}"
    text += f", а в прошлом платеже был {tail(past_account)}. На какой отправить?" if past_account else ". На какой?"
    trace.add(
        StepKind.CLARIFY,
        "Спросил, на какой счёт отправить",
        f"в справочнике у {name} несколько разных счетов, выбор за пользователем, угадывать счёт нельзя.",
        Basis.GAP,
    )
    suggestions = [f"Отправить на {tail(a)}" for a in directory_accounts]
    if past_account and past_account not in directory_accounts:
        suggestions.append(f"Как в прошлый раз ({tail(past_account)})")
    response = agent._clarify(state, intent, trace, text, suggestions)
    state.awaiting = "account"
    state.account_options = list(directory_accounts)
    state.account_past = past_account or None
    return response


def _balance_warnings(bank: BankClient, trace: Trace, payer: str, amount: Decimal) -> list[str]:
    """Остаток счёта списания: не хватает — предупреждение, но не блок (банк решит сам)."""
    try:
        balance = Decimal(bank.get_balance(payer).balance)
    except BankError as err:
        trace.add(
            StepKind.API_CALL,
            "Не смог проверить остаток счёта списания",
            err.human_message,
            Basis.GAP,
            source=f"GET {err.path}",
            http_status=err.status,
        )
        return [f"Не удалось проверить остаток на счёте {tail(payer)} — банк может отклонить платёж."]
    trace.add(StepKind.API_CALL, f"Проверил остаток счёта {tail(payer)}", format_money(balance), call=bank.last_call)
    if validate_amount(amount, available=balance).warning:
        warning = f"На счёте {tail(payer)} {format_money(balance)}, меньше суммы платежа — банк может отклонить."
        trace.add(StepKind.CALCULATION, "Остаток меньше суммы платежа", warning, Basis.FACT)
        return [warning]
    return []


def _audit_draft(state: SessionState, session_id: str | None, document_id: int, amount: Decimal) -> None:
    for event in (EventType.DRAFT_CREATED, EventType.CONFIRMATION_REQUESTED):
        write_event(
            AuditEvent(
                event=event,
                actor="agent",
                session_id=session_id,
                client_id=state.client_id,
                document_id=document_id,
                amount=f"{amount:.2f}",
            )
        )


def _draft_text(draft: PaymentDraft, amount: Decimal) -> str:
    lines = [
        DRAFT_TITLE,
        "",
        f"**{format_money(amount, draft.currency)}** → **{draft.recipient_name}** (УНП {draft.recipient_unp})",
        f"Счёт получателя: {draft.recipient_account}",
        f"Назначение: «{draft.purpose}»",
        f"Списать со счёта: {draft.payer_account}",
    ]
    if draft.warnings:
        lines += ["", *[f"⚠️ {w}" for w in draft.warnings]]
    return "\n".join(lines)


# ---------- Новый платёж (L-07) ----------

_CURRENCY_NOISE_RE = re.compile(r"\b(?:byn|br|бел\.?|руб(?:\.|л\w*)?)(?=\W|$)", re.IGNORECASE)
AMOUNT_EXAMPLES = ["500 BYN", "1 000 BYN", "5 000 BYN"]


def continue_new_payment(awaiting: str | None, message: str, intent: Intent, names: list[str]) -> Intent | None:
    """Ответ на уточнение → NEW_PAYMENT с найденными полями. Другое явное намерение — None (платёж бросаем)."""
    if intent.type not in (IntentType.NEW_PAYMENT, IntentType.UNKNOWN):
        return None
    text = message.strip()
    if awaiting == "purpose" and intent.type == IntentType.UNKNOWN:
        return Intent(type=IntentType.NEW_PAYMENT, purpose=text, source="context")
    cleaned = _CURRENCY_NOISE_RE.sub(" ", text)
    parsed = parse_rules("переведи " + cleaned, counterparties=names) or Intent(type=IntentType.NEW_PAYMENT)
    counterparty = parsed.counterparty
    if awaiting != "counterparty" and counterparty and match_counterparty(cleaned, names) is None:
        counterparty = None  # «да», «ок» и прочий шум не считаем получателем, когда спрашивали другое
    if intent.type == IntentType.NEW_PAYMENT:
        return intent.model_copy(
            update={
                "counterparty": intent.counterparty or counterparty,
                "amount": intent.amount if intent.amount is not None else parsed.amount,
                "amount_text": intent.amount_text or parsed.amount_text,
                "purpose": intent.purpose or parsed.purpose,
                "source": "context",
            }
        )
    return parsed.model_copy(update={"type": IntentType.NEW_PAYMENT, "counterparty": counterparty, "source": "context"})


def new_payment(
    agent: BankAgent,
    state: SessionState,
    bank: BankClient,
    ctx: Context,
    intent: Intent,
    trace: Trace,
    chosen_account: str | None = None,
) -> AgentResponse:
    """Новый платёж по нескольким ходам: получатель → сумма → назначение → счёт списания → черновик."""
    fresh = state.partial is None
    partial = state.partial or PartialPayment()
    state.partial = partial
    _merge_fields(partial, intent, trace, fresh)
    try:
        response = _advance(agent, state, bank, ctx, partial, trace, chosen_account)
    except BankError as err:
        merged = Intent(
            type=IntentType.NEW_PAYMENT,
            counterparty=partial.counterparty,
            amount=partial.amount,
            purpose=partial.purpose,
        )
        state.partial = None
        return agent._bank_error(state, merged, err, trace)
    if response.kind != ResponseKind.CLARIFICATION:
        state.partial = None
    return response


def _merge_fields(p: PartialPayment, intent: Intent, trace: Trace, fresh: bool) -> None:
    parts: list[str] = []
    if intent.counterparty:
        p.counterparty, p.recipient, p.recipient_warning = intent.counterparty, None, None
        parts.append(f"получатель — {intent.counterparty}")
    if intent.amount is not None:
        p.amount, p.amount_checked = intent.amount, False
        parts.append(f"сумма — {format_money(intent.amount)}")
    if intent.purpose and intent.purpose.strip():
        p.purpose, p.purpose_note = intent.purpose.strip(), None
        parts.append(f"назначение — «{p.purpose}»")
    title = "Понял запрос: новый платёж" if fresh else "Получил ответ на уточнение"
    trace.add(StepKind.INTENT, title, "; ".join(parts) or "получатель, сумма и назначение не названы", Basis.USER)


def _ask(
    agent: BankAgent,
    state: SessionState,
    trace: Trace,
    awaiting: str,
    text: str,
    suggestions: list[str],
    title: str,
    reason: str,
) -> AgentResponse:
    trace.add(StepKind.CLARIFY, title, reason, Basis.GAP)
    response = agent._clarify(state, Intent(type=IntentType.NEW_PAYMENT), trace, text, suggestions)
    state.awaiting = awaiting  # type: ignore[assignment]
    return response


def _advance(
    agent: BankAgent,
    state: SessionState,
    bank: BankClient,
    ctx: Context,
    p: PartialPayment,
    trace: Trace,
    chosen_account: str | None,
) -> AgentResponse:
    if p.recipient is None and not p.counterparty and p.amount is None:
        examples = [f"500 BYN {n}" for n in ctx.names[:3]] or ["500 BYN ООО Альфа"]
        return _ask(
            agent, state, trace, "counterparty",
            "Укажите сумму и получателя — без этого я не смогу подготовить платёж.", examples,
            "Спросил сумму и получателя",
            "Без суммы и получателя нельзя сформировать платёжное поручение.",
        )  # fmt: skip
    if p.recipient is None:
        asked = _resolve_recipient(agent, state, ctx, p, trace, chosen_account)
        if asked is not None:
            return asked
    assert p.recipient is not None
    recipient = p.recipient

    asked = _check_amount(agent, state, bank, ctx, p, trace)
    if asked is not None:
        return asked
    assert p.amount is not None
    amount = p.amount

    if ctx.docs_error is not None:
        raise ctx.docs_error
    found = [
        d for d in agent._filter_by_counterparty(ctx.documents, recipient.name, recipient.unp)
        if d.status.id not in NOT_A_PAYMENT
    ]  # fmt: skip
    asked = _check_purpose(agent, state, p, trace, found)
    if asked is not None:
        return asked
    assert p.purpose is not None

    payer = _choose_payer(bank, trace, p, recipient.name, found)
    if payer is None:
        return AgentResponse(kind=ResponseKind.ANSWER, text="У вас нет счетов, с которых можно сделать платёж.")
    warnings = [w for w in (p.purpose_note, p.recipient_warning) if w]
    warnings.extend(_balance_warnings(bank, trace, payer, amount))
    return _create_draft(
        state,
        bank,
        trace,
        payer=payer,
        amount=amount,
        currency_code="933",
        currency="BYN",
        purpose=p.purpose,
        recipient_name=recipient.name,
        recipient_unp=recipient.unp,
        recipient_account=recipient.account,
        bank_name=recipient.bank,
        bic=recipient.bic,
        based_on=None,
        warnings=warnings,
        fill_title="Заполнил реквизиты платежа",
    )


def _resolve_recipient(
    agent: BankAgent, state: SessionState, ctx: Context, p: PartialPayment, trace: Trace, chosen_account: str | None
) -> AgentResponse | None:
    """Найти получателя; None — получатель определён (p.recipient заполнен), иначе вернуть вопрос."""
    if not p.counterparty:
        text = (
            f"Кому перевести {format_money(p.amount)}? Укажите получателя."
            if p.amount is not None
            else ("Укажите получателя платежа.")
        )
        return _ask(
            agent, state, trace, "counterparty", text, ctx.names,
            "Спросил получателя", "Без получателя нельзя сформировать платёжное поручение.",
        )  # fmt: skip
    if ctx.docs_error is not None:
        raise ctx.docs_error
    match = resolve_counterparty(p.counterparty, ctx.counterparties, ctx.documents)
    if match.status in (MatchStatus.MISSING, MatchStatus.NOT_FOUND):
        asked = p.counterparty
        p.counterparty = None
        trace.add(StepKind.VALIDATION, f"Получатель «{asked}» не найден", match.message, Basis.GAP)
        return _ask(
            agent, state, trace, "counterparty", match.message, match.suggestions,
            "Спросил получателя", "Получателя нет в справочнике и истории платежей, выдумывать реквизиты нельзя.",
        )  # fmt: skip
    name, unp = agent._pick_option(match)
    if name is None:  # под запрос подходят разные получатели
        p.counterparty = None
        return _ask(
            agent, state, trace, "counterparty", match.message, match.suggestions,
            "Спросил, какой получатель нужен", "Под запрос подходит несколько получателей.",
        )  # fmt: skip
    candidates = match.candidates
    accounts = list(dict.fromkeys(c.account for c in candidates))
    option: CounterpartyOption = next((c for c in candidates if c.account == chosen_account), candidates[0])
    warning: str | None = match.message if match.status == MatchStatus.HISTORY_ONLY else None
    if chosen_account:
        if chosen_account not in accounts:
            option = option.model_copy(update={"account": chosen_account})
            warning = f"Счёт получателя {tail(chosen_account)} отличается от справочника. Проверьте."
        trace.add(StepKind.DECISION, "Счёт получателя выбран пользователем", tail(chosen_account), Basis.USER)
    elif len(accounts) > 1:
        past = next(
            (d.attr(Attr.CONTRAGENT_ACCOUNT) or "" for d in agent._filter_by_counterparty(ctx.documents, name, unp)),
            "",
        )
        return _ask_account(agent, state, Intent(type=IntentType.NEW_PAYMENT), trace, name, accounts, past)
    p.counterparty, p.recipient, p.recipient_warning = name, option, warning
    trace.add(
        StepKind.VALIDATION,
        f"Определил получателя: {name}",
        warning or f"УНП {unp}, найден в справочнике.",
        Basis.GAP if warning else Basis.FACT,
    )
    return None


def _scheduled_for(bank: BankClient, recipient: CounterpartyOption) -> tuple[Decimal, date, str] | None:
    """B-33: ближайший по дате плановый платёж этому контрагенту в BYN: сумма, срок, назначение — из API, не от LLM."""
    try:
        records = bank.get_scheduled_payments(date_from=demo_today().isoformat())
    except BankError:
        return None
    norm = normalize_name(recipient.name)
    found: list[tuple[date, str, Decimal, str]] = []
    for rec in records:
        if rec.get("currency") != "BYN":
            continue
        if not (
            (recipient.unp and rec.get("unp") == recipient.unp) or normalize_name(rec.get("counterparty") or "") == norm
        ):
            continue
        try:
            due = date.fromisoformat(rec["due_date"])
            found.append((due, str(rec.get("id")), Decimal(str(rec["amount"])), str(rec.get("purpose") or "").strip()))
        except (KeyError, ValueError, InvalidOperation):
            continue
    if not found:
        return None
    due, _, amount, purpose = min(found, key=lambda r: (r[0], r[1]))
    return (amount, due, purpose) if amount > 0 else None


def _last_payment(agent: BankAgent, ctx: Context, recipient: CounterpartyOption) -> tuple[Decimal, date] | None:
    """B-33: последний по дате прошлый платёж этому контрагенту в BYN (не черновик и не отклонённый)."""
    for d in agent._filter_by_counterparty(ctx.documents, recipient.name, recipient.unp):  # новые — первыми
        if d.status.id in NOT_A_PAYMENT or _doc_currency(d) != "BYN":
            continue
        amount = _doc_amount(d)
        if amount > 0 and _doc_date(d) != date.min:
            return amount, _doc_date(d)
    return None


def _amount_suggestions(
    agent: BankAgent, bank: BankClient, ctx: Context, recipient: CounterpartyOption | None
) -> list[str]:
    """Кнопки под вопросом о сумме: «Как в плановом», «Как в прошлый раз» (если есть данные) + обычные примеры."""
    buttons: list[str] = []
    if recipient is not None:
        if (sched := _scheduled_for(bank, recipient)) is not None:
            buttons.append(f"Как в плановом: {format_money(sched[0])}")
        if (last := _last_payment(agent, ctx, recipient)) is not None:
            buttons.append(f"Как в прошлый раз: {format_money(last[0])}")
    return [*buttons, *AMOUNT_EXAMPLES]


def _purpose_from_scheduled(p: PartialPayment, purpose: str, due: date, trace: Trace) -> None:
    """Сумма из планового → и назначение из него же (если пользователь не назвал своё и текст не похож на команду).
    Иначе назначение, как раньше, возьмёт _check_purpose из прошлого платежа."""
    from agent.injection import looks_like_instruction

    if p.purpose is not None or not purpose or looks_like_instruction(purpose):
        return
    p.purpose = purpose
    p.purpose_note = f"Назначение взял из планового платежа со сроком {due.strftime('%d.%m.%Y')}, проверьте."
    trace.add(StepKind.DECISION, "Предложил назначение из планового платежа", p.purpose_note, Basis.ASSUMPTION)


def _amount_from_reference(
    agent: BankAgent, bank: BankClient, ctx: Context, p: PartialPayment, trace: Trace
) -> str | None:
    """«Плановый» / «так же»: взять сумму из данных. None — взята (p.amount), иначе — почему нельзя (для переспроса)."""
    ref, p.amount_ref = p.amount_ref, None
    assert p.recipient is not None
    if ref == "scheduled":
        found = _scheduled_for(bank, p.recipient)
        if found is None:
            return f"Планового платежа для {p.recipient.name} у вас нет."
        title = f"Сумма взята из планового платежа от {found[1].strftime('%d.%m')}"
        detail = f"Срок планового платежа {found[1].strftime('%d.%m.%Y')}: {format_money(found[0])}."
        _purpose_from_scheduled(p, found[2], found[1], trace)
    else:
        found = _last_payment(agent, ctx, p.recipient)
        if found is None:
            return f"Прошлых платежей {p.recipient.name} в истории нет."
        title = f"Сумма взята из прошлого платежа от {found[1].strftime('%d.%m.%Y')}"
        detail = f"Последний платёж {p.recipient.name}: {format_money(found[0])}."
    p.amount, p.amount_checked = found[0], False
    trace.add(StepKind.DECISION, title, detail, Basis.FACT)
    return None


def _check_amount(
    agent: BankAgent, state: SessionState, bank: BankClient, ctx: Context, p: PartialPayment, trace: Trace
) -> AgentResponse | None:
    name = p.recipient.name if p.recipient else "получателю"
    refused = _amount_from_reference(agent, bank, ctx, p, trace) if p.amount_ref and p.amount is None else None
    p.amount_ref = None
    if p.amount is None:
        question = f"Какую сумму перевести {name}?"
        if refused:
            question = f"{refused} {question}"
            trace.add(StepKind.VALIDATION, "Сумму по ссылке взять не из чего", refused, Basis.GAP)
        return _ask(
            agent, state, trace, "amount", question, _amount_suggestions(agent, bank, ctx, p.recipient),
            "Спросил сумму", "Без суммы нельзя сформировать платёжное поручение.",
        )  # fmt: skip
    if p.amount_checked:
        return None
    check = validate_amount(p.amount)
    if not check.ok:
        message = check.message or "Сумма указана неверно"
        trace.add(StepKind.VALIDATION, "Сумма не прошла проверку", f"{message} (указано: {p.amount}).", Basis.USER)
        p.amount = None
        return _ask(
            agent, state, trace, "amount", f"{message}. Укажите правильную сумму.",
            _amount_suggestions(agent, bank, ctx, p.recipient),
            "Попросил исправить сумму", message + ".",
        )  # fmt: skip
    p.amount_checked = True
    trace.add(StepKind.VALIDATION, "Проверил сумму", format_money(p.amount), Basis.USER)
    return None


def _check_purpose(
    agent: BankAgent, state: SessionState, p: PartialPayment, trace: Trace, found: list[Document]
) -> AgentResponse | None:
    if p.purpose is None:
        past = next((d for d in found if d.attr(Attr.PURPOSE)), None)
        if past is None:
            return _ask(
                agent, state, trace, "purpose", "Укажите назначение платежа.", [],
                "Спросил назначение платежа", "Прошлых платежей этому получателю нет, взять назначение неоткуда.",
            )  # fmt: skip
        p.purpose = past.attr(Attr.PURPOSE)
        number = past.attr(Attr.DOC_NUMBER) or str(past.id)
        p.purpose_note = f"Назначение взял из прошлого платежа №{number} от {past.attr(Attr.DOC_DATE)}, проверьте."
        trace.add(
            StepKind.DECISION, "Предложил назначение из прошлого платежа", p.purpose_note, Basis.ASSUMPTION,
            data={"based_on_document_id": past.id},
        )  # fmt: skip
        return None
    check = validate_purpose(p.purpose)
    if not check.ok:
        message = check.message or "Назначение указано неверно"
        p.purpose, p.purpose_note = None, None
        trace.add(StepKind.VALIDATION, "Назначение не прошло проверку", message, Basis.USER)
        return _ask(agent, state, trace, "purpose", f"{message}.", [], "Попросил исправить назначение", message + ".")
    if p.purpose_note:  # назначение подставил агент (из планового), допущение уже в трассе — не «от пользователя»
        return None
    trace.add(StepKind.VALIDATION, "Назначение указано пользователем", f"«{p.purpose}»", Basis.USER)
    return None


def _choose_payer(bank: BankClient, trace: Trace, p: PartialPayment, name: str, found: list[Document]) -> str | None:
    """Счёт списания: единственный; иначе тот, с которого чаще платили получателю; иначе с наибольшим остатком."""
    accounts = bank.get_client().accounts
    trace.add(StepKind.API_CALL, "Получил счета клиента", f"счетов: {len(accounts)}", call=bank.last_call)
    if not accounts:
        trace.add(StepKind.DECISION, "У клиента нет счетов", "Списывать не с чего.", Basis.GAP)
        return None
    if len(accounts) == 1:
        trace.add(StepKind.DECISION, "Счёт списания — единственный", tail(accounts[0]), Basis.FACT)
        return accounts[0]
    counts = Counter(a for d in found if (a := d.attr(Attr.CUSTOMER_ACCOUNT)) in accounts)
    candidates = accounts
    if counts:
        top = max(counts.values())
        candidates = [a for a in accounts if counts.get(a) == top]
        if len(candidates) == 1:
            reason = f"с него чаще всего платили {name} ({top} из {sum(counts.values())} платежей)"
            trace.add(StepKind.DECISION, f"Выбрал счёт списания {tail(candidates[0])}", reason, Basis.ASSUMPTION)
            return candidates[0]
    balances: dict[str, tuple[Decimal, str]] = {}
    for account in candidates:
        try:
            bal = bank.get_balance(account)
            balances[account] = (Decimal(bal.balance), bal.currency.alphaCode)
            trace.add(
                StepKind.API_CALL,
                f"Остаток счёта {tail(account)}",
                format_money(*balances[account]),
                call=bank.last_call,
            )
        except BankError as err:
            trace.add(
                StepKind.API_CALL, f"Не смог получить остаток счёта {tail(account)}", err.human_message, Basis.GAP
            )
    byn = {a: v for a, v in balances.items() if v[1] == "BYN"}
    pool = byn or balances
    if not pool:
        trace.add(
            StepKind.DECISION, f"Выбрал счёт списания {tail(candidates[0])}",
            "остатки получить не удалось, взял первый счёт клиента", Basis.ASSUMPTION,
        )  # fmt: skip
        return candidates[0]
    best = max(pool, key=lambda a: pool[a][0])
    why = "платежи этому получателю шли с нескольких счетов поровну" if counts else f"платежей {name} в истории нет"
    trace.add(
        StepKind.DECISION, f"Выбрал счёт списания {tail(best)}",
        f"{why}, взял счёт с наибольшим остатком: {format_money(*pool[best])}.", Basis.ASSUMPTION,
    )  # fmt: skip
    p.payer_account = best
    return best


def _reset_otp(state) -> None:  # noqa: ANN001 — SessionState из core (без циклического импорта)
    state.otp = None
    state.otp_sends = 0
    state.confirmation_id = None

"""Повтор платежа (L-05): последний платёж контрагенту → черновик в банке → «подтвердите». ВЛАДЕЛЕЦ: lead.

Здесь платёж только ГОТОВИТСЯ (create + patch). Подпись — исключительно в BankAgent.confirm (core.py).
Реквизиты берутся только из ответов банка (прошлый платёж и справочник), суммы считает код на Decimal.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from agent.bank_client import BankClient, BankError
from agent.core import (
    BankAgent,
    Context,
    SessionState,
    Trace,
    _doc_currency,
    format_money,
)
from agent.intents import Intent
from agent.validation import MatchStatus, compare_with_directory, normalize_name, resolve_counterparty, validate_amount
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
    document_id = bank.create_document()
    trace.add(StepKind.API_CALL, "Создал черновик платежа", f"документ {document_id}", call=bank.last_call)
    attrs: dict[str, str | None] = {
        Attr.PAYMENT_TYPE: "1",
        Attr.PAYMENT_URGENCY: "21",
        Attr.CHARGES_TYPE: "1",
        Attr.DOC_NUMBER: str(document_id),
        Attr.CURRENCY_CODE: last.attr(Attr.CURRENCY_CODE) or "933",
        Attr.CUSTOMER_ACCOUNT: payer,
        Attr.AMOUNT: f"{amount:.2f}",
        Attr.PURPOSE: last.attr(Attr.PURPOSE),
        Attr.CONTRAGENT: last.attr(Attr.CONTRAGENT),
        Attr.CONTRAGENT_UNP: last.attr(Attr.CONTRAGENT_UNP),
        Attr.CONTRAGENT_ACCOUNT: recipient_account,
        Attr.CONTRAGENT_BANK_NAME: bank_name,
        Attr.CONTRAGENT_BIC: bic,
        Attr.CONTRAGENT_COUNTRY: "112",
    }
    patched = bank.patch_document(document_id, {k: v for k, v in attrs.items() if v})
    trace.add(StepKind.API_CALL, "Заполнил реквизиты из прошлого платежа", patched.status.name, call=bank.last_call)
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
        currency=_doc_currency(last),
        recipient_name=last.attr(Attr.CONTRAGENT) or name,
        recipient_unp=last.attr(Attr.CONTRAGENT_UNP) or unp,
        recipient_account=recipient_account,
        recipient_bank=bank_name,
        purpose=last.attr(Attr.PURPOSE) or "",
        based_on_document_id=last.id,
        warnings=warnings,
    )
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
    text = (
        f"У {name} в справочнике {len(directory_accounts)} счёта: {listing}, "
        f"а в прошлом платеже был {tail(past_account)}. На какой отправить?"
    )
    trace.add(
        StepKind.CLARIFY,
        "Спросил, на какой счёт отправить",
        f"в справочнике у {name} несколько разных счетов, выбор за пользователем, угадывать счёт нельзя.",
        Basis.GAP,
    )
    suggestions = [f"Отправить на {tail(a)}" for a in directory_accounts]
    if past_account not in directory_accounts:
        suggestions.append(f"Как в прошлый раз ({tail(past_account)})")
    response = agent._clarify(state, intent, trace, text, suggestions)
    state.awaiting = "account"
    state.account_options = list(directory_accounts)
    state.account_past = past_account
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

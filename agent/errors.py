"""L-09: единая таблица «вызов банка → что не удалось сделать» и тексты сбоев. ВЛАДЕЛЕЦ: lead.

Один источник правды: по методу и пути вызова (как в `BankClient.last_call` / `BankError`) возвращает
название действия для пользователя и последствие для текущего сценария.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from agent.bank_client import BankError
from agent.intents import IntentType


@dataclass(frozen=True)
class Failed:
    """Что именно не получилось и что из этого следует."""

    key: str  # history | balance | client | counterparties | create | patch | sign | other
    action: str  # «получить историю платежей» — после «Я не смог …»
    effect: str  # последствие, законченное предложение с заглавной буквы


# (метод, шаблон пути, ключ, действие)
ACTIONS: list[tuple[str, re.Pattern[str], str, str]] = [
    ("GET", re.compile(r"/accounts/[^/]+/balance$"), "balance", "проверить остаток по счёту"),
    ("GET", re.compile(r"/clients/\d+/documents$"), "history", "получить историю платежей"),
    ("GET", re.compile(r"/clients/\d+/counterparties$"), "counterparties", "получить справочник контрагентов"),
    ("GET", re.compile(r"/clients/\d+/scheduled-payments$"), "scheduled", "получить плановые платежи"),
    ("GET", re.compile(r"/clients/\d+$"), "client", "получить данные клиента"),
    ("POST", re.compile(r"/clients/\d+/documents$"), "create", "создать черновик платежа"),
    ("PATCH", re.compile(r"/documents/\d+$"), "patch", "заполнить реквизиты черновика"),
    ("POST", re.compile(r"/documents/\d+/sign$"), "sign", "подписать платёж"),
    ("POST", re.compile(r"/documents/\d+/otp$"), "sign", "отправить SMS-код подтверждения"),
]

PAYMENT_INTENTS = {IntentType.REPEAT_PAYMENT, IntentType.NEW_PAYMENT}
NOT_SENT = "Платёж НЕ отправлен, деньги не списаны."
SCENARIO_EFFECTS = {
    IntentType.BALANCE: "Не могу назвать сумму на счетах.",
    IntentType.FIND_PAYMENT: "Не могу найти платёж.",
    IntentType.FORECAST: "Не могу построить прогноз до конца месяца.",
}


def _document_id(path: str) -> str | None:
    m = re.search(r"/documents/(\d+)", path)
    return m.group(1) if m else None


def describe_failure(method: str, path: str, intent_type: IntentType) -> Failed:
    """Название действия и последствие для сбоя вызова `method path` в сценарии `intent_type`."""
    key, action = "other", "получить данные из банка"
    for m, pattern, k, a in ACTIONS:
        if m == method.upper() and pattern.search(path):
            key, action = k, a
            break
    if intent_type in PAYMENT_INTENTS:
        doc = _document_id(path)
        effects = {
            "create": f"Черновик не создан. {NOT_SENT}",
            "patch": f"Черновик №{doc or '?'} остался пустым в документах, реквизиты не заполнены. {NOT_SENT}",
            "sign": f"Платёж не подписан. {NOT_SENT}",
        }
        effect = effects.get(key, f"Платёж не подготовлен. {NOT_SENT}")
    else:
        effect = SCENARIO_EFFECTS.get(intent_type, "Не могу выполнить запрос.")
    if intent_type == IntentType.FORECAST and key == "balance":
        action = "получить остаток по счетам"
    return Failed(key, action, effect)


def failure_text(err: BankError, failed: Failed) -> str:
    """Спокойный ответ: что случилось → что не удалось и что из этого следует → что можно сделать."""
    text = f"{err.human_message} Я не смог {failed.action}. {failed.effect}"
    if err.retryable:
        return text + " Можно повторить попытку."
    if err.status == 403:
        return text + " Проверьте, что выбран нужный клиент и счёт."
    if err.status in (409, 422):
        return text + " Проверьте реквизиты и сумму или начните заново."
    return text

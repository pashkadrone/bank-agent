"""Единая точка входа понимания запроса: правила + LLM (L-02). ВЛАДЕЛЕЦ: lead."""

from __future__ import annotations

from collections.abc import Sequence

from agent.intents import Intent, IntentType
from agent.llm import LLMClient, LLMUnavailable
from agent.rules import parse_rules

_CONFIRMS = {IntentType.CONFIRM_YES, IntentType.CONFIRM_NO}


def parse_intent(
    message: str,
    *,
    counterparties: Sequence[str] = (),
    pending_draft: bool = False,
    llm: LLMClient | None = None,
) -> Intent:
    """Фраза → Intent. «Да/нет» и «почему?» разбирают только правила, остальное — LLM с запасным разбором."""
    rules = parse_rules(message, counterparties=counterparties, pending_draft=pending_draft)

    if pending_draft and rules is not None and rules.type in _CONFIRMS:
        return rules  # деньги не доверяем LLM
    if rules is not None and rules.type == IntentType.EXPLAIN:
        return rules

    if llm is not None:
        try:
            result = llm.extract(message, counterparties)
        except LLMUnavailable:
            fallback = rules or Intent(type=IntentType.UNKNOWN)
            return fallback.model_copy(update={"source": "rules_fallback"})
        if result.type == IntentType.UNKNOWN and rules is not None:
            return rules
        return result

    return rules or Intent(type=IntentType.UNKNOWN)

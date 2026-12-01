"""Агент. get_agent() отдаёт реализацию AgentProtocol по переменной окружения AGENT."""

from __future__ import annotations

import os

from contracts.agent import AgentProtocol


def get_agent() -> AgentProtocol:
    kind = os.environ.get("AGENT", "fake")
    if kind == "real":
        from agent.core import BankAgent  # появится в задаче L-04 (docs/tasks/lead.md)

        return BankAgent()
    from agent.fake_agent import FakeAgent

    return FakeAgent()

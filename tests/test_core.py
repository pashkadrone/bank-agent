"""L-04: BankAgent против mock-банка (через TestClient, без сети и LLM)."""

import httpx
import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import BankAgent, format_money
from contracts.agent import ResponseKind
from contracts.audit import read_events
from mock_bank import app as mock_bank

C20, C30 = 2000000020, 2000000030


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")


@pytest.fixture
def agent() -> BankAgent:
    return BankAgent(
        bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=TestClient(mock_bank.app)), llm=None
    )


def test_format_money():
    from decimal import Decimal

    assert format_money(Decimal("6750.8")) == "6 750,80 BYN"
    assert format_money(Decimal("0")) == "0,00 BYN"


def test_find_beta_directly(agent):
    r = agent.handle("a", C20, "Найди последний платёж Бете")
    assert r.kind == ResponseKind.ANSWER
    assert "16.11.2026" in r.text and "1 950,00" in r.text


def test_empty_period_then_all_time(agent):
    r = agent.handle("a", C20, "Найди платёж Альфе за октябрь")
    assert r.kind == ResponseKind.ANSWER
    assert "не нашёл" in r.text and "октябрь 2026" in r.text
    assert "Искать за всё время" in r.suggestions
    r2 = agent.handle("a", C20, "Искать за всё время")
    assert "12.11.2026" in r2.text and "840,50" in r2.text


def test_astra_two_accounts_not_ambiguous(agent):
    r = agent.handle("a", C30, "Найди последний платёж АСТРЕ")
    assert r.kind == ResponseKind.ANSWER
    assert "14.11.2026" in r.text and "6 300,50" in r.text


def test_teta_history_only_warning(agent):
    r = agent.handle("a", C30, "Найди платёж Тете")
    assert r.kind == ResponseKind.ANSWER
    assert "18.11.2026" in r.text
    assert "нет в справочнике" in r.text


def test_unknown_counterparty(agent):
    r = agent.handle("a", C20, "Найди платёж Рогам и копытам")
    assert r.kind == ResponseKind.CLARIFICATION
    assert "ООО Гамма" in r.suggestions


def test_bank_down_gives_retry_without_traceback(tmp_path):
    def boom(request):
        raise httpx.ConnectError("refused")

    agent = BankAgent(
        bank_factory=lambda cid, sid: BankClient(
            cid, session_id=sid, http=httpx.Client(base_url="http://x", transport=httpx.MockTransport(boom))
        ),
        llm=None,
    )
    r = agent.handle("a", C20, "Найди последний платёж Бете")
    assert r.kind == ResponseKind.ERROR
    assert "Повторить" in r.suggestions
    assert "Traceback" not in r.text and "ConnectError" not in r.text
    assert any(s.http_status == 503 for s in r.trace)


class FlakyHttp:
    """Первый GET /documents возвращает 500 (как сбой из D-004), дальше — настоящий mock-банк."""

    def __init__(self) -> None:
        self._real = TestClient(mock_bank.app)
        self.failed = False

    def request(self, method, url, **kwargs):
        if not self.failed and url.endswith("/documents"):
            self.failed = True
            return httpx.Response(500, json={"message": "boom"})
        return self._real.request(method, url, **kwargs)


def test_retry_after_fault():
    http = FlakyHttp()
    agent = BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)
    r = agent.handle("a", C20, "Найди последний платёж Бете")
    assert r.kind == ResponseKind.ERROR and "Повторить" in r.suggestions
    assert any(s.http_status == 500 and "/documents" in (s.source or "") for s in r.trace)
    r2 = agent.handle("a", C20, "Повторить")
    assert r2.kind == ResponseKind.ANSWER and "16.11.2026" in r2.text


def test_balance(agent):
    r = agent.handle("a", C20, "Сколько у меня денег")
    assert r.kind == ResponseKind.ANSWER
    assert "44 780,00 BYN" in r.text


def test_greeting_and_unknown_message(agent):
    hi = agent.handle("a", C20, "Привет!")
    assert hi.kind == ResponseKind.ANSWER
    assert hi.text == "Здравствуйте! Я ИИ-помощник СберБизнес. Чем могу вам помочь?"
    assert hi.suggestions

    r = agent.handle("a", C20, "что ты умеешь")  # D-015: без LLM консультант отвечает статьёй «Что умеет помощник»
    assert r.kind == ResponseKind.ANSWER and "Я помогаю" in r.text and r.suggestions


def test_confirm_without_draft_is_blocked(agent):
    r = agent.confirm("a", "999", True)
    assert r.kind == ResponseKind.ANSWER and "Нет платежа" in r.text
    assert "payment_blocked" in [e.event.value for e in read_events()]


def test_audit_has_intent_without_message_text(agent):
    agent.handle("a", C20, "Найди последний платёж Бете")
    events = [e for e in read_events() if e.event.value == "intent"]
    assert events and events[0].details["intent"] == "find_payment"
    assert "Бете" not in events[0].model_dump_json()


def test_explain_does_not_overwrite_last_scenario(agent):
    assert "Пока нечего" in agent.explain("zzz").text
    agent.handle("a", C20, "Найди последний платёж Бете")
    first = agent.explain("a")
    second = agent.handle("a", C20, "Почему ты так решил?")
    assert first.text == second.text and "Какие данные получил" in first.text


def test_suggestion_buttons_make_sense(tmp_path, monkeypatch):
    """Кнопки, которые агент сам предлагает, должны работать (а не «не нашёл получателя «последние»»)."""
    from fastapi.testclient import TestClient

    import mock_bank.app as mb
    from agent.bank_client import BankClient
    from agent.core import BankAgent
    from contracts.agent import ResponseKind

    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "a.jsonl"))
    mb.reset_state()
    http = TestClient(mb.app)
    a = BankAgent(bank_factory=lambda c, s: BankClient(c, session_id=s, http=http), llm=None)
    listing = a.handle("s", 2000000020, "Покажи последние платежи")
    assert listing.kind == ResponseKind.ANSWER and "18.11.2026" in listing.text and "/documents" in listing.text
    assert "не нашёл" not in listing.text.lower()
    assert a.handle("s2", 2000000020, "Повтори этот платёж").kind == ResponseKind.CLARIFICATION  # без поиска — спросит
    a.handle("s3", 2000000020, "Найди последний платёж Бете")
    again = a.handle("s3", 2000000020, "Повтори этот платёж")
    assert again.kind == ResponseKind.CONFIRMATION_REQUIRED and again.draft.recipient_name == "ООО Бета"
    first_button = listing.suggestions[0]
    assert a.handle("s4", 2000000020, first_button).kind == ResponseKind.CONFIRMATION_REQUIRED


def test_s1_counterparty_answer_not_hijacked_by_llm():
    """B-11 (Windows-прогон): на «какой контрагент?» ответ «Гамма» модель принимала за новый платёж."""
    from agent.intents import Intent, IntentType
    from agent.llm import LLMClient, LLMUnavailable

    class _WrongLLM(LLMClient):
        def __init__(self) -> None:  # без сети
            pass

        def extract(self, message, counterparties):  # type: ignore[no-untyped-def]
            if message.strip() == "Гамма":
                return Intent(type=IntentType.NEW_PAYMENT, counterparty="ООО Гамма", source="llm")
            raise LLMUnavailable("нет связи")

    mock_bank.reset_state()
    http = TestClient(mock_bank.app)
    a = BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=_WrongLLM())
    first = a.handle("s", 2000000020, "Найди мой последний платёж поставщику")
    assert first.kind == ResponseKind.CLARIFICATION
    r = a.handle("s", 2000000020, "Гамма")
    assert r.kind == ResponseKind.ANSWER and "18.11.2026" in r.text and "6 750,80" in r.text


def test_confirmation_events_have_request_id(agent):
    draft = agent.handle("s", 2000000020, "Повтори последний платёж Гамме").draft
    agent.confirm("s", draft.draft_id, True)
    granted = [e for e in read_events() if e.event == "confirmation_granted"]
    assert granted and all(e.request_id for e in granted)


def test_find_skips_unsent_draft(agent):
    """Живой прогон: после отказа от черновика Бете «последний платёж Бете» возвращал этот черновик (24.11)."""
    draft = agent.handle("s", 2000000020, "Повтори последний платёж Бете").draft
    agent.confirm("s", draft.draft_id, False)
    r = agent.handle("s2", 2000000020, "Найди последний платёж Бете")
    assert "16.11.2026" in r.text and "1 950,00" in r.text and "Готов к подписанию" not in r.text

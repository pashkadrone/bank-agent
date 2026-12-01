"""L-05/L-06: повтор платежа и подпись — граничные случаи, двойной confirm, гонка потоков."""

import re
import threading
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from agent.bank_client import BankClient
from agent.core import BankAgent
from contracts.agent import ResponseKind
from contracts.audit import read_events
from mock_bank import app as mock_bank

C20, C30, C32 = 2000000020, 2000000030, 2000000032


class CountingHttp:
    """Обёртка над mock-банком: считает POST /sign; может уронить первые N подписей кодом 503."""

    def __init__(self, fail_signs: int = 0) -> None:
        self._real = TestClient(mock_bank.app)
        self.sign_calls = 0
        self.fail_signs = fail_signs
        self._lock = threading.Lock()

    def request(self, method, url, **kwargs):
        if method == "POST" and url.endswith("/sign"):
            with self._lock:
                self.sign_calls += 1
                fail = self.sign_calls <= self.fail_signs
            if fail:
                return httpx.Response(503, json={"message": "unavailable"})
        return self._real.request(method, url, **kwargs)


@pytest.fixture
def http(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mock_bank.reset_state()
    return CountingHttp()


@pytest.fixture
def agent(http) -> BankAgent:
    return BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)


def doc_of(http, client: int, doc_id: int):
    return next(d for d in BankClient(client, http=http).get_documents() if d.id == doc_id)


def events(name: str):
    return [e for e in read_events() if e.event.value == name]


def test_s12_astra_asks_which_account(agent, http):
    r = agent.handle("s", C30, "Повтори последний платёж АСТРЕ")
    assert r.kind == ResponseKind.CLARIFICATION and r.draft is None
    assert "2 счёта" in r.text and "…39390000" in r.text and "…39400000" in r.text and "…39330000" in r.text
    assert len(r.suggestions) >= 2 and any("39400000" in s for s in r.suggestions)
    assert any(s.kind.value == "clarify" and "несколько" in s.detail for s in r.trace)
    assert not any(d.status.id == 17010 for d in BankClient(C30, http=http).get_documents())  # черновика ещё нет

    second = agent.handle("s", C30, "второй")
    assert second.kind == ResponseKind.CONFIRMATION_REQUIRED
    d = second.draft
    assert d is not None
    assert d.recipient_account == "BY47BPSB30121962750139400000"
    assert (d.amount, d.recipient_unp, d.based_on_document_id) == ("6300.50", "200000107", 20095205)
    assert not any("отличается от справочника" in w for w in d.warnings)
    doc = doc_of(http, C30, int(d.draft_id))
    assert doc.status.id == 17010 and doc.attr("COMMON_COLUMNS_CONTRAGENT_ACCOUNT") == d.recipient_account
    assert [s.kind.value for s in second.trace].count("clarify") == 1  # вопрос сохранился в цепочке


def test_s12_answer_by_account_tail_and_as_before(agent):
    agent.handle("s", C30, "Повтори последний платёж АСТРЕ")
    r = agent.handle("s", C30, "Отправить на …39390000")
    assert r.draft is not None and r.draft.recipient_account == "BY96BPSB30121962750139390000"
    agent.confirm("s", r.draft.draft_id, False)
    agent.handle("t", C30, "Повтори последний платёж АСТРЕ")
    r2 = agent.handle("t", C30, "как в прошлый раз")
    assert r2.draft is not None and r2.draft.recipient_account == "BY02BPSB30121962750139330000"
    assert any("отличается от справочника" in w for w in r2.draft.warnings)


def test_s13_teta_not_in_directory(agent):
    r = agent.handle("s", C30, "Повтори последний платёж Тете")
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED and r.draft is not None
    assert any("нет в справочнике" in w for w in r.draft.warnings)
    assert (r.draft.amount, r.draft.recipient_unp, r.draft.based_on_document_id) == (
        "7450.00",
        r.draft.recipient_unp,
        20095207,
    )
    assert r.draft.recipient_name == "ООО Тета"


def test_no_counterparty_asks_then_continues(agent):
    r = agent.handle("s", C20, "Повтори последний платёж")
    assert r.kind == ResponseKind.CLARIFICATION
    r2 = agent.handle("s", C20, "Гамма")
    assert r2.kind == ResponseKind.CONFIRMATION_REQUIRED and r2.draft.recipient_name == "ООО Гамма"


def test_no_payments_to_repeat(agent):
    r = agent.handle("s", C20, "Повтори последний платёж Деймосу")
    assert r.draft is None and r.kind != ResponseKind.CONFIRMATION_REQUIRED


def test_low_balance_warning_and_bank_rejects_sign(agent, http):
    r = agent.handle("s", C32, "Повтори последний платёж Фобосу")
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED and r.draft is not None
    assert r.draft.amount == "11850.40"
    assert any("меньше суммы платежа" in w for w in r.draft.warnings)
    assert any(s.http_status == 200 and "/balance" in (s.source or "") for s in r.trace)

    err = agent.confirm("s", r.draft.draft_id, True)
    assert err.kind == ResponseKind.ERROR and "Недостаточно средств" in err.text
    assert doc_of(http, C32, int(r.draft.draft_id)).status.id == 17010
    assert not events("payment_signed")
    assert "Нет платежа" in agent.confirm("s", r.draft.draft_id, True).text  # черновик снят, повтор не пройдёт


def test_double_confirm_signs_once(agent, http):
    d = agent.handle("s", C20, "Повтори последний платёж Гамме").draft
    assert "Принят банком" in agent.confirm("s", d.draft_id, True).text
    second = agent.confirm("s", d.draft_id, True)
    assert second.kind == ResponseKind.ANSWER and "уже отправлен" in second.text
    assert http.sign_calls == 1 and len(events("payment_signed")) == 1
    blocked = events("payment_blocked")
    assert blocked and blocked[-1].details["reason"] == "already_signed"


def test_concurrent_confirm_signs_once(agent, http):
    d = agent.handle("s", C20, "Повтори последний платёж Гамме").draft
    barrier = threading.Barrier(2)
    results = []

    def click():
        barrier.wait()
        results.append(agent.confirm("s", d.draft_id, True))

    threads = [threading.Thread(target=click) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    texts = sorted(r.text for r in results)
    assert sum("Принят банком" in t for t in texts) == 1 and sum("уже отправлен" in t for t in texts) == 1
    assert http.sign_calls == 1
    assert len(events("payment_signed")) == 1 and len(events("confirmation_granted")) == 1
    assert doc_of(http, C20, int(d.draft_id)).status.id == 17020


def test_unknown_draft_id_blocked(agent, http):
    d = agent.handle("s", C20, "Повтори последний платёж Гамме").draft
    r = agent.confirm("s", "123456", True)
    assert "Нет платежа" in r.text
    blocked = events("payment_blocked")
    assert blocked and blocked[-1].details["reason"] == "draft_mismatch"
    assert http.sign_calls == 0
    assert "Принят банком" in agent.confirm("s", d.draft_id, True).text  # настоящий черновик жив


def test_confirm_in_other_session_blocked(agent, http):
    d = agent.handle("s", C20, "Повтори последний платёж Гамме").draft
    assert "Нет платежа" in agent.confirm("other", d.draft_id, True).text
    assert http.sign_calls == 0


def test_sign_retryable_error_keeps_draft(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mock_bank.reset_state()
    http = CountingHttp(fail_signs=1)
    agent = BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)
    d = agent.handle("s", C20, "Повтори последний платёж Гамме").draft
    first = agent.confirm("s", d.draft_id, True)
    assert first.kind == ResponseKind.ERROR and "НЕ отправлен" in first.text and "ещё раз" in first.text
    assert doc_of(http, C20, int(d.draft_id)).status.id == 17010
    assert not events("payment_signed")
    assert "Принят банком" in agent.confirm("s", d.draft_id, True).text  # только новым явным подтверждением
    assert http.sign_calls == 2 and len(events("payment_signed")) == 1


def test_sign_document_called_in_exactly_one_place():
    """Правило №1: в agent/*.py ровно один вызов sign_document(...) — внутри confirm-ветки approved=True."""
    calls = []
    for path in sorted(Path("agent").glob("*.py")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#")[0]
            if re.search(r"\bsign_document\(", code) and not re.search(r"\bdef\s+sign_document\(", code):
                calls.append((path.name, n))
    assert len(calls) == 1, calls
    assert calls[0][0] == "core.py"


def test_sign_retry_after_lost_response_is_not_double(tmp_path, monkeypatch):
    """Банк подписал, но ответ потерялся (504): повторное «Подтверждаю» не подписывает второй раз."""
    import httpx
    from fastapi.testclient import TestClient

    import mock_bank.app as mb
    from agent.bank_client import BankClient
    from agent.core import BankAgent
    from contracts.agent import ResponseKind

    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "a.jsonl"))
    monkeypatch.setenv("DEMO_TODAY", "2026-11-24")
    mb.reset_state()
    inner = TestClient(mb.app)
    lost = {"n": 0}

    def transport(request: httpx.Request) -> httpx.Response:
        resp = inner.request(request.method, request.url.path, params=request.url.params,
                             content=request.content, headers=request.headers)  # fmt: skip
        if request.url.path.endswith("/sign") and lost["n"] == 0:
            lost["n"] += 1
            raise httpx.ReadTimeout("ответ потерялся")  # банк уже подписал
        return httpx.Response(resp.status_code, content=resp.content, headers=resp.headers)

    http = httpx.Client(base_url="http://testserver", transport=httpx.MockTransport(transport))
    agent = BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=None)
    r = agent.handle("s", 2000000020, "Повтори последний платёж Гамме")
    assert r.kind == ResponseKind.CONFIRMATION_REQUIRED and r.draft
    first = agent.confirm("s", r.draft.draft_id, True)
    assert first.kind == ResponseKind.ERROR and "НЕ отправлен" in first.text
    second = agent.handle("s", 2000000020, "Подтверждаю")
    assert second.kind == ResponseKind.ANSWER and "Принят банком" in second.text
    balance = next(b for b in mb.BALANCES if b["accountNumber"].endswith("330020") and b["clientId"] == 2000000020)
    assert balance["balance"] == "13079.20"  # списано ровно один раз: 19830.00 − 6750.80

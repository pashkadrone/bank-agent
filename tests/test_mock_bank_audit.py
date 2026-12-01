"""B-08: аудит на стороне mock-банка (logs/audit.jsonl), сквозной X-Request-ID."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from contracts.audit import AuditEvent, EventType, read_events, write_event
from mock_bank import app as bank_app
from mock_bank.app import app

bank = TestClient(app, headers={"Authorization": "Bearer demo-token"})
CLIENT = 2000000020
DOCS = f"/api/v1/clients/{CLIENT}/documents"
ACCOUNT = "BY02BPSB30121962750139330010"
CREATE_BODY = {"docType": "PAYDOCBY", "serviceType": "MOBILE_CLIENT", "customerCreatorId": 30700047}


@pytest.fixture(autouse=True)
def audit_file(monkeypatch, tmp_path) -> Path:
    path = tmp_path / "audit.jsonl"
    monkeypatch.setenv("AUDIT_LOG", str(path))
    monkeypatch.setattr(bank_app, "FAULT_TIMEOUT_SECONDS", 0)
    bank_app.reset_state()
    yield path
    bank_app.reset_state()


def by_request(request_id: str) -> list[AuditEvent]:
    return [e for e in read_events() if e.request_id == request_id]


def test_full_cycle_is_audited_with_one_request_id(audit_file):
    h = {"X-Request-ID": "trace-1", "X-Client-Id": str(CLIENT)}
    doc_id = bank.post(DOCS, json=CREATE_BODY, headers=h).json()["id"]
    attrs = {
        "COMMON_COLUMNS_CUSTOMER_ACCOUNT": ACCOUNT,
        "COMMON_COLUMNS_AMOUNT": "250",
        "PAYMENT_PURPOSE": "x",
        "COMMON_COLUMNS_CONTRAGENT": "y",
        "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": "1",
        "COMMON_COLUMNS_CONTRAGENT_ACCOUNT": "BY02BPSB30121962750139330000",
    }
    patch = {"attributes": [{"enumName": k, "value": v} for k, v in attrs.items()]}
    bank.patch(f"{DOCS}/{doc_id}", json=patch, headers=h)
    sign = {"signerId": 1, "signType": "OTP_SMS", "signature": "000000"}
    assert bank.post(f"{DOCS}/{doc_id}/sign", json=sign, headers=h).status_code == 200

    for line in audit_file.read_text(encoding="utf-8").splitlines():
        json.loads(line)  # каждая строка — валидный JSON
    events = by_request("trace-1")
    assert [e.http_method for e in events] == ["POST", "PATCH", "POST"]
    assert all(e.actor == "mock_bank" and e.event == EventType.API_CALL and e.client_id == CLIENT for e in events)
    assert all(e.duration_ms is not None and e.duration_ms >= 0 for e in events)
    signed = events[-1]
    assert signed.path.endswith("/sign") and signed.document_id == doc_id and signed.amount == "250.00"


def test_401_is_logged_as_api_error():
    r = bank.get(DOCS, headers={"X-Request-ID": "trace-401", "Authorization": ""})
    assert r.status_code == 401
    (event,) = by_request("trace-401")
    assert event.event == EventType.API_ERROR and event.http_status == 401
    assert event.client_id == CLIENT  # X-Client-Id нет — берём id из пути


def test_client_id_header_wins_over_path():
    bank.get(DOCS, headers={"X-Request-ID": "trace-h", "X-Client-Id": "2000000021"})  # 403
    (event,) = by_request("trace-h")
    assert event.client_id == 2000000021 and event.http_status == 403


def test_missing_request_id_is_still_logged():
    bank.get(DOCS, headers={"Authorization": "Bearer demo-token"})
    events = read_events()
    assert len(events) == 1 and events[0].request_id is None and events[0].http_status == 400


def test_fault_gives_fault_injected_and_api_error():
    bank.post("/_admin/faults", json={"path_contains": "/documents", "status": 503})
    bank.get(DOCS, headers={"X-Request-ID": "trace-f"})
    kinds = [e.event for e in by_request("trace-f")]
    assert kinds == [EventType.FAULT_INJECTED, EventType.API_ERROR]


def test_admin_logged_health_not(audit_file):
    bank.get("/health")
    assert not audit_file.exists()
    bank.post("/_admin/reset")
    (event,) = read_events()
    assert event.event == EventType.API_CALL and event.path == "/_admin/reset" and event.client_id is None


def test_agent_and_bank_events_share_request_id():
    write_event(AuditEvent(event=EventType.API_CALL, actor="agent", request_id="trace-x", http_method="GET"))
    bank.get(DOCS, headers={"X-Request-ID": "trace-x"})
    assert [e.actor for e in by_request("trace-x")] == ["agent", "mock_bank"]


def test_audit_write_failure_does_not_break_request(monkeypatch):
    def broken(event):
        raise OSError("диск недоступен")

    monkeypatch.setattr(bank_app, "write_event", broken)
    assert bank.get(DOCS, headers={"X-Request-ID": "trace-e"}).status_code == 200

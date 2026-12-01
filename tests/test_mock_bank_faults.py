"""B-07: внедрение сбоев для демо (D-004) и /_admin/reset."""

import json

import pytest
from fastapi.testclient import TestClient

from mock_bank import app as bank_app
from mock_bank.app import app

bank = TestClient(app, headers={"Authorization": "Bearer demo-token", "X-Request-ID": "req-f"})
DOCS = "/api/v1/clients/2000000020/documents"
CREATE_BODY = {"docType": "PAYDOCBY", "serviceType": "MOBILE_CLIENT", "customerCreatorId": 30700047}


@pytest.fixture(autouse=True)
def clean_state(monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(bank_app, "FAULT_TIMEOUT_SECONDS", 0)
    bank_app.reset_state()
    yield
    bank_app.reset_state()


def add_fault(**spec):
    return bank.post("/_admin/faults", json=spec)


def test_error_fault_fires_once():
    r = add_fault(path_contains="/documents", status=500, times=1)
    assert r.status_code == 201 and r.json()["id"] == 1 and r.json()["mode"] == "error"
    first = bank.get(DOCS)
    assert first.status_code == 500
    assert set(first.json()) == {"timestamp", "status", "error", "message", "path"}
    assert first.headers["X-Request-ID"] == "req-f"
    assert bank.get(DOCS).status_code == 200


def test_method_filter():
    add_fault(path_contains="/documents", method="post", status=503)
    assert bank.get(DOCS).status_code == 200
    assert bank.post(DOCS, json=CREATE_BODY).status_code == 503
    assert bank.post(DOCS, json=CREATE_BODY).status_code == 201


def test_empty_mode_returns_empty_list():
    add_fault(path_contains="/documents", mode="empty")
    r = bank.get(DOCS)
    assert r.status_code == 200 and r.json() == []
    assert len(bank.get(DOCS).json()) == 8


def test_timeout_mode_returns_504():
    add_fault(path_contains="/documents", mode="timeout")
    r = bank.get(DOCS)
    assert r.status_code == 504 and r.json()["error"] == "Gateway Timeout"


def test_times_two_fires_twice_and_list_updates():
    add_fault(path_contains="/documents", times=2)
    assert bank.get("/_admin/faults").json()[0]["times"] == 2
    assert bank.get(DOCS).status_code == 500
    assert bank.get("/_admin/faults").json()[0]["times"] == 1
    assert bank.get(DOCS).status_code == 500
    assert bank.get("/_admin/faults").json() == []
    assert bank.get(DOCS).status_code == 200


def test_fault_does_not_hide_header_errors_or_other_paths():
    add_fault(path_contains="/documents")
    assert bank.get(DOCS, headers={"Authorization": ""}).status_code == 401
    assert bank.get("/health").status_code == 200
    assert bank.get("/api/v1/clients/2000000020").status_code == 200
    assert bank.get("/_admin/faults").status_code == 200
    assert bank.get(DOCS).status_code == 500


def test_bad_fault_body_is_400():
    for spec in ({"path_contains": "/x", "mode": "boom"}, {"path_contains": "/x", "times": 0}, {"status": 500}):
        r = add_fault(**spec)
        assert r.status_code == 400
        assert set(r.json()) == {"timestamp", "status", "error", "message", "path"}


def test_admin_needs_no_headers():
    plain = TestClient(app)
    assert plain.get("/_admin/faults").status_code == 200
    assert plain.post("/_admin/reset").json() == {"status": "ok"}


def test_reset_clears_faults_documents_and_balances():
    account = "BY02BPSB30121962750139330010"
    doc_id = bank.post(DOCS, json=CREATE_BODY).json()["id"]
    attrs = {
        "COMMON_COLUMNS_CUSTOMER_ACCOUNT": account,
        "COMMON_COLUMNS_AMOUNT": "100",
        "PAYMENT_PURPOSE": "x",
        "COMMON_COLUMNS_CONTRAGENT": "y",
        "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": "1",
        "COMMON_COLUMNS_CONTRAGENT_ACCOUNT": "BY02BPSB30121962750139330000",
    }
    bank.patch(f"{DOCS}/{doc_id}", json={"attributes": [{"enumName": k, "value": v} for k, v in attrs.items()]})
    sign = {"signerId": 1, "signType": "OTP_SMS", "signature": "000000"}
    assert bank.post(f"{DOCS}/{doc_id}/sign", json=sign).status_code == 200
    add_fault(path_contains="/balance", times=5)
    assert bank.post("/_admin/reset").status_code == 200
    assert bank.get("/_admin/faults").json() == []
    assert len(bank.get(DOCS).json()) == 8
    balance = bank.get(f"/api/v1/accounts/{account}/balance", headers={"X-Client-Id": "2000000020"})
    assert balance.json()["balance"] == "24950.00"


def test_fault_is_written_to_audit(tmp_path):
    add_fault(path_contains="/documents", status=502)
    bank.get(DOCS, headers={"X-Client-Id": "2000000020"})
    lines = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    event = next(e for e in map(json.loads, lines) if e["event"] == "fault_injected")
    assert event["event"] == "fault_injected" and event["actor"] == "mock_bank"
    assert event["request_id"] == "req-f" and event["client_id"] == 2000000020
    assert event["http_method"] == "GET" and event["http_status"] == 502
    assert event["details"] == {"mode": "error", "fault_id": 1}

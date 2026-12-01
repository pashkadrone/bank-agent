"""B-04: создание черновика POST /clients/{id}/documents, идемпотентность, изменяемое состояние."""

import pytest
from fastapi.testclient import TestClient

from mock_bank import app as bank_app
from mock_bank.app import app

bank = TestClient(app, headers={"Authorization": "Bearer demo-token", "X-Request-ID": "test"})
URL = "/api/v1/clients/2000000020/documents"
BODY = {"docType": "PAYDOCBY", "serviceType": "MOBILE_CLIENT", "customerCreatorId": 30700047}


@pytest.fixture(autouse=True)
def clean_state():
    bank_app.reset_state()
    yield
    bank_app.reset_state()


def count_docs() -> int:
    return len(bank.get(URL, params={"limit": 100}).json())


def test_create_returns_201_location_and_first_id():
    r = bank.post(URL, json=BODY)
    assert r.status_code == 201
    assert r.json() == {"id": 20099001}
    assert r.headers["Location"] == f"{URL}/20099001"
    assert bank.post(URL, json=BODY).json()["id"] == 20099002


def test_created_draft_is_visible_with_status_filter():
    doc_id = bank.post(URL, json=BODY).json()["id"]
    docs = bank.get(URL, params={"statusId": 17001}).json()
    assert [d["id"] for d in docs] == [doc_id]
    assert docs[0]["status"]["name"] == "Черновик"
    assert docs[0]["isFavorite"] is False
    date_attr = next(a for a in docs[0]["attributes"] if a["enumName"] == "COMMON_COLUMNS_DOC_DATE")
    assert date_attr["value"] == "24.11.2026"
    assert count_docs() == 9


def test_same_key_same_body_returns_same_id_without_new_doc():
    headers = {"X-Idempotency-Key": "key-1"}
    first = bank.post(URL, json=BODY, headers=headers)
    second = bank.post(URL, json=BODY, headers=headers)
    assert second.status_code == 201
    assert second.json() == first.json()
    assert count_docs() == 9


def test_same_key_other_body_is_409():
    headers = {"X-Idempotency-Key": "key-2"}
    bank.post(URL, json=BODY, headers=headers)
    r = bank.post(URL, json={**BODY, "serviceType": "INTERNET_CLIENT"}, headers=headers)
    assert r.status_code == 409
    assert set(r.json()) == {"timestamp", "status", "error", "message", "path"}
    assert count_docs() == 9


def test_bad_doc_type_and_service_type_are_400():
    assert bank.post(URL, json={**BODY, "docType": "XXX"}).status_code == 400
    assert bank.post(URL, json={**BODY, "serviceType": "FAX"}).status_code == 400
    assert count_docs() == 8


def test_bad_json_body_is_400():
    assert bank.post(URL, json={"docType": "PAYDOCBY"}).status_code == 400
    assert bank.post(URL, content="не json", headers={"Content-Type": "application/json"}).status_code == 400


def test_foreign_and_unknown_client():
    assert bank.post(URL, json=BODY, headers={"X-Client-Id": "2000000021"}).status_code == 403
    assert bank.post("/api/v1/clients/1/documents", json=BODY).status_code == 404


def test_reset_state_removes_created_documents():
    bank.post(URL, json=BODY, headers={"X-Idempotency-Key": "key-3"})
    bank_app.reset_state()
    assert count_docs() == 8
    assert bank.post(URL, json=BODY, headers={"X-Idempotency-Key": "key-3"}).json()["id"] == 20099001

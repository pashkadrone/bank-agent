"""B-06: подпись документа (D-005), списание с баланса, идемпотентность."""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from mock_bank import app as bank_app
from mock_bank.app import app

bank = TestClient(app, headers={"Authorization": "Bearer demo-token", "X-Request-ID": "test"})
CLIENT = 2000000020
URL = f"/api/v1/clients/{CLIENT}/documents"
ACCOUNT = "BY02BPSB30121962750139330010"  # у клиента 20 остаток 24950.00
CREATE_BODY = {"docType": "PAYDOCBY", "serviceType": "MOBILE_CLIENT", "customerCreatorId": 30700047}
SIGN_BODY = {"signerId": 30700047, "signType": "OTP_SMS", "signature": "000000"}
ERROR_FIELDS = {"timestamp", "status", "error", "message", "path"}


@pytest.fixture(autouse=True)
def clean_state():
    bank_app.reset_state()
    yield
    bank_app.reset_state()


def balance() -> Decimal:
    r = bank.get(f"/api/v1/accounts/{ACCOUNT}/balance", headers={"X-Client-Id": str(CLIENT)})
    return Decimal(r.json()["balance"])


def make_doc(amount: str = "1000.50", fill: bool = True) -> int:
    doc_id = bank.post(URL, json=CREATE_BODY).json()["id"]
    if fill:
        attrs = {
            "COMMON_COLUMNS_CUSTOMER_ACCOUNT": ACCOUNT,
            "COMMON_COLUMNS_AMOUNT": amount,
            "PAYMENT_PURPOSE": "Оплата",
            "COMMON_COLUMNS_CONTRAGENT": "ООО АСТРА",
            "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": "200000100",
            "COMMON_COLUMNS_CONTRAGENT_ACCOUNT": "BY02BPSB30121962750139330000",
        }
        body = {"attributes": [{"enumName": k, "value": v} for k, v in attrs.items()]}
        assert bank.patch(f"{URL}/{doc_id}", json=body).json()["status"]["id"] == 17010
    return doc_id


def sign(doc_id: int, body: dict | None = None, headers: dict | None = None):
    return bank.post(f"{URL}/{doc_id}/sign", json=body or SIGN_BODY, headers=headers)


def status_of(doc_id: int) -> int:
    return next(d["status"]["id"] for d in bank.get(URL, params={"limit": 100}).json() if d["id"] == doc_id)


def test_full_cycle_create_patch_sign():
    doc_id = make_doc("1000.50")
    r = sign(doc_id)
    assert r.status_code == 200
    doc = r.json()
    assert doc["status"]["id"] == 17020 and doc["status"]["name"] == "Принят банком"
    attrs = {a["enumName"]: a["value"] for a in doc["attributes"]}
    assert attrs["COMMON_COLUMNS_DOC_REFERENCE"] == f"IFT00000{doc_id}"
    assert attrs["COMMON_COLUMNS_DATE_RECEIVED"].startswith("24.11.2026 ")
    assert balance() == Decimal("24950.00") - Decimal("1000.50")


def test_second_sign_is_409_and_balance_unchanged():
    doc_id = make_doc()
    sign(doc_id)
    after_first = balance()
    r = sign(doc_id)
    assert r.status_code == 409 and set(r.json()) == ERROR_FIELDS
    assert balance() == after_first


def test_idempotent_repeat_returns_same_without_second_withdrawal():
    doc_id = make_doc()
    key = {"X-Idempotency-Key": "k1"}
    first = sign(doc_id, headers=key)
    after_first = balance()
    again = sign(doc_id, headers=key)
    assert again.status_code == 200 and again.json() == first.json()
    assert balance() == after_first
    other = {**SIGN_BODY, "signerId": 1}
    conflict = sign(doc_id, other, key)
    assert conflict.status_code == 409


def test_incomplete_draft_is_409():
    doc_id = make_doc(fill=False)
    r = sign(doc_id)
    assert r.status_code == 409
    assert status_of(doc_id) == 17001
    assert balance() == Decimal("24950.00")


def test_wrong_code_is_422_and_status_kept():
    doc_id = make_doc()
    r = sign(doc_id, {**SIGN_BODY, "signature": "123456"})
    assert r.status_code == 422
    assert status_of(doc_id) == 17010
    assert balance() == Decimal("24950.00")


def test_wrong_sign_type_is_422():
    doc_id = make_doc()
    assert sign(doc_id, {**SIGN_BODY, "signType": "GOS_ECP"}).status_code == 422
    assert status_of(doc_id) == 17010


def test_insufficient_funds_is_422_and_balance_unchanged():
    doc_id = make_doc("99999.00")
    r = sign(doc_id)
    assert r.status_code == 422
    assert "Недостаточно средств" in r.json()["message"]
    assert status_of(doc_id) == 17010
    assert balance() == Decimal("24950.00")


def test_executed_fixture_document_is_409():
    assert sign(20095192).status_code == 409


def test_unknown_document_404_and_foreign_client_403():
    assert sign(1).status_code == 404
    doc_id = make_doc()
    r = sign(doc_id, headers={"X-Client-Id": "2000000021"})
    assert r.status_code == 403
    assert status_of(doc_id) == 17010

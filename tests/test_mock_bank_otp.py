"""B-12 / D-011: SMS-код подтверждения платежа (заглушка): выдача, сверка, попытки, срок, аудит."""

import re
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from contracts.audit import log_path
from mock_bank import app as bank_app
from mock_bank.app import app

bank = TestClient(app, headers={"Authorization": "Bearer demo-token", "X-Request-ID": "test-otp"})
CLIENT = 2000000020
URL = f"/api/v1/clients/{CLIENT}/documents"
ACCOUNT = "BY02BPSB30121962750139330010"  # у клиента 20 остаток 24950.00
CREATE_BODY = {"docType": "PAYDOCBY", "serviceType": "MOBILE_CLIENT", "customerCreatorId": 30700047}
FULL_ATTRS = {
    "COMMON_COLUMNS_CUSTOMER_ACCOUNT": ACCOUNT,
    "COMMON_COLUMNS_AMOUNT": "1000.50",
    "PAYMENT_PURPOSE": "Оплата",
    "COMMON_COLUMNS_CONTRAGENT": "ООО АСТРА",
    "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": "200000100",
    "COMMON_COLUMNS_CONTRAGENT_ACCOUNT": "BY02BPSB30121962750139330000",
}


@pytest.fixture(autouse=True)
def clean_state(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    bank_app.reset_state()
    yield
    bank_app.reset_state()


def balance() -> Decimal:
    r = bank.get(f"/api/v1/accounts/{ACCOUNT}/balance", headers={"X-Client-Id": str(CLIENT)})
    return Decimal(r.json()["balance"])


def make_doc(ready: bool = True) -> int:
    doc_id = bank.post(URL, json=CREATE_BODY).json()["id"]
    if ready:
        body = {"attributes": [{"enumName": k, "value": v} for k, v in FULL_ATTRS.items()]}
        assert bank.patch(f"{URL}/{doc_id}", json=body).json()["status"]["id"] == 17010
    return doc_id


def otp(doc_id: int):
    return bank.post(f"{URL}/{doc_id}/otp")


def sign(doc_id: int, code: str):
    body = {"signerId": 30700047, "signType": "OTP_SMS", "signature": code}
    return bank.post(f"{URL}/{doc_id}/sign", json=body)


def wrong(code: str) -> str:
    return "999999" if code != "999999" else "111111"


def test_otp_then_sign_with_demo_code():
    doc_id = make_doc()
    r = otp(doc_id)
    assert r.status_code == 200
    data = r.json()
    assert re.fullmatch(r"\d{6}", data["demo_code"])
    assert data["expires_in"] == 120 and data["attempts_left"] == 3
    done = sign(doc_id, data["demo_code"])
    assert done.status_code == 200 and done.json()["status"]["id"] == 17020
    assert balance() == Decimal("24950.00") - Decimal("1000.50")


def test_phone_is_masked():
    assert otp(make_doc()).json()["phone_masked"] == "+375 33 ***-**-52"
    assert bank_app.mask_phone(None) == "+375 ** ***-**-**"
    assert bank_app.mask_phone("12") == "+375 ** ***-**-**"


def test_code_is_zero_padded_six_digits(monkeypatch):
    monkeypatch.setattr(bank_app.secrets, "randbelow", lambda n: 42)
    assert otp(make_doc()).json()["demo_code"] == "000042"


def test_wrong_code_decrements_attempts():
    doc_id = make_doc()
    code = otp(doc_id).json()["demo_code"]
    first = sign(doc_id, wrong(code))
    assert first.status_code == 422
    assert "осталось 2 попытки" in first.json()["message"]
    second = sign(doc_id, wrong(code))
    assert "осталось 1 попытка" in second.json()["message"]
    assert code not in first.json()["message"]
    assert sign(doc_id, code).status_code == 200  # верный код ещё работает


def test_three_wrong_then_correct_code_is_dead():
    doc_id = make_doc()
    code = otp(doc_id).json()["demo_code"]
    for _ in range(3):
        assert sign(doc_id, wrong(code)).status_code == 422
    r = sign(doc_id, code)
    assert r.status_code == 422 and "истёк" in r.json()["message"]
    assert code not in r.json()["message"]
    assert balance() == Decimal("24950.00")


def test_repeated_otp_invalidates_old_code(monkeypatch):
    codes = iter([111111, 222222])
    monkeypatch.setattr(bank_app.secrets, "randbelow", lambda n: next(codes))
    doc_id = make_doc()
    old = otp(doc_id).json()["demo_code"]
    new = otp(doc_id).json()
    assert (old, new["demo_code"]) == ("111111", "222222") and new["attempts_left"] == 3
    assert sign(doc_id, old).status_code == 422
    assert sign(doc_id, new["demo_code"]).status_code == 200


def test_repeated_otp_resets_attempts():
    doc_id = make_doc()
    code = otp(doc_id).json()["demo_code"]
    sign(doc_id, wrong(code))
    assert otp(doc_id).json()["attempts_left"] == 3


def test_expired_code(monkeypatch):
    monkeypatch.setattr(bank_app, "OTP_TTL_SECONDS", 0)
    doc_id = make_doc()
    code = otp(doc_id).json()["demo_code"]
    r = sign(doc_id, code)
    assert r.status_code == 422 and "истёк" in r.json()["message"]
    assert balance() == Decimal("24950.00")


def test_code_burns_after_success():
    doc_id = make_doc()
    code = otp(doc_id).json()["demo_code"]
    assert sign(doc_id, code).status_code == 200
    assert (CLIENT, doc_id) not in bank_app.OTP_CODES
    assert sign(doc_id, code).status_code == 409  # документ уже подписан


def test_code_kept_when_funds_are_insufficient():
    doc_id = make_doc()
    bank.patch(f"{URL}/{doc_id}", json={"attributes": [{"enumName": "COMMON_COLUMNS_AMOUNT", "value": "999999.00"}]})
    code = otp(doc_id).json()["demo_code"]
    r = sign(doc_id, code)
    assert r.status_code == 422 and "Недостаточно средств" in r.json()["message"]
    assert (CLIENT, doc_id) in bank_app.OTP_CODES


def test_idempotent_replay_after_otp_sign():
    doc_id = make_doc()
    code = otp(doc_id).json()["demo_code"]
    body = {"signerId": 30700047, "signType": "OTP_SMS", "signature": code}
    key = {"X-Idempotency-Key": "otp-1"}
    first = bank.post(f"{URL}/{doc_id}/sign", json=body, headers=key)
    again = bank.post(f"{URL}/{doc_id}/sign", json=body, headers=key)
    assert first.status_code == again.status_code == 200 and first.json() == again.json()
    assert balance() == Decimal("24950.00") - Decimal("1000.50")


def test_old_code_000000_works_without_otp():
    doc_id = make_doc()
    assert sign(doc_id, "000000").status_code == 200


def test_000000_rejected_when_otp_issued(monkeypatch):
    monkeypatch.setattr(bank_app.secrets, "randbelow", lambda n: 123456)
    doc_id = make_doc()
    otp(doc_id)
    assert sign(doc_id, "000000").status_code == 422


def test_draft_is_409():
    r = otp(make_doc(ready=False))
    assert r.status_code == 409 and r.json()["status"] == 409


def test_foreign_client_403_and_unknown_doc_404():
    doc_id = make_doc()
    assert bank.post(f"{URL}/{doc_id}/otp", headers={"X-Client-Id": "2000000021"}).status_code == 403
    assert otp(1).status_code == 404
    assert bank.post("/api/v1/clients/1/documents/1/otp").status_code == 404


def test_audit_has_no_code():
    doc_id = make_doc()
    code = otp(doc_id).json()["demo_code"]
    sign(doc_id, wrong(code))
    sign(doc_id, code)
    text = log_path().read_text(encoding="utf-8")
    assert "/otp" in text  # вызов записан
    assert code not in text


def test_after_three_wrong_000000_is_rejected():
    doc_id = make_doc()
    code = otp(doc_id).json()["demo_code"]
    for _ in range(3):
        sign(doc_id, wrong(code))
    r = sign(doc_id, "000000")
    assert r.status_code == 422 and "истёк" in r.json()["message"]
    assert balance() == Decimal("24950.00")


def test_after_expiry_000000_is_rejected_and_new_otp_revives(monkeypatch):
    doc_id = make_doc()
    monkeypatch.setattr(bank_app, "OTP_TTL_SECONDS", 0)
    otp(doc_id)
    for _ in range(2):  # и первая проверка, и повторная после удаления кода не должны пускать 000000
        r = sign(doc_id, "000000")
        assert r.status_code == 422 and "истёк" in r.json()["message"]
    assert balance() == Decimal("24950.00")
    monkeypatch.setattr(bank_app, "OTP_TTL_SECONDS", 120)
    code = otp(doc_id).json()["demo_code"]
    assert sign(doc_id, code).status_code == 200

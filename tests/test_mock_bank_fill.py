"""B-05: PATCH /clients/{id}/documents/{docId} — слияние реквизитов, валидация, статусы."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mock_bank import app as bank_app
from mock_bank.app import app

bank = TestClient(app, headers={"Authorization": "Bearer demo-token", "X-Request-ID": "test"})
URL = "/api/v1/clients/2000000020/documents"
CREATE_BODY = {"docType": "PAYDOCBY", "serviceType": "MOBILE_CLIENT", "customerCreatorId": 30700047}
OWN_ACCOUNT = "BY02BPSB30121962750139330010"  # счёт клиента 20
FOREIGN_ACCOUNT = "BY65BPSB30121926726139330221"  # счёт клиента 23
CONTRAGENT_ACCOUNT = "BY02BPSB30121962750139330000"
FULL = {
    "COMMON_COLUMNS_CUSTOMER_ACCOUNT": OWN_ACCOUNT,
    "COMMON_COLUMNS_AMOUNT": "5000.5",
    "PAYMENT_PURPOSE": "Оплата по договору",
    "COMMON_COLUMNS_CONTRAGENT": "ООО АСТРА",
    "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": "200000100",
    "COMMON_COLUMNS_CONTRAGENT_ACCOUNT": CONTRAGENT_ACCOUNT,
}


@pytest.fixture(autouse=True)
def clean_state():
    bank_app.reset_state()
    yield
    bank_app.reset_state()


@pytest.fixture
def draft() -> str:
    """URL свежесозданного черновика клиента 20."""
    return f"{URL}/{bank.post(URL, json=CREATE_BODY).json()['id']}"


def attrs(**values: str | None) -> dict:
    return {"attributes": [{"enumName": k, "value": v} for k, v in values.items()]}


def as_dict(doc: dict) -> dict:
    return {a["enumName"]: a["value"] for a in doc["attributes"]}


def test_partial_patch_keeps_draft_with_missing_list(draft):
    r = bank.patch(draft, json=attrs(PAYMENT_PURPOSE="Оплата"))
    assert r.status_code == 200
    doc = r.json()
    assert doc["status"]["id"] == 17001
    description = doc["status"]["businessDescription"]
    assert "COMMON_COLUMNS_AMOUNT" in description and "PAYMENT_PURPOSE" not in description
    assert as_dict(doc)["PAYMENT_PURPOSE"] == "Оплата"


def test_full_patch_makes_ready_to_sign(draft):
    doc = bank.patch(draft, json=attrs(**FULL)).json()
    assert doc["status"]["id"] == 17010
    assert doc["status"]["name"] == "Готов к подписанию"
    assert doc["status"]["businessDescription"] is None
    assert as_dict(doc)["COMMON_COLUMNS_AMOUNT"] == "5000.50"


def test_unp_is_filled_from_client(draft):
    doc = bank.patch(draft, json=attrs(PAYMENT_PURPOSE="x")).json()
    assert as_dict(doc)["COMMON_COLUMNS_CUSTOMER_UNP"] == "791006979"


def test_clearing_with_null_or_empty_returns_to_draft(draft):
    bank.patch(draft, json=attrs(**FULL))
    for empty in (None, ""):
        bank.patch(draft, json=attrs(**FULL))
        doc = bank.patch(draft, json=attrs(PAYMENT_PURPOSE=empty)).json()
        assert doc["status"]["id"] == 17001
        assert "PAYMENT_PURPOSE" not in as_dict(doc)


def test_merge_updates_in_place_and_is_favorite(draft):
    bank.patch(draft, json=attrs(PAYMENT_PURPOSE="a", PAYMENT_TYPE="1"))
    before = [a["enumName"] for a in bank.patch(draft, json=attrs(CHARGES_TYPE="1")).json()["attributes"]]
    body = {**attrs(PAYMENT_PURPOSE="b"), "isFavorite": True}
    doc = bank.patch(draft, json=body).json()
    assert [a["enumName"] for a in doc["attributes"]] == before
    assert as_dict(doc)["PAYMENT_PURPOSE"] == "b" and doc["isFavorite"] is True


@pytest.mark.parametrize("amount", ["-5", "0", "abc", "1.234", "NaN"])
def test_bad_amount_is_422(draft, amount):
    r = bank.patch(draft, json=attrs(COMMON_COLUMNS_AMOUNT=amount))
    assert r.status_code == 422
    assert set(r.json()) == {"timestamp", "status", "error", "message", "path"}


def test_bad_iban_is_422(draft):
    assert bank.patch(draft, json=attrs(COMMON_COLUMNS_CONTRAGENT_ACCOUNT="BY123")).status_code == 422
    assert bank.patch(draft, json=attrs(COMMON_COLUMNS_CUSTOMER_ACCOUNT="by123")).status_code == 422


def test_foreign_debit_account_is_422(draft):
    r = bank.patch(draft, json=attrs(COMMON_COLUMNS_CUSTOMER_ACCOUNT=FOREIGN_ACCOUNT))
    assert r.status_code == 422
    assert "не принадлежит" in r.json()["message"]


def test_invalid_patch_changes_nothing(draft):
    bank.patch(draft, json={"attributes": [{"enumName": "PAYMENT_PURPOSE", "value": "a"}]})
    bad = attrs(PAYMENT_PURPOSE="b", COMMON_COLUMNS_AMOUNT="-1")
    assert bank.patch(draft, json=bad).status_code == 422
    doc = next(d for d in bank.get(URL).json() if d["id"] == int(draft.rsplit("/", 1)[1]))
    assert as_dict(doc)["PAYMENT_PURPOSE"] == "a"


def test_executed_document_is_409():
    r = bank.patch(f"{URL}/20095192", json=attrs(PAYMENT_PURPOSE="x"))
    assert r.status_code == 409


def test_duplicate_enum_name_is_400(draft):
    item = {"enumName": "PAYMENT_PURPOSE", "value": "a"}
    body = {"attributes": [item, {**item, "value": "b"}]}
    assert bank.patch(draft, json=body).status_code == 400


def test_read_only_and_unknown_attrs_are_400(draft):
    assert bank.patch(draft, json=attrs(COMMON_COLUMNS_DOC_REFERENCE="X")).status_code == 400
    assert bank.patch(draft, json=attrs(COMMON_COLUMNS_CUSTOMER_UNP="1")).status_code == 400
    assert bank.patch(draft, json=attrs(NO_SUCH_ATTR="1")).status_code == 400


def test_unknown_or_foreign_document_is_404_and_foreign_client_403(draft):
    assert bank.patch(f"{URL}/1", json=attrs(PAYMENT_PURPOSE="x")).status_code == 404
    foreign_url = "/api/v1/clients/2000000021/documents/20095192"
    assert bank.patch(foreign_url, json=attrs(PAYMENT_PURPOSE="x")).status_code == 404
    assert bank.patch(draft, json=attrs(PAYMENT_PURPOSE="x"), headers={"X-Client-Id": "2000000021"}).status_code == 403
    assert bank.patch(draft, json={"attributes": "x"}).status_code == 400


def test_reset_keeps_initial_fixtures_untouched():
    bank_app.DOCUMENTS["2000000020"][0]["status"]["name"] = "изменено"
    bank_app.DOCUMENTS["2000000020"][0]["attributes"].clear()
    initial = json.loads(
        (Path(__file__).resolve().parent.parent / "data" / "fixtures" / "documents.json").read_text(encoding="utf-8")
    )
    synthetic = json.loads(
        (Path(__file__).resolve().parent.parent / "data" / "fixtures" / "synthetic_documents.json").read_text(
            encoding="utf-8"
        )
    )
    for client_id, docs in synthetic.items():  # B-18: к документам организаторов добавлены синтетические
        initial.setdefault(client_id, []).extend(docs)
    assert bank_app._DOCUMENTS_INITIAL == initial
    bank_app.reset_state()
    assert bank_app.DOCUMENTS == initial

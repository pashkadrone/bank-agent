"""B-10: коды ответов по всем эндпоинтам (сводная таблица — mock_bank/README.md)."""

import pytest
from fastapi.testclient import TestClient

from mock_bank import app as bank_app
from mock_bank.app import app

bank = TestClient(app)  # заголовки передаём явно
AUTH = {"Authorization": "Bearer demo-token", "X-Request-ID": "codes"}
CLIENT = "/api/v1/clients/2000000020"
ACCOUNT = "BY02BPSB30121962750139330010"
CREATE = {"docType": "PAYDOCBY", "serviceType": "MOBILE_CLIENT", "customerCreatorId": 30700047}
SIGN = {"signerId": 30700047, "signType": "OTP_SMS", "signature": "000000"}
ERROR_FIELDS = {"timestamp", "status", "error", "message", "path"}

# (метод, путь, тело) — все эндпоинты /api/v1
ENDPOINTS = {
    "get_client": ("GET", CLIENT, None),
    "get_counterparties": ("GET", f"{CLIENT}/counterparties", None),
    "get_balance": ("GET", f"/api/v1/accounts/{ACCOUNT}/balance", None),
    "get_documents": ("GET", f"{CLIENT}/documents", None),
    "post_documents": ("POST", f"{CLIENT}/documents", CREATE),
    "patch_document": ("PATCH", f"{CLIENT}/documents/20095192", {"attributes": []}),
    "post_sign": ("POST", f"{CLIENT}/documents/20095192/sign", SIGN),
}


@pytest.fixture(autouse=True)
def clean_state(monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    bank_app.reset_state()
    yield
    bank_app.reset_state()


def call(name: str, headers: dict | None = AUTH):
    method, path, body = ENDPOINTS[name]
    return bank.request(method, path, json=body, headers=headers)


@pytest.mark.parametrize("name", ENDPOINTS)
def test_400_without_request_id(name):
    r = call(name, {"Authorization": "Bearer demo-token"})
    assert r.status_code == 400 and set(r.json()) == ERROR_FIELDS


@pytest.mark.parametrize("name", ENDPOINTS)
def test_401_without_token(name):
    r = call(name, {"X-Request-ID": "codes"})
    assert r.status_code == 401 and set(r.json()) == ERROR_FIELDS


@pytest.mark.parametrize("name", ENDPOINTS)
@pytest.mark.parametrize("status", [500, 502, 504])
def test_injected_5xx(name, status):
    method, path, _ = ENDPOINTS[name]
    spec = {"path_contains": path, "method": method, "status": status}
    assert bank.post("/_admin/faults", json=spec).status_code == 201
    r = call(name)
    assert r.status_code == status and set(r.json()) == ERROR_FIELDS
    assert call(name).status_code != status  # сбой одноразовый


def test_client_200_400_403_404():
    assert bank.get(CLIENT, headers=AUTH).json()["id"] == 2000000020
    assert bank.get("/api/v1/clients/abc", headers=AUTH).status_code == 400
    assert bank.get(CLIENT, headers={**AUTH, "X-Client-Id": "2000000021"}).status_code == 403
    assert bank.get("/api/v1/clients/1", headers=AUTH).status_code == 404


def test_counterparties_200_400_403_404():
    assert len(bank.get(f"{CLIENT}/counterparties", headers=AUTH).json()) == 4  # + ООО Дельта (B-18)
    assert bank.get("/api/v1/clients/abc/counterparties", headers=AUTH).status_code == 400
    r = bank.get(f"{CLIENT}/counterparties", headers={**AUTH, "X-Client-Id": "2000000021"})
    assert r.status_code == 403
    assert bank.get("/api/v1/clients/1/counterparties", headers=AUTH).status_code == 404


def test_sign_400_on_broken_body():
    r = bank.post(f"{CLIENT}/documents/20095192/sign", json={"signType": "OTP_SMS"}, headers=AUTH)
    assert r.status_code == 400 and set(r.json()) == ERROR_FIELDS


def test_patch_400_on_broken_body():
    r = bank.patch(f"{CLIENT}/documents/20095192", json={"attributes": "x"}, headers=AUTH)
    assert r.status_code == 400

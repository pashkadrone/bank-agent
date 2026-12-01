"""B-01: заголовки, авторизация (D-003), единый формат ошибок, 403 по X-Client-Id."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from mock_bank.app import app

bank = TestClient(app)
FIXTURES = Path(__file__).resolve().parent.parent / "data" / "fixtures"
ACCOUNT = "BY02BPSB30121962750139330011"  # есть и у клиента 2000000021, и у 2000000022
AUTH = {"Authorization": "Bearer demo-token", "X-Request-ID": "req-1"}
ERROR_FIELDS = {"timestamp", "status", "error", "message", "path"}
CLIENT_20_URL = "/api/v1/clients/2000000020"


def headers(client_id: int | str | None = None) -> dict[str, str]:
    result = dict(AUTH)
    if client_id is not None:
        result["X-Client-Id"] = str(client_id)
    return result


def test_health_without_headers():
    assert bank.get("/health").status_code == 200


def test_missing_request_id_is_400():
    r = bank.get(CLIENT_20_URL, headers={"Authorization": "Bearer demo-token"})
    assert r.status_code == 400
    assert set(r.json()) == ERROR_FIELDS


def test_missing_token_is_401():
    r = bank.get(CLIENT_20_URL, headers={"X-Request-ID": "req-1"})
    assert r.status_code == 401
    assert set(r.json()) == ERROR_FIELDS
    assert r.headers["X-Request-ID"] == "req-1"


def test_empty_bearer_is_401():
    r = bank.get(CLIENT_20_URL, headers={"X-Request-ID": "req-1", "Authorization": "Bearer "})
    assert r.status_code == 401


def test_non_bearer_scheme_is_401():
    r = bank.get(CLIENT_20_URL, headers={"X-Request-ID": "req-1", "Authorization": "Basic abc"})
    assert r.status_code == 401


def test_request_id_echoed():
    r = bank.get(CLIENT_20_URL, headers=headers())
    assert r.status_code == 200
    assert r.headers["X-Request-ID"] == "req-1"
    assert bank.get("/health", headers={"X-Request-ID": "h-1"}).headers["X-Request-ID"] == "h-1"


def test_non_integer_client_id_header_is_400():
    r = bank.get(CLIENT_20_URL, headers=headers("abc"))
    assert r.status_code == 400
    assert set(r.json()) == ERROR_FIELDS


def test_non_numeric_path_is_400_api_error():
    r = bank.get("/api/v1/clients/abc", headers=headers())
    assert r.status_code == 400
    body = r.json()
    assert set(body) == ERROR_FIELDS
    assert body["status"] == 400 and body["path"] == "/api/v1/clients/abc"


def test_unknown_route_is_api_error_404():
    r = bank.get("/api/v1/nothing", headers=headers())
    assert r.status_code == 404
    assert set(r.json()) == ERROR_FIELDS


def test_method_not_allowed_is_api_error_405():
    r = bank.delete(CLIENT_20_URL, headers=headers())
    assert r.status_code == 405
    assert set(r.json()) == ERROR_FIELDS


def test_balance_depends_on_client_id():
    r = bank.get(f"/api/v1/accounts/{ACCOUNT}/balance", headers=headers(2000000022))
    assert r.status_code == 200 and r.json()["balance"] == "18.00"
    r = bank.get(f"/api/v1/accounts/{ACCOUNT}/balance", headers=headers(2000000021))
    assert r.status_code == 200 and r.json()["balance"] == "36750.00"


def test_balance_without_client_id_returns_first_row():
    r = bank.get(f"/api/v1/accounts/{ACCOUNT}/balance", headers=headers())
    assert r.status_code == 200 and r.json()["balance"] == "36750.00"


def test_foreign_account_is_403():
    r = bank.get(f"/api/v1/accounts/{ACCOUNT}/balance", headers=headers(2000000020))
    assert r.status_code == 403
    assert set(r.json()) == ERROR_FIELDS


def test_client_20_cannot_read_account_of_client_31():
    balances = json.loads((FIXTURES / "balances.json").read_text(encoding="utf-8"))
    account_31 = next(b["accountNumber"] for b in balances if b["clientId"] == 2000000031)
    r = bank.get(f"/api/v1/accounts/{account_31}/balance", headers=headers(2000000020))
    assert r.status_code == 403


def test_unknown_account_is_404():
    r = bank.get("/api/v1/accounts/BY00BPSB00000000000000000000/balance", headers=headers(2000000020))
    assert r.status_code == 404


def test_foreign_client_resources_are_403():
    for suffix in ("", "/documents", "/counterparties"):
        r = bank.get(f"/api/v1/clients/2000000021{suffix}", headers=headers(2000000020))
        assert r.status_code == 403, suffix
    assert bank.get(f"{CLIENT_20_URL}/documents", headers=headers(2000000020)).status_code == 200


def test_unknown_client_is_404_not_403():
    assert bank.get("/api/v1/clients/1", headers=headers(2000000020)).status_code == 404

"""B-03: баланс счёта — формат IBAN, 404/403, строковый остаток, сброс состояния."""

from fastapi.testclient import TestClient

from mock_bank import app as bank_app
from mock_bank.app import app

bank = TestClient(app, headers={"Authorization": "Bearer demo-token", "X-Request-ID": "test"})
ERROR_FIELDS = {"timestamp", "status", "error", "message", "path"}
ACCOUNT_20 = "BY02BPSB30121962750139330010"


def balance(account: str, client_id: int | None = None):
    headers = {"X-Client-Id": str(client_id)} if client_id else {}
    return bank.get(f"/api/v1/accounts/{account}/balance", headers=headers)


def test_valid_account_returns_string_balance():
    r = balance(ACCOUNT_20, 2000000020)
    assert r.status_code == 200
    assert r.json()["balance"] == "24950.00"
    assert r.json()["currency"]["alphaCode"] == "BYN"


def test_short_iban_is_400():
    r = balance("BY123")
    assert r.status_code == 400
    assert set(r.json()) == ERROR_FIELDS


def test_lowercase_and_wrong_length_are_400():
    assert balance(ACCOUNT_20.lower()).status_code == 400
    assert balance(ACCOUNT_20 + "0").status_code == 400
    assert balance(ACCOUNT_20[:-1]).status_code == 400
    assert balance("XX" + ACCOUNT_20[2:]).status_code == 400
    assert balance("BYAA" + ACCOUNT_20[4:]).status_code == 400


def test_valid_mask_unknown_account_is_404():
    assert balance("BY00BPSB00000000000000000000").status_code == 404


def test_foreign_account_is_403():
    assert balance(ACCOUNT_20, 2000000021).status_code == 403


def test_reset_state_restores_balances():
    row = next(b for b in bank_app.BALANCES if b["accountNumber"] == ACCOUNT_20 and b["clientId"] == 2000000020)
    row["balance"] = "1.00"
    assert balance(ACCOUNT_20, 2000000020).json()["balance"] == "1.00"
    bank_app.reset_state()
    assert balance(ACCOUNT_20, 2000000020).json()["balance"] == "24950.00"

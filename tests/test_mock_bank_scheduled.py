"""B-14: GET /clients/{id}/scheduled-payments (D-012) — фильтры, сортировка, доступ."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from mock_bank import app as app_module
from mock_bank.app import app

AUTH = {"Authorization": "Bearer demo-token", "X-Request-ID": "test"}
bank = TestClient(app, headers=AUTH)
FIXTURES = Path(__file__).resolve().parent.parent / "data" / "fixtures"
URL = "/api/v1/clients/2000000020/scheduled-payments"
FIELDS = {"id", "counterparty", "unp", "amount", "currency", "due_date", "purpose", "recurrence", "source"}


def fixture_records(client_id: str) -> list[dict]:
    return json.loads((FIXTURES / "scheduled_payments.json").read_text(encoding="utf-8"))[client_id]


def ids(params: dict | None = None) -> list[str]:
    r = bank.get(URL, params=params)
    assert r.status_code == 200
    return [p["id"] for p in r.json()]


def test_client_20_sorted_and_copies():
    r = bank.get(URL)
    assert r.status_code == 200
    rows = r.json()
    assert [p["id"] for p in rows] == ["SP-001", "SP-002", "SP-003"]
    assert [p["due_date"] for p in rows] == sorted(p["due_date"] for p in rows)
    assert all(set(p) == FIELDS and p["source"] == "synthetic" and p["currency"] == "BYN" for p in rows)
    assert rows[0]["amount"] == "2500.00" and rows[0]["unp"] == "200000101"
    assert r.headers["X-Request-ID"] == "test"
    # вызывающий не должен менять фикстуры: правим результат внутри приложения и читаем снова
    rows[0]["amount"] = "1.00"
    assert bank.get(URL).json()[0]["amount"] == "2500.00"
    assert app_module.SCHEDULED["2000000020"][0]["amount"] == "2500.00"


def test_date_filter_is_inclusive_and_excludes_december():
    assert ids({"dateFrom": "2026-11-28", "dateTo": "2026-11-30"}) == ["SP-001", "SP-002"]
    assert ids({"dateTo": "2026-11-30"}) == ["SP-001", "SP-002"]
    assert ids({"dateFrom": "2026-11-29"}) == ["SP-002", "SP-003"]
    assert ids({"dateFrom": "2026-12-15", "dateTo": "2026-12-15"}) == ["SP-003"]
    assert ids({"dateFrom": "2026-12-16"}) == []


def test_bad_dates_are_400():
    for params in ({"dateFrom": "28.11.2026"}, {"dateTo": "вчера"}, {"dateFrom": "2026-12-01", "dateTo": "2026-11-01"}):
        r = bank.get(URL, params=params)
        assert r.status_code == 400, params
        assert {"timestamp", "status", "error", "message", "path"} <= set(r.json())


def test_foreign_client_is_403():
    r = bank.get(URL, headers={"X-Client-Id": "2000000032"})
    assert r.status_code == 403
    assert bank.get(URL, headers={"X-Client-Id": "2000000020"}).status_code == 200


def test_unknown_client_is_404():
    assert bank.get("/api/v1/clients/1/scheduled-payments").status_code == 404


def test_client_without_plans_is_empty():
    r = bank.get("/api/v1/clients/2000000021/scheduled-payments")
    assert r.status_code == 200 and r.json() == []


def test_other_clients_have_their_own_plans():
    assert bank.get("/api/v1/clients/2000000032/scheduled-payments").json() == fixture_records("2000000032")
    assert bank.get("/api/v1/clients/2000000033/scheduled-payments").json() == fixture_records("2000000033")


def test_missing_headers():
    anon = TestClient(app)
    assert anon.get(URL, headers={"X-Request-ID": "t"}).status_code == 401
    assert anon.get(URL, headers={"Authorization": "Bearer x"}).status_code == 400

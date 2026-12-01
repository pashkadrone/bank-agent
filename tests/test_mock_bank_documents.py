"""B-02: фильтры, сортировка и пагинация GET /clients/{id}/documents."""

import json
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from mock_bank.app import app

bank = TestClient(app, headers={"Authorization": "Bearer demo-token", "X-Request-ID": "test"})
FIXTURES = Path(__file__).resolve().parent.parent / "data" / "fixtures"
URL = "/api/v1/clients/2000000020/documents"
ERROR_FIELDS = {"timestamp", "status", "error", "message", "path"}


def _date(doc: dict) -> datetime:
    value = next(a["value"] for a in doc["attributes"] if a["enumName"] == "COMMON_COLUMNS_DOC_DATE")
    return datetime.strptime(value, "%d.%m.%Y")


def fixture_docs() -> list[dict]:
    docs = json.loads((FIXTURES / "documents.json").read_text(encoding="utf-8"))["2000000020"]
    docs += json.loads((FIXTURES / "synthetic_documents.json").read_text(encoding="utf-8"))["2000000020"]  # B-18
    return sorted(docs, key=lambda d: (_date(d), d["id"]), reverse=True)


def ids(params: dict | None = None) -> list[int]:
    r = bank.get(URL, params=params)
    assert r.status_code == 200
    return [d["id"] for d in r.json()]


def test_no_filters_returns_all_newest_first():
    assert ids() == [d["id"] for d in fixture_docs()]
    assert len(ids()) == 8


def test_date_from():
    expected = [d["id"] for d in fixture_docs() if _date(d) >= datetime(2026, 11, 17)]
    assert len(expected) == 2
    assert ids({"dateFrom": "2026-11-17"}) == expected


def test_date_to_inclusive():
    assert ids({"dateFrom": "2026-11-12", "dateTo": "2026-11-13"}) == [20095194, 20095193]


def test_is_favorite():
    expected = [d["id"] for d in fixture_docs() if d["isFavorite"]]
    assert len(expected) == 2
    assert ids({"isFavorite": "true"}) == expected
    assert len(ids({"isFavorite": "false"})) == 6


def test_limit_offset():
    expected = [d["id"] for d in fixture_docs()][2:4]
    assert ids({"limit": 2, "offset": 2}) == expected


def test_offset_beyond_end_is_empty():
    assert ids({"offset": 100}) == []


def test_doc_type_and_status():
    assert len(ids({"docType": "PAYDOCBY"})) == 8
    assert ids({"docType": "XXX"}) == []
    assert len(ids({"statusId": 17041})) == 8
    assert ids({"statusId": 17001}) == []


def test_empty_period_is_empty_list():
    assert ids({"dateFrom": "2026-09-01", "dateTo": "2026-09-30"}) == []  # октябрь занят синтетикой (B-18)


def assert_bad_request(params: dict) -> None:
    r = bank.get(URL, params=params)
    assert r.status_code == 400, params
    assert set(r.json()) == ERROR_FIELDS


def test_bad_dates_are_400():
    assert_bad_request({"dateFrom": "2026-13-01"})
    assert_bad_request({"dateTo": "01.11.2026"})
    assert_bad_request({"dateFrom": "2026-11-20", "dateTo": "2026-11-01"})


def test_bad_pagination_is_400():
    for params in ({"limit": 101}, {"limit": 0}, {"offset": -1}, {"limit": "abc"}, {"statusId": "abc"}):
        assert_bad_request(params)


def test_limit_100_allowed():
    assert bank.get(URL, params={"limit": 100}).status_code == 200


def test_access_check_kept():
    r = bank.get(URL, headers={"X-Client-Id": "2000000021"})
    assert r.status_code == 403
    assert bank.get("/api/v1/clients/1/documents").status_code == 404

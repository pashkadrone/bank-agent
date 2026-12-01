"""Собирает data/fixtures/*.json из сырых текстов data/raw/*.txt (выгрузка из docx организаторов).

Запуск: uv run python scripts/build_fixtures.py
Скрипт идемпотентный: можно запускать сколько угодно раз.

Известные проблемы исходных данных, которые здесь чинятся:
- в clients.txt встречается `"id": NULL` (невалидный JSON) -> null;
- в balances.txt остатки целыми числами без валюты -> строка "24950.00" и валюта BYN/933;
- документы и контрагенты разложены по clientId.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "fixtures"

BYN = {"code": "933", "alphaCode": "BYN"}


def _json_tail(text: str) -> object:
    """Берёт JSON начиная с первой { и чинит NULL."""
    start = text.index("{")
    body = re.sub(r"\bNULL\b", "null", text[start:])
    return json.loads(body)


def build_clients() -> list[dict]:
    data = _json_tail((RAW / "clients.txt").read_text(encoding="utf-8"))
    return data["clients"]


def build_counterparties() -> dict[str, list[dict]]:
    text = (RAW / "counterparties.txt").read_text(encoding="utf-8")
    head, _ = text.split("Список контрагентов", 1)
    pairs = re.findall(r"(\d{10})\s*\n\s*(CP-\d{3})", head)
    # В исходнике есть дубли id (CP-007 и CP-010 встречаются дважды с разными счетами),
    # а CP-008 и CP-011 отсутствуют. Ничего не "чиним": берём все записи как есть —
    # это готовые кейсы неоднозначности для агента (см. docs/data-issues.md).
    by_id: dict[str, list[dict]] = {}
    for cp in _json_tail(text)["counterparties"]:
        by_id.setdefault(cp["counterparty_id"], []).append(cp)
    result: dict[str, list[dict]] = {}
    for client_id, cp_id in pairs:
        records = by_id.get(cp_id)
        if not records:
            print(f"  ! {cp_id} (клиент {client_id}) нет в справочнике — пропущен")
            continue
        result.setdefault(client_id, []).extend(records)
    return result


def build_balances() -> list[dict]:
    text = (RAW / "balances.txt").read_text(encoding="utf-8")
    rows = re.findall(r"(\d{10})\s*\n\s*(BY\w{26})\s*\n\s*(\d+(?:[.,]\d+)?)", text)
    return [
        {
            "accountNumber": acc,
            "clientId": int(cid),
            "currency": BYN,
            "balance": f"{float(bal.replace(',', '.')):.2f}",
        }
        for cid, acc, bal in rows
    ]


def build_documents() -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}
    for f in sorted(RAW.glob("documents_*.txt")):
        client_id = f.stem.split("_")[1]
        result[client_id] = _json_tail(f.read_text(encoding="utf-8"))["documents"]
    return result


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    outputs = {
        "clients.json": build_clients(),
        "counterparties.json": build_counterparties(),
        "balances.json": build_balances(),
        "documents.json": build_documents(),
    }
    for name, payload in outputs.items():
        (OUT / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        size = len(payload)
        print(f"{name}: {size} записей")


if __name__ == "__main__":
    main()

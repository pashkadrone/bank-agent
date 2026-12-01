#!/usr/bin/env bash
# Поднимает всё: mock-банк :8000, API агента :8001, веб-интерфейс :5173. Ctrl+C останавливает всё.
set -e
cd "$(dirname "$0")/.."
trap 'kill 0' EXIT
uv run uvicorn mock_bank.app:app --port 8000 &
uv run uvicorn agent.server:app --port 8001 --reload --reload-dir agent --reload-dir contracts &
(cd web && npm run dev) &
wait

# Команды запускаются из корня репозитория. Без make (Windows) — см. README.
.PHONY: setup fixtures bank agent web dev check check-py check-web types llm reset-log

setup:            ## поставить зависимости Python и фронта
	uv sync
	cd web && npm install

fixtures:         ## пересобрать data/fixtures из data/raw
	uv run python scripts/build_fixtures.py

bank:             ## mock-банк: http://localhost:8000/docs
	uv run uvicorn mock_bank.app:app --reload --port 8000

agent:            ## API агента: http://localhost:8001/docs  (AGENT=real — настоящий агент, иначе заглушка)
	uv run uvicorn agent.server:app --reload --port 8001

web:              ## веб-интерфейс: http://localhost:5173
	cd web && npm run dev

dev:              ## всё сразу: банк + агент + интерфейс (Ctrl+C останавливает всё)
	./scripts/dev.sh

check: check-py check-web   ## ВСЁ: линтеры, тесты, сборка фронта. Пушить только при зелёном!

check-py:
	uv run ruff check . --fix
	uv run ruff format .
	uv run pytest -q

check-web:
	cd web && npm run lint && npm run build

types:            ## TypeScript-типы из API агента (агент должен быть запущен: make agent)
	cd web && npm run gen:types

llm:              ## скачать локальную модель
	ollama pull qwen2.5:7b-instruct

reset-log:
	rm -f logs/audit.jsonl

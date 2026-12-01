# AI-агент для бизнес-банка ИП

Прототип для хакатона. Предприниматель пишет в чат на естественном языке, а агент сам ходит в банковское API (симуляция),
находит платежи, готовит черновик платежа, **ждёт явного подтверждения** перед отправкой, считает прогноз
«хватит ли денег» и объясняет каждый свой шаг: что факт, что допущение, чего не хватило.

Все данные синтетические. LLM работает локально (Ollama), данные никуда не уходят.

## Быстрый старт

Нужны: [git](https://git-scm.com), [uv](https://docs.astral.sh/uv/getting-started/installation/), [Node.js 20+](https://nodejs.org), [Ollama](https://ollama.com) (только для настоящего агента).

```bash
git clone <url-репозитория> && cd bank-agent
git checkout <твоя-ветка>      # lead / backend / frontend
make setup                     # зависимости
make check                     # линтер и тесты, должно быть зелёным
make dev                       # банк :8000 + агент :8001 + интерфейс http://localhost:5173 (с заглушкой агента)
```

Настоящий агент (с LLM):
```bash
make llm                       # один раз: скачать qwen2.5:7b-instruct
AGENT=real make dev
```

Без `make` (Windows), в трёх терминалах: `uv run uvicorn mock_bank.app:app --port 8000`, `uv run uvicorn agent.server:app --port 8001`, `cd web && npm run dev`. Тесты: `uv run pytest`.

## Устройство

```
web/ (React) ──/api──▶ agent/server.py → agent/ (LLM + логика) ──HTTP──▶ mock_bank/ (FastAPI)
                                   └──────────── logs/audit.jsonl ◀─────────┘
contracts/ — общие модели: банк API, ответ агента, аудит
```

| Папка | Что внутри | Владелец |
|---|---|---|
| `contracts/` | Pydantic-модели: API банка, `AgentResponse` / `TraceStep`, аудит | lead |
| `agent/` | Разбор запроса, цепочки, подтверждение, объяснения; `server.py` — HTTP API для фронта | lead (`forecast.py` — backend) |
| `mock_bank/` | Имитация API банка по спецификациям, внедрение сбоев | backend |
| `web/` | React: веб-макет приложения «СберБизнес» (образцы в `docs/design/`) + AI-помощник | frontend |
| `data/raw` → `data/fixtures` | Данные организаторов → нормализованный JSON (`make fixtures`) | — |
| `docs/spec/` | ТЗ и спецификации API (из docx организаторов) | — |
| `docs/tasks/` | ТЗ на каждого участника с проверками | lead |
| `handoff/` | Состояние работы каждого — передача контекста между сессиями нейросетей | каждый свой |

## Команда и процесс

| Роль | Ветка | Инструмент | ТЗ |
|---|---|---|---|
| lead — ядро агента, интеграция | `lead` | Claude Code | [docs/tasks/lead.md](docs/tasks/lead.md) |
| backend — mock-банк, сбои, аудит, прогноз | `backend` | ChatGPT Codex | [docs/tasks/backend.md](docs/tasks/backend.md) |
| frontend — интерфейс, тестирование, демо | `frontend` | Claude Code | [docs/tasks/frontend.md](docs/tasks/frontend.md) |

- План по часам: [docs/PLAN.md](docs/PLAN.md)
- Правила для нейросетей: [AGENTS.md](AGENTS.md) (`CLAUDE.md` подключает его же)
- Решения: [docs/decisions.md](docs/decisions.md) · Проблемы данных: [docs/data-issues.md](docs/data-issues.md)
- Демо-сценарии: [docs/demo-scenarios.md](docs/demo-scenarios.md)

Работаем каждый в своей ветке и пушим только при зелёном `make check`. На синках lead сливает ветки в `main`, а все
подтягивают `main` к себе (`git merge main`).

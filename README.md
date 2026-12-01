# AI-агент для бизнес-банка ИП

Прототип для хакатона. Предприниматель пишет в чат на естественном языке, а агент сам ходит в банковское API (симуляция),
находит платежи, готовит черновик платежа, **ждёт явного подтверждения** перед отправкой, считает прогноз
«хватит ли денег» и объясняет каждый свой шаг: что факт, что допущение, чего не хватило.

Все данные синтетические. LLM работает локально (Ollama), данные никуда не уходят.

## Быстрый старт

Нужны (Windows и macOS): [git](https://git-scm.com), [uv](https://docs.astral.sh/uv/getting-started/installation/), [Node.js 20+](https://nodejs.org), [Ollama](https://ollama.com) (только для настоящего агента).

```bash
git clone <url-репозитория> && cd bank-agent
git checkout <твоя-ветка>      # lead / backend / frontend
uv run tasks.py setup                     # зависимости
uv run tasks.py check                     # линтер и тесты, должно быть зелёным
uv run tasks.py dev                       # банк :8000 + агент :8001 + интерфейс http://localhost:5173 (с заглушкой агента)
```

Настоящий агент (с LLM):
```bash
uv run tasks.py llm                       # один раз: скачать модель из LLM_MODEL (.env)
uv run tasks.py dev --real
```

Все команды одинаковые на Windows (PowerShell) и macOS — это `tasks.py`. Список: `uv run tasks.py help`.
Настройки — в `.env` (скопируй `.env.example`). Если ноутбук слабый для LLM, в `.env` можно указать Ollama на маке лидера (`LLM_BASE_URL`).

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
| `data/raw` → `data/fixtures` | Данные организаторов → нормализованный JSON (`uv run tasks.py fixtures`) | — |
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

Работаем каждый в своей ветке и пушим только при зелёном `uv run tasks.py check`. На синках lead сливает ветки в `main`, а все
подтягивают `main` к себе (`git merge main`).

# AI-агент для бизнес-банка ИП

Прототип для хакатона. Предприниматель пишет (или говорит) в чат, а агент ходит в API банка (симуляция): ищет платежи,
повторяет их через черновик с подтверждением и SMS-кодом, считает прогноз «хватит ли денег», отвечает на вопросы о банке
и объясняет каждое решение (факт, допущение, пробел, источник). Данные синтетические, LLM только локальная (Ollama).

Для жюри: [JURY.md](JURY.md).

## Архитектура

```
web/ (React + Vite, :5173) ──/api──▶ agent/server.py (FastAPI, :8001) ──▶ agent/ (правила + LLM)
                                              │                                │ HTTP
                                              │                                ▼
                                              │                     mock_bank/ (FastAPI, :8000)
                                              ├──▶ Ollama (модель eriktonon/qwen3.8-uncensored, :11434)
                                              ├──▶ faster-whisper (голосовой ввод)
                                              └──▶ logs/audit.jsonl (журнал аудита)
```

## Требования

- Python 3.12 (uv поставит сам), [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Node.js 20+
- [Ollama](https://ollama.com/download) (только для запуска с `--real`)
- git

Команды одинаковые на Windows и macOS: `uv run tasks.py <команда>`. Список команд: `uv run tasks.py help`.

## Установка

```bash
git clone https://github.com/pashkadrone/bank-agent
cd bank-agent
```

Зависимости Python и фронта:

```bash
uv run tasks.py setup
```

Локальная модель (нужен запущенный Ollama, ~6,5 ГБ):

```bash
uv run tasks.py llm
```

Модель распознавания речи (~0,5 ГБ, один раз; не запускай одновременно с первым `dev`):

```bash
uv run tasks.py whisper
```

Настройки: скопируй `.env.example` в `.env` (в git не попадает, `tasks.py` его читает сам).

## Запуск

Банк :8000 + агент :8001 + интерфейс http://localhost:5173, агент-заглушка без LLM:

```bash
uv run tasks.py dev
```

С настоящим агентом (LLM + Whisper):

```bash
uv run tasks.py dev --real
```

То же, но интерфейс доступен по сети через https (нужен для микрофона на телефоне; адрес `https://<IP компьютера>:5173`,
предупреждение о самоподписанном сертификате: «Дополнительно» → «Перейти»):

```bash
uv run tasks.py dev --real --lan
```

Готовность агента: http://127.0.0.1:8001/api/health (`"llm":"ready"`, `"whisper":"ready"`). Первый ответ модели после
загрузки может занять около 20 с. Остановить: Ctrl+C. Если порты заняты старым запуском, `dev` сообщит об этом.

Включить SMS-код перед подписью (как в демо):

```bash
OTP_ENABLED=1 uv run tasks.py dev --real
```

### Переменные окружения

Задаются в `.env` или в окружении (проверено по коду).

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `AGENT` | `fake` | `real` = настоящий агент (то же, что `--real`) |
| `AGENT_LLM` | пусто | `off` — настоящий агент без LLM, только правила |
| `LLM_MODEL` | `eriktonon/qwen3.8-uncensored` | модель Ollama (её же скачивает `tasks.py llm`) |
| `LLM_BASE_URL` | `http://127.0.0.1:11434/v1` | адрес Ollama (можно другой компьютер в сети) |
| `LLM_TIMEOUT` | `8` | таймаут запроса к LLM, секунды (у консультанта свой, 40 с) |
| `OTP_ENABLED` | `0` | `1` — SMS-код перед подписью |
| `WHISPER_MODEL` | `small` | модель Whisper (`base`, `small`, `large-v3-turbo`) |
| `WHISPER_DEVICE` | `auto` | `cpu` — не использовать видеочип |
| `WHISPER_PRELOAD` | `1` | `0` — не грузить Whisper при старте |
| `DEMO_TODAY` | `2026-11-24` | «сегодня» для прогноза и банка |
| `BANK_URL` | `http://127.0.0.1:8000` | адрес mock-банка для агента |
| `AUDIT_LOG` | `logs/audit.jsonl` | файл журнала аудита |
| `MOCK_FAULT_TIMEOUT` | `10` | длительность имитации тайм-аута банка, секунды |
| `AGENT_URL` | `http://127.0.0.1:8001` | для `demo-check` |

## Проверки

Линтер, тесты Python, линтер и сборка фронта (перед пушем должно быть зелёным; при `OTP_ENABLED=1` в `.env` тесты
ждут `0`, поставь его на время проверки):

```bash
uv run tasks.py check
```

Прогон демо-сценариев S1–S15 по HTTP (сначала `dev --real` в другом окне):

```bash
uv run tasks.py demo-check
```

## Структура

| Папка | Что внутри |
|---|---|
| `agent/` | ядро: `core.py` (маршрутизация, подпись), `payments.py`, `forecast*.py`, `planner.py` и `plan_executor.py` (план модели), `consultant.py` и `knowledge/` (консультант), `injection.py`, `scope.py`, `answer_guard.py`, `server.py` |
| `mock_bank/` | имитация API банка, внедрение сбоев, SMS-код |
| `web/` | React: макет приложения банка + AI-помощник, «Инфо» → журнал и режим жюри |
| `contracts/` | общие Pydantic-модели: API банка, ответ агента, аудит |
| `data/` | данные организаторов и нормализованные фикстуры (`uv run tasks.py fixtures`) |
| `tests/`, `scripts/` | тесты, `demo_check.py` |
| `docs/` | документация |
| `handoff/` | записки состояния работы по ролям |

## Документация

- [docs/run.md](docs/run.md) — запуск с нуля пошагово, частые проблемы
- [docs/decisions.md](docs/decisions.md) — решения D-001…D-015
- [docs/demo-scenarios.md](docs/demo-scenarios.md) — сценарии S1–S15; [docs/demo-script.md](docs/demo-script.md) — ручной прогон
- [docs/data-issues.md](docs/data-issues.md) — проблемы данных; [docs/spec/](docs/spec/) — ТЗ и спецификации API
- [AGENTS.md](AGENTS.md) — правила для нейросетей-разработчиков

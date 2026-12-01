# Handoff: lead (записка для продолжения после сжатия контекста)

> Обновляется в КОНЦЕ каждой сессии, читается в НАЧАЛЕ следующей. Старое не удаляй — переноси в «История».

## Сейчас (2026-12-01, вторая половина дня)
- **Ветка:** `lead`. `main` = `lead` (последнее слияние — после L-14 и кнопок-подсказок). CI зелёный (Linux + Windows).
- **Готово у lead:** L-00…L-11, L-13 (голос), L-14 (SMS-код). Тестов 344, `uv run tasks.py check` зелёный.
- **Дальше у lead:** L-12 интеграция с фронтом, L-15 (после B-14), L-16 (после B-15), L-17 (JURY.md + README).
- **Модель:** `eriktonon/qwen3.8-uncensored` (решение лида, в `.env` и по умолчанию в коде). qwen2.5 не используем.

## Команда и как работаем
- lead — pashkadrone (macOS, Claude Code). backend — Егор, `gukegor83-cell` (второй аккаунт Tibetmanah), Windows, ChatGPT Codex.
  frontend — новичок `k1dovx`, Windows, Claude Code; делает фронт САМ (не забирать у него).
- Процесс lead: код пишут агенты на **Sonnet** (по 2 параллельно, в РАЗНЫХ файлах; общий `core.py` — только одному агенту,
  второй пишет отдельный модуль, подключаю сам одной строкой). **Opus (я) делает ревью**, правит важное сам
  (подпись/безопасность пишу сам), гоняет живую проверку и коммитит. Агенты не коммитят и не запускают `tasks.py check`.
- Чужие ветки сливаю в **отдельной копии** (`git worktree` в scratchpad) — в основной папке могут работать агенты.
- Живая проверка: банк `uvicorn mock_bank.app:app --port 8030`, агент `AGENT=real BANK_URL=http://localhost:8030 WHISPER_PRELOAD=0
  uvicorn agent.server:app --port 8031`, ждать `/api/health` → `"llm":"ready"`, гонять через `/api/chat`, `/api/confirm`,
  `/api/explain`, сбои через `/_admin/faults`. В конце убить процессы по портам (`lsof -ti :8030 -ti :8031 | xargs kill`).
- CI ждать: `until [ "$(gh run list -R pashkadrone/bank-agent -b main -L 1 --json status --jq '.[0].status')" = "completed" ]; do sleep 10; done`.

## Архитектура (кратко)
`web/` (React, порт 5173) → `/api/*` → `agent/server.py` (8001) → `agent/core.py` BankAgent → `agent/bank_client.py` → `mock_bank/app.py` (8000).
- `agent/core.py` — маршрутизация, состояние сессии, поиск, остаток, список платежей, confirm/подпись (ЕДИНСТВЕННЫЙ вызов
  `sign_document` в `_sign_approved`, под `state.lock`; тест это проверяет), SMS-поток (`_send_otp`, `_otp_rejected`).
- `agent/payments.py` — повтор и новый платёж, черновик; `agent/forecast_scenario.py` — ответ прогноза; `agent/forecast.py` — расчёт (Егор);
  `agent/explain.py` — «почему?» (шаблоны по trace, без LLM); `agent/errors.py` — таблица «вызов → действие/последствие»;
  `agent/nlu.py` + `rules.py` + `llm.py` — понимание (правила для да/нет и fallback, LLM извлекает поля, защита от выдумок);
  `agent/validation.py` — поиск контрагента; `agent/speech.py` — Whisper (`/api/transcribe`).
- Решения D-001…D-013 в `docs/decisions.md` (D-011 SMS под флагом `OTP_ENABLED=1`; D-012 плановые платежи; D-013 статусы).

## Ждём от других
- **frontend (k1dovx):** запушил F-01…F-05 в `frontend` (ветка на СТАРОМ main). Дальше приоритет: F-14 (SMS-код), F-07 (журнал аудита),
  F-08 (режим жюри + reject-next), F-13 (микрофон). Когда готово: слить `frontend` в main через worktree, прогнать 13 сценариев в UI,
  включить `OTP_ENABLED=1`.
- **backend (Егор):** B-13 (проверка на Windows!), B-14 (плановые платежи), B-15 (статусы), B-16 (`tasks.py demo-check`), B-11 багфиксы.
  Мелочь: устаревший докстринг «СЕЙЧАС ЭТО КАРКАС» в начале `mock_bank/app.py`.

## Проблемы и ограничения
- Первый ответ LLM без прогрева ~11 с — сервер прогревает при старте (`/api/health.warmup`).
- «сколько я потратил за неделю» — такого намерения нет (UNKNOWN → подсказки).
- Повтор платежа списывает с того же счёта, что и прошлый платёж (у Васина Гамме — со счёта …0020).
- Whisper на Windows не проверен вживую (B-13).

## Нужно от других (кому → что → зачем)
- frontend → шторка подтверждения: `/api/confirm` с `draft.draft_id`; при `kind=="otp_required"` — экран кода (F-14).
- frontend → `/api/health.warmup.llm` = warming/ready — показать «Помощник просыпается…».
- backend → после B-14/B-15 написать lead: подключу L-15/L-16.

## История
| Время | Задача | Итог |
|---|---|---|
| Ч0–Ч2 | Каркас репо, контракты, ТЗ на троих, CI | ✅ |
| | L-01 клиент банка, L-02 понимание, L-03 валидация, L-04 поиск | ✅ |
| | Слияние backend (B-00…B-10) в main, ревью + живая проверка | ✅ |
| | L-13 голос (Whisper), L-05/L-06 повтор и подпись | ✅ |
| | L-07 новый платёж, L-08 прогноз, L-09 ошибки, L-10 объяснения | ✅ |
| | B-12 (Егор) + L-14 SMS-код | ✅ |
| | Кнопки-подсказки (список платежей, «повтори этот») | ✅ |

# Handoff: lead (записка для продолжения после сжатия контекста)

> Обновляется в КОНЦЕ каждой сессии, читается в НАЧАЛЕ следующей. Старое не удаляй — переноси в «История».

## Сейчас (2026-12-01, вечер; защита — 2026-12-02)
- **Ветки:** `lead` впереди `main` (планировщик D-014, Дельта, demo-check, docs/run.md, turbo-Whisper). В `main` переносим
  ПОСЛЕ B-20 (тесты Егора на инъекции через агента) и зелёного CI. `main` держим чистым: задачи-доки пушим только в `lead`,
  ребята делают `git pull origin lead`.
- **Готово у lead:** L-00…L-15, L-18 (планировщик подключён: составной запрос → `make_plan` → `validate_plan` →
  шаги через `_dispatch` → `merge_responses`; отклонённый план = шаг gap и старый путь). Тестов 536, demo-check ✅15 ⚠️1 (S3 —
  разные request_id у подтверждения и подписи при SMS, так задумано: связь через confirmation_id).
- **Скип:** B-15/L-16 (живые статусы). **Завтра:** документ для жюри + README (взять `docs/run.md` Егора), репетиция.
- **Демо:** `OTP_ENABLED=1 uv run tasks.py dev --real --lan` → у всех `https://<IP мака>:5173` (самоподписанный сертификат,
  «Дополнительно → Перейти»; https нужен для микрофона). Защиту показывать с мака на `localhost:5173`. Перед защитой —
  `uv run tasks.py demo-check`.
- **LLM:** `eriktonon/qwen3.8-uncensored`, Ollama запущена вручную с `OLLAMA_HOST=0.0.0.0` (Егор ходит по сети, IP мака в
  коворкинге 10.65.158.13). Вернуть как было: `pkill -f "ollama serve"; launchctl unsetenv OLLAMA_HOST; open -a Ollama`.
- **Голос:** `WHISPER_MODEL=large-v3-turbo` (в локальном `.env`), на видеочипе Mac (MPS, `int8_float16`) ~2 с, при сбое
  MPS сам повторяет на процессоре. small на шуме сильно хуже (сравнение 01.12: «Квати клинни» vs «Хватит ли мне денег»).
- **Важные фиксы дня:** экраны не съедают демо-сбои (`X-Demo-Source: ui`); 127.0.0.1 вместо localhost (Windows −2 с);
  поиск не считает черновики платежами; `crypto.randomUUID` → `newId()` (белый экран по http://IP); JSON-режим планировщика
  вместо строгой схемы (qwen терял шаги).
- **Урок:** пушить только отдельной командой после `rc=0` у check (дважды `check | tail && push` пропустил красное).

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
- **frontend (k1dovx, «Ваня»):** всё до F-14 + фильтр операций + сверка презентации слиты. Отдано: UI составных ответов,
  QUICK_EXAMPLES, длинные предупреждения в шторке, «Распознаю…», слайд «Безопасность», S1=4 контрагента + S14 в demo-script,
  потом F-12 (репетиция + запасное видео). PWA на айфон — обсудили, ОТЛОЖЕНО (вариант: manifest + без рамки, ~40 мин).
- **backend (Егор):** B-13…B-14, B-16…B-19, B-21…B-23 приняты. Ждём B-20 (tests/test_injection.py через BankAgent),
  S3→✅ и S15 в demo-check, encoding в test_skeleton. После B-20: слить в lead → check → demo-check → в main. Модель берёт с мака лида по Wi-Fi коворкинга (IP мака
  `10.65.158.13`, Ollama запущена вручную с `OLLAMA_HOST=0.0.0.0:11434`; после хакатона вернуть: `pkill -f "ollama serve";
  launchctl unsetenv OLLAMA_HOST; open -a Ollama`).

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
| | Слияние B-13/B-14 + L-15, слияние фронта F-01…F-14, живая проверка в UI, фикс «экран съедает сбой» | ✅ |
| | Планировщик D-014 (B-19/B-21 Егор + L-18), детектор «похоже на команду» в черновике, данные-атаки Дельта, demo-check, turbo-Whisper на MPS | ✅ |
| | Баги из Windows-прогона Егора: 127.0.0.1 вместо localhost (−2 с на запрос), S1 «Гамма» не угоняется LLM, request_id у confirmation_granted, тесты не зависят от .env | ✅ |

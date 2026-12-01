# ТЗ: backend — mock-банк, сбои, аудит, прогноз

**Нейросеть:** ChatGPT Codex (CLI, приложение или Codex в ChatGPT, подключённый к GitHub) · **Ветка:** `backend`
**Папки:** `mock_bank/`, `agent/forecast.py`, `tests/test_mock_bank*.py`, `tests/test_forecast.py`

Codex сам читает `AGENTS.md`. Формулировка задачи: «Прочитай AGENTS.md, docs/decisions.md и docs/tasks/backend.md.
Выполни задачу B-0X, сверяясь со спецификацией docs/spec/<файл>. Потом выполни пункт Проверка».

Главный источник правды — `docs/spec/api-*.md` и `docs/decisions.md` (D-002…D-005).
Задача сделана, только когда **все** пункты «Проверка» выполнены и `uv run tasks.py check` зелёный.
Mock-банк хранит созданные документы **в памяти** (сброс через `/_admin/reset` или перезапуск).

---

### [x] B-00. Окружение (Ч0–Ч1)
**Сделать (Windows):** установить [Git for Windows](https://git-scm.com/download/win), uv (`powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`),
[Node.js 20+](https://nodejs.org), Codex (расширение Codex в VS Code или Codex CLI). В PowerShell: `git clone https://github.com/pashkadrone/bank-agent`,
`cd bank-agent`, `git checkout backend`, `uv run tasks.py setup`, `uv run tasks.py bank`.
Все команды проекта — `uv run tasks.py …` (make на Windows нет). Файлы читать/писать с `encoding="utf-8"`.
**Проверка:** http://localhost:8000/docs открывается; `GET /api/v1/clients/2000000020` возвращает Васина; `uv run tasks.py check` зелёный.

### [x] B-01. Заголовки, авторизация, единый формат ошибок (Ч1–Ч3) — spec: все файлы, D-003
**Сделать:**
- Middleware: нет `X-Request-ID` → 400; нет или пустой `Authorization: Bearer …` → 401. `X-Request-ID` возвращать в ответе.
- Все ошибки — формат `contracts.bank.ApiError` (функция `api_error` уже есть). Нечисловой `id` клиента → 400, не 422 FastAPI.
- Счёт/клиент чужой для `X-Client-Id` → 403.

**Проверка (`tests/test_mock_bank_auth.py`):** без X-Request-ID → 400; без токена → 401; клиент 22 запрашивает баланс счёта
`…330011` с `X-Client-Id: 2000000022` → 18.00, с `X-Client-Id: 2000000021` → 36750.00; клиент 20 запрашивает счёт клиента 31 → 403;
`/clients/abc` → 400 в формате ApiError.

### [x] B-02. Фильтры документов (Ч3–Ч5) — spec: `api-documents.md`
**Сделать:** `docType`, `statusId`, `dateFrom`, `dateTo` (запрос в `YYYY-MM-DD`, в документах дата `DD.MM.YYYY` в `COMMON_COLUMNS_DOC_DATE`),
`isFavorite`, `limit` (по умолчанию 20, максимум 100), `offset`. Сортировка: новые сначала. Неверная дата или `dateFrom > dateTo` → 400. Нет документов → `[]` и 200.

**Проверка:** клиент 20: `dateFrom=2026-11-17` → 2 документа; `isFavorite=true` → 2; `limit=2&offset=2` → 3-й и 4-й по новизне;
`dateFrom=2026-13-01` → 400; `dateFrom=2026-10-01&dateTo=2026-10-31` → `[]`.

### [x] B-03. Баланс (Ч5–Ч6) — spec: `api-balance.md`
**Сделать:** проверка формата IBAN (`BY` + 2 цифры + 24 символа, всего 28) → 400; неизвестный счёт → 404; чужой → 403 (B-01).
Баланс уменьшается после успешной подписи (B-06).

**Проверка:** `BY123` → 400; `BY00BPSB00000000000000000000` → 404; верный счёт → 200 с `balance` строкой `"24950.00"`.

### [x] B-04. Создание черновика `POST /clients/{id}/documents` (Ч6–Ч8) — spec: `api-create-document.md`
**Сделать:** новый `id` (начиная с 20099001), статус 17001 «Черновик», 201 + заголовок `Location`. Идемпотентность:
тот же `X-Idempotency-Key` и то же тело → тот же `id`; тот же ключ и другое тело → 409. Неверный `docType` → 400.
Созданный документ виден в `GET /documents`.

**Проверка:** тесты на 201 + Location, повтор с тем же ключом → тот же id, 409 на конфликт, 400 на `docType="XXX"`.

### [x] B-05. Заполнение `PATCH /clients/{id}/documents/{docId}` (Ч8–Ч11) — spec: `api-fill-document.md`
**Сделать:** слияние атрибутов (`null`/`""` очищает); дубли enumName в запросе → 400; read-only атрибуты (`READ_ONLY_ATTRS`) → 400;
отрицательная/нулевая сумма или неверный IBAN → 422; документ не в статусе Черновик/Готов → 409.
Все `REQUIRED_FOR_SIGN` заполнены → статус 17010 «Готов к подписанию», иначе 17001 и в `businessDescription` — список незаполненных полей.
Подставить `COMMON_COLUMNS_CUSTOMER_UNP` из клиента автоматически.

**Проверка:** частичный PATCH → «Черновик» + список полей; полный → «Готов к подписанию»; сумма `-5` → 422; PATCH исполненного
документа 20095192 → 409; дубль enumName → 400.

### [x] B-06. Подпись `POST .../sign` (Ч11–Ч13) — spec: `api-sign-document.md`, D-005
**Сделать:** `signature == "000000"` → 200, статус 17020 «Принят банком», добавить `COMMON_COLUMNS_DATE_RECEIVED` и
`COMMON_COLUMNS_DOC_REFERENCE` (`IFT00000` + id), списать сумму с баланса счёта. Неверный код → 422. Статус не 17010 → 409.
Уже подписан → 409. Идемпотентность по ключу (повтор не списывает второй раз).

**Проверка:** полный цикл create → patch → sign в одном тесте: статус «Принят банком», баланс уменьшился ровно на сумму;
повторный sign → 409, баланс не изменился; sign неполного черновика → 409; код `123456` → 422.

### [x] B-07. Внедрение сбоев для демо (Ч13–Ч16) — D-004
**Сделать:** `POST /_admin/faults`, `GET /_admin/faults`, `POST /_admin/reset` по D-004. Режимы `error` (любой статус), `empty` (`[]`),
`timeout` (sleep 10 с → 504). `times` — сколько раз сработать. Каждый сработавший сбой пишет `FAULT_INJECTED` в аудит.

**Проверка:** включить `{"path_contains":"/documents","status":500,"times":1}` → первый GET documents → 500, второй → 200.
`mode=empty` → `[]`. `reset` → сбоев нет, созданные документы удалены, балансы исходные.

### [x] B-08. Аудит на стороне банка (Ч22–Ч24)
**Сделать:** middleware пишет на каждый запрос `AuditEvent(actor="mock_bank", event=API_CALL или API_ERROR, request_id, client_id,
http_method, path, http_status, duration_ms)` через `contracts.audit.write_event`. Для sign — `document_id` и `amount`.

**Проверка:** после B-06-теста в `logs/audit.jsonl` по одному `request_id` видны строки и агента, и банка; каждая строка — валидный JSON.

### [x] B-09. Расчёт прогноза `agent/forecast.py` (Ч24–Ч28) — D-008
**Сделать:** чистая функция без HTTP и LLM:
`forecast(balances: list[Balance], documents: list[Document], today: date) -> ForecastResult` (pydantic-модель в том же файле):
`verdict` (`enough` / `not_enough` / `unknown`), `total_balance`, `expected_outflow`, `projected_end_balance`, `days_left`,
`avg_daily_outflow`, `facts: list[str]`, `assumptions: list[str]`, `gaps: list[str]`. Всё в `Decimal`.
Учитываются только исполненные/принятые исходящие платежи в BYN. Нет истории → `unknown` + gap.

**Проверка (`tests/test_forecast.py`):** клиент 20 (today=2026-11-24) → `enough`, `total_balance=44780.00`;
клиент 32 → `not_enough`; клиент 33 → `unknown` и в gaps «нет истории платежей»; в любом ответе есть gap «нет данных о поступлениях».
Проверить расчёт руками в комментарии теста (формула + цифры).

### [x] B-10. Тесты на все коды ошибок (Ч28–Ч32)
**Сделать:** для каждого эндпоинта — тест на каждый код из его спецификации, который мы имитируем. Таблица «эндпоинт × код → есть тест» в `mock_bank/README.md`.

**Проверка:** `uv run tasks.py check` зелёный, таблица без пустых клеток (или с пометкой «не имитируем, потому что …»).

### [ ] B-11. Багфиксы и помощь (Ч32–Ч47)
**Сделать:** брать баги из `handoff/frontend.md` (раздел «Найденные баги») и из `handoff/lead.md`. Помогать на прогонах демо.
**Проверка:** у каждого исправленного бага есть тест, баг отмечен в handoff как исправленный.

### [x] B-12. SMS-код для подписи — заглушка (D-011) — СРОЧНО
**Сделать:** `POST /api/v1/clients/{id}/documents/{docId}/otp` (те же заголовки и проверки доступа, документ должен быть в статусе
«Готов к подписанию», иначе 409): случайный 6-значный код (`secrets`), срок 120 с, 3 попытки, повторный запрос — новый код.
Ответ 200 `{"phone_masked": "+375 33 ***-**-52"` (из `contacts.chiefPhone` клиента, маска), `"expires_in": 120, "attempts_left": 3, "demo_code": "<код>"}`.
В `/sign` при `signType="OTP_SMS"`: если для документа выдан код — `signature` должен совпасть (неверный → 422 «Неверный код подтверждения,
осталось N попыток», попытки кончились или истёк → 422 «Код истёк, запросите новый» и код аннулируется); совпал → подпись, код сгорает.
Если код не выдавался — по-старому принимать `000000` (D-005). Код НЕ писать в аудит. `reset_state()` очищает коды.

**Проверка:** тест: otp → sign с `demo_code` → «Принят банком»; неверный код → 422 и attempts_left уменьшается; 3 неверных → даже верный не проходит;
повторный otp → старый код не работает; документ в статусе «Черновик» → 409; в `logs/audit.jsonl` нет кода; старые тесты подписи с `000000` зелёные.

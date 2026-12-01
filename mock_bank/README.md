# mock_bank — имитация банковского API

Mock-банк (FastAPI) по спецификациям `docs/spec/api-*.md` на синтетических данных `data/fixtures/`.

## Как запустить
- `uv run tasks.py bank` — http://localhost:8000/docs
- `uv run tasks.py check` — линтер и все тесты (`tests/test_mock_bank*.py`)

## Заголовки и авторизация (D-003)
Для всех `/api/v1/*` (но не для `/health`, `/docs`, `/_admin/*`):
- `X-Request-ID` — обязателен (иначе 400), возвращается в ответе, пишется в аудит;
- `Authorization: Bearer <любой непустой токен>` (иначе 401), например `Bearer demo-token`;
- `X-Client-Id` — id вызывающего клиента (имитация JWT). Необязателен; нечисловой → 400. Чужой клиент/счёт → 403.
  Один номер счёта может быть у разных клиентов — баланс берётся по `X-Client-Id`.

Все ошибки — единый формат `ApiError` (`timestamp`, `status`, `error`, `message`, `path`).

## Демо-сбои (D-004)
- `POST /_admin/faults` `{"path_contains": "/documents", "method": "GET", "status": 500, "times": 1, "mode": "error|empty|timeout"}`
- `GET /_admin/faults` — активные сбои; `POST /_admin/reset` — сбросить сбои, созданные документы, балансы, ключи идемпотентности.
- Сбои применяются только к `/api/v1/*` после проверки заголовков; `timeout` ждёт 10 с (`MOCK_FAULT_TIMEOUT`) и отвечает 504.

## Подпись (D-005)
`POST .../sign`: `signType="OTP_SMS"`, `signature="000000"`; любое другое → 422. Успех: статус 17020, `DATE_RECEIVED`,
`DOC_REFERENCE`, списание суммы с баланса.

## SMS-код подтверждения (D-011)
`POST .../documents/{docId}/otp` (без тела; документ в статусе 17010, иначе 409): случайный 6-значный код на 120 с, 3 попытки,
повторный вызов выдаёт новый код (старый недействителен). Ответ: `phone_masked`, `expires_in`, `attempts_left`, `demo_code`
(`demo_code` — только в симуляции). Если код выдан, `/sign` сверяет `signature` с ним: неверный → 422 «Неверный код подтверждения,
осталось N попыток»; истёк или попытки кончились → 422 «Код истёк, запросите новый» (код аннулируется); верный → подпись, код сгорает
(при ошибке списания код остаётся). Если код не запрашивали — по-старому `000000` (D-005). Код в аудит не пишется.

## Аудит
Каждый вызов `/api/v1/*` и `/_admin/*` пишет событие в `logs/audit.jsonl` (`actor="mock_bank"`, `request_id`, статус, `duration_ms`);
сработавший сбой — дополнительно `fault_injected`.

## Отступления от spec
- Ошибки везде в формате `ApiError`, в том числе у баланса (в spec баланса другой пример: `requestId`, `error.code`).
- IBAN проверяется только по маске `BY` + 2 цифры + 24 символа A-Z/0-9, без контрольной суммы mod-97 (счета в фикстурах синтетические).
- `X-Idempotency-Key` необязателен (в spec обязателен); повтор с тем же ключом и телом → 201 (create) / 200 (sign), другое тело → 409.
- `customerCreatorId` при создании — id сотрудника (30700047), с `{id}` клиента не сверяется; пользователь не проверяется на существование.
- Неизвестный `enumName` в PATCH → 400. Пример PATCH в spec использует 20095192, а в данных он «Исполнен» → 409.
- Подпись: только `OTP_SMS`/`000000` (D-005); `GOS_ECP`, роли, лимиты и статус 17015 «Ожидает вторую подпись» не моделируются;
  «недостаточно средств» → 422 (в spec такого кода нет); валюта документа и счёта не сверяется.
- `GET /documents/{docId}` в spec нет — не реализован.

## Плановые платежи (D-012, наше расширение)
`GET /api/v1/clients/{id}/scheduled-payments?dateFrom=YYYY-MM-DD&dateTo=YYYY-MM-DD` — будущие списания клиента из
`data/fixtures/scheduled_payments.json` (синтетика, `"source": "synthetic"`). Заголовки и доступ — как у документов
(404 неизвестный клиент, 403 чужой X-Client-Id, 400 неверная дата или dateFrom > dateTo). Границы дат включительно по `due_date`,
порядок — по `due_date`, затем `id`. Нет плановых — `[]`. Этого эндпоинта нет в spec организаторов.

## Коды ответов: эндпоинт × код → тест
Тесты лежат в `tests/test_mock_bank_<имя>.py`; в клетках сокращение `<имя>::<тест>`:
`auth`, `balance`, `documents`, `create`, `fill`, `sign`, `faults`, `audit`, `codes`.
Легенда: `—` — этого кода нет в spec для эндпоинта (у `/_admin/*` spec нет вовсе, там только то, что мы реализовали);
«не имитируем» — код есть в spec, но мы его не воспроизводим (причина указана).
Любой 5xx можно получить на любом эндпоинте через демо-сбой: `codes::test_injected_5xx` проверяет каждый эндпоинт × 500/502/504
(коды, которых нет в spec для эндпоинта, помечены «вне spec»).

| Эндпоинт | 200/201 | 400 | 401 | 403 | 404 | 409 | 422 |
|---|---|---|---|---|---|---|---|
| GET `/clients/{id}` | codes::test_client_200_400_403_404 | то же; codes::test_400_without_request_id | codes::test_401_without_token | то же (X-Client-Id чужой) | то же; auth::test_unknown_client_is_404_not_403 | — | — |
| GET `/clients/{id}/counterparties` | codes::test_counterparties_200_400_403_404 | то же; codes::test_400_without_request_id | codes::test_401_without_token | то же | то же | — | — |
| GET `/accounts/{acc}/balance` | balance::test_valid_account_returns_string_balance; auth::test_balance_depends_on_client_id | balance::test_short_iban_is_400; balance::test_lowercase_and_wrong_length_are_400; контрольная сумма — не имитируем (счета синтетические) | codes::test_401_without_token | balance::test_foreign_account_is_403 | balance::test_valid_mask_unknown_account_is_404 | — | — |
| GET `/clients/{id}/documents` | documents::test_no_filters_returns_all_newest_first (+ фильтры в том же файле) | documents::test_bad_dates_are_400; documents::test_bad_pagination_is_400 | codes::test_401_without_token | documents::test_access_check_kept | то же | — | — |
| GET `/clients/{id}/scheduled-payments` (D-012, вне spec) | scheduled::test_client_20_sorted_and_copies; scheduled::test_client_without_plans_is_empty | scheduled::test_bad_dates_are_400 | scheduled::test_missing_headers | scheduled::test_foreign_client_is_403 | scheduled::test_unknown_client_is_404 | — | — |
| POST `/clients/{id}/documents` | create::test_create_returns_201_location_and_first_id | create::test_bad_doc_type_and_service_type_are_400; create::test_bad_json_body_is_400 | codes::test_401_without_token | create::test_foreign_and_unknown_client (403 = чужой X-Client-Id, не права `customerCreatorId`) | create::test_foreign_and_unknown_client; пользователь `customerCreatorId` — не имитируем (нет справочника сотрудников) | create::test_same_key_other_body_is_409 | — |
| PATCH `/clients/{id}/documents/{docId}` | fill::test_full_patch_makes_ready_to_sign | fill::test_duplicate_enum_name_is_400; fill::test_read_only_and_unknown_attrs_are_400; codes::test_patch_400_on_broken_body | codes::test_401_without_token | fill::test_unknown_or_foreign_document_is_404_and_foreign_client_403 | то же | fill::test_executed_document_is_409 | fill::test_bad_amount_is_422; fill::test_bad_iban_is_422; fill::test_foreign_debit_account_is_422 |
| POST `/clients/{id}/documents/{docId}/sign` | sign::test_full_cycle_create_patch_sign | codes::test_sign_400_on_broken_body; неверный Base64 подписи — не имитируем (подпись — OTP-код) | codes::test_401_without_token | sign::test_unknown_document_404_and_foreign_client_403; права/лимит по роли `signerId` — не имитируем (нет матрицы подписей) | sign::test_unknown_document_404_and_foreign_client_403 | sign::test_second_sign_is_409_and_balance_unchanged; sign::test_incomplete_draft_is_409; sign::test_executed_fixture_document_is_409 | sign::test_wrong_code_is_422_and_status_kept; sign::test_wrong_sign_type_is_422; sign::test_insufficient_funds_is_422_and_balance_unchanged |
| POST `/clients/{id}/documents/{docId}/otp` | otp::test_otp_then_sign_with_demo_code | codes::test_401_without_token (общий middleware) | — (общий middleware) | otp::test_foreign_client_403_and_unknown_doc_404 | то же | otp::test_draft_is_409 | — |
| POST `/_admin/faults` | faults::test_error_fault_fires_once (201) | faults::test_bad_fault_body_is_400 | — (без авторизации: faults::test_admin_needs_no_headers) | — | — | — | — |
| GET `/_admin/faults` | faults::test_times_two_fires_twice_and_list_updates | — | — | — | — | — | — |
| POST `/_admin/reset` | faults::test_reset_clears_faults_documents_and_balances | — | — | — | — | — | — |

| Эндпоинт | 500 | 502 | 504 |
|---|---|---|---|
| GET `/clients/{id}` | codes::test_injected_5xx | codes::test_injected_5xx (вне spec) | codes::test_injected_5xx (вне spec) |
| GET `/clients/{id}/counterparties` | codes::test_injected_5xx | codes::test_injected_5xx (вне spec) | codes::test_injected_5xx (вне spec) |
| GET `/accounts/{acc}/balance` | codes::test_injected_5xx (вне spec) | codes::test_injected_5xx | codes::test_injected_5xx; faults::test_timeout_mode_returns_504 |
| GET `/clients/{id}/documents` | codes::test_injected_5xx | codes::test_injected_5xx (вне spec) | codes::test_injected_5xx (вне spec) |
| POST `/clients/{id}/documents` | codes::test_injected_5xx | codes::test_injected_5xx (вне spec) | codes::test_injected_5xx (вне spec) |
| PATCH `/clients/{id}/documents/{docId}` | codes::test_injected_5xx | codes::test_injected_5xx (вне spec) | codes::test_injected_5xx (вне spec) |
| POST `/clients/{id}/documents/{docId}/sign` | codes::test_injected_5xx | codes::test_injected_5xx (вне spec) | codes::test_injected_5xx (вне spec) |
| POST `/clients/{id}/documents/{docId}/otp` | через общий middleware (сбой на `/documents`) | то же | то же |
| `/_admin/*` | — | — | — |

Неизвестный маршрут и неверный метод (404/405 вне spec) → `auth::test_unknown_route_is_api_error_404`,
`auth::test_method_not_allowed_is_api_error_405`.

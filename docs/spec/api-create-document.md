Общая информация о методе
Назначение: Инициализация нового электронного платежного документа (черновика) для корпоративного клиента банка.
Метод и URI: POST /api/v1/clients/{id}/documents
Протокол: HTTPS
Формат передачи данных: application/json; charset=utf-8
Аутентификация: JWT
2. Описание запроса (Request)
Заголовки запроса (Headers)
Наименование
Тип данных
Обязательность
Описание
Authorization
string
Да
Токен доступа
X-Request-ID
string (UUID)
Да
Уникальный идентификатор запроса для сквозной трассировки
X-Idempotency-Key
string (UUID)
Да
Ключ идемпотентности для предотвращения создания дубликатов черновиков при повторном сетевом запросе
Content-Type
string
Да
Тип передаваемого контента
Параметры пути (Path Parameters)
Наименование
Тип данных
Обязательность
Описание
Пример
id
integer (int64)
Да
Уникальный системный идентификатор клиента банка
2000000020
Структура тела запроса (Request Body)
Передаются только системные метаданные инициатора и тип создаваемого документа
Поле (JSON Path)
Тип данных
Обязательность
Описание и бизнес-логика
Пример
docType
string (Enum)
Да
Код типа создаваемого документа
"PAYDOCBY"
serviceType
string (Enum)
Да
Канал ДБО, из которого инициировано создание (MOBILE_CLIENT, INTERNET_CLIENT)
"MOBILE_CLIENT"
customerCreatorId
integer (int64)
Да
Идентификатор клиента
30700047
Пример HTTP-запроса
http
POST /api/v1/clients/2000000020/documents
Host: api.bank.by
Authorization: Bearer <access_token>
X-Request-ID: b2c3d4e5-f6a7-8901-bcde-f12345678901
X-Idempotency-Key: c3d4e5f6-a7b8-9012-cdef-123456789012
Content-Type: application/json
{
  "docType": "PAYDOCBY",
  "serviceType": "MOBILE_CLIENT",
  "customerCreatorId": 30700047
}
Описание ответа (Response)
Коды возврата HTTP (Status Codes)
HTTP Код
Статус
Описание сценария
201
Created
Черновик документа успешно создан в системе ДБО. В заголовке Location возвращается URI созданного документа, в теле ответа — его id.
400
Bad Request
Некорректный синтаксис JSON, неверное значение docType/serviceType или отсутствует обязательный заголовок.
401
Unauthorized
Токен авторизации отсутствует, невалиден или истек.
403
Forbidden
У пользователя customerCreatorId отсутствуют права на создание документов типа docType для клиента {id}.
404
Not Found
Клиент с указанным id или пользователь customerCreatorId не найдены.
409
Conflict
Повторный запрос с тем же X-Idempotency-Key, но с отличными параметрами в теле запроса.
500
Internal Server Error
Внутренняя ошибка сервиса ДБО или сбой при генерации идентификатора.
Пример тела ответа при ошибке (403 Forbidden)
json
{
  "timestamp": "2026-11-24T01:57:00Z",
  "status": 403,
  "error": "Forbidden",
  "message": "У пользователя customerCreatorId=30700047 отсутствуют полномочия на создание документов PAYDOCBY",
  "path": "/api/v1/clients/2000000020/documents"
}
Структура тела успешного ответа (201 Created)
Поле (JSON Path)
Тип данных
Обязательность
Описание
Пример
id
integer (int64)
Да
Уникальный системный идентификатор созданного документа в системе ДБО
20095192
Пример тела успешного ответа (201 Created)
http
HTTP/1.1 201 Created
Content-Type: application/json; charset=utf-8
Location: /api/v1/clients/2000000020/documents/20095192
X-Request-ID: b2c3d4e5-f6a7-8901-bcde-f12345678901
{
  "id": 20095192
}

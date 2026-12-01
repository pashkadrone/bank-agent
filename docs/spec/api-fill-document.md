1. Общая информация о методе
Назначение: Сохранение и обновление бизнес-реквизитов (attributes) и признака избранного (isFavorite) в существующем документе-черновике клиента банка.
Метод и URI: PATCH /api/v1/clients/{id}/documents/{documentId}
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
Уникальный идентификатор клиента банка
2000000020
documentId
integer (int64)
Да
Уникальный системный идентификатор редактируемого документа
20095192

Структура тела запроса (Request Body)
Поле (JSON Path)
Тип данных
Обязательность
Описание и логика обработки
Пример
isFavorite
boolean
Нет
Обновление признака добавления документа в «Избранное» (если не передано — сохраняется текущее значение)
true
attributes
array [object]
Да
Массив обновляемых или добавляемых бизнес-атрибутов документа
—
attributes[].enumName
string (Enum)
Да
Системный код реквизита (PAYMENT_TYPE, PAYMENT_URGENCY, CHARGES_TYPE, COMMON_COLUMNS_DOC_DATE, COMMON_COLUMNS_DOC_NUMBER, COMMON_COLUMNS_CUSTOMER_ACCOUNT, COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE, COMMON_COLUMNS_AMOUNT, PAYMENT_PURPOSE, COMMON_COLUMNS_CONTRAGENT, COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER, COMMON_COLUMNS_CONTRAGENT_ACCOUNT, CONTRAGENT_BANK_NAME, COMMON_COLUMNS_CONTRAGENT_BANK_BIC, COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE)
"PAYMENT_PURPOSE"
attributes[].value
string / null
Да
Новое значение реквизита. Передача null или пустой строки "" очищает значение атрибута в черновике
"Оплата по договору №15 от 20.11.2026"
Пример HTTP-запроса
http
PATCH /api/v1/clients/2000000020/documents/20095192 HTTP/1.1
Host: api.bank.by
Authorization: Bearer <access_token>
X-Request-ID: d4e5f6a7-b8c9-0123-def0-234567890123
Content-Type: application/json
{
  "isFavorite": false,
  "attributes": [
    {
      "enumName": "PAYMENT_TYPE",
      "value": "1"
    },
    {
      "enumName": "PAYMENT_PURPOSE",
      "value": "Оплата по договору №15 от 20.11.2026"
    },
    {
      "enumName": "PAYMENT_URGENCY",
      "value": "21"
    },
    {
      "enumName": "CHARGES_TYPE",
      "value": "1"
    },
    {
      "enumName": "COMMON_COLUMNS_DOC_NUMBER",
      "value": "2026112"
    },
    {
      "enumName": "COMMON_COLUMNS_CUSTOMER_ACCOUNT",
      "value": "BY69BPSB30121159460179330000"
    },
    {
      "enumName": "COMMON_COLUMNS_CONTRAGENT",
      "value": "ООО АСТРА"
    },
    {
      "enumName": "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER",
      "value": "200000100"
    },
    {
      "enumName": "COMMON_COLUMNS_CONTRAGENT_ACCOUNT",
      "value": "BY02BPSB30121962750139330000"
    },
    {
      "enumName": "COMMON_COLUMNS_CONTRAGENT_BANK_BIC",
      "value": "BPSBBY2X"
    },
    {
      "enumName": "CONTRAGENT_BANK_NAME",
      "value": "ОАО 'СБЕР БАНК' Г.МИНСК"
    },
    {
      "enumName": "COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE",
      "value": "112"
    },
    {
      "enumName": "COMMON_COLUMNS_AMOUNT",
      "value": "5000.00"
    }
  ]
}
3. Описание ответа (Response)
Коды возврата HTTP (Status Codes)
HTTP Код
Статус
Описание сценария
200
OK
Реквизиты документа успешно сохранены. В теле возвращается актуальный объект документа (включая актуальный статус готовности к подписанию).
400
Bad Request
Некорректный синтаксис JSON, дублирование одинаковых enumName в одном запросе или попытка изменить системный read-only атрибут.
401
Unauthorized
Токен авторизации отсутствует, невалиден или истек.
403
Forbidden
У пользователя отсутствуют права на редактирование документов клиента {id}.
404
Not Found
Клиент {id} или документ {documentId} не найдены (либо документ не принадлежит данному клиенту).
409
Conflict
Редактирование невозможно: документ находится в финальном или заблокированном статусе (например, «Подписан», «На исполнении в АБС», «Исполнен»).
422
Unprocessable Entity
Ошибка валидации формата или бизнес-логики переданных реквизитов (неверный ключ IBAN, отрицательная сумма и т.д.).
500
Internal Server Error
Внутренняя ошибка сервиса ДБО или сбой при сохранении в БД.
Структура тела успешного ответа (200 OK)
Возвращается обновленный объект документа в каноническом формате системы ДБО:
Поле (JSON Path)
Тип данных
Обязательность
Описание и бизнес-логика
Пример
id
integer (int64)
Да
Уникальный системный идентификатор документа
20095192
docType
string (Enum)
Да
Код типа документа (PAYDOCBY)
"PAYDOCBY"
attributes
array [object]
Да
Полный актуальный массив всех сохраненных бизнес-атрибутов документа
—
attributes[].enumName
string (Enum)
Да
Системный код реквизита
"COMMON_COLUMNS_AMOUNT"
attributes[].value
string / null
Да
Сохраненное значение реквизита
"5000.00"
status
object
Да
Актуальный статус документа (например, переход из «Черновик» в «Готов к подписанию» при заполнении всех обязательных полей)
—
status.id
integer (int32)
Да
Системный код статуса
17010
status.name
string
Да
Наименование статуса для UI
"Готов к подписанию"
status.businessDescription
string / null
Нет
Описание статуса или перечень незаполненных обязательных полей для черновика
null
status.iconName
string
Нет
Иконка статуса (InProgress, Warning, Success, Error)
"InProgress"
status.statusColor
string
Нет
HEX-код цвета бейджа статуса
"#F5A623"
customerCreatorId
integer (int64)
Да
Идентификатор создателя документа
30700047
postClientCreatorId
integer (int64)
Нет
Идентификатор должности/роли создателя
1100000025
serviceType
string (Enum)
Да
Канал создания документа (MOBILE_CLIENT)
"MOBILE_CLIENT"
isFavorite
boolean
Да
Признак «Избранный документ»
false
Пример тела ответа при конфликте статусов (409 Conflict)
json
{
  "timestamp": "2026-11-24T02:31:00Z",
  "status": 409,
  "error": "Conflict",
  "message": "Редактирование запрещено: документ id=20095192 находится в статусе 'Исполнен' (17041)",
  "path": "/api/v1/clients/2000000020/documents/20095192"
}

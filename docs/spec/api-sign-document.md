1. Общая информация о методе
Назначение: Криптографическая верификация подписи уполномоченного лица клиента, фиксация факта подписания и передача платежного документа в автоматизированную банковскую систему (АБС) для исполнения.
Метод и URI: POST /api/v1/clients/{id}/documents/{documentId}/sign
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
Ключ идемпотентности для защиты от повторного списания средств при дублировании запроса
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
documentId
integer (int64)
Да
Уникальный идентификатор подписываемого документа
20095192
Структура тела запроса (Request Body)
Поле (JSON Path)
Тип данных
Обязательность
Описание и бизнес-правила
Пример
signerId
integer (int64)
Да
Идентификатор клиента
30700047
signType
string (Enum)
Да
Тип используемого средства ЭЦП / подтверждения
GOS_ECP — сертификат ГосСУОК РБ
OTP_SMS — одноразовый пароль
"GOS_ECP"
signature
string (Base64)
Да
Открепленная электронная цифровая подпись (CMS / PKCS#7 в кодировке Base64) или код подтверждения
certificateSerial
string
Нет
Серийный номер сертификата открытого ключа (обязателен для GOS_ECP и MOBILE_ECP)
"4A1B2C3D4E5F6789"
Пример HTTP-запроса
http
POST /api/v1/clients/2000000020/documents/20095192/sign HTTP/1.1
Host: api.bank.by
Authorization: Bearer <access_token>
X-Request-ID: e5f6a7b8-c9d0-1234-ef01-345678901234
X-Idempotency-Key: f6a7b8c9-d0e1-2345-f012-456789012345
Content-Type: application/json
{
  "signerId": 30700047,
  "postClientSignerId": 1100000025,
  "signType": "GOS_ECP",
  "signature": "MIIBgAYJKoZIhvcNAQcCoIIBcTCCAW0CAQEx...",
  "certificateSerial": "4A1B2C3D4E5F6789"
}

3. Описание ответа (Response)
Коды возврата HTTP (Status Codes)
HTTP Код
Статус
Описание сценария
200
OK
Подпись успешно проверена. Документ переведен в статус «Принят банком» (отправлен в АБС) либо «Требуется вторая подпись» (согласно матрице подписей клиента).
400
Bad Request
Нарушена структура JSON, отсутствует обязательный заголовок или неверный формат Base64 в поле signature.
401
Unauthorized
Токен авторизации отсутствует, невалиден или истек.
403
Forbidden
У пользователя signerId с ролью postClientSignerId нет права подписи платежных документов или превышен лимит суммы по роли.
404
Not Found
Клиент {id} или документ {documentId} не найдены.
409
Conflict
Документ уже подписан этим пользователем, находится в некорректном для подписания статусе (например, неполный черновик или уже исполнен), либо конфликт X-Idempotency-Key.
422
Unprocessable Entity
Криптографическая проверка ЭЦП не пройдена (подпись не соответствует хэшу документа, сертификат отозван или истек срок его действия).
500
Internal Server Error
Внутренняя ошибка сервиса ДБО, криптопровайдера или недоступность шлюза АБС.
Пример тела ответа при ошибке проверки подписи (422 Unprocessable Entity)
json
{
  "timestamp": "2026-11-24T02:59:10Z",
  "status": 422,
  "error": "Unprocessable Entity",
  "message": "Ошибка проверки ЭЦП: сертификат открытого ключа отозван или истек срок его действия",
  "path": "/api/v1/clients/2000000020/documents/20095192/sign"
}

Структура тела успешного ответа (200 OK)
Возвращается актуальное состояние документа после наложения подписи и регистрации приема в банке (появляется системный атрибут COMMON_COLUMNS_DATE_RECEIVED и при получении от АБС — COMMON_COLUMNS_DOC_REFERENCE):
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
Полный массив атрибутов документа, дополненный датой приема в банк (COMMON_COLUMNS_DATE_RECEIVED)
—
attributes[].enumName
string (Enum)
Да
Системный код реквизита
"COMMON_COLUMNS_DATE_RECEIVED"
attributes[].value
string / null
Да
Значение реквизита
"24.11.2026 02:59:10"
status
object
Да
Новый статус документа после подписания
—
status.id
integer (int32)
Да
Системный код статуса (например, 17020 — «Принят банком» / 17015 — «Ожидает вторую подпись»)
17020
status.name
string
Да
Наименование статуса для отображения пользователю
"Принят банком"
status.businessDescription
string / null
Нет
Дополнительная информация о маршрутизации документа
null
status.iconName
string
Нет
Иконка статуса (InProgress, Success, Warning, Error)
"InProgress"
status.statusColor
string
Нет
HEX-код цвета бейджа статуса
"#2B7DE9"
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
Канал создания документа
"MOBILE_CLIENT"
isFavorite
boolean
Да
Признак «Избранный документ»
false
Пример тела успешного ответа (200 OK)
json
{
  "id": 20095192,
  "attributes": [
    {
      "enumName": "PAYMENT_TYPE",
      "value": "1"
    },
    {
      "enumName": "COMMON_COLUMNS_CUSTOMER_UNP",
      "value": "300001736"
    },
    {
      "enumName": "CONTRAGENT_BANK_NAME",
      "value": "ОАО 'СБЕР БАНК' Г.МИНСК"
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
      "enumName": "COMMON_COLUMNS_DOC_DATE",
      "value": "24.11.2026"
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
      "enumName": "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE",
      "value": "933"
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
      "enumName": "COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE",
      "value": "112"
    },
    {
      "enumName": "COMMON_COLUMNS_AMOUNT",
      "value": "5000.00"
    },
    {
      "enumName": "COMMON_COLUMNS_DATE_RECEIVED",
      "value": "24.11.2026 02:59:10"
    }
  ],
  "docType": "PAYDOCBY",
  "status": {
    "id": 17020,
    "name": "Принят банком",
    "businessDescription": null,
    "iconName": "InProgress",
    "statusColor": "#2B7DE9"
  },
  "customerCreatorId": 30700047,
  "postClientCreatorId": 1100000025,
  "serviceType": "MOBILE_CLIENT",
  "isFavorite": false
}

Общая информация о методе
Назначение: Получение документов клиента банка (ЮЛ/ИП) с их актуальными статусами и набором бизнес-реквизитов.
Протокол: HTTPS
Формат передачи данных: application/json; charset=utf-8
Аутентификация: JWT
Описание запроса (Request)
Метод и URI: GET /api/v1/clients/{id}/documents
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
Уникальный идентификатор запроса для сквозного логирования и трассировки
Параметры пути (Path Parameters)
Наименование
Тип данных
Обязательность
Описание
Пример
id
integer
Да
Уникальный системный идентификатор клиента в АБС банка
2000000020

Query-параметры (Фильтрация и пагинация)
Пример
GET /api/v1/clients/2000000020/documents?docType=PAYDOCBY&dateFrom=2026-11-01
Наименование
Тип данных
Обязательность
Описание
Пример
docType
string
Нет
Фильтр по коду типа документа
PAYDOCBY
statusId
integer (int32)
Нет
Фильтр по системному идентификатору статуса
17041
dateFrom
string (date)
Нет
Начало периода выборки (формат YYYY-MM-DD)
2026-11-01
dateTo
string (date)
Нет
Конец периода выборки (формат YYYY-MM-DD)
2026-11-23
isFavorite
boolean
Нет
Фильтр по признаку «Избранный документ»
false
limit
integer (int32)
Нет
Количество документов на странице (по умолчанию 20, макс. 100)
20
offset
integer (int32)
Нет
Смещение от начала списка (по умолчанию 0)
0
Описание ответа (Response)
Коды ответа
HTTP Код
Статус
Описание сценария
200
OK
Запрос выполнен успешно. Возвращен массив документов (если документов нет, возвращается [])
400
Bad Request
Некорректный формат id клиента, невалидные даты фильтрации или отсутствует заголовок X-Request-ID
401
Unauthorized
Отсутствует, невалиден или истек токен авторизации
403
Forbidden
У вызывающей системы или пользователя нет прав на просмотр документов данного клиента
404
Not Found
Клиент с указанным id не найден в системе
500
Internal Server Error
Внутренняя ошибка сервиса ДБО или таймаут при обращении к АБС
Пример тела ответа при ошибке (404 Not Found)
json
{
  "timestamp": "2026-11-23T06:30:00Z",
  "status": 404,
  "error": "Not Found",
  "message": "Клиент с id=2000000020 не найден",
  "path": "/api/v1/clients/2000000020/documents"
}
Структура тела успешного ответа (200 OK)
Корневой элемент ответа — массив объектов (array [object]). Описание полей каждого объекта документа:
Поле
Тип данных
Обязательность
Описание и бизнес-логика
Пример
[].id
integer (int64)
Да
Уникальный внутренний идентификатор документа в системе ДБО
20095191
[].docType
string
Да
Код типа электронного документа (PAYDOCBY — платежное поручение в белорусских рублях)
"PAYDOCBY"
[].attributes
array [object]
Да
Динамический массив бизнес-атрибутов документа в формате ключ-значение (EAV)
—
[].attributes[].enumName
string
Да
Системный код реквизита документа (см. справочник атрибутов ниже)
"PAYMENT_PURPOSE"
[].attributes[].value
string / null
Да
Значение реквизита, приведенное к строковому типу
"Оплата по договору"
[].status
object
Да
Объект текущего статуса обработки документа
—
[].status.id
integer (int32)
Да
Системный код статуса документа
17041
[].status.name
string
Да
Наименование статуса для отображения пользователю
"Исполнен"
[].status.businessDescription
string / null
Нет
Расширенное описание статуса или причина отказа банка (заполняется при отклонении)
null
[].status.iconName
string
Нет
Идентификатор иконки статуса для UI (Success, Warning, Error, InProgress)
"Success"
[].status.statusColor
string
Нет
HEX-код цвета бейджа статуса для UI
"#21A19A"
[].customerCreatorId
integer (int64)
Да
Идентификатор пользователя (сотрудника клиента), создавшего документ
30700047
[].postClientCreatorId
integer (int64)
Нет
Идентификатор должности / роли создателя в структуре организации клиента
1100000025
[].serviceType
string (Enum)
Да
Канал ДБО, через который создан документ (MOBILE_CLIENT, INTERNET_CLIENT)
"MOBILE_CLIENT"
[].isFavorite
boolean
Да
Признак добавления документа в «Избранное» (шаблоны)
false
Справочник атрибутов в массиве attributes (для docType = PAYDOCBY)
Значение enumName
Формат value
Описание реквизита
Пример
PAYMENT_TYPE
string (код)
Вид платежа / операции
"1"
PAYMENT_URGENCY
string (код)
Очередность платежа (согласно законодательству РБ)
"21"
CHARGES_TYPE
string (код)
Код оплаты банковских комиссий
"1"
COMMON_COLUMNS_DOC_DATE
DD.MM.YYYY
Дата составления документа
"10.11.2026"
COMMON_COLUMNS_DOC_NUMBER
string
Номер документа, присвоенный клиентом
"2026111"
COMMON_COLUMNS_DOC_REFERENCE
string
Уникальный референс проводки в АБС банка
"IFT0000020095191"
COMMON_COLUMNS_CUSTOMER_UNP
string (9 цифр)
УНП плательщика (клиента)
"300001736"
COMMON_COLUMNS_CUSTOMER_ACCOUNT
string (IBAN)
Счет списания плательщика
"BY69BPSB30121159460179330000"
COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE
string 
Цифровой код валюты счета/платежа (933 — BYN)
"933"
COMMON_COLUMNS_AMOUNT
decimal string
Сумма платежа с разделителем . и 2 знаками после запятой
"5000.00"
PAYMENT_PURPOSE
string
Назначение платежа
"Оплата по договору"
COMMON_COLUMNS_CONTRAGENT
string
Наименование бенефициара (контрагента)
"ООО АСТРА"
COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER
string
УНП / идентификационный номер бенефициара
"200000100"
COMMON_COLUMNS_CONTRAGENT_ACCOUNT
string (IBAN)
Счет зачисления бенефициара
"BY02BPSB30121962750139330000"
CONTRAGENT_BANK_NAME
string
Наименование банка бенефициара
"ОАО 'СБЕР БАНК' Г.МИНСК"
COMMON_COLUMNS_CONTRAGENT_BANK_BIC
string
БИК банка бенефициара
"BPSBBY2X"
COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE
string (ISO 3166-1)
Цифровой код страны банка бенефициара (112 — Беларусь)
"112"
COMMON_COLUMNS_DATE_RECEIVED
DD.MM.YYYY HH:mm:ss
Дата и время поступления документа в банк
"10.11.2026 14:22:22"
COMMON_COLUMNS_DATE_EXECUTION
DD.MM.YYYY HH:mm:ss
Дата и время фактического исполнения документа банком
"10.11.2026 14:24:16"
Пример тела успешного ответа (200 OK)
json
[
  {
    "id": 20095191,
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
        "value": "Оплата по договору"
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
        "value": "10.11.2026"
      },
      {
        "enumName": "COMMON_COLUMNS_DOC_NUMBER",
        "value": "2026111"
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
        "value": "10.11.2026 14:22:22"
      },
      {
        "enumName": "COMMON_COLUMNS_DATE_EXECUTION",
        "value": "10.11.2026 14:24:16"
      },
      {
        "enumName": "COMMON_COLUMNS_DOC_REFERENCE",
        "value": "IFT0000020095191"
      }
    ],
    "docType": "PAYDOCBY",
    "status": {
      "id": 17041,
      "name": "Исполнен",
      "businessDescription": null,
      "iconName": "Success",
      "statusColor": "#21A19A"
    },
    "customerCreatorId": 30700047,
    "postClientCreatorId": 1100000025,
    "serviceType": "MOBILE_CLIENT",
    "isFavorite": false
  }
]

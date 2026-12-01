"""Модели банковского API (mock). Источник правды — docs/spec/api-*.md.

ВЛАДЕЛЕЦ: lead. Меняется только через PR с пометкой [contracts] и записью в docs/decisions.md.
"""

from __future__ import annotations

from enum import IntEnum

from pydantic import BaseModel, ConfigDict, Field

# ---------- Справочники ----------


class StatusId(IntEnum):
    """Статусы документа. 17010/17015/17020/17041 — из спецификации, 17001/17050 — наше решение (D-002)."""

    DRAFT = 17001  # Черновик
    READY_TO_SIGN = 17010  # Готов к подписанию
    WAITING_SECOND_SIGN = 17015  # Ожидает вторую подпись
    ACCEPTED = 17020  # Принят банком
    EXECUTED = 17041  # Исполнен
    REJECTED = 17050  # Отклонен


STATUS_NAMES: dict[StatusId, str] = {
    StatusId.DRAFT: "Черновик",
    StatusId.READY_TO_SIGN: "Готов к подписанию",
    StatusId.WAITING_SECOND_SIGN: "Ожидает вторую подпись",
    StatusId.ACCEPTED: "Принят банком",
    StatusId.EXECUTED: "Исполнен",
    StatusId.REJECTED: "Отклонен",
}


class Attr:
    """Коды реквизитов платёжки PAYDOCBY (attributes[].enumName)."""

    PAYMENT_TYPE = "PAYMENT_TYPE"
    PAYMENT_URGENCY = "PAYMENT_URGENCY"
    CHARGES_TYPE = "CHARGES_TYPE"
    DOC_DATE = "COMMON_COLUMNS_DOC_DATE"
    DOC_NUMBER = "COMMON_COLUMNS_DOC_NUMBER"
    DOC_REFERENCE = "COMMON_COLUMNS_DOC_REFERENCE"
    CUSTOMER_UNP = "COMMON_COLUMNS_CUSTOMER_UNP"
    CUSTOMER_ACCOUNT = "COMMON_COLUMNS_CUSTOMER_ACCOUNT"
    CURRENCY_CODE = "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE"
    AMOUNT = "COMMON_COLUMNS_AMOUNT"
    PURPOSE = "PAYMENT_PURPOSE"
    CONTRAGENT = "COMMON_COLUMNS_CONTRAGENT"
    CONTRAGENT_UNP = "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER"
    CONTRAGENT_ACCOUNT = "COMMON_COLUMNS_CONTRAGENT_ACCOUNT"
    CONTRAGENT_BANK_NAME = "CONTRAGENT_BANK_NAME"
    CONTRAGENT_BIC = "COMMON_COLUMNS_CONTRAGENT_BANK_BIC"
    CONTRAGENT_COUNTRY = "COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE"
    DATE_RECEIVED = "COMMON_COLUMNS_DATE_RECEIVED"
    DATE_EXECUTION = "COMMON_COLUMNS_DATE_EXECUTION"


# Реквизиты, без которых черновик нельзя подписать (409 на /sign).
REQUIRED_FOR_SIGN = [
    Attr.CUSTOMER_ACCOUNT,
    Attr.AMOUNT,
    Attr.PURPOSE,
    Attr.CONTRAGENT,
    Attr.CONTRAGENT_UNP,
    Attr.CONTRAGENT_ACCOUNT,
]

# Системные реквизиты: клиент не может менять их через PATCH (400).
READ_ONLY_ATTRS = [Attr.DOC_REFERENCE, Attr.DATE_RECEIVED, Attr.DATE_EXECUTION, Attr.CUSTOMER_UNP]


# ---------- Клиенты ----------


class Branch(BaseModel):
    id: int
    bic: str | None = None  # у клиента 2000000034 в данных null
    nameBic: str


class ClientType(BaseModel):
    id: int | None = None  # в исходных данных встречается NULL
    nameShort: str
    description: str


class LawAddress(BaseModel):
    address: str
    country: str
    region: str | None = None
    zip: str | None = None


class Contacts(BaseModel):
    chiefName: str | None = None
    chiefPhone: str | None = None


class Client(BaseModel):
    id: int
    name: str
    branch: Branch
    unp: str
    type: ClientType
    lawAddress: LawAddress
    contacts: Contacts | None = None
    accounts: list[str] = Field(default_factory=list)


# ---------- Баланс ----------


class Currency(BaseModel):
    code: str  # "933"
    alphaCode: str  # "BYN"


class Balance(BaseModel):
    accountNumber: str
    clientId: int
    currency: Currency
    balance: str  # decimal-строка "15420.50" — считать через Decimal, НЕ float


# ---------- Контрагенты ----------


class Counterparty(BaseModel):
    counterparty_id: str
    name: str
    unp: str
    account: str
    bank: str
    bic: str


# ---------- Документы ----------


class DocAttribute(BaseModel):
    enumName: str
    value: str | None = None


class DocStatus(BaseModel):
    id: int
    name: str
    businessDescription: str | None = None
    iconName: str | None = None
    statusColor: str | None = None


class Document(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int
    docType: str = "PAYDOCBY"
    attributes: list[DocAttribute] = Field(default_factory=list)
    status: DocStatus
    customerCreatorId: int
    postClientCreatorId: int | None = None
    serviceType: str = "MOBILE_CLIENT"
    isFavorite: bool = False

    def attr(self, name: str) -> str | None:
        """Значение реквизита по enumName или None."""
        for a in self.attributes:
            if a.enumName == name:
                return a.value
        return None


class CreateDocumentRequest(BaseModel):
    docType: str = "PAYDOCBY"
    serviceType: str = "MOBILE_CLIENT"
    customerCreatorId: int


class CreateDocumentResponse(BaseModel):
    id: int


class PatchDocumentRequest(BaseModel):
    isFavorite: bool | None = None
    attributes: list[DocAttribute] = Field(default_factory=list)


class SignRequest(BaseModel):
    signerId: int
    postClientSignerId: int | None = None
    signType: str = "OTP_SMS"  # GOS_ECP | OTP_SMS — в симуляции OTP_SMS
    signature: str  # в симуляции: код подтверждения
    certificateSerial: str | None = None


class ApiError(BaseModel):
    """Единый формат ошибки для всех эндпоинтов (из спецификации)."""

    timestamp: str
    status: int
    error: str
    message: str
    path: str

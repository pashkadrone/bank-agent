"""FakeAgent — заглушка агента с заранее заготовленными ответами.

Нужна, чтобы веб-интерфейс (web/) можно было делать и проверять, пока настоящий агент не готов.
Используется по умолчанию (AGENT=fake), веб-интерфейс ходит в неё через agent/server.py.
Реализует contracts.agent.AgentProtocol. Банк и LLM НЕ вызывает.
"""

from __future__ import annotations

import os

from contracts.agent import (
    AgentResponse,
    Basis,
    OtpChallenge,
    PaymentDraft,
    ResponseKind,
    StepKind,
    TraceStep,
)


class FakeAgent:
    def __init__(self) -> None:
        self._last: dict[str, AgentResponse] = {}

    def handle(self, session_id: str, client_id: int, message: str) -> AgentResponse:
        text = message.lower()
        if "повтори" in text:
            resp = self._draft(client_id)
        elif "хватит" in text:
            resp = self._forecast()
        elif "переведи" in text and not any(ch.isdigit() for ch in text):
            resp = AgentResponse(
                kind=ResponseKind.CLARIFICATION,
                text="Укажите сумму и получателя — без этого я не смогу подготовить платёж.",
                trace=[
                    TraceStep(
                        n=1,
                        kind=StepKind.CLARIFY,
                        title="Не хватает суммы и получателя",
                        detail="Для платежа обязательны сумма и получатель, в запросе их нет.",
                        basis=Basis.GAP,
                    )
                ],
                suggestions=["Переведи 500 BYN ООО Альфа", "Повтори последний платёж Гамме"],
            )
        elif "500" in text and "ошиб" in text:
            resp = AgentResponse(
                kind=ResponseKind.ERROR,
                text="Сервис документов банка сейчас не отвечает (ошибка 500). "
                "Я не смог получить историю платежей. Попробовать ещё раз?",
                trace=[
                    TraceStep(
                        n=1,
                        kind=StepKind.ERROR,
                        title="Ошибка API документов",
                        source="GET /api/v1/clients/2000000020/documents",
                        http_status=500,
                        basis=Basis.FACT,
                    )
                ],
                suggestions=["Повторить"],
            )
        else:
            resp = self._search(client_id)
        self._last[session_id] = resp
        return resp

    def confirm(self, session_id: str, draft_id: str, approved: bool, otp: str | None = None) -> AgentResponse:
        otp_on = os.environ.get("OTP_ENABLED") == "1"  # D-011: SMS-шаг включается флагом, пока он не готов везде
        if approved and otp is None and otp_on:  # шаг 1 — «отправляем SMS»
            resp = AgentResponse(
                kind=ResponseKind.OTP_REQUIRED,
                text="Отправил SMS с кодом на +375 33 ***-**-52. Введите код из 6 цифр.",
                otp=OtpChallenge(
                    draft_id=draft_id,
                    phone_masked="+375 33 ***-**-52",
                    expires_in=120,
                    attempts_left=3,
                    demo_code="482913",
                ),  # fmt: skip
            )
            self._last[session_id] = resp
            return resp
        if approved and otp_on and otp != "482913":
            return AgentResponse(
                kind=ResponseKind.OTP_REQUIRED,
                text="Неверный код. Осталось попыток: 2.",
                otp=OtpChallenge(
                    draft_id=draft_id,
                    phone_masked="+375 33 ***-**-52",
                    expires_in=120,
                    attempts_left=2,
                    demo_code="482913",
                ),  # fmt: skip
            )
        if not approved:
            resp = AgentResponse(
                kind=ResponseKind.ANSWER,
                text="Хорошо, платёж **не отправлен**. Черновик сохранён, его можно удалить или изменить.",
                trace=[TraceStep(n=1, kind=StepKind.CONFIRMATION, title="Пользователь отказался", basis=Basis.USER)],
            )
        else:
            resp = AgentResponse(
                kind=ResponseKind.ANSWER,
                text=f"Платёж подписан и передан в банк. Статус: **Принят банком**. Документ №{draft_id}.",
                trace=[
                    TraceStep(n=1, kind=StepKind.CONFIRMATION, title="Пользователь подтвердил", basis=Basis.USER),
                    TraceStep(
                        n=2,
                        kind=StepKind.API_CALL,
                        title="Документ подписан",
                        source=f"POST /api/v1/clients/2000000020/documents/{draft_id}/sign",
                        http_status=200,
                    ),
                ],
            )
        self._last[session_id] = resp
        return resp

    def explain(self, session_id: str) -> AgentResponse:
        last = self._last.get(session_id)
        if last is None:
            return AgentResponse(kind=ResponseKind.ANSWER, text="Пока объяснять нечего — задайте вопрос.")
        lines = [f"{s.n}. **{s.title}** [{s.basis.value}] {s.detail}" for s in last.trace]
        return AgentResponse(
            kind=ResponseKind.ANSWER, text="Вот что я сделал:\n\n" + "\n".join(lines), trace=last.trace
        )

    # ---- заготовки ----

    def _search(self, client_id: int) -> AgentResponse:
        return AgentResponse(
            kind=ResponseKind.ANSWER,
            text="Последний платёж ООО Гамма: **18.11.2026**, **6 750,80 BYN**, "
            "«Оплата по счету № 91 от 15.11.2026 за оборудование».\n\n"
            "_Источник: API документов, документ №20095197._",
            trace=[
                TraceStep(n=1, kind=StepKind.INTENT, title="Намерение: найти платёж", basis=Basis.USER),
                TraceStep(
                    n=2,
                    kind=StepKind.API_CALL,
                    title="Получил историю платежей",
                    detail="6 документов за ноябрь 2026",
                    source=f"GET /api/v1/clients/{client_id}/documents",
                    http_status=200,
                ),
                TraceStep(n=3, kind=StepKind.DECISION, title="Выбрал самый поздний по дате платёж ООО Гамма"),
            ],
        )

    def _draft(self, client_id: int) -> AgentResponse:
        draft = PaymentDraft(
            draft_id="20099001",
            client_id=client_id,
            payer_account="BY02BPSB30121962750139330010",
            amount="6750.80",
            recipient_name="ООО Гамма",
            recipient_unp="200000103",
            recipient_account="BY02BPSB30121962750139330000",
            recipient_bank="ОАО 'СБЕР БАНК' Г.МИНСК",
            purpose="Оплата по счету № 91 от 15.11.2026 за оборудование",
            based_on_document_id=20095197,
            warnings=["Счёт получателя в платеже отличается от счёта в справочнике контрагентов"],
        )
        return AgentResponse(
            kind=ResponseKind.CONFIRMATION_REQUIRED,
            text="Черновик платежа подготовлен. Проверьте реквизиты и **подтвердите отправку**.",
            draft=draft,
            trace=[
                TraceStep(n=1, kind=StepKind.API_CALL, title="Нашёл прошлый платёж", source="GET .../documents"),
                TraceStep(n=2, kind=StepKind.API_CALL, title="Создал черновик", source="POST .../documents"),
                TraceStep(
                    n=3, kind=StepKind.API_CALL, title="Заполнил реквизиты", source="PATCH .../documents/20099001"
                ),
                TraceStep(n=4, kind=StepKind.CONFIRMATION, title="Жду подтверждения"),
            ],
        )

    def _forecast(self) -> AgentResponse:
        return AgentResponse(
            kind=ResponseKind.ANSWER,
            text="**Хватит.** Остаток 44 780,00 BYN; ожидаемые списания до конца месяца ≈ 18 391,30 BYN; "
            "останется ≈ 26 388,70 BYN.",
            trace=[
                TraceStep(n=1, kind=StepKind.API_CALL, title="Баланс по 2 счетам: 44 780,00 BYN", basis=Basis.FACT),
                TraceStep(
                    n=2,
                    kind=StepKind.CALCULATION,
                    title="Списания оценены по истории за ноябрь",
                    basis=Basis.ASSUMPTION,
                    detail="Предполагаю, что темп платежей сохранится. Запланированных платежей в данных нет.",
                ),
                TraceStep(n=3, kind=StepKind.CALCULATION, title="Поступлений в данных нет", basis=Basis.GAP),
            ],
        )

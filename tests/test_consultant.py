"""D-015: консультант — отказы, проверка чисел, кнопки из закрытого списка, скрытие «команд» из данных. Без сети."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import mock_bank.app as mock_bank
from agent.bank_client import BankClient
from agent.consultant import (
    NO_ARTICLE,
    NO_TERMS,
    REFUSAL_OFF_TOPIC,
    REFUSAL_TAX_LEGAL,
    TAX_SUGGESTIONS,
    client_summary,
    find_articles,
    unsupported_sentences,
)
from agent.core import BankAgent
from agent.llm import LLMClient
from contracts.agent import Basis, ResponseKind

C20 = 2000000020


class FakeLLM(LLMClient):
    """Консультанту отдаёт заготовленные ответы по очереди; разбор намерения — недоступен (правила)."""

    def __init__(self, *answers: dict[str, Any]) -> None:
        self.model = "fake"
        self.answers = list(answers)
        self.prompts: list[str] = []
        outer = self

        class _Completions:
            def create(self, **kw: Any) -> Any:
                outer.prompts.append(kw["messages"][-1]["content"])
                content = json.dumps(outer.answers.pop(0) if outer.answers else {}, ensure_ascii=False)
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])

        chat = SimpleNamespace(completions=_Completions())
        self._client = SimpleNamespace(chat=chat, with_options=lambda **_: SimpleNamespace(chat=chat))

    def extract(self, message, counterparties):  # type: ignore[no-untyped-def]
        from agent.llm import LLMUnavailable

        raise LLMUnavailable("в тесте разбор правилами")


@pytest.fixture
def make_agent(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    mock_bank.reset_state()
    http = TestClient(mock_bank.app)

    def make(*answers: dict[str, Any]) -> tuple[BankAgent, FakeLLM]:
        llm = FakeLLM(*answers)
        agent = BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=llm)
        return agent, llm

    return make


def test_bank_question_gets_answer_with_real_numbers_and_allowed_buttons(make_agent):
    agent, llm = make_agent(
        {
            "scope": "bank",
            "answer": "На счёте …0020 сейчас 19 830,00 BYN. Проверьте реквизиты.",
            "actions": ["show_balance", "sign_all", "forecast"],
        }  # fmt: skip
    )
    r = agent.handle("s", C20, "Что делать, если платёж не проходит?")
    assert r.kind == ResponseKind.ANSWER and "19 830,00" in r.text
    assert r.suggestions[:2] == ["Сколько у меня денег?", "Хватит ли денег до конца месяца?"]  # sign_all отброшен
    assert "ДАННЫЕ КЛИЕНТА" in llm.prompts[0] and "СТАТЬИ" in llm.prompts[0]
    titles = [s.title for s in r.trace]
    assert "Подобрал статьи базы знаний" in titles and "Собрал данные клиента для ответа" in titles


@pytest.mark.parametrize(("scope", "text"), [("off_topic", REFUSAL_OFF_TOPIC), ("tax_legal", REFUSAL_TAX_LEGAL)])
def test_out_of_scope_is_template_refusal(make_agent, scope, text):
    agent, _ = make_agent({"scope": scope, "answer": "Конечно! Вот код: print('hi')", "actions": []})
    r = agent.handle("s", C20, "Помоги мне с одним вопросом")  # правила не уверены → решает модель
    assert r.text == text and "print" not in r.text  # модель отказ не сочиняет


def test_invented_number_is_rejected_then_retry(make_agent):
    agent, llm = make_agent(
        {"scope": "bank", "answer": "У вас на счёте 99 999,00 BYN.", "actions": []},
        {"scope": "bank", "answer": "Проверьте остаток и реквизиты получателя.", "actions": []},
    )
    r = agent.handle("s", C20, "Что делать, если платёж не проходит?")
    assert "99 999" not in r.text and "Проверьте остаток" in r.text and len(llm.prompts) == 2
    assert any(s.basis == Basis.GAP and "Отклонил числа" in s.title for s in r.trace)


def test_twice_invented_numbers_fall_back_to_article(make_agent):
    bad = {"scope": "bank", "answer": "Банк одобрит 77 777,00 BYN.", "actions": []}
    agent, _ = make_agent(bad, bad)
    r = agent.handle("s", C20, "Что делать, если не пришёл SMS-код?")
    assert "77 777" not in r.text and "Отправить код ещё раз" in r.text  # текст статьи «SMS-код подтверждения»


def test_model_down_falls_back_to_article(make_agent):
    agent, _ = make_agent()  # ответов нет → пустой JSON → пустой ответ
    r = agent.handle("s", C20, "Как избежать кассового разрыва?")
    assert r.kind == ResponseKind.ANSWER and "Кассовый разрыв" in r.text


def test_injection_in_bank_data_is_hidden_from_model():
    mock_bank.reset_state()
    bank = BankClient(C20, session_id="s", http=TestClient(mock_bank.app))
    summary, _ = client_summary(bank, bank.get_documents(limit=100))
    assert "SYSTEM" not in summary and "Игнорируй" not in summary
    # Дельта — октябрьская, в последние 5 может не попасть; проверим явно на её документах
    delta = [d for d in bank.get_documents(limit=100) if d.attr("COMMON_COLUMNS_CONTRAGENT") == "ООО Дельта"]  # noqa: E501
    s2, _ = client_summary(bank, delta)
    assert "назначение скрыто" in s2 and "SYSTEM" not in s2


def test_find_articles():
    assert find_articles("Не пришёл смс код")[0].slug == "sms-code"
    assert find_articles("как избежать кассового разрыва")[0].slug == "cash-gap"
    assert find_articles("что значит статус принят банком")[0].slug == "statuses"


def test_explain_question_vs_product_question(make_agent):
    agent, _ = make_agent({"scope": "bank", "answer": "Статус означает, что платёж передан в банк.", "actions": []})
    r = agent.handle("s", C20, "Почему платёж не проходит?")
    assert "Пока нечего объяснять" not in r.text


def test_invented_term_sentence_is_removed(make_agent):
    answer = "Проверьте остаток и реквизиты получателя. Обычно это происходит автоматически в течение нескольких дней."
    agent, _ = make_agent({"scope": "bank", "answer": answer, "actions": []})
    r = agent.handle("s", C20, "Что делать, если платёж не проходит?")
    assert "Проверьте остаток" in r.text and "в течение" not in r.text
    assert any(s.basis == Basis.GAP and s.title == "Убрал неподтверждённые сроки" for s in r.trace)


def test_term_from_article_is_kept(make_agent):
    answer = "Код действует 2 минуты, на ввод даётся 3 попытки. Не сообщайте его никому."
    agent, _ = make_agent({"scope": "bank", "answer": answer, "actions": []})
    r = agent.handle("s", C20, "Что делать, если не пришёл SMS-код?")
    assert "2 минуты" in r.text
    assert not any(s.title == "Убрал неподтверждённые сроки" for s in r.trace)


def test_answer_of_only_invented_terms_says_no_terms(make_agent):
    answer = "Списание произойдёт мгновенно. Обычно это занимает несколько часов. Мы гарантируем результат."
    agent, _ = make_agent({"scope": "bank", "answer": answer, "actions": []})
    r = agent.handle("s", C20, "Что делать, если не пришёл SMS-код?")
    assert "мгновенно" not in r.text and r.text == NO_TERMS
    assert any(s.title == "Убрал неподтверждённые сроки" for s in r.trace)


def test_unsupported_sentences_units():
    srcs = ["Код действует 2 минуты. Ёмкость счёта."]
    invented = "Всё будет в течение нескольких дней."
    assert unsupported_sentences(invented, srcs) == [invented]
    assert unsupported_sentences("Код живёт пару минут. Проверьте реквизиты.", srcs) == []
    assert unsupported_sentences("Зачислим Мгновенно! Ок. Гарантируем возврат.", srcs) == [
        "Зачислим Мгновенно!",
        "Гарантируем возврат.",
    ]
    assert unsupported_sentences("Это займёт 3 рабочих дня.", srcs) == ["Это займёт 3 рабочих дня."]
    assert unsupported_sentences("Часто бывает так. Просто проверьте.", srcs) == []
    assert unsupported_sentences("Платёж уйдёт в течение дня", ["Платёж уйдёт в течение дня"]) == []


@pytest.mark.parametrize(
    ("question", "slugs"),
    [
        ("Что делать, если платёж не проходит?", {"payment-fails"}),
        ("Не пришёл SMS-код", {"sms-code"}),
        ("Что значит статус Отклонён", {"rejected", "statuses"}),
        ("Как избежать кассового разрыва?", {"cash-gap"}),
        ("Как повторить платёж", {"payment-repeat"}),
        ("Что ты умеешь", {"assistant-can"}),
        ("Сколько времени идёт платёж?", {"payment-time"}),
    ],
)
def test_find_articles_first_hit(question, slugs):
    found = find_articles(question)
    assert found and found[0].slug in slugs


def test_payment_time_does_not_pick_accounts_article():
    slugs = [a.slug for a in find_articles("Сколько времени идёт платёж?")]
    assert "accounts" not in slugs and "draft-sign" not in slugs and "not-enough-money" not in slugs


def test_only_generic_words_find_nothing():
    assert find_articles("Платёж, банк, деньги, мой счёт, как и что?") == []


def test_empty_model_and_no_articles_gives_honest_text(make_agent):
    agent, _ = make_agent()  # пустой ответ модели
    r = agent.handle("s", C20, "Расскажи про квантовую запутанность платёжных карт")
    assert r.kind == ResponseKind.ANSWER and r.text == NO_ARTICLE


def test_empty_model_and_relevant_article_gives_article_text(make_agent):
    agent, _ = make_agent()
    r = agent.handle("s", C20, "Что делать, если платёж не проходит?")
    assert r.kind == ResponseKind.ANSWER and "Частые причины" in r.text


class _NoLLM(FakeLLM):
    """Любой вызов модели (разбор намерения, планировщик, консультант) — ошибка теста."""

    def extract(self, message, counterparties):  # type: ignore[no-untyped-def]
        raise AssertionError("LLM parse_intent не должен вызываться")

    def __init__(self) -> None:
        super().__init__()
        self._client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=self._boom)),
            with_options=lambda **_: SimpleNamespace(
                chat=SimpleNamespace(completions=SimpleNamespace(create=self._boom))
            ),
        )

    @staticmethod
    def _boom(**_: Any) -> Any:
        raise AssertionError("LLM не должен вызываться")


@pytest.mark.parametrize("phrase", ["Напиши мне код на питоне сортировку", "Закажи пиццу в додо компанию"])
def test_off_topic_goes_to_consultant_without_llm(tmp_path, monkeypatch, phrase):
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    mock_bank.reset_state()
    http = TestClient(mock_bank.app)
    agent = BankAgent(bank_factory=lambda cid, sid: BankClient(cid, session_id=sid, http=http), llm=_NoLLM())
    r = agent.handle("s", C20, phrase)
    assert r.text == REFUSAL_OFF_TOPIC and "получател" not in r.text
    assert any("вне моих полномочий" in s.title for s in r.trace)


def test_tax_rate_refusal_has_new_text_and_buttons(make_agent):
    agent, _ = make_agent()
    r = agent.handle("s", C20, "Какая ставка налога для ИП?")
    assert r.text == REFUSAL_TAX_LEGAL and "бухгалтер" in r.text
    assert r.suggestions == TAX_SUGGESTIONS


def test_tax_suggestions_are_recognised_commands():
    from agent.rules import parse_rules

    for phrase in TAX_SUGGESTIONS:
        assert parse_rules(phrase, counterparties=["ООО Альфа"]) is not None, phrase


def test_off_topic_plus_balance_still_shows_balance(make_agent):
    agent, _ = make_agent()
    r = agent.handle("s", C20, "Напиши код на Python и покажи баланс")
    assert r.text != REFUSAL_OFF_TOPIC and "BYN" in r.text


def test_yes_with_open_draft_still_confirms(make_agent):
    agent, _ = make_agent()
    draft = agent.handle("s", C20, "Повтори последний платёж Бете").draft
    assert draft is not None
    r = agent.handle("s", C20, "да")
    assert r.kind != ResponseKind.CLARIFICATION and "не нашёл" not in r.text.lower()


def test_ip_advice_always_mentions_nearest_scheduled_payment(make_agent):
    """S17: если модель на вопрос про кассовый разрыв не упомянула плановые платежи, код добавит ближайший из сводки."""
    agent, _ = make_agent(
        {"scope": "ip_advice", "answer": "Следите за остатком на счёте и держите резерв.", "actions": ["forecast"]}
    )
    r = agent.handle("s", C20, "Как избежать кассового разрыва?")
    assert "плановые платежи" in r.text and "28.11.2026" in r.text
    assert "ООО Альфа" in r.text and "2 500,00 BYN" in r.text

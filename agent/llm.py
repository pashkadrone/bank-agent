"""Разбор запроса через локальную LLM (Ollama, openai-SDK). ВЛАДЕЛЕЦ: lead.

LLM только ИЗВЛЕКАЕТ куски текста; суммы и даты нормализует код (agent/intents.py).
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import openai

from agent.intents import Intent, IntentType, normalize_amount, normalize_period
from agent.rules import resolve_counterparty_text


class LLMUnavailable(Exception):
    """LLM недоступна, ответила слишком долго или вернула непригодный ответ."""


RETRY_DELAY_S = 1.5  # пауза перед единственным повтором (тесты обнуляют)
LLM_LOG_PATH = Path(__file__).resolve().parent.parent / "logs" / "llm.jsonl"


def _write_llm_log(
    caller: str, kwargs: dict[str, Any], started: float, answer: str | None, exc: Exception | None
) -> None:
    """Одна строка в logs/llm.jsonl (без промпта). Любая ошибка записи глотается. LLM_LOG=0 — выключено."""
    try:
        if os.environ.get("LLM_LOG", "1") == "0":
            return
        chars = sum(len(str(m.get("content") or "")) for m in kwargs.get("messages") or [])
        row = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "caller": caller,
            "model": str(kwargs.get("model")),
            "ms": int((time.monotonic() - started) * 1000),
            "ok": exc is None,
            "error": type(exc).__name__ if exc is not None else None,
            "prompt_chars": chars,
            "answer": answer[:500] if answer is not None else None,
        }
        LLM_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LLM_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 — журнал никогда не роняет ответ
        pass


def chat_with_retry(client: Any, *, caller: str, **kwargs: Any) -> Any:
    """chat.completions.create с 1 повтором на 500/обрыв соединения (не на таймаут и не на 4xx) и журналом."""
    started = time.monotonic()
    try:
        try:
            resp = client.chat.completions.create(**kwargs)
        except openai.APITimeoutError:
            raise
        except (openai.InternalServerError, openai.APIConnectionError):
            time.sleep(RETRY_DELAY_S)
            resp = client.chat.completions.create(**kwargs)
    except Exception as exc:
        _write_llm_log(caller, kwargs, started, None, exc)
        raise
    try:
        answer: str | None = resp.choices[0].message.content or ""
    except Exception:  # noqa: BLE001
        answer = None
    _write_llm_log(caller, kwargs, started, answer, None)
    return resp


_TYPES = [t.value for t in IntentType if t not in (IntentType.CONFIRM_YES, IntentType.CONFIRM_NO)]

_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": _TYPES},
        "counterparty": {"type": ["string", "null"]},
        "amount_text": {"type": ["string", "null"]},
        "period_text": {"type": ["string", "null"]},
        "purpose": {"type": ["string", "null"]},
    },
    "required": ["type", "counterparty", "amount_text", "period_text", "purpose"],
    "additionalProperties": False,
}

_SYSTEM_PROMPT = """Ты разбираешь запросы пользователя к банковскому ассистенту ИП. Язык запросов — русский.
Ты ТОЛЬКО извлекаешь поля из фразы. Ничего не считай, не выдумывай, не переводи числа в цифры.
Отвечай строго одним JSON-объектом с полями:
- type: одно из find_payment (найти платёж), repeat_payment (повторить прошлый платёж), new_payment (перевести,
  оплатить, скинуть деньги, создать платёж), forecast (хватит ли денег, прогноз), balance (сколько денег, остаток),
  explain (почему так решил, объясни), unknown (не подходит ничего).
- counterparty: получатель так, как написал пользователь («Гамме», «Рогам и копытам»); null, если не назван или
  сказано обобщённо («поставщику», «контрагенту», «кому-нибудь»).
- amount_text: кусок текста с суммой целиком, включая копейки, как есть («1 250,50», «пятьсот», «-500», «1.5к»,
  «150 рублей 50 копеек»); иначе null.
- period_text: кусок текста с периодом («за октябрь», «в прошлом месяце», «за неделю»); иначе null.
- purpose: назначение платежа («за доставку»); иначе null. Период назначением не является.
Список известных контрагентов клиента: {names}.

Примеры:
Фраза: Найди мой последний платёж поставщику
{{"type":"find_payment","counterparty":null,"amount_text":null,"period_text":null,"purpose":null}}
Фраза: Повтори последний платёж Гамме
{{"type":"repeat_payment","counterparty":"Гамме","amount_text":null,"period_text":null,"purpose":null}}
Фраза: Хватит ли мне денег до конца месяца?
{{"type":"forecast","counterparty":null,"amount_text":null,"period_text":null,"purpose":null}}
Фраза: скинь Альфе 300
{{"type":"new_payment","counterparty":"Альфе","amount_text":"300","period_text":null,"purpose":null}}
Фраза: Оплати Бете 1 250,50 за доставку
{{"type":"new_payment","counterparty":"Бете","amount_text":"1 250,50","period_text":null,"purpose":"за доставку"}}
Фраза: Переведи денег
{{"type":"new_payment","counterparty":null,"amount_text":null,"period_text":null,"purpose":null}}
Фраза: Найди платёж Альфе за октябрь
{{"type":"find_payment","counterparty":"Альфе","amount_text":null,"period_text":"за октябрь","purpose":null}}
Фраза: сколько у меня денег
{{"type":"balance","counterparty":null,"amount_text":null,"period_text":null,"purpose":null}}
Фраза: Почему ты так решил?
{{"type":"explain","counterparty":null,"amount_text":null,"period_text":null,"purpose":null}}
"""


def _in_message(fragment: str, message: str) -> bool:
    """Каждое слово фрагмента (его основа — первые 4 символа, цифры — целиком) встречается во фразе."""
    msg = re.sub(r"\s+", " ", message.lower().replace("ё", "е"))
    msg_compact = msg.replace(" ", "")
    for word in re.findall(r"[\w.,-]+", fragment.lower().replace("ё", "е")):
        if any(ch.isdigit() for ch in word):
            if word.strip(".,") not in msg_compact:
                return False
        elif len(word) > 2 and word[:4] not in msg:
            return False
    return True


class LLMClient:
    def __init__(self, timeout: float | None = None) -> None:
        self.model = os.environ.get("LLM_MODEL", "eriktonon/qwen3.8-uncensored")
        self._client = openai.OpenAI(
            base_url=os.environ.get("LLM_BASE_URL", "http://127.0.0.1:11434/v1"),
            api_key="ollama",
            timeout=timeout if timeout is not None else float(os.environ.get("LLM_TIMEOUT", "8")),
            max_retries=0,
        )

    def _complete(self, message: str, names: Sequence[str], response_format: dict[str, Any]) -> str:
        prompt = _SYSTEM_PROMPT.format(names=", ".join(names) if names else "неизвестны")
        resp = chat_with_retry(
            self._client,
            caller="extract",
            model=self.model,
            temperature=0,
            messages=[{"role": "system", "content": prompt}, {"role": "user", "content": f"Фраза: {message}"}],
            response_format=response_format,  # type: ignore[arg-type]
        )
        return resp.choices[0].message.content or ""

    def extract(self, message: str, counterparties: Sequence[str]) -> Intent:
        schema_format = {
            "type": "json_schema",
            "json_schema": {"name": "intent", "schema": _SCHEMA, "strict": True},
        }
        try:
            try:
                content = self._complete(message, counterparties, schema_format)
            except (openai.BadRequestError, openai.UnprocessableEntityError):
                content = self._complete(message, counterparties, {"type": "json_object"})
        except openai.OpenAIError as exc:
            raise LLMUnavailable(f"LLM недоступна: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 — любые сетевые сбои трактуем как недоступность
            raise LLMUnavailable(f"Ошибка обращения к LLM: {exc}") from exc
        return self._to_intent(content, counterparties, message)

    @staticmethod
    def _to_intent(content: str, counterparties: Sequence[str], message: str) -> Intent:
        # qwen3-подобные модели пишут рассуждения в <think>…</think> — выбрасываем, берём первый JSON-объект.
        text = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL)
        text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
        if not text.startswith("{") and (m := re.search(r"\{.*\}", text, flags=re.DOTALL)):
            text = m.group(0)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMUnavailable("LLM вернула невалидный JSON") from exc
        if not isinstance(data, dict) or data.get("type") not in _TYPES:
            raise LLMUnavailable("LLM вернула неизвестный тип намерения")

        def field(name: str) -> str | None:
            value = data.get(name)
            value = value.strip() or None if isinstance(value, str) else None
            # Защита от выдумок: извлечённый кусок обязан быть в исходной фразе (по основам слов).
            if value is not None and not _in_message(value, message):
                return None
            return value

        amount_text = field("amount_text")
        period_text = field("period_text")
        period_from, period_to = normalize_period(period_text)
        return Intent(
            type=IntentType(data["type"]),
            counterparty=resolve_counterparty_text(field("counterparty"), counterparties),
            amount=normalize_amount(amount_text),
            amount_text=amount_text,
            purpose=field("purpose"),
            period_from=period_from,
            period_to=period_to,
            period_text=period_text,
            source="llm",
        )

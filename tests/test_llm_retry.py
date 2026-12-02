"""B-27/B-28: повтор запроса к LLM и журнал logs/llm.jsonl."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import openai
import pytest

from agent import llm

_REQ = httpx.Request("POST", "http://x/v1/chat/completions")


def _resp(code: int) -> httpx.Response:
    return httpx.Response(code, request=_REQ)


def _ok(text: str = "ответ") -> SimpleNamespace:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


class FakeClient:
    def __init__(self, *results: object) -> None:
        self.results = list(results)
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: object) -> object:
        self.calls += 1
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "RETRY_DELAY_S", 0)
    monkeypatch.setattr(llm, "LLM_LOG_PATH", tmp_path / "logs" / "llm.jsonl")
    monkeypatch.delenv("LLM_LOG", raising=False)


def _call(client: FakeClient):
    return llm.chat_with_retry(
        client, caller="extract", model="m", messages=[{"role": "user", "content": "СЕКРЕТНЫЙ ПРОМПТ"}]
    )


def _rows(tmp_path) -> list[dict]:
    path = tmp_path / "logs" / "llm.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_500_then_success() -> None:
    c = FakeClient(openai.InternalServerError("boom", response=_resp(500), body=None), _ok())
    assert _call(c).choices[0].message.content == "ответ"
    assert c.calls == 2


def test_500_twice_raises() -> None:
    err = openai.InternalServerError("boom", response=_resp(500), body=None)
    c = FakeClient(err, err)
    with pytest.raises(openai.InternalServerError):
        _call(c)
    assert c.calls == 2


def test_connection_error_retried() -> None:
    c = FakeClient(openai.APIConnectionError(request=_REQ), _ok())
    _call(c)
    assert c.calls == 2


def test_timeout_not_retried() -> None:
    c = FakeClient(openai.APITimeoutError(request=_REQ), _ok())
    with pytest.raises(openai.APITimeoutError):
        _call(c)
    assert c.calls == 1


def test_400_not_retried() -> None:
    c = FakeClient(openai.BadRequestError("bad", response=_resp(400), body=None), _ok())
    with pytest.raises(openai.BadRequestError):
        _call(c)
    assert c.calls == 1


def test_log_row(tmp_path) -> None:
    _call(FakeClient(_ok("привет")))
    (row,) = _rows(tmp_path)
    assert set(row) == {"ts", "caller", "model", "ms", "ok", "error", "prompt_chars", "answer"}
    assert row["caller"] == "extract" and row["model"] == "m" and row["ok"] is True and row["error"] is None
    assert row["prompt_chars"] == len("СЕКРЕТНЫЙ ПРОМПТ") and row["answer"] == "привет"
    assert "СЕКРЕТНЫЙ" not in (tmp_path / "logs" / "llm.jsonl").read_text(encoding="utf-8")


def test_log_failure_row(tmp_path) -> None:
    with pytest.raises(openai.BadRequestError):
        _call(FakeClient(openai.BadRequestError("bad", response=_resp(400), body=None)))
    (row,) = _rows(tmp_path)
    assert row["ok"] is False and row["error"] == "BadRequestError" and row["answer"] is None


def test_log_disabled(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LLM_LOG", "0")
    _call(FakeClient(_ok()))
    assert not (tmp_path / "logs").exists()


def test_log_unwritable_does_not_break(tmp_path, monkeypatch) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setattr(llm, "LLM_LOG_PATH", blocker / "llm.jsonl")
    assert _call(FakeClient(_ok())).choices[0].message.content == "ответ"

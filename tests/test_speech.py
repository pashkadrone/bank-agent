"""Тесты голосового ввода (D-010): быстрые — без модели; тест с реальной Whisper — pytest -m llm."""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent import speech
from agent.server import app

client = TestClient(app)


def test_empty_audio() -> None:
    with pytest.raises(speech.SpeechError, match="Пустая запись"):
        speech.transcribe(b"")


def test_too_big_audio() -> None:
    with pytest.raises(speech.SpeechError, match="10 МБ"):
        speech.transcribe(b"0" * (speech.MAX_BYTES + 1))


def test_garbage_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenModel:
        def transcribe(self, *args: object, **kwargs: object) -> None:
            raise RuntimeError("invalid data")

    monkeypatch.setattr(speech, "get_model", lambda: BrokenModel())
    with pytest.raises(speech.SpeechError, match="Не удалось прочитать аудио"):
        speech.transcribe(b"not an audio file", "x.webm")


def test_too_long_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    class Info:
        duration = 61.0

    class LongModel:
        def transcribe(self, *args: object, **kwargs: object) -> tuple[list, Info]:
            return [], Info()

    monkeypatch.setattr(speech, "get_model", lambda: LongModel())
    with pytest.raises(speech.SpeechError, match="60 секунд"):
        speech.transcribe(b"data", "x.webm")


def test_endpoint_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = speech.TranscriptionResult(text="повтори последний платёж", duration_s=2.5, model="small")
    monkeypatch.setattr(speech, "transcribe", lambda data, filename=None: fake)
    r = client.post("/api/transcribe", files={"file": ("a.webm", b"abc", "audio/webm")})
    assert r.status_code == 200
    assert r.json() == {"text": "повтори последний платёж", "duration_s": 2.5, "model": "small"}


def test_endpoint_audit_has_no_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    fake = speech.TranscriptionResult(text="секретная фраза", duration_s=1.0, model="small")
    monkeypatch.setattr(speech, "transcribe", lambda data, filename=None: fake)
    client.post("/api/transcribe", files={"file": ("a.webm", b"abc", "audio/webm")})
    log = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert "voice_transcribed" in log
    assert "секретная" not in log


def test_endpoint_speech_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(data: bytes, filename: str | None = None) -> None:
        raise speech.SpeechError("Пустая запись")

    monkeypatch.setattr(speech, "transcribe", boom)
    r = client.post("/api/transcribe", files={"file": ("a.webm", b"", "audio/webm")})
    assert r.status_code == 400
    assert r.json() == {"detail": "Пустая запись"}


def test_endpoint_unexpected_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(data: bytes, filename: str | None = None) -> None:
        raise RuntimeError("секретный трейсбек")

    monkeypatch.setattr(speech, "transcribe", boom)
    r = client.post("/api/transcribe", files={"file": ("a.webm", b"abc", "audio/webm")})
    assert r.status_code == 500
    assert r.json() == {"detail": "Распознавание временно недоступно"}


@pytest.mark.llm
def test_real_whisper(tmp_path: Path) -> None:
    """Реальная модель на речи, сгенерированной macOS `say`. Печатает время 1-го и 2-го вызова (pytest -s)."""
    if shutil.which("say") is None:
        pytest.skip("Нужна macOS `say` для генерации речи")
    wav = tmp_path / "phrase.wav"
    subprocess.run(
        ["say", "-v", "Milena", "--data-format=LEI16@16000", "-o", str(wav), "Повтори последний платёж Гамме"],
        check=True,
    )
    data = wav.read_bytes()
    times = []
    for _ in range(2):
        t0 = time.perf_counter()
        result = speech.transcribe(data, wav.name)
        times.append(time.perf_counter() - t0)
    print(f"\nТекст: {result.text!r}; 1-й вызов {times[0]:.1f} с, 2-й {times[1]:.1f} с; модель {result.model}")
    text = result.text.lower()
    assert "плат" in text
    assert "гамм" in text


def test_gpu_failure_falls_back_to_cpu(monkeypatch):
    """MPS экспериментальный: сбой распознавания на видеочипе → повтор на процессоре, пользователь не замечает."""
    from types import SimpleNamespace

    from agent import speech

    class Broken:
        def transcribe(self, *a, **k):
            raise IndexError("vector")

    class Cpu:
        def transcribe(self, *a, **k):
            return iter([SimpleNamespace(text=" Повтори последний платёж Гамме ")]), SimpleNamespace(duration=2.0)

    monkeypatch.setattr(speech, "_model", Broken())
    monkeypatch.setattr(speech, "_device", "mps")
    monkeypatch.setattr(speech, "_load", lambda gpu: Cpu())
    r = speech.transcribe(b"RIFF....", "x.wav")
    assert r.text == "Повтори последний платёж Гамме" and isinstance(speech._model, Cpu)

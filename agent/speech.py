"""Локальное распознавание речи (Whisper через faster-whisper). ВЛАДЕЛЕЦ: lead. Решение D-010.

Аудио не сохраняется и никуда не отправляется: байты живут только в памяти (или во временном файле на время
декодирования, который сразу удаляется). Модель грузится лениво, один раз на процесс.
Веса скачиваются при первом запуске: uv run tasks.py whisper.
"""

from __future__ import annotations

import logging
import os
import platform
import tempfile
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel

MAX_BYTES = 10 * 1024 * 1024
MAX_DURATION_S = 60.0
LANGUAGE = "ru"
# Подсказка модели: банковская лексика и имена из демо-данных. Связные предложения; голый список слов (с «повтори
# последний платёж» и BYN) заставлял small терять начало фразы — проверено на реальной модели.
INITIAL_PROMPT = (
    "Банковские операции: платёж, перевод, контрагент, остаток. Контрагенты: ООО Альфа, ООО Бета, ООО Гамма."
)

_model: Any = None
_device = "cpu"
_lock = threading.Lock()
log = logging.getLogger(__name__)


class SpeechError(Exception):
    """Ошибка распознавания с понятным русским сообщением (показывается пользователю)."""


class TranscriptionResult(BaseModel):
    text: str
    duration_s: float
    model: str


def model_name() -> str:
    return os.environ.get("WHISPER_MODEL", "small")


def _use_gpu() -> bool:
    """WHISPER_DEVICE: auto (по умолчанию) — видеочип Apple Silicon (MPS), если он есть; cpu — всегда процессор."""
    wanted = os.environ.get("WHISPER_DEVICE", "auto").lower()
    return wanted in ("auto", "mps") and platform.system() == "Darwin" and platform.machine() == "arm64"


def _load(gpu: bool) -> Any:
    from faster_whisper import WhisperModel

    global _device
    if gpu:
        try:
            # MPS в ctranslate2 экспериментальный: float16 падает, int8_float16 работает (~2 с на фразу у turbo).
            model = WhisperModel(model_name(), device="mps", compute_type="int8_float16")
            _device = "mps"
            return model
        except Exception as exc:  # noqa: BLE001 — нет MPS / не поддержано: работаем на процессоре
            log.warning("Whisper на видеочипе не запустился (%s) — использую процессор", exc)
    _device = "cpu"
    return WhisperModel(model_name(), device="cpu", compute_type="int8")


def get_model() -> Any:
    """Модель Whisper: загружается при первом обращении, потокобезопасно, один раз на процесс."""
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                _model = _load(_use_gpu())
    return _model


def _fallback_to_cpu() -> Any:
    """Сбой распознавания на видеочипе → один раз перезагрузить модель на процессоре."""
    global _model
    with _lock:
        if _device != "cpu":
            log.warning("Whisper: сбой на видеочипе — переключаюсь на процессор")
            _model = _load(False)
    return _model


def _run(model: Any, path: Path) -> tuple[str, float]:
    segments, info = model.transcribe(
        str(path), language=LANGUAGE, beam_size=1, vad_filter=True, initial_prompt=INITIAL_PROMPT
    )
    return " ".join(s.text.strip() for s in segments).strip(), float(info.duration)


def preload() -> str:
    """Загрузить (и при необходимости скачать) модель заранее. Возвращает имя модели."""
    get_model()
    return model_name()


def transcribe(data: bytes, filename: str | None = None) -> TranscriptionResult:
    if not data:
        raise SpeechError("Пустая запись. Нажмите на микрофон и скажите фразу ещё раз.")
    if len(data) > MAX_BYTES:
        raise SpeechError("Файл слишком большой (больше 10 МБ). Запишите более короткую фразу.")

    suffix = Path(filename).suffix if filename else ""
    path: Path | None = None
    try:
        # PyAV читает контейнер надёжнее из файла (webm/ogg), поэтому пишем во временный файл и сразу удаляем.
        with tempfile.NamedTemporaryFile(suffix=suffix or ".audio", delete=False) as tmp:
            tmp.write(data)
            path = Path(tmp.name)
        model = get_model()
        try:
            try:
                text, duration = _run(model, path)
            except Exception:
                if _device == "cpu":
                    raise
                text, duration = _run(_fallback_to_cpu(), path)  # тот же файл, повтор на процессоре
            if duration > MAX_DURATION_S:
                raise SpeechError("Запись длиннее 60 секунд. Скажите фразу короче.")
        except SpeechError:
            raise
        except Exception as exc:
            raise SpeechError("Не удалось прочитать аудио. Запишите фразу ещё раз.") from exc
    finally:
        if path is not None:
            path.unlink(missing_ok=True)
    return TranscriptionResult(text=text, duration_s=round(duration, 2), model=model_name())

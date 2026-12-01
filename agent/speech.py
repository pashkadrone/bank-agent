"""Локальное распознавание речи (Whisper через faster-whisper). ВЛАДЕЛЕЦ: lead. Решение D-010.

Аудио не сохраняется и никуда не отправляется: байты живут только в памяти (или во временном файле на время
декодирования, который сразу удаляется). Модель грузится лениво, один раз на процесс.
Веса скачиваются при первом запуске: uv run tasks.py whisper.
"""

from __future__ import annotations

import os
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
_lock = threading.Lock()


class SpeechError(Exception):
    """Ошибка распознавания с понятным русским сообщением (показывается пользователю)."""


class TranscriptionResult(BaseModel):
    text: str
    duration_s: float
    model: str


def model_name() -> str:
    return os.environ.get("WHISPER_MODEL", "small")


def get_model() -> Any:
    """Модель Whisper: загружается при первом обращении, потокобезопасно, один раз на процесс."""
    global _model
    if _model is None:
        with _lock:
            if _model is None:
                from faster_whisper import WhisperModel

                _model = WhisperModel(model_name(), device="cpu", compute_type="int8")
    return _model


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
            segments, info = model.transcribe(
                str(path),
                language=LANGUAGE,
                beam_size=1,
                vad_filter=True,
                initial_prompt=INITIAL_PROMPT,
            )
            duration = float(info.duration)
            if duration > MAX_DURATION_S:
                raise SpeechError("Запись длиннее 60 секунд. Скажите фразу короче.")
            text = " ".join(s.text.strip() for s in segments).strip()
        except SpeechError:
            raise
        except Exception as exc:
            raise SpeechError("Не удалось прочитать аудио. Запишите фразу ещё раз.") from exc
    finally:
        if path is not None:
            path.unlink(missing_ok=True)
    return TranscriptionResult(text=text, duration_s=round(duration, 2), model=model_name())

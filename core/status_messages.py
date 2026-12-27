# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Editable messages emitted by shared core operations."""

from __future__ import annotations

from typing import NamedTuple


class Message(NamedTuple):
    code: str
    english: str
    spanish: str


class StatusText(str):
    code: str
    values: dict[str, str | int]

    def __new__(cls, message: Message, **values: str | int) -> StatusText:
        text = super().__new__(cls, message.english.format(**values))
        text.code = message.code
        text.values = values
        return text


# Keep codes and named placeholders unchanged; edit the display text.
CHECK_RUNNING = Message("job.check_running", "Checking ComfyUI...", "Comprobando ComfyUI...")
COMFY_RUNNING = Message("core.comfy_running", "ComfyUI is running", "ComfyUI está en ejecución")
STARTING_COMFY = Message("core.starting_comfy", "Starting ComfyUI...", "Iniciando ComfyUI...")
COMFY_STARTING = Message("core.comfy_starting", "ComfyUI is starting...", "ComfyUI está iniciando...")
WAITING_COMFY = Message("core.waiting_comfy", "Waiting for ComfyUI ({elapsed}s)...",
                        "Esperando a ComfyUI ({elapsed}s)...")
COMFY_STOPPED = Message("core.comfy_stopped", "Checking pulse... Time of death: {time}.",
                        "Comprobando el pulso... Hora de la muerte: {time}.")
COMFY_STOP_UNCONFIRMED = Message("core.comfy_stop_unconfirmed",
                                 "ComfyUI shutdown could not be confirmed.",
                                 "No se pudo confirmar que ComfyUI se haya cerrado.")
PREPARING_FRAME = Message("core.preparing_frame", "Preparing {slot} frame {current}/{total}...",
                          "Preparando fotograma {slot} {current}/{total}...")
RESULT_EXISTS = Message("job.result_exists", "Result already exists", "El resultado ya existe")
SAVING_IMAGE = Message("core.saving_image", "Saving image {current}/{total}",
                       "Guardando imagen {current}/{total}")
SAVING_FRAME = Message("core.saving_frame", "Saving frame {current}/{total}",
                       "Guardando fotograma {current}/{total}")

_BY_CODE = {entry.code: entry for entry in (
    CHECK_RUNNING, COMFY_RUNNING, STARTING_COMFY, COMFY_STARTING, WAITING_COMFY,
    COMFY_STOPPED, COMFY_STOP_UNCONFIRMED,
    PREPARING_FRAME, RESULT_EXISTS, SAVING_IMAGE, SAVING_FRAME,
)}


def localize(message: StatusText, language: str) -> str:
    entry = _BY_CODE[message.code]
    return (entry.spanish if language == "es" else entry.english).format(**message.values)

# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Compile a single interpreted Comfy node plus bridge LoadImage/SaveImage helpers."""

from __future__ import annotations

from typing import Any

from .nodespec import NodeSpec

MAIN_ID = "1"
LOAD_PREFIX = "cb_in_"
SAVE_PREFIX = "cb_out_"


def compile_single_node(
    spec: NodeSpec,
    widget_values: dict[str, Any],
    image_files: dict[str, str],
) -> dict[str, Any]:
    """Return an API-format prompt.

    `image_files` maps IMAGE/MASK input names to uploaded ComfyUI filenames.
    LoadImage / SaveImage nodes are infrastructure, not user nodes.
    """
    prompt: dict[str, Any] = {}
    main_inputs: dict[str, Any] = {}

    for inp in spec.inputs:
        if inp.kind == "widget":
            if inp.name in widget_values:
                main_inputs[inp.name] = widget_values[inp.name]
            elif inp.required and inp.default is not None:
                main_inputs[inp.name] = inp.default
            continue
        if inp.type in {"IMAGE", "MASK"} and inp.name in image_files:
            load_id = f"{LOAD_PREFIX}{inp.name}"
            prompt[load_id] = {
                "class_type": "LoadImage",
                "inputs": {"image": image_files[inp.name]},
            }
            # LoadImage: output 0 = IMAGE, output 1 = MASK
            index = 1 if inp.type == "MASK" else 0
            main_inputs[inp.name] = [load_id, index]

    for name, value in widget_values.items():
        if name not in main_inputs:
            main_inputs[name] = value

    prompt[MAIN_ID] = {"class_type": spec.class_type, "inputs": main_inputs}

    if spec.is_output_node:
        return prompt

    for i, out in spec.image_outputs():
        save_id = f"{SAVE_PREFIX}{out.name}"
        prompt[save_id] = {
            "class_type": "SaveImage",
            "inputs": {
                "images": [MAIN_ID, i],
                "filename_prefix": "genpulse",
            },
        }
    return prompt


def first_history_image(history: dict[str, Any]) -> dict[str, Any] | None:
    outputs = history.get("outputs") or {}
    # Prefer our SaveImage helpers, then any node that produced images.
    ordered_ids = [k for k in outputs if str(k).startswith(SAVE_PREFIX)]
    ordered_ids += [k for k in outputs if k not in ordered_ids]
    for node_id in ordered_ids:
        node_out = outputs[node_id] or {}
        images = node_out.get("images") or []
        if images:
            return images[0]
    return None

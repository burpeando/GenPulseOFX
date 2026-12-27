# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Map the universal OFX slots onto a NodeSpec's widgets and IMAGE links."""

from __future__ import annotations

import json
from typing import Any

from .nodespec import NodeSpec


def parse_extra(extra: Any) -> dict[str, Any]:
    if extra is None or extra == "":
        return {}
    if isinstance(extra, dict):
        return extra
    if not isinstance(extra, str):
        return {}
    extra = extra.strip()
    if not extra:
        return {}
    try:
        data = json.loads(extra)
    except json.JSONDecodeError as exc:
        raise ValueError(f"extra JSON is invalid: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("extra JSON must be an object")
    return data


def map_widgets(
    spec: NodeSpec,
    floats: list[Any],
    ints: list[Any],
    bools: list[Any],
    strings: list[Any],
    extra: Any,
) -> dict[str, Any]:
    extra_obj = parse_extra(extra)
    values: dict[str, Any] = {}
    fi = ii = bi = si = 0
    for inp in spec.widgets():
        if inp.type == "FLOAT":
            val = floats[fi] if fi < len(floats) else inp.default
            fi += 1
        elif inp.type == "INT":
            val = ints[ii] if ii < len(ints) else inp.default
            ii += 1
            if val is not None:
                val = int(val)
        elif inp.type == "BOOLEAN":
            val = bools[bi] if bi < len(bools) else inp.default
            bi += 1
            val = bool(val)
        elif inp.type == "STRING":
            val = strings[si] if si < len(strings) else inp.default
            si += 1
        elif inp.type == "COMBO":
            val = inp.default
        else:
            val = inp.default
        if inp.name in extra_obj:
            val = extra_obj[inp.name]
        values[inp.name] = val
    for name, val in extra_obj.items():
        values[name] = val
    return values


def map_image_slots(spec: NodeSpec, inputs: dict[str, str]) -> dict[str, str]:
    """Match Image1..ImageN (sorted) to IMAGE/MASK link inputs in spec order."""
    slots = []
    for key, path in inputs.items():
        if not path:
            continue
        slots.append((key, path))

    def slot_key(item: tuple[str, str]) -> tuple[int, str]:
        name = item[0]
        prefix = "Image"
        if name.startswith(prefix) and name[len(prefix) :].isdigit():
            return (int(name[len(prefix) :]), name)
        return (10_000, name)

    slots.sort(key=slot_key)
    links = spec.link_inputs()
    image_links = [i for i in links if i.type in {"IMAGE", "MASK"}]
    mapped: dict[str, str] = {}
    for slot, inp in zip(slots, image_links):
        mapped[inp.name] = slot[1]
    return mapped

# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Normalized NodeSpec: ComfyUI object_info minus host/version quirks."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any

PRIMITIVE_TYPES = {"INT", "FLOAT", "BOOLEAN", "STRING", "COMBO"}
HIDDEN_INPUT_NAMES = {
    "prompt",
    "extra_pnginfo",
    "unique_id",
    "dynprompt",
    "output_dir",
    "workflow",
}


@dataclass
class InputSpec:
    name: str
    type: str
    kind: str  # "link" | "widget"
    required: bool = True
    default: Any = None
    min: float | None = None
    max: float | None = None
    step: float | None = None
    multiline: bool = False
    options: list[Any] | None = None
    tooltip: str | None = None


@dataclass
class OutputSpec:
    name: str
    type: str
    is_list: bool = False


@dataclass
class NodeSpec:
    class_type: str
    display_name: str
    category: str
    is_output_node: bool = False
    inputs: list[InputSpec] = field(default_factory=list)
    outputs: list[OutputSpec] = field(default_factory=list)
    spec_hash: str = ""

    def widgets(self, type_name: str | None = None) -> list[InputSpec]:
        out = [i for i in self.inputs if i.kind == "widget"]
        if type_name:
            out = [i for i in out if i.type == type_name]
        return out

    def link_inputs(self, type_name: str | None = None) -> list[InputSpec]:
        out = [i for i in self.inputs if i.kind == "link"]
        if type_name:
            wanted = {type_name}
            if type_name == "IMAGE":
                wanted.add("MASK")
            out = [i for i in out if i.type in wanted]
        return out

    def image_outputs(self) -> list[tuple[int, OutputSpec]]:
        return [(i, o) for i, o in enumerate(self.outputs) if o.type in {"IMAGE", "MASK"}]


def _extra(spec: list[Any]) -> dict[str, Any]:
    if len(spec) > 1 and isinstance(spec[1], dict):
        return spec[1]
    return {}


def _parse_type(spec: list[Any]) -> tuple[str, dict[str, Any], list[Any] | None]:
    extra = _extra(spec)
    type_field = spec[0] if spec else "UNKNOWN"
    if isinstance(type_field, list):
        return "COMBO", extra, list(type_field)
    return str(type_field), extra, extra.get("options") if isinstance(extra.get("options"), list) else None


def _kind(type_name: str, extra: dict[str, Any]) -> str:
    if extra.get("forceInput"):
        return "link"
    if type_name in PRIMITIVE_TYPES:
        return "widget"
    return "link"


def _default(type_name: str, extra: dict[str, Any], options: list[Any] | None) -> Any:
    if "default" in extra:
        return extra["default"]
    if type_name == "INT":
        return 0
    if type_name == "FLOAT":
        return 0.0
    if type_name == "BOOLEAN":
        return False
    if type_name == "COMBO" and options:
        return options[0]
    if type_name == "STRING":
        return ""
    return None


def _inputs_from_group(
    group: dict[str, Any], required: bool
) -> list[InputSpec]:
    result: list[InputSpec] = []
    if not isinstance(group, dict):
        return result
    for name, raw in group.items():
        if name in HIDDEN_INPUT_NAMES:
            continue
        if not isinstance(raw, list):
            raw = [raw]
        type_name, extra, options = _parse_type(raw)
        result.append(
            InputSpec(
                name=name,
                type=type_name,
                kind=_kind(type_name, extra),
                required=required,
                default=_default(type_name, extra, options),
                min=extra.get("min"),
                max=extra.get("max"),
                step=extra.get("step"),
                multiline=bool(extra.get("multiline", False)),
                options=options,
                tooltip=extra.get("tooltip"),
            )
        )
    return result


def _ordered_names(entry: dict[str, Any]) -> list[str] | None:
    order = entry.get("input_order")
    if not isinstance(order, dict):
        return None
    names: list[str] = []
    for key in ("required", "optional"):
        group = order.get(key)
        if isinstance(group, list):
            names.extend(str(n) for n in group)
    return names or None


def normalize_node(class_type: str, entry: dict[str, Any]) -> NodeSpec:
    raw_input = entry.get("input") or {}
    inputs = _inputs_from_group(raw_input.get("required") or {}, True)
    inputs += _inputs_from_group(raw_input.get("optional") or {}, False)

    ordered = _ordered_names(entry)
    if ordered:
        rank = {name: i for i, name in enumerate(ordered)}
        inputs.sort(key=lambda inp: rank.get(inp.name, 10_000))

    out_types = list(entry.get("output") or [])
    out_names = list(entry.get("output_name") or [])
    out_lists = list(entry.get("output_is_list") or [])
    outputs: list[OutputSpec] = []
    for i, type_name in enumerate(out_types):
        name = out_names[i] if i < len(out_names) else str(type_name)
        is_list = bool(out_lists[i]) if i < len(out_lists) else False
        outputs.append(OutputSpec(name=str(name), type=str(type_name), is_list=is_list))

    spec = NodeSpec(
        class_type=class_type,
        display_name=str(entry.get("display_name") or entry.get("name") or class_type),
        category=str(entry.get("category") or ""),
        is_output_node=bool(entry.get("output_node", False)),
        inputs=inputs,
        outputs=outputs,
    )
    spec.spec_hash = hash_spec(spec)
    return spec


def spec_to_dict(spec: NodeSpec) -> dict[str, Any]:
    return asdict(spec)


def spec_from_dict(data: dict[str, Any]) -> NodeSpec:
    inputs = [InputSpec(**inp) for inp in data.get("inputs") or []]
    outputs = [OutputSpec(**out) for out in data.get("outputs") or []]
    return NodeSpec(
        class_type=data["class_type"],
        display_name=data.get("display_name") or data["class_type"],
        category=data.get("category") or "",
        is_output_node=bool(data.get("is_output_node", False)),
        inputs=inputs,
        outputs=outputs,
        spec_hash=data.get("spec_hash") or "",
    )


def hash_spec(spec: NodeSpec) -> str:
    payload = {
        "class_type": spec.class_type,
        "inputs": [asdict(i) for i in spec.inputs],
        "outputs": [asdict(o) for o in spec.outputs],
        "is_output_node": spec.is_output_node,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]

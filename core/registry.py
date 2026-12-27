# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""object_info -> NodeSpec catalog, persisted on disk, with a simple diff."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .nodespec import NodeSpec, normalize_node, spec_from_dict, spec_to_dict
from .paths import catalog_path


@dataclass
class CatalogDiff:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)

    def empty(self) -> bool:
        return not (self.added or self.removed or self.modified)


@dataclass
class Catalog:
    nodes: dict[str, NodeSpec]
    catalog_hash: str = ""
    fetched_at: str = ""
    source_url: str = ""

    def get(self, class_type: str) -> NodeSpec | None:
        return self.nodes.get(class_type)


def _hash_catalog(nodes: dict[str, NodeSpec]) -> str:
    import hashlib

    parts = [f"{k}:{v.spec_hash}" for k, v in sorted(nodes.items())]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def normalize_object_info(object_info: dict[str, Any]) -> Catalog:
    nodes = {
        class_type: normalize_node(class_type, entry)
        for class_type, entry in object_info.items()
        if isinstance(entry, dict)
    }
    return Catalog(nodes=nodes, catalog_hash=_hash_catalog(nodes))


def diff_catalogs(old: Catalog | None, new: Catalog) -> CatalogDiff:
    if old is None:
        return CatalogDiff(added=sorted(new.nodes))
    old_keys = set(old.nodes)
    new_keys = set(new.nodes)
    modified = [
        name
        for name in sorted(old_keys & new_keys)
        if old.nodes[name].spec_hash != new.nodes[name].spec_hash
    ]
    return CatalogDiff(
        added=sorted(new_keys - old_keys),
        removed=sorted(old_keys - new_keys),
        modified=modified,
    )


def save_catalog(catalog: Catalog, path: Path | None = None) -> Path:
    path = path or catalog_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "catalog_hash": catalog.catalog_hash,
        "fetched_at": catalog.fetched_at,
        "source_url": catalog.source_url,
        "nodes": {k: spec_to_dict(v) for k, v in catalog.nodes.items()},
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def load_catalog(path: Path | None = None) -> Catalog | None:
    path = path or catalog_path()
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    nodes_raw = payload.get("nodes") or {}
    nodes = {k: spec_from_dict(v) for k, v in nodes_raw.items()}
    return Catalog(
        nodes=nodes,
        catalog_hash=payload.get("catalog_hash") or _hash_catalog(nodes),
        fetched_at=payload.get("fetched_at") or "",
        source_url=payload.get("source_url") or "",
    )


def stamp(catalog: Catalog, source_url: str) -> Catalog:
    catalog.fetched_at = datetime.now(timezone.utc).isoformat()
    catalog.source_url = source_url
    catalog.catalog_hash = _hash_catalog(catalog.nodes)
    return catalog

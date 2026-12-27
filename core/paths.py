# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Shared locations for cache and the on-disk catalog."""

from __future__ import annotations

import os
from pathlib import Path


def _local_app_data() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local)
    return Path(os.environ.get("TEMP", "."))


def app_data_dir() -> Path:
    return _local_app_data() / "GenPulse"


def config_path() -> Path:
    env = os.environ.get("GENPULSE_CONFIG")
    if env:
        return Path(env)
    return app_data_dir() / "config.json"


def logs_dir() -> Path:
    return app_data_dir() / "logs"


def cache_root() -> Path:
    env = os.environ.get("GENPULSE_CACHE")
    if env:
        return Path(env)
    return app_data_dir() / "cache"


def catalog_path() -> Path:
    env = os.environ.get("GENPULSE_CATALOG")
    if env:
        return Path(env)
    return app_data_dir() / "catalog" / "v1.json"


def comfy_url() -> str:
    # Imported lazily: config.py reads config_path() from this module.
    from core.config import load_config

    return load_config().comfy_url

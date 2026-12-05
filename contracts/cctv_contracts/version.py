"""Workspace version: the root ``package.json``, else ``APP_VERSION``, else ``dev``.

The root ``package.json`` is the single source of truth. A source checkout reads it directly; a
container image has no ``package.json`` next to the installed packages, so its build passes the
version in as the ``APP_VERSION`` build argument instead.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

PACKAGE_JSON = "package.json"
VERSION_KEY = "version"
VERSION_ENV = "APP_VERSION"
UNKNOWN_VERSION = "dev"
WORKSPACE_ROOT = Path(__file__).resolve().parents[2]


def package_version(path: Path) -> str | None:
    """The ``version`` field of a ``package.json``, or ``None`` when it is missing or unreadable."""
    try:
        version = json.loads(path.read_text(encoding="utf-8")).get(VERSION_KEY)
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(version, str) or not version.strip():
        return None
    return version.strip()


@lru_cache(maxsize=1)
def app_version() -> str:
    return package_version(WORKSPACE_ROOT / PACKAGE_JSON) or os.environ.get(VERSION_ENV, "").strip() or UNKNOWN_VERSION

"""Discover a package's modules, so features plug in without editing shared files."""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterable
from types import ModuleType


def discover(package: str, path: Iterable[str]) -> tuple[ModuleType, ...]:
    """Import every public module of ``package`` found on ``path``, in name order."""
    found = sorted(m.name for m in pkgutil.iter_modules(list(path)) if not m.name.startswith("_"))
    return tuple(importlib.import_module(f"{package}.{name}") for name in found)

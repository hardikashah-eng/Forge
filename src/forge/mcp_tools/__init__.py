"""MCP tools that are discovered, not added by editing ``forge/mcp_server.py``.

A module here defines ``TOOLS`` (the tool names it adds) and ``register(server)``, which
defines them with ``@server.tool()``. The tool-list test checks every name in ``TOOLS``
is served, so features that add different tools don't edit the same lines. See
CONTRIBUTING.md.
"""

from __future__ import annotations

import importlib
import pkgutil
from functools import cache
from types import ModuleType
from typing import Any


@cache
def modules() -> tuple[ModuleType, ...]:
    found = sorted(m.name for m in pkgutil.iter_modules(__path__) if not m.name.startswith("_"))
    return tuple(importlib.import_module(f"{__name__}.{name}") for name in found)


def register_all(server: Any) -> None:
    for module in modules():
        module.register(server)


def names() -> set[str]:
    return {name for module in modules() for name in getattr(module, "TOOLS", ())}

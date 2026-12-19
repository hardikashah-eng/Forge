"""MCP tools that are discovered, not added by editing ``forge/mcp_server.py``.

A module here defines ``TOOLS`` (the tool names it adds) and ``register(server)``, which
defines them with ``@server.tool()``. The tool-list test checks every name in ``TOOLS``
is served, so features that add different tools don't edit the same lines. See
CONTRIBUTING.md.
"""

from __future__ import annotations

from functools import cache
from types import ModuleType
from typing import Any

from forge.plugins import discover


@cache
def modules() -> tuple[ModuleType, ...]:
    """The tool modules in this package, in name order."""
    return discover(__name__, __path__)


def register_all(server: Any) -> None:
    """Define every module's tools on ``server``."""
    for module in modules():
        module.register(server)


def names() -> set[str]:
    """Every tool name the modules declare in ``TOOLS``."""
    return {name for module in modules() for name in getattr(module, "TOOLS", ())}

"""Commands and hooks that are discovered, not wired in by editing ``forge/cli.py``.

A feature adds one module to this package instead of editing shared files, so pull
requests that add different features don't conflict. A module may define any of:

``add_parsers(sub)``
    register its own subcommands on the top-level parser;
``run(args) -> int | None``
    handle its subcommands (return None for any other command);
``add_score_options(parser)`` / ``before_score(args)`` / ``score_extras(args, card) -> str``
    add options to ``forge score``, act before scoring, and append Markdown to the
    scorecard (never to the score or the fingerprint);
``add_post_options(parser)`` / ``post_note(args, token, gate) -> str``
    add options to ``forge post`` and a note at the top of the posted scorecard;
``adjust_status(args, gate, state, description) -> (state, description)``
    change the commit status ``forge post`` is about to set (e.g. shadow mode).

Modules run in name order. See CONTRIBUTING.md.
"""

from __future__ import annotations

import argparse
from functools import cache
from types import ModuleType
from typing import Any

from forge.plugins import discover


@cache
def modules() -> tuple[ModuleType, ...]:
    """The command modules in this package, in name order."""
    return discover(__name__, __path__)


def _each(hook: str) -> list[Any]:
    return [getattr(m, hook) for m in modules() if callable(getattr(m, hook, None))]


def add_parsers(sub: Any) -> None:
    """Let every module register its subcommands."""
    for hook in _each("add_parsers"):
        hook(sub)


def add_score_options(parser: argparse.ArgumentParser) -> None:
    """Let every module add options to ``forge score``."""
    for hook in _each("add_score_options"):
        hook(parser)


def add_post_options(parser: argparse.ArgumentParser) -> None:
    """Let every module add options to ``forge post``."""
    for hook in _each("add_post_options"):
        hook(parser)


def run(args: argparse.Namespace) -> int | None:
    """Run a module's subcommand; None if no module handles ``args.command``."""
    for hook in _each("run"):
        handled = hook(args)
        if handled is not None:
            return int(handled)
    return None


def before_score(args: argparse.Namespace) -> None:
    """Let every module act before ``forge score`` scores (e.g. point at evidence)."""
    for hook in _each("before_score"):
        hook(args)


def score_extras(args: argparse.Namespace, card: Any) -> str:
    """Markdown the modules append to the scorecard; never part of the score."""
    return "".join(str(hook(args, card)) for hook in _each("score_extras"))


def post_note(args: argparse.Namespace, token: str, gate: str | None) -> str:
    """Notes the modules put at the top of the posted scorecard."""
    return "".join(str(hook(args, token, gate)) for hook in _each("post_note"))


def adjust_status(
    args: argparse.Namespace, gate: str | None, state: str, description: str
) -> tuple[str, str]:
    """Let modules change the status ``forge post`` sets, in name order."""
    for hook in _each("adjust_status"):
        state, description = hook(args, gate, state, description)
    return state, description

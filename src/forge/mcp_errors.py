"""MCP tool failures the caller can fix are reported with their reason.

The MCP SDK treats any exception a tool raises, other than its own ``ToolError``, as a
crash: the agent sees only ``Error executing tool <name>``. Most of Forge's failures are
nothing of the kind. A base revision that doesn't resolve, a path that doesn't exist or a
suite, registry, evidence or change-set file that doesn't validate is the caller's to fix,
and the agent can only fix it if it is told what went wrong. ``ForgeServer`` passes those
on as tool errors with their message; anything else stays hidden, as the SDK intends.
"""

from __future__ import annotations

import logging
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from forge.gitutil import GitError
from forge.spec import SpecError

logger = logging.getLogger(__name__)

# Failures that come from what the caller passed or pointed at: git (revisions, not a
# repository), a spec Forge can't verify, files that can't be read (OSError) and files or
# arguments that don't validate (ValueError: JSON, pydantic, SuiteError, RegistryError).
INPUT_ERRORS: tuple[type[Exception], ...] = (GitError, SpecError, OSError, ValueError)


def input_error(exc: BaseException) -> Exception | None:
    """The caller-fixable error behind a failed tool call, or None if it was a crash."""
    cause = exc.__cause__ if isinstance(exc, UnexpectedToolError) else None
    return cause if isinstance(cause, INPUT_ERRORS) else None


class ForgeServer(MCPServer[Any]):
    """An MCP server whose tools report caller-fixable failures with their reason."""

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        """Call a tool; an input error comes back as a ``ToolError`` that names it."""
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError as exc:
            cause = input_error(exc)
            if cause is None:
                raise
            logger.debug("Tool %r failed on its input", name, exc_info=cause)
            message = f"Error executing tool {name}: {type(cause).__name__}: {cause}"
            raise ToolError(message) from cause

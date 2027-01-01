"""Read-only automotive replay evidence analysis."""

from typing import Any

from forge.automotive import analyze

TOOLS = ("analyze_drive_replay",)


def register(server: Any) -> None:
    @server.tool()  # type: ignore[untyped-decorator]
    def analyze_drive_replay(skill: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Analyze paired DRIVE exports in memory. See docs/automotive.md for the schema."""
        return analyze(skill, payload)

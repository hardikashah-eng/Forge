"""Operator-owned, bounded live probes for a development bench."""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, model_validator

from forge.hil import Id, Strict


class Probe(Strict):
    vendor: Literal["trace32", "winidea", "nsight", "sanitizer"]
    executable: str
    args: list[str] = Field(default_factory=list)
    tool: Id | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def checked(self) -> Self:
        if not Path(self.executable).is_absolute():
            raise ValueError("pin an absolute vendor executable")
        if self.vendor == "trace32" and self.tool != "trace32_get_status":
            raise ValueError("TRACE32 status only")
        if self.vendor == "winidea" and not self.tool:
            raise ValueError("configure an audited read-only status tool")
        if self.vendor in {"nsight", "sanitizer"} and (self.args or self.arguments or self.tool):
            raise ValueError("fixed NVIDIA commands only")
        return self


class Capture(Strict):
    bench: Id
    session: Id
    probes: list[Probe] = Field(min_length=1, max_length=8)


async def mcp_status(probe: Probe) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import CallToolResult

    spec = StdioServerParameters(command=probe.executable, args=probe.args)
    async with stdio_client(spec) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = (await session.list_tools()).tools
        selected = next((t for t in tools if t.name == probe.tool), None)
        if selected is None:
            raise ValueError("tool absent")
        if probe.vendor == "winidea" and (
            not selected.annotations or selected.annotations.read_only_hint is not True
        ):
            raise ValueError("missing read-only annotation")
        response = await session.call_tool(selected.name, probe.arguments)
        if not isinstance(response, CallToolResult) or response.is_error:
            raise ValueError("probe failed")
        return response.model_dump(mode="json", by_alias=True, exclude_none=True)


async def nvidia(probe: Probe) -> dict[str, Any]:
    args = (
        ["sessions", "list", "--output-format", "json"]
        if probe.vendor == "nsight"
        else ["--version"]
    )
    proc = await asyncio.create_subprocess_exec(
        probe.executable, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        out, _ = await proc.communicate()
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode or len(out) > 262144:
        raise ValueError("invalid probe output")
    return (
        {"sessions": json.loads(out)}
        if probe.vendor == "nsight"
        else {"version": out.decode().strip()}
    )


async def observe(p: Probe) -> dict[str, Any]:
    event: dict[str, Any] = {"vendor": p.vendor, "started_ns": time.time_ns(), "tool": p.tool}
    try:
        async with asyncio.timeout(12):
            result = await (mcp_status(p) if p.tool else nvidia(p))
            if len(json.dumps(result, allow_nan=False)) > 262144:
                raise ValueError("oversize response")
            event.update(status="observed", data=result)
    except Exception as exc:
        event.update(status="unknown", error=type(exc).__name__)
    event["finished_ns"] = time.time_ns()
    return event


async def capture(config: Capture) -> dict[str, Any]:
    events = await asyncio.gather(*(observe(p) for p in config.probes))
    return {"bench": config.bench, "session": config.session, "events": events}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    config = Capture.model_validate_json(parser.parse_args().config.read_bytes())
    report = asyncio.run(capture(config))
    print(json.dumps(report))
    return int(any(e["status"] != "observed" for e in report["events"]))


if __name__ == "__main__":
    raise SystemExit(main())

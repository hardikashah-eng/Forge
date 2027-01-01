"""Local Linux scheduler, memory and thermal observations for a Farm worker."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any


def read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return None


def sample(pid: int, proc: Path = Path("/proc"), sysroot: Path = Path("/sys")) -> dict[str, Any]:
    if pid < 1:
        raise ValueError("expected positive PID")
    cpu = read(proc / "stat")
    mem = read(proc / "meminfo")
    tasks = proc / str(pid) / "task"
    return {
        "time_ns": time.time_ns(),
        "pid": pid,
        "cpu_jiffies": cpu.splitlines()[0] if cpu else None,
        "meminfo": [
            s
            for s in (mem or "").splitlines()
            if s.startswith(("MemAvailable:", "MemTotal:", "SwapFree:"))
        ],
        "schedstat": {p.parent.name: read(p) for p in tasks.glob("*/schedstat")},
        "thermal_millidegrees": {
            p.parent.name: read(p) for p in (sysroot / "class/thermal").glob("thermal_zone*/temp")
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int)
    parser.add_argument("--count", type=int, choices=range(1, 61), default=2, metavar="N")
    args = parser.parse_args()
    for i in range(args.count):
        if i:
            time.sleep(1)
        print(json.dumps(sample(args.pid)), flush=True)


if __name__ == "__main__":
    main()

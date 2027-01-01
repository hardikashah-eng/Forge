"""Summarize Nsight SQLite copy events starting in one aligned time window."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def copies(path: Path, start_ns: int, end_ns: int) -> dict[str, float]:
    """Count each transfer once by start time, across all contexts in the export."""
    if end_ns <= start_ns:
        raise ValueError("expected a positive time window")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        table = db.execute("SELECT type FROM sqlite_master WHERE name='CUPTI_ACTIVITY_KIND_MEMCPY'")
        if table.fetchone() != ("table",):
            raise ValueError("missing Nsight CUDA memcpy table")
        rows = db.execute(
            'SELECT start, "end", bytes FROM CUPTI_ACTIVITY_KIND_MEMCPY '
            "WHERE start >= ? AND start < ?",
            (start_ns, end_ns),
        )
        total = duration = 0
        for start, stop, size in rows:
            if any(type(v) is not int for v in (start, stop, size)) or stop < start or size < 0:
                raise ValueError("invalid transfer event")
            total += size
            duration += stop - start
    return {"copy_mb": total / 1e6, "copy_ms": duration / 1e6}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("start_ns", type=int)
    parser.add_argument("end_ns", type=int)
    args = parser.parse_args()
    try:
        print(json.dumps(copies(args.export, args.start_ns, args.end_ns)))
    except (ValueError, sqlite3.Error, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

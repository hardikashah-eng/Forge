"""Single-pool HIL reconciler with a local transactional backend or HTTPS bridge."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

from forge.hil import Decision, Policy, Pool, transition


def local(db: sqlite3.Connection, pool_id: str, now: int, p: Policy, apply: bool) -> Decision:
    with db:
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        row = db.execute("SELECT data FROM state WHERE id=1").fetchone()
        if row is None:
            raise ValueError("missing scheduler snapshot")
        current = Pool.model_validate_json(row[0])
        if current.pool != pool_id:
            raise ValueError("pool mismatch")
        new, d = transition(current, now, p)
        if apply and d.actions:
            db.execute(
                "INSERT INTO audit VALUES(?,?,?,?)",
                (current.revision, now, row[0], d.model_dump_json()),
            )
            db.execute("UPDATE state SET data=? WHERE id=1", (new.model_dump_json(),))
        return d


def init(path: Path, fixture: Path) -> None:
    data = Pool.model_validate_json(fixture.read_bytes())
    path.touch(exist_ok=False, mode=0o600)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE state(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT NOT NULL)")
        db.execute(
            "CREATE TABLE audit(revision INTEGER PRIMARY KEY, at_s INTEGER,"
            " before_json TEXT, decision TEXT)"
        )
        db.execute("INSERT INTO state VALUES(1,?)", (data.model_dump_json(),))


def remote(endpoint: str, pool_id: str, p: Policy, apply: bool) -> Decision:
    url = urlsplit(endpoint)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("use a fixed HTTPS pool URL")
    token = os.environ.get("FORGE_HIL_TOKEN")
    if not token:
        raise ValueError("missing FORGE_HIL_TOKEN")
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    with closing(HTTPSConnection(url.hostname, url.port, timeout=10)) as conn:
        conn.request("GET", url.path or "/", headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"snapshot rejected {response.status}")
        current = Pool.model_validate_json(response.read(8_000_001))
        if current.pool != pool_id:
            raise ValueError("pool mismatch")
        now = int(time.time())
        _, d = transition(current, now, p)
        if apply and d.actions:
            headers["If-Match"] = f'"{current.revision}"'
            headers["Idempotency-Key"] = f"{pool_id}:{current.revision}"
            body = json.dumps(
                {
                    "pool": pool_id,
                    "expires": min(current.observed + 30, now + 10),
                    "decision": d.model_dump(),
                }
            )
            conn.request("POST", url.path or "/", body=body, headers=headers)
            reply = conn.getresponse()
            if reply.status != 200:
                raise RuntimeError(f"commit rejected {reply.status}")
            receipt = json.loads(reply.read(4096))
            if receipt != {"pool": pool_id, "revision": current.revision + 1}:
                raise ValueError("unconfirmed commit")
        return d


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", type=Path)
    source.add_argument("--endpoint")
    parser.add_argument("--init", type=Path)
    parser.add_argument("--pool", required=True)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--interval", type=int, default=0, help="seconds, 0 runs once")
    args = parser.parse_args()
    if args.interval and args.interval < 5:
        parser.error("interval must be at least five seconds")
    if args.init:
        if not args.db or args.apply:
            parser.error("initialize a local database separately")
        init(args.db, args.init)
        return 0
    policy = Policy.model_validate_json(args.policy.read_bytes()) if args.policy else Policy()
    errors = 0
    while True:
        try:
            if args.db:
                uri = args.db.resolve().as_uri() + "?mode=rw"
                with closing(sqlite3.connect(uri, uri=True)) as db:
                    d = local(db, args.pool, int(time.time()), policy, args.apply)
            else:
                d = remote(args.endpoint, args.pool, policy, args.apply)
            print(
                json.dumps(
                    {
                        "pool": args.pool,
                        "applied": args.apply and bool(d.actions),
                        "time": int(time.time()),
                        **d.model_dump(),
                    }
                ),
                flush=True,
            )
            errors = 0
        except (ValueError, RuntimeError, OSError, HTTPException, sqlite3.Error) as exc:
            errors += 1
            print(f"HIL reconciliation failed: {type(exc).__name__}", file=sys.stderr)
            if errors >= 3 or not args.interval:
                return 2
        if not args.interval:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())

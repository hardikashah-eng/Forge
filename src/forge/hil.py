"""Deterministic repair decisions for a single isolated HIL pool."""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
Nat = Annotated[int, Field(ge=0)]
Mode = Literal["active", "standby", "draining", "quarantined", "maintenance"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Bench(Strict):
    id: Id
    profile: Id
    mode: Mode
    heartbeat: Nat
    probes_failed: Nat
    running: bool
    changed: Nat
    selftest_passed_at: Nat | None = None


class Job(Strict):
    id: Id
    profile: Id
    state: Literal["failed", "queued", "running"]
    since: Nat
    failure: Literal["transport", "worker_lost", "product", "safety", "unknown"] | None = None
    retry_safe: bool = False
    attempts: Nat = 0
    bench: Id | None = None
    target: Id | None = None


class Pool(Strict):
    pool: Id
    revision: Nat
    observed: Nat
    isolated: bool
    paused: bool
    benches: list[Bench]
    jobs: list[Job]
    last_scale: Nat = 0
    source_time: Nat | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        by_id = {b.id: b for b in self.benches}
        if len(by_id) != len(self.benches) or len({j.id for j in self.jobs}) != len(self.jobs):
            raise ValueError("duplicate bench or job")
        if self.last_scale > self.observed or (self.source_time or 0) > self.observed:
            raise ValueError("invalid scale time")
        for b in self.benches:
            if max(b.heartbeat, b.changed, b.selftest_passed_at or 0) > self.observed:
                raise ValueError("bench timestamp ahead of snapshot")
        for j in self.jobs:
            if j.since > self.observed:
                raise ValueError("job timestamp ahead of snapshot")
            if j.state == "running" and (j.bench not in by_id or not by_id[j.bench].running):
                raise ValueError("running lease missing")
        return self


class Policy(Strict):
    stale_s: Nat = 60
    failures: Annotated[int, Field(ge=1)] = 3
    backlog: Annotated[int, Field(ge=1)] = 10
    wait_s: Nat = 120
    cooldown_s: Nat = 300
    retry_limit: Nat = 2
    max_actions: Annotated[int, Field(ge=1, le=50)] = 5


class Action(Strict):
    kind: Literal["drain", "quarantine", "recover", "activate", "retry", "unpin"]
    subject: Id
    reason: str
    target: Id | None = None


class Decision(Strict):
    revision: Nat
    actions: list[Action] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)


def plan(pool: Pool, now: int, p: Policy) -> Decision:
    d = Decision(revision=pool.revision)
    if (
        pool.paused
        or not pool.isolated
        or not 0 <= now - pool.observed <= 30
        or now - (pool.source_time if pool.source_time is not None else pool.observed) > 30
    ):
        d.alerts.append("paused, non-isolated, stale or future snapshot")
        return d
    idle = []
    reserves = []
    available = set()
    pinned = {j.target for j in pool.jobs if j.state == "queued"}
    for b in sorted(pool.benches, key=lambda b: b.id):
        if b.mode == "maintenance":
            continue
        age = now - b.heartbeat
        bad = age > p.stale_s or b.probes_failed >= p.failures
        passed = b.selftest_passed_at
        if b.mode == "draining":
            if not b.running:
                d.actions.append(Action(kind="quarantine", subject=b.id, reason="lease cleared"))
        elif b.mode == "quarantined":
            if (
                not b.running
                and not b.probes_failed
                and age <= p.stale_s
                and now - b.changed >= p.cooldown_s
                and passed is not None
                and b.changed < passed
                and now - passed <= p.stale_s
            ):
                d.actions.append(Action(kind="recover", subject=b.id, reason="fresh self-test"))
        elif bad:
            d.actions.append(
                Action(
                    kind="drain" if b.running else "quarantine",
                    subject=b.id,
                    reason=f"heartbeat age {age}s, failed probes {b.probes_failed}",
                )
            )
        elif b.mode == "active":
            available.add(b.id)
            if not b.running and not b.probes_failed and b.id not in pinned:
                idle.append(b)
        elif (
            not b.running
            and not b.probes_failed
            and passed is not None
            and passed >= b.changed
            and now - passed <= p.stale_s
        ):
            reserves.append(b)
    queued = [j for j in pool.jobs if j.state == "queued"]
    for j in queued:
        if j.target and j.target not in available:
            d.actions.append(Action(kind="unpin", subject=j.id, reason="target unavailable"))
    for profile in sorted({j.profile for j in queued}):
        waiting = [j for j in queued if j.profile == profile and now - j.since >= p.wait_s]
        if len(waiting) < p.backlog:
            continue
        d.alerts.append(f"{profile}: {len(waiting)} aged jobs")
        spare = next((b for b in reserves if b.profile == profile), None)
        if (
            spare
            and now - pool.last_scale >= p.cooldown_s
            and not any(a.kind == "activate" for a in d.actions)
        ):
            d.actions.append(
                Action(kind="activate", subject=spare.id, reason=f"{len(waiting)} aged jobs")
            )
    for j in sorted(pool.jobs, key=lambda j: (j.since, j.id)):
        if j.state != "failed":
            continue
        if (
            j.failure not in {"transport", "worker_lost"}
            or not j.retry_safe
            or j.attempts >= p.retry_limit
            or not j.bench
        ):
            d.alerts.append(f"{j.id}: preserved {j.failure} failure")
            continue
        if now - j.since < min(3600, 30 * 2 ** min(j.attempts, 7)):
            continue
        target = next((b for b in idle if b.profile == j.profile and b.id != j.bench), None)
        if target is None:
            reserve = next(
                (b for b in reserves if b.profile == j.profile and b.id != j.bench), None
            )
            if (
                reserve
                and now - pool.last_scale >= p.cooldown_s
                and not any(a.kind == "activate" for a in d.actions)
            ):
                d.actions.append(
                    Action(kind="activate", subject=reserve.id, reason="retry needs alternate")
                )
            d.alerts.append(f"{j.id}: no compatible alternate")
            continue
        idle.remove(target)
        d.actions.append(Action(kind="retry", subject=j.id, target=target.id, reason=j.failure))
    if len(d.actions) > p.max_actions:
        d.alerts.append("batch limit reached")
        d.actions = d.actions[: p.max_actions]
    return d


def transition(pool: Pool, now: int, p: Policy) -> tuple[Pool, Decision]:
    """Apply only a freshly computed plan. Caller commits with a revision guard."""
    d = plan(pool, now, p)
    new = pool.model_copy(deep=True)
    jobs = {j.id: j for j in new.jobs}
    benches = {b.id: b for b in new.benches}
    modes: dict[str, Mode] = {
        "drain": "draining",
        "quarantine": "quarantined",
        "recover": "standby",
        "activate": "active",
    }
    for a in d.actions:
        if a.kind in {"retry", "unpin"}:
            j = jobs[a.subject]
            j.target = a.target
            if a.kind == "retry":
                j.attempts += 1
                j.state = "queued"
                j.since = now
                j.bench = None
                j.failure = None
        else:
            b = benches[a.subject]
            b.mode = modes[a.kind]
            b.changed = now
            if a.kind == "activate":
                new.last_scale = now
    if d.actions:
        new.revision += 1
        new.source_time = pool.source_time if pool.source_time is not None else pool.observed
        new.observed = now
    return new, d

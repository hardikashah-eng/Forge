"""Policy packs: shipped sets of standards rules for a safety or coding standard.

A pack lives in ``standards/packs/<name>.yaml`` (shipped as ``forge/_standards/packs``)
and holds rules in the same format as a standards file, plus ``refs`` (which clauses of
the standard a rule maps to) and ``supersedes`` (default rules it replaces). A repo turns
packs on in its own ``.forge/standards/<language>.yaml``::

    packs:
      - misra-cpp-2023                     # rules added as shipped (proposed)
      - pack: iso26262-cpp
        status: active                     # every rule of the pack active
        rules: { iso26262.no-global-variables: disabled }   # one rule's status

Rules ship as ``proposed``, so turning a pack on changes no verdict until a reviewer
makes rules active. When a pack rule is active, the default rules it ``supersedes`` are
disabled, so one finding isn't penalized twice. The repo's own ``rules`` still win: they
are merged after the packs, by ``id``, as before.

This module reads only files shipped with Forge, never from the repo being scored, so a
PR can't change what a pack holds. Each pack's bytes are hashed into the standards
sources (``forge-pack:<name>``), which are part of the verdict fingerprint.
"""

from __future__ import annotations

import hashlib
from importlib import resources
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

Status = Literal["active", "proposed", "disabled"]


class PackError(ValueError):
    """A repo names a pack that doesn't exist, or uses it wrongly."""


class Pack(BaseModel):
    """One policy pack file."""

    model_config = ConfigDict(extra="forbid")

    pack: str
    version: str
    language: str
    title: str
    standard: str
    rules: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("rules")
    @classmethod
    def _rules_have_ids(cls, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ids = [r.get("id") for r in rules]
        if any(not isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("every pack rule needs a unique string id")
        return rules


class PackRef(BaseModel):
    """How a repo's standards file turns one pack on."""

    model_config = ConfigDict(extra="forbid")

    pack: str
    status: Status | None = None  # every rule of the pack; None keeps the shipped status
    rules: dict[str, Status] = Field(default_factory=dict)  # per-rule status, wins over status


def _packaged_dir() -> Any:
    return resources.files("forge").joinpath("_standards", "packs")


def _source_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "standards" / "packs"


def available() -> list[str]:
    """The names of every shipped pack, sorted."""
    root = _packaged_dir()
    if root.is_dir():
        return sorted(p.name.removesuffix(".yaml") for p in root.iterdir()
                      if p.name.endswith(".yaml"))  # fmt: skip
    return sorted(p.stem for p in _source_dir().glob("*.yaml"))


def _pack_bytes(name: str) -> bytes:
    if name not in available():
        raise PackError(f"unknown policy pack {name!r}; known: {', '.join(available())}")
    packaged = _packaged_dir().joinpath(f"{name}.yaml")
    if packaged.is_file():
        return bytes(packaged.read_bytes())
    return (_source_dir() / f"{name}.yaml").read_bytes()


def load(name: str) -> tuple[Pack, str]:
    """A shipped pack and the sha256 of its bytes."""
    raw = _pack_bytes(name)
    try:
        pack = Pack.model_validate(yaml.safe_load(raw))
    except ValidationError as err:
        raise PackError(f"policy pack {name!r} is malformed: {err}") from err
    if pack.pack != name:
        raise PackError(f"policy pack file {name}.yaml declares pack {pack.pack!r}")
    return pack, hashlib.sha256(raw).hexdigest()


def refs_in(override: dict[str, Any]) -> list[PackRef]:
    """The packs a repo's standards override turns on, in order."""
    raw = override.get("packs") or []
    if not isinstance(raw, list):
        raise PackError("`packs` must be a list of pack names or {pack: ...} entries")
    out: list[PackRef] = []
    for entry in raw:
        try:
            ref = PackRef(pack=entry) if isinstance(entry, str) else PackRef.model_validate(entry)
        except ValidationError as err:
            raise PackError(f"bad `packs` entry {entry!r}: {err}") from err
        if ref.pack in {r.pack for r in out}:
            raise PackError(f"policy pack {ref.pack!r} is listed twice")
        out.append(ref)
    return out


def _rules_with_status(pack: Pack, ref: PackRef) -> list[dict[str, Any]]:
    unknown = sorted(set(ref.rules) - {r["id"] for r in pack.rules})
    if unknown:
        raise PackError(f"policy pack {pack.pack!r} has no rules {', '.join(unknown)}")
    rules: list[dict[str, Any]] = []
    for shipped in pack.rules:
        rule = {**shipped, "pack": pack.pack}
        rule.setdefault("status", "proposed")
        if ref.status is not None:
            rule["status"] = ref.status
        if shipped["id"] in ref.rules:
            rule["status"] = ref.rules[shipped["id"]]
        rules.append(rule)
    return rules


def apply(
    language: str, data: dict[str, Any], override: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, str]]:
    """``data`` (the default standards) with the packs ``override`` turns on merged in.

    Returns the merged data and the packs' sources (``forge-pack:<name>`` -> sha256). Pack
    rules are added after the default rules, in the order the packs are listed; a pack rule
    with the id of an earlier rule replaces it. Each active pack rule disables the rules it
    ``supersedes``. The repo's own rules are merged afterwards by the caller.
    """
    refs = refs_in(override)
    if not refs:
        return data, {}
    by_id: dict[str, dict[str, Any]] = {r["id"]: dict(r) for r in data.get("rules", [])}
    order = list(by_id)
    sources: dict[str, str] = {}
    for ref in refs:
        pack, sha = load(ref.pack)
        if pack.language != language:
            raise PackError(f"policy pack {pack.pack!r} is for {pack.language}, not {language}")
        sources[f"forge-pack:{pack.pack}"] = sha
        for rule in _rules_with_status(pack, ref):
            if rule["id"] not in by_id:
                order.append(rule["id"])
            by_id[rule["id"]] = rule
            if rule["status"] == "active":
                for gone in rule.get("supersedes", []):
                    if gone in by_id and by_id[gone].get("pack") is None:
                        by_id[gone] = {**by_id[gone], "status": "disabled",
                                       "superseded_by": rule["id"]}  # fmt: skip
    return {**data, "rules": [by_id[i] for i in order]}, sources

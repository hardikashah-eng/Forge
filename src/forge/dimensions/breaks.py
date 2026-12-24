"""Breaks: public API removed or changed incompatibly while callers remain. See the spec."""

from __future__ import annotations

import ast
from fractions import Fraction
from typing import NamedTuple

import yaml

from forge import codemodel, globs, pyast
from forge.context import Context
from forge.dimensions import Dimension, DimensionResult, Item, Signal, _langs, round_half_up
from forge.risk_profile import ProfileError, refuse
from forge.risk_profile import load as load_profile
from forge.spec import Spec


class _Params(NamedTuple):
    """How a Python function can be called (``self``/``cls`` left out)."""

    names: tuple[str, ...]  # every named parameter
    required: tuple[str, ...]  # named parameters with no default
    by_position: tuple[str, ...]  # can be passed positionally
    by_keyword: tuple[str, ...]  # can be passed by keyword
    variadic: tuple[str, ...]  # "*args" and "**kwargs", as named at the base


def _signature(node: ast.stmt) -> _Params | None:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    args = node.args
    defaulted = {a.arg for a in [*args.posonlyargs, *args.args][::-1][: len(args.defaults)]}
    posonly = [a.arg for a in args.posonlyargs]
    either = [a.arg for a in args.args]
    if posonly and posonly[0] in ("self", "cls"):
        posonly = posonly[1:]
    elif either and either[0] in ("self", "cls") and not posonly:
        either = either[1:]
    kwonly = [a.arg for a in args.kwonlyargs]
    defaulted |= {
        a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults, strict=True) if d is not None
    }
    names = [*posonly, *either, *kwonly]
    variadic = [f"*{args.vararg.arg}"] if args.vararg else []
    variadic += [f"**{args.kwarg.arg}"] if args.kwarg else []
    return _Params(
        names=tuple(names),
        required=tuple(n for n in names if n not in defaulted),
        by_position=tuple(posonly + either),
        by_keyword=tuple(either + kwonly),
        variadic=tuple(variadic),
    )


def _incompatible(before: _Params, after: _Params) -> list[str]:
    """What about ``after`` breaks a call that matched ``before``, one note per change."""
    kept = [p for p in before.names if p in after.names]
    notes = [f"removed parameter {p}" for p in before.names if p not in after.names]
    notes += [
        f"new required parameter {p}" if p not in before.names else f"parameter {p} is now required"
        for p in after.required
        if p not in before.required
    ]
    notes += [
        f"parameter {p} is now keyword-only"
        for p in kept
        if p in before.by_position and p not in after.by_position
    ]
    notes += [
        f"parameter {p} is now positional-only"
        for p in kept
        if p in before.by_keyword and p not in after.by_keyword
    ]
    kinds = {v.startswith("**") for v in after.variadic}  # renaming *args is no break
    notes += [f"removed parameter {v}" for v in before.variadic if v.startswith("**") not in kinds]
    return notes


def criticality(ctx: Context, path: str, default: float) -> float:
    """Criticality of a path from .forge/risk-profile.yaml (most specific rule wins).

    Raises ``ProfileError`` for a profile whose criticality can't be used; ``Breaks.run``
    turns that into a refusal."""
    load_profile(ctx.policy_tree)
    profile = ctx.policy_tree / ".forge" / "risk-profile.yaml"
    if not profile.is_file():
        return default
    data = yaml.safe_load(profile.read_text(encoding="utf-8")) or {}
    best: tuple[int, float] | None = None
    for rule in data.get("rules", []):
        pattern = str(rule.get("path", ""))
        if globs.match(path.split("::")[0], pattern) and (best is None or len(pattern) > best[0]):
            best = (len(pattern), float(rule.get("score", default)))
    return float(data.get("default", default)) if best is None else best[1]


class Breaks(Dimension):
    id = "breaks"
    title = "Breaks"
    order = 20
    spec_file = "scoring/breaks.v2.md"
    spec_sha256 = "33aa54227589d80f2c2af3cd49f4eaf00663f500f14c1a218384e1c31bda1dc7"

    def run(self, ctx: Context) -> DimensionResult:
        """Score as usual, but a break weighted by an unusable risk profile is refused
        (the policy's ``on_check_error``) instead of crashing the scorecard."""
        try:
            return super().run(ctx)
        except ProfileError as exc:
            result = DimensionResult(id=self.id, title=self.title, direction="lower_is_better",
                                     score=None, spec_path=self.spec_file)  # fmt: skip
            return refuse(result, ctx.policy.gate.on_check_error, exc)

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        files = [
            p for p in ctx.changed_in("python") + ctx.deleted_in("python") if not ctx.is_test(p)
        ]
        files = [p for p in files if ctx.exists_in_base(p)]
        other = [p for p in _langs.changed(ctx, include_deleted=True) if ctx.exists_in_base(p)]
        if not files and not other:
            return result
        points = {k: int(v) for k, v in spec.params["points"].items()}
        default_c = float(spec.params["default_criticality"])
        references = self._references(ctx)
        counts = dict.fromkeys(points, 0)
        weighted = Fraction(0)
        for path in sorted(files):
            base = pyast.parse(ctx.read("base", path))
            if base is None:
                continue
            head = pyast.parse(ctx.read("head", path))
            old_api = pyast.public_symbols(base)
            new_api = pyast.public_symbols(head) if head else {}
            c = criticality(ctx, path, default_c)
            for name, node in sorted(old_api.items()):
                leaf = name.rsplit(".", 1)[-1]
                used = references.get(leaf, set()) - {path}
                where = f" (used in {sorted(used)[0]})" if used else ""
                if name not in new_api:
                    kind = "removed_used" if used else "removed_unused"
                    message = f"public {name} was removed{where}"
                else:
                    before, after = _signature(node), _signature(new_api[name])
                    if before is None or after is None:
                        continue
                    notes = _incompatible(before, after)
                    if not notes:
                        continue
                    kind = "signature_used" if used else "signature_unused"
                    message = f"{name}: {', '.join(notes)}{where}"
                counts[kind] += 1
                weighted += points[kind] * (Fraction(1, 2) + Fraction(str(c)))
                result.items.append(
                    Item(signal=kind, path=path, line=getattr(node, "lineno", 0), message=message)
                )
        if other:
            weighted += self._other_languages(ctx, other, points, default_c, counts, result)
        result.signals = [
            Signal(id=k, label=k.replace("_", " "), raw=float(n), good=0, bad=0, weight=0,
                   points=float(n * points[k]))
            for k, n in counts.items()
        ]  # fmt: skip
        result.score = min(100, round_half_up(weighted))
        result.extra["count"] = sum(counts.values())
        hard = counts["removed_used"] + counts["signature_used"]
        soft = counts["removed_unused"] + counts["signature_unused"]
        declared = self._declared(ctx, spec)
        if hard:
            result.gate = "review" if declared else "block"
            result.reasons.append(
                f"{hard} break(s) with callers in this repo"
                + (f"; declared: {declared}" if declared else "; not declared (Forge-Breaks:)")
            )
        elif soft:
            result.gate = "review"
            result.reasons.append(f"{soft} public API change(s) with no callers in this repo")
        return result

    def _other_languages(
        self, ctx: Context, files: list[str], points: dict[str, int], default_c: float,
        counts: dict[str, int], result: DimensionResult,
    ) -> Fraction:  # fmt: skip
        """Go, Rust, TypeScript, C++: public functions and methods removed, or changed so
        existing calls break (a parameter removed or a new required one), with callers
        elsewhere in the same language counting as used."""
        refs, _ = _langs.references(ctx, ctx.head_tree, skip=set(ctx.changed))
        weighted = Fraction(0)
        for path in sorted(files):
            lang = _langs.language(path)
            base = _langs.module(ctx, "base", path)
            if base is None or lang is None:
                continue
            head = _langs.module(ctx, "head", path)
            old_api = base.public()
            pairs = codemodel.match_public(old_api, head.public() if head else {})
            c = criticality(ctx, path, default_c)
            for name, func in sorted(old_api.items()):
                if base.in_test(func):
                    continue
                used = refs[lang].get(func.name, set()) - {path}
                where = f" (used in {sorted(used)[0]})" if used else ""
                after = pairs[name]
                if after is None:
                    kind = "removed_used" if used else "removed_unused"
                    message = f"public {name} was removed{where}"
                else:
                    removed = [p for p in func.params if p not in after.params]
                    added_required = [p for p in after.required if p not in func.params]
                    if not removed and not added_required:
                        continue
                    kind = "signature_used" if used else "signature_unused"
                    change = ", ".join(
                        [f"removed parameter {p}" for p in removed]
                        + [f"new required parameter {p}" for p in added_required]
                    )
                    message = f"{name}: {change}{where}"
                counts[kind] += 1
                weighted += points[kind] * (Fraction(1, 2) + Fraction(str(c)))
                result.items.append(Item(signal=kind, path=path, line=func.start, message=message))
        return weighted + self._prototypes(ctx, files, refs, points, default_c, counts, result)

    def _prototypes(
        self, ctx: Context, files: list[str], refs: dict[str, dict[str, set[str]]],
        points: dict[str, int], default_c: float, counts: dict[str, int], result: DimensionResult,
    ) -> Fraction:  # fmt: skip
        """C++ functions declared in headers (prototypes, defined in a source file): removed,
        or changed so existing calls break, scored like definitions."""
        weighted = Fraction(0)
        for path in sorted(p for p in files if _langs.language(p) == "cpp"):
            base = _langs.module(ctx, "base", path)
            if base is None or not base.declarations:
                continue
            factor = Fraction(1, 2) + Fraction(str(criticality(ctx, path, default_c)))
            for func, after in _langs.changed_prototypes(base, _langs.module(ctx, "head", path)):
                used = refs["cpp"].get(func.name, set()) - {path}
                where = f" (used in {sorted(used)[0]})" if used else ""
                label = f"{func.qualname}({', '.join(func.params)})"
                if after is None:
                    kind, message = "removed", f"public {label} was removed{where}"
                else:
                    lost, required = _langs.lost_and_required(func, after)
                    if not lost and not required:
                        continue
                    kind = "signature"
                    notes = [f"removed parameter {p}" for p in lost]
                    notes += [f"new required parameter {p}" for p in required]
                    message = f"{label}: {', '.join(notes)}{where}"
                kind += "_used" if used else "_unused"
                counts[kind] += 1
                weighted += points[kind] * factor
                result.items.append(Item(signal=kind, path=path, line=func.start, message=message))
        return weighted

    def _references(self, ctx: Context) -> dict[str, set[str]]:
        refs: dict[str, set[str]] = {}
        for file in pyast.python_files(ctx.head_tree):
            rel = file.relative_to(ctx.head_tree).as_posix()
            if rel in ctx.changed:
                continue  # the PR's own files are updated with it
            tree = pyast.parse(file.read_text(encoding="utf-8", errors="replace"))
            if tree is None:
                continue
            for name in pyast.names_used(tree):
                refs.setdefault(name, set()).add(rel)
        return refs

    def _declared(self, ctx: Context, spec: Spec) -> str:
        return "; ".join(ctx.trailers(str(spec.params["declare_trailer"])))

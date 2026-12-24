"""Risk: likelihood of a defect × criticality, worst unit dominating. See the spec."""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

import yaml

from forge import gitutil, globs, pyast
from forge.context import Context
from forge.dimensions import (
    Dimension,
    DimensionResult,
    Item,
    Signal,
    _langs,
    norm,
    round_half_up,
    worst,
)
from forge.risk_profile import ProfileError, refuse
from forge.risk_profile import load as load_profile
from forge.spec import Spec

_DAY = 86400


@dataclass
class _Unit:
    path: str
    name: str
    line: int
    lines: int
    c: Fraction
    raw: dict[str, float]
    p: Fraction = Fraction(0)

    @property
    def r(self) -> Fraction:
        return self.c * self.p


class Risk(Dimension):
    id = "risk"
    title = "Risk"
    order = 10
    spec_file = "scoring/risk.v2.md"
    spec_sha256 = "8e9f9dadbac0773542c13a4119e282cd80123c79f83c86a919f48b48f44bfe51"

    def score(self, ctx: Context, spec: Spec) -> DimensionResult:
        result = self.new_result(spec, score=None)
        try:  # checked first: a profile that can't be used holds every PR, code or not
            load_profile(ctx.policy_tree)
        except ProfileError as exc:
            return refuse(result, ctx.policy.gate.on_check_error, exc)
        build_paths = list(spec.params["build_paths"])
        code_like = (".py", ".c", ".cc", ".cpp", ".h", ".hpp", ".go", ".rs", ".ts", ".tsx",
                     ".js", ".java", ".proto", ".sql")  # fmt: skip
        files = [
            p for p in ctx.changed + ctx.deleted
            if not ctx.is_test(p) and not _langs.is_test_file(ctx, p)
            and (p.endswith(code_like) or globs.match_any(p, build_paths))
        ]  # fmt: skip
        if not files:
            return result
        profile = self._profile(ctx, float(spec.params["default_criticality"]))
        history = _History(ctx, re.compile(str(spec.params["bugfix_pattern"]), re.IGNORECASE))
        refs, test_refs = self._references(ctx)
        concurrency = set(spec.params["concurrency_modules"])
        other_concurrency = {k: list(v) for k, v in spec.params["concurrency_imports"].items()}
        other_refs: tuple[dict[str, dict[str, set[str]]], dict[str, set[str]]] | None = None

        units: list[_Unit] = []
        for path in sorted(files):
            c = Fraction(
                str(self._criticality(profile, path, float(spec.params["default_criticality"])))
            )
            file_raw = {
                "bugfix": float(history.bugfixes(path)),
                "churn": float(history.churn(path)),
            }
            build = 1.0 if globs.match_any(path, build_paths) else 0.0
            added, removed = ctx.line_changes(path)
            if path.endswith(".py"):
                units += self._python_units(
                    ctx, path, c, file_raw, build, added, removed, refs, test_refs, concurrency
                )
            elif _langs.language(path):
                if other_refs is None:
                    other_refs = _langs.references(ctx, ctx.head_tree)
                units += self._other_units(ctx, path, c, file_raw, build, added, removed,
                                           other_refs, other_concurrency)  # fmt: skip
            else:
                name = path.rsplit("/", 1)[-1].split(".")[0]
                units.append(
                    _Unit(path, path, 1, len(added) + len(removed), c,
                          {**file_raw, "fan_in": float(len(refs.get(name, set()) - {path})),
                           "test_gap": 0.0 if name in test_refs else 1.0, "change_type": build})
                )  # fmt: skip
        if not units:
            return result

        defs = {d["id"]: d for d in spec.params["likelihood"]}
        for unit in units:
            unit.p = sum(
                (Fraction(str(d["weight"])) * (1 - norm(unit.raw[k], d["good"], d["bad"]))
                 for k, d in defs.items()),
                Fraction(0),
            )  # fmt: skip
        worst = max(units, key=lambda u: (u.r, u.path, u.name))
        total_lines = sum(max(u.lines, 1) for u in units)
        weighted = sum((max(u.lines, 1) * u.r for u in units), Fraction(0)) / total_lines
        blend = spec.params["blend"]
        score = 100 * (
            Fraction(str(blend["worst"])) * worst.r
            + Fraction(str(blend["line_weighted"])) * weighted
        )
        result.score = round_half_up(score)

        for k, d in defs.items():
            n = norm(worst.raw[k], d["good"], d["bad"])
            result.signals.append(
                Signal(id=k, label=f"{d['label']} (riskiest unit)", raw=worst.raw[k],
                       good=float(d["good"]), bad=float(d["bad"]), weight=float(d["weight"]),
                       normalized=float(n),
                       points=float(100 * Fraction(str(d["weight"])) * (1 - n) * worst.c))
            )  # fmt: skip
        result.signals.append(
            Signal(id="worst", label=f"Riskiest unit r = c × p ({worst.name})",
                   raw=float(worst.r), good=0, bad=1, weight=float(blend["worst"]),
                   points=float(100 * Fraction(str(blend["worst"])) * worst.r))
        )  # fmt: skip
        result.signals.append(
            Signal(id="line_weighted", label="Line-weighted mean unit risk", raw=float(weighted),
                   good=0, bad=1, weight=float(blend["line_weighted"]),
                   points=float(100 * Fraction(str(blend["line_weighted"])) * weighted))
        )  # fmt: skip
        for u in sorted(units, key=lambda u: (-u.r, u.path, u.line))[:25]:
            result.items.append(
                Item(signal="unit", path=u.path, line=u.line,
                     message=f"{u.name}: c={float(u.c):.2f} × p={float(u.p):.2f} = "
                             f"r={float(u.r):.2f} ({u.lines} lines)")
            )  # fmt: skip
        result.extra["units"] = len(units)
        result.extra["max_criticality"] = float(max(u.c for u in units))
        result.extra["profile"] = "found" if profile is not None else "default criticality"
        if profile is None:
            self._no_profile(ctx, result, float(spec.params["default_criticality"]))
        return result

    @staticmethod
    def _no_profile(ctx: Context, result: DimensionResult, default: float) -> None:
        """Without a reviewed risk profile every unit gets the default criticality, which
        caps Risk at 100 × default — usually below the review threshold. Say so; and when
        policy requires a profile, ask for review instead of passing silently."""
        cap = round(100 * default)
        result.incomplete.append(
            f"no reviewed risk profile (.forge/risk-profile.yaml): every unit uses the default "
            f"criticality {default:g}, so Risk can't exceed {cap} and isn't enforced"
        )
        if ctx.policy.gate.require_risk_profile:
            result.gate = worst(result.gate, "review")
            result.reasons.append("policy requires a reviewed risk profile and none was found")

    def _python_units(
        self, ctx: Context, path: str, c: Fraction, file_raw: dict[str, float], build: float,
        added: set[int], removed: set[int], refs: dict[str, set[str]], test_refs: set[str],
        concurrency: set[str],
    ) -> list[_Unit]:  # fmt: skip
        head = pyast.parse(ctx.read("head", path))
        base = pyast.parse(ctx.read("base", path))
        module = pyast.module_name(path)
        uses_concurrency = any(
            name.split(".")[0] in concurrency
            for tree in (head, base) if tree is not None
            for name in pyast.imports(tree, module)
        )  # fmt: skip
        base_fns = {f.qualname: f for f in pyast.functions(base)} if base else {}
        head_fns = {f.qualname: f for f in pyast.functions(head)} if head else {}
        units: list[_Unit] = []
        for qualname in sorted(set(base_fns) | set(head_fns)):
            new, old = head_fns.get(qualname), base_fns.get(qualname)
            touched = (new is not None and new.touches(added)) or (
                old is not None and old.touches(removed)
            )
            if not touched:
                continue
            fn = new or old
            assert fn is not None  # noqa: S101 - one of them exists by construction
            lines = sum(1 for n in added if new and new.start <= n <= new.end)
            lines += sum(1 for n in removed if old and old.start <= n <= old.end)
            signature = 0.5 if new and old and new.params != old.params else 0.0
            change = max(build, 1.0 if uses_concurrency else 0.0, signature)
            units.append(
                _Unit(path, qualname, fn.start, lines, c,
                      {**file_raw, "fan_in": float(len(refs.get(fn.name, set()) - {path})),
                       "test_gap": 0.0 if fn.name in test_refs else 1.0, "change_type": change})
            )  # fmt: skip
        if not units and (added or removed):  # module-level change
            units.append(
                _Unit(path, module or path, 1, len(added) + len(removed), c,
                      {**file_raw, "fan_in": float(len(refs.get(module.rsplit(".", 1)[-1], set()))),
                       "test_gap": 0.0 if module.rsplit(".", 1)[-1] in test_refs else 1.0,
                       "change_type": max(build, 1.0 if uses_concurrency else 0.0)})
            )  # fmt: skip
        return units

    def _other_units(
        self, ctx: Context, path: str, c: Fraction, file_raw: dict[str, float], build: float,
        added: set[int], removed: set[int],
        refs: tuple[dict[str, dict[str, set[str]]], dict[str, set[str]]],
        concurrency: dict[str, list[str]],
    ) -> list[_Unit]:  # fmt: skip
        """Go, Rust, TypeScript and C++: one unit per touched function, as for Python."""
        lang = _langs.language(path) or ""
        names, test_names = refs[0].get(lang, {}), refs[1].get(lang, set())
        head = _langs.module(ctx, "head", path)
        base = _langs.module(ctx, "base", path)
        markers = concurrency.get(lang, [])
        uses_concurrency = any(
            imports_marker(lang, imp, m)
            for mod in (head, base) if mod is not None
            for imp in mod.imports for m in markers
        )  # fmt: skip
        base_fns = {f.qualname: f for f in _langs.production_functions(base)} if base else {}
        head_fns = {f.qualname: f for f in _langs.production_functions(head)} if head else {}
        units: list[_Unit] = []
        for qualname in sorted(set(base_fns) | set(head_fns)):
            new, old = head_fns.get(qualname), base_fns.get(qualname)
            touched = (new is not None and new.touches(added)) or (
                old is not None and old.touches(removed)
            )
            fn = new or old
            if not touched or fn is None:
                continue
            lines = sum(1 for n in added if new and new.start <= n <= new.end)
            lines += sum(1 for n in removed if old and old.start <= n <= old.end)
            signature = 0.5 if new and old and new.params != old.params else 0.0
            change = max(build, 1.0 if uses_concurrency else 0.0, signature)
            units.append(
                _Unit(path, qualname, fn.start, lines, c,
                      {**file_raw, "fan_in": float(len(names.get(fn.name, set()) - {path})),
                       "test_gap": 0.0 if fn.name in test_names else 1.0, "change_type": change})
            )  # fmt: skip
        if not units and (added or removed):  # declarations, imports, top-level code
            stem = path.rsplit("/", 1)[-1].split(".")[0]
            units.append(
                _Unit(path, path, 1, len(added) + len(removed), c,
                      {**file_raw, "fan_in": float(len(names.get(stem, set()) - {path})),
                       "test_gap": 0.0 if stem in test_names else 1.0,
                       "change_type": max(build, 1.0 if uses_concurrency else 0.0)})
            )  # fmt: skip
        return units

    def _references(self, ctx: Context) -> tuple[dict[str, set[str]], set[str]]:
        refs: dict[str, set[str]] = {}
        test_refs: set[str] = set()
        for file in pyast.python_files(ctx.head_tree):
            rel = file.relative_to(ctx.head_tree).as_posix()
            tree = pyast.parse(file.read_text(encoding="utf-8", errors="replace"))
            if tree is None:
                continue
            names = pyast.names_used(tree)
            if ctx.is_test(rel):
                test_refs |= names
            for name in names:
                refs.setdefault(name, set()).add(rel)
        return refs, test_refs

    def _profile(self, ctx: Context, default: float) -> dict[str, object] | None:
        path = ctx.policy_tree / ".forge" / "risk-profile.yaml"
        if not path.is_file():
            return None
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        data.setdefault("default", default)
        return data

    def _criticality(self, profile: dict[str, object] | None, path: str, default: float) -> float:
        return criticality(profile, path, default)


def criticality(profile: dict[str, object] | None, path: str, default: float) -> float:
    """A path's criticality: the longest matching rule in the reviewed profile, else its
    default, else ``default``."""
    if profile is None:
        return default
    best: tuple[int, float] | None = None
    rules = profile.get("rules", [])
    for rule in rules if isinstance(rules, list) else []:
        pattern = str(rule.get("path", ""))
        if globs.match(path, pattern) and (best is None or len(pattern) > best[0]):
            best = (len(pattern), float(rule.get("score", 0.2)))
    fallback = profile.get("default", default)
    return float(fallback) if best is None else best[1]  # type: ignore[arg-type]


class _History:
    """Commit counts per file, relative to the base commit's date (never the clock)."""

    def __init__(self, ctx: Context, pattern: re.Pattern[str]) -> None:
        self.ctx = ctx
        self.pattern = pattern
        stamp = self._git("show", "-s", "--format=%ct", ctx.compare_sha).strip()
        self.now = int(stamp) if stamp else 0

    def _git(self, *args: str) -> str:
        return self.ctx.git(*args)

    def _subjects(self, path: str, days: int) -> list[str]:
        since = self.now - days * _DAY
        out = self._git("log", "--format=%ct%x09%s", self.ctx.compare_sha, "--",
                        gitutil.literal_pathspec(path))  # fmt: skip
        subjects = []
        for line in out.splitlines():
            stamp, _, subject = line.partition("\t")
            if stamp.isdigit() and since <= int(stamp) <= self.now:
                subjects.append(subject)
        return subjects

    def churn(self, path: str) -> int:
        return len(self._subjects(path, 90))

    def bugfixes(self, path: str) -> int:
        return sum(1 for s in self._subjects(path, 365) if self.pattern.search(s))


def imports_marker(language: str, imported: str, marker: str) -> bool:
    """True when an import names a ``concurrency_imports`` marker or a module inside it.

    TypeScript's ``node:`` scheme names the same built-in module as the bare name
    (``node:worker_threads`` is ``worker_threads``), so it is dropped before matching.
    """
    if language == "typescript":
        imported = imported.removeprefix("node:")
    return (
        imported == marker
        or imported.startswith((marker + "/", marker + "::"))
        or imported.strip('<>"') == marker.strip("<>")
    )

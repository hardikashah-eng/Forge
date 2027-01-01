"""Read-only planning surface. The separate service owns scheduler writes."""

from typing import Any

from forge.hil import Policy, Pool, plan

TOOLS = ("plan_hil_recovery", "inspect_farm_issue")


def register(server: Any) -> None:
    @server.tool()  # type: ignore[untyped-decorator]
    def plan_hil_recovery(
        snapshot: dict[str, Any], now_s: int, policy: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Preview HIL actions on supplied data only. Does not contact any bench."""
        return plan(
            Pool.model_validate(snapshot), now_s, Policy.model_validate(policy or {})
        ).model_dump()

    @server.tool()  # type: ignore[untyped-decorator]
    def inspect_farm_issue(issue: dict[str, Any], catalog: list[dict[str, Any]]) -> dict[str, Any]:
        """Compare Jira, GitHub or generic observations to trusted coverage in memory."""
        from forge.farm_triage import Coverage, normalize
        from forge.field_regression import gaps, verdict

        c = normalize(issue, [Coverage.model_validate(row) for row in catalog])
        return {
            "incident": c.incident,
            "bench_result": c.bench_result,
            "gaps": gaps(c),
            "field": verdict(c, c.field),
            "control": verdict(c, c.control),
        }

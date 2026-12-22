"""GitLab members: a job that was skipped never ran, so it isn't still running."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from forge import gitlab, linked_merge
from forge.changeset import Changeset, Member, MemberResult
from forge.linked_merge import Ref
from forge.scorecard import Scorecard

SHA = "c" * 40
PROJECT = "https://gitlab.example.com/api/v4/projects/grp%2Finfra"


class FakeClient:
    """One GitLab project whose head pipeline succeeded, with the given job statuses."""

    project = PROJECT

    def __init__(self, jobs: list[dict[str, Any]], pipeline: str = "success") -> None:
        self.jobs = jobs
        self.pipeline = pipeline

    def request(self, method: str, url: str, body: Any = None) -> Any:
        assert method == "GET" and url.startswith(PROJECT)
        if url.endswith("/approvals"):
            return {"approved_by": [{"user": {"username": "rev"}}]}
        if "/statuses" in url:
            return self.jobs if "page=1" in url else []
        return {
            "sha": SHA, "state": "opened", "author": {"username": "dev"},
            "detailed_merge_status": "mergeable", "has_conflicts": False,
            "head_pipeline": {"sha": SHA, "status": self.pipeline},
        }  # fmt: skip


def _fetch(jobs: list[dict[str, Any]], pipeline: str = "success") -> linked_merge.MemberState:
    client = cast(gitlab.Client, cast(Any, FakeClient(jobs, pipeline)))
    provider = linked_merge.GitLabProvider(lambda project: client)
    return provider.fetch("infra", Ref("gitlab", "grp/infra", 3))


def _job(job_id: int, name: str, status: str, **extra: Any) -> dict[str, Any]:
    return {"id": job_id, "name": name, "status": status, **extra}


def test_a_skipped_job_is_neither_running_nor_failing() -> None:
    state = _fetch([_job(1, "test", "success"), _job(2, "notify-on-failure", "skipped")])

    assert state.running == ()
    assert state.failing == ()


def test_a_set_with_a_skipped_job_is_ready() -> None:
    state = _fetch([_job(1, "test", "success"), _job(2, "cleanup", "skipped")])
    decision = linked_merge.evaluate(_changeset(), [state])

    assert decision.outcome == "ready"
    assert decision.members[0].status == "success"


def test_the_latest_run_of_a_job_still_decides() -> None:
    # Skipped first, then run again and failed: the newest entry counts.
    failed = _fetch([_job(1, "e2e", "skipped"), _job(2, "e2e", "failed")])
    # Failed first, then skipped on a later pipeline: the job didn't run there.
    skipped = _fetch([_job(1, "e2e", "failed"), _job(2, "e2e", "skipped")])

    assert failed.failing == ("e2e",)
    assert skipped.failing == () and skipped.running == ()


@pytest.mark.parametrize(
    ("status", "running", "failing"),
    [
        ("running", ("build",), ()),
        ("pending", ("build",), ()),
        ("created", ("build",), ()),
        ("manual", ("build",), ()),
        ("failed", (), ("build",)),
        ("canceled", (), ("build",)),
        ("success", (), ()),
    ],
)
def test_other_job_states_are_unchanged(
    status: str, running: tuple[str, ...], failing: tuple[str, ...]
) -> None:
    state = _fetch([_job(1, "build", status)])

    assert (state.running, state.failing) == (running, failing)


def test_a_skipped_pipeline_and_skipped_jobs_leave_the_member_ready() -> None:
    state = _fetch([_job(1, "lint", "skipped")], pipeline="skipped")

    assert state.running == () and state.failing == ()


def _changeset() -> Changeset:
    member = Member(name="infra", repo=Path("."), base="main", gitlab_project="grp/infra", mr=3)
    card = Scorecard(
        base="b0", head=SHA, policy_revision="p", gate="pass", dimensions=[], fingerprint="card"
    )
    result = MemberResult(member=member, changed_lines=10, scorecard=card)
    return Changeset(
        link="JIRA-7",
        gate="pass",
        members=[result],
        dimensions=[],
        spec_sha256="s",
        fingerprint="f" * 64,
    )

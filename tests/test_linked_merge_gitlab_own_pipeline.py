"""GitLab: Forge's own *Forge linked merge* status doesn't hold the set back.

GitLab adds an external commit status to the newest pipeline for that commit, so the
pending (or failed) status Forge sets while the set waits becomes part of the member's head
pipeline. The pipeline then reads ``running`` (or ``failed``) because of Forge itself. Each
job is still read on its own, so the pipeline's overall status only counts when Forge's own
status can't be the reason for it.
"""

from __future__ import annotations

from typing import Any

from forge import gitlab, linked_merge
from forge.changeset import Changeset
from forge.linked_merge import Ref

API = "https://gitlab.example.com/api/v4"
HEAD = "c" * 40
REF = Ref("gitlab", "grp/infra", 3)
_TERMINAL = {"success", "failed", "canceled", "skipped", "manual"}


class FakeGitLab(gitlab.Client):
    """One merge request whose head pipeline folds in every status on its commit, the way
    GitLab folds an external status into the newest pipeline for that commit."""

    def __init__(self, jobs: dict[str, str], approved: bool = True) -> None:
        super().__init__(API, "t", "grp/infra")
        self.statuses: list[dict[str, Any]] = [
            {"id": i, "name": name, "status": status, "author": {"username": "ci"}}
            for i, (name, status) in enumerate(sorted(jobs.items()), 1)
        ]
        self.approved = approved
        self.pipeline: str | None = None  # None: computed from the statuses
        self.source = "merge_request_event"

    def add_status(self, name: str, status: str, author: str) -> None:
        self.statuses.append({"id": len(self.statuses) + 1, "name": name, "status": status,
                              "description": "", "author": {"username": author}})  # fmt: skip

    def _pipeline_status(self) -> str:
        if self.pipeline is not None:
            return self.pipeline
        latest: dict[str, str] = {}
        for entry in sorted(self.statuses, key=lambda e: int(e["id"]), reverse=True):
            latest.setdefault(str(entry["name"]), str(entry["status"]))
        states = set(latest.values())
        if states - _TERMINAL:
            return "running"
        return "failed" if states & {"failed", "canceled"} else "success"

    def request(self, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
        first = "page=1" in url
        if method == "GET" and url.endswith("/approvals"):
            users = [{"user": {"username": "rev"}}] if self.approved else []
            return {"approved_by": users}
        if method == "GET" and "/statuses" in url:
            return list(self.statuses) if first else []
        if method == "GET" and "/notes" in url:
            return []
        if method == "GET":
            return {"sha": HEAD, "state": "opened", "author": {"username": "dev"},
                    "detailed_merge_status": "mergeable", "has_conflicts": False,
                    "head_pipeline": {"sha": HEAD, "status": self._pipeline_status(),
                                      "source": self.source}}  # fmt: skip
        if method == "POST" and "/statuses/" in url and body is not None:
            self.add_status(str(body["name"]), str(body["state"]), "forge-bot")
            self.statuses[-1]["description"] = str(body["description"])
            return {}
        if method in ("POST", "PUT"):
            return {}
        raise AssertionError(f"unexpected {method} {url}")


def _provider(fake: FakeGitLab, trusted: tuple[str, ...] = ()) -> linked_merge.GitLabProvider:
    return linked_merge.GitLabProvider(lambda project: fake, trusted)


def _changeset() -> Changeset:
    member = {"name": "infra", "repo": ".", "base": "main", "gitlab_project": "grp/infra",
              "mr": 3}  # fmt: skip
    card = {"base": "b" * 40, "head": HEAD, "policy_revision": "p" * 40, "gate": "pass",
            "dimensions": [], "fingerprint": "f" * 64}  # fmt: skip
    return Changeset.model_validate({
        "link": "LINK-1", "gate": "pass", "dimensions": [], "spec_sha256": "s" * 64,
        "fingerprint": "v" * 64,
        "members": [{"member": member, "changed_lines": 1, "scorecard": card}],
    })  # fmt: skip


# ---------- the bug: Forge's own status read back as the pipeline's ----------


def test_own_pending_status_is_not_read_as_a_running_pipeline() -> None:
    fake = FakeGitLab({"build": "success", "test": "success"})
    fake.add_status(linked_merge.CONTEXT, "pending", "forge-bot")
    assert fake._pipeline_status() == "running"  # GitLab: the pipeline waits on Forge

    state = _provider(fake).fetch("infra", REF)

    assert state.running == ()
    assert state.failing == ()


def test_own_failed_status_is_not_read_as_a_failed_pipeline() -> None:
    fake = FakeGitLab({"build": "success", "test": "success"})
    fake.add_status(linked_merge.CONTEXT, "failed", "forge-bot")
    assert fake._pipeline_status() == "failed"

    state = _provider(fake).fetch("infra", REF)

    assert state.failing == ()
    assert state.running == ()


def test_a_set_that_waited_becomes_ready_once_approved() -> None:
    """The first run waits for an approval and sets pending, which GitLab folds into the
    head pipeline. Once the approval arrives, the set is ready (on main it waited for good,
    on "still running: pipeline", a pipeline held only by Forge's own pending status)."""
    fake = FakeGitLab({"build": "success", "test": "success"}, approved=False)
    provider = _provider(fake)
    providers: dict[str, linked_merge.Provider] = {"gitlab": provider}
    cs = _changeset()

    first = linked_merge.evaluate(cs, linked_merge.gather(cs, providers))
    linked_merge.apply(first, linked_merge.gather(cs, providers), providers, comment=False)
    assert first.outcome == "waiting"
    assert first.members[0].blockers == [f"needs 1 more approval(s) of {HEAD[:7]}"]
    assert fake._pipeline_status() == "running"

    fake.approved = True
    second = linked_merge.evaluate(cs, linked_merge.gather(cs, providers))

    assert second.outcome == "ready"
    assert second.members[0].blockers == []


def test_a_set_that_failed_recovers_once_the_job_is_fixed() -> None:
    fake = FakeGitLab({"build": "success", "test": "failed"})
    providers: dict[str, linked_merge.Provider] = {"gitlab": _provider(fake)}
    cs = _changeset()

    first = linked_merge.evaluate(cs, linked_merge.gather(cs, providers))
    linked_merge.apply(first, linked_merge.gather(cs, providers), providers, comment=False)
    assert first.outcome == "waiting"
    assert fake.statuses[-1]["status"] == "failed"  # Forge's own failure, now in the pipeline

    fake.add_status("test", "success", "ci")  # the job is re-run and passes
    second = linked_merge.evaluate(cs, linked_merge.gather(cs, providers))

    assert second.outcome == "ready"


def test_external_pipeline_of_only_forge_status_recovers() -> None:
    """A project with no CI: Forge's own failed status is the whole (``external``) pipeline."""
    fake = FakeGitLab({})
    fake.add_status(linked_merge.CONTEXT, "failed", "forge-bot")
    fake.source = "external"

    assert _provider(fake).fetch("infra", REF).failing == ()


# ---------- unchanged: the pipeline still counts when Forge can't be the reason ----------


def test_failed_pipeline_with_no_jobs_still_counts() -> None:
    """A CI configuration error fails the pipeline before any job exists: nothing else to
    read, so the failure counts even after Forge's own status failed too."""
    fake = FakeGitLab({})
    fake.add_status(linked_merge.CONTEXT, "failed", "forge-bot")
    fake.source = "merge_request_event"

    assert _provider(fake).fetch("infra", REF).failing == ("pipeline",)


def test_running_pipeline_counts_before_forge_set_anything() -> None:
    fake = FakeGitLab({"build": "success"})
    fake.pipeline = "running"

    assert _provider(fake).fetch("infra", REF).running == ("pipeline",)


def test_running_pipeline_counts_when_own_status_is_success() -> None:
    fake = FakeGitLab({"build": "success"})
    fake.add_status(linked_merge.CONTEXT, "success", "forge-bot")
    fake.pipeline = "running"

    assert _provider(fake).fetch("infra", REF).running == ("pipeline",)


def test_failed_pipeline_counts_when_own_status_is_pending() -> None:
    fake = FakeGitLab({"build": "success"})
    fake.add_status(linked_merge.CONTEXT, "pending", "forge-bot")
    fake.pipeline = "failed"

    assert _provider(fake).fetch("infra", REF).failing == ("pipeline",)


def test_untrusted_forge_named_status_does_not_excuse_the_pipeline() -> None:
    fake = FakeGitLab({"build": "success"})
    fake.add_status(linked_merge.CONTEXT, "pending", "mallory")

    state = _provider(fake, trusted=("forge-bot",)).fetch("infra", REF)

    assert state.own_status is None
    assert state.running == ("pipeline",)


def test_jobs_are_still_read_one_by_one() -> None:
    fake = FakeGitLab({"build": "success", "deploy": "running", "test": "failed"})
    fake.add_status(linked_merge.CONTEXT, "pending", "forge-bot")

    state = _provider(fake).fetch("infra", REF)

    assert state.running == ("deploy",)
    assert state.failing == ("test",)

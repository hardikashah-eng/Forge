"""Linked PRs merge together or not at all: the decision, the hosts and the command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from forge import cli, github, gitlab, linked_merge
from forge.changeset import Changeset, Member, MemberResult
from forge.linked_merge import MemberState, OwnStatus, Ref
from forge.policy import GateLevel
from forge.scorecard import Scorecard

A1, A2 = "a" * 40, "a1" * 20
B1, B2 = "b" * 40, "b1" * 20
GL1 = "c" * 40


def _cs(
    heads: dict[str, str], gate: GateLevel = "pass", after: dict[str, list[str]] | None = None
) -> Changeset:
    where: dict[str, dict[str, Any]] = {
        "api": {"repository": "org/api", "pr": 1},
        "web": {"repository": "org/web", "pr": 2},
        "infra": {"gitlab_project": "grp/infra", "mr": 3},
    }
    members = [
        MemberResult(
            member=Member(
                name=name,
                repo=Path("."),
                base="main",
                merge_after=(after or {}).get(name, []),
                **where[name],
            ),
            changed_lines=10,
            scorecard=Scorecard(
                base="b0",
                head=head,
                policy_revision="p",
                gate="pass",
                dimensions=[],
                fingerprint="card",
            ),  # fmt: skip
        )
        for name, head in heads.items()
    ]
    return Changeset(
        link="JIRA-7", gate=gate, members=members, dimensions=[], spec_sha256="s",
        fingerprint="f" * 64,
    )  # fmt: skip


def _ready(name: str, head: str, **changes: Any) -> MemberState:
    ref = {"api": Ref("github", "org/api", 1), "web": Ref("github", "org/web", 2),
           "infra": Ref("gitlab", "grp/infra", 3)}[name]  # fmt: skip
    fields: dict[str, Any] = {"state": "open", "approved_by": ("rev",)}
    fields.update(changes)
    return MemberState(name=name, ref=ref, head=head, **fields)


# ---------- the decision ----------


def test_all_ready_set_passes_on_every_member() -> None:
    d = linked_merge.evaluate(_cs({"api": A1, "web": B1}), [_ready("api", A1), _ready("web", B1)])

    assert d.outcome == "ready"
    assert [m.status for m in d.members] == ["success", "success"]
    assert d.members[0].description.startswith(f"Forge set {d.fingerprint[:12]}: ready")
    assert "api → web" in d.headline


@pytest.mark.parametrize(
    ("change", "state", "words"),
    [
        ({"failing": ("ci/test",)}, "failure", "failing: ci/test"),
        ({"approved_by": ()}, "pending", "needs 1 more approval(s) of bbbbbbb"),
        ({"behind": True}, "pending", "is behind its base branch"),
        ({"mergeable": False}, "failure", "has merge conflicts"),
        ({"mergeable": None}, "pending", "mergeability not computed yet"),
        ({"running": ("build",)}, "pending", "still running: build"),
        ({"changes_requested_by": ("lee",)}, "failure", "changes requested by lee"),
        ({"draft": True}, "pending", "is a draft"),
    ],
)
def test_one_member_not_ready_holds_every_member(
    change: dict[str, Any], state: str, words: str
) -> None:
    d = linked_merge.evaluate(
        _cs({"api": A1, "web": B1}), [_ready("api", A1), _ready("web", B1, **change)]
    )

    assert d.outcome == "waiting"
    assert [m.status for m in d.members] == [state, state]  # api is held too
    assert d.headline == f"waiting on web (org/web#2): {words}"
    assert all("waiting on web (org/web#2)" in m.description for m in d.members)
    assert d.members[0].ready and not d.members[1].ready


def test_a_push_to_one_member_resets_the_whole_set() -> None:
    cs = _cs({"api": A1, "web": B1})
    before = linked_merge.evaluate(cs, [_ready("api", A1), _ready("web", B1)])

    after = linked_merge.evaluate(cs, [_ready("api", A1), _ready("web", B2)])

    assert after.fingerprint != before.fingerprint
    assert after.outcome == "stale"
    assert [m.status for m in after.members] == ["pending", "pending"]
    assert "re-score the set: web (org/web#2) moved to b1b1b1b" in after.headline


def test_a_block_verdict_blocks_every_member() -> None:
    d = linked_merge.evaluate(
        _cs({"api": A1, "web": B1}, gate="block"), [_ready("api", A1), _ready("web", B1)]
    )
    assert d.outcome == "blocked"
    assert {m.status for m in d.members} == {"failure"}


def test_a_member_merged_alone_breaks_the_set() -> None:
    d = linked_merge.evaluate(
        _cs({"api": A1, "web": B1}),
        [_ready("api", A1, state="merged"), _ready("web", B1)],
    )

    assert d.outcome == "broken"
    assert "api (org/api#1) merged alone at aaaaaaa" in d.headline
    assert d.members[0].status is None  # merged: nothing left to gate
    assert d.members[1].status == "failure"


def test_merging_in_order_after_the_set_was_ready() -> None:
    cs = _cs({"api": A1, "web": B1})
    ready = linked_merge.evaluate(cs, [_ready("api", A1), _ready("web", B1)])
    own = OwnStatus("success", ready.members[0].description)

    merging = linked_merge.evaluate(
        cs, [_ready("api", A1, state="merged", own_status=own), _ready("web", B1)]
    )
    assert merging.outcome == "merging"
    assert merging.members[1].status == "success"
    assert merging.headline == "merging: api merged; merge web next"

    # web changed after api merged with the set: the set no longer holds together
    moved = linked_merge.evaluate(
        cs, [_ready("api", A1, state="merged", own_status=own), _ready("web", B2)]
    )
    assert moved.outcome == "broken"
    assert "another member changed after it" in moved.headline

    done = linked_merge.evaluate(
        cs,
        [_ready("api", A1, state="merged", own_status=own),
         _ready("web", B1, state="merged", own_status=own)],
    )  # fmt: skip
    assert done.outcome == "complete"
    assert all(m.status is None for m in done.members)


def test_a_closed_member_breaks_the_set() -> None:
    d = linked_merge.evaluate(
        _cs({"api": A1, "web": B1}), [_ready("api", A1), _ready("web", B1, state="closed")]
    )
    assert d.outcome == "broken"
    assert "web (org/web#2) was closed without merging" in d.headline


def test_merge_order_follows_merge_after_then_manifest_order() -> None:
    cs = _cs({"api": A1, "web": B1, "infra": GL1}, after={"api": ["infra"]})
    assert linked_merge.merge_order([m.member for m in cs.members]) == ["web", "infra", "api"]

    loop = _cs({"api": A1, "web": B1}, after={"api": ["web"], "web": ["api"]})
    with pytest.raises(ValueError, match="cycle"):
        linked_merge.merge_order([m.member for m in loop.members])
    with pytest.raises(ValueError, match="isn't in the set"):
        linked_merge.merge_order([m.member for m in _cs({"api": A1}, after={"api": ["x"]}).members])


def test_a_member_without_a_pr_cannot_be_gated() -> None:
    with pytest.raises(ValueError, match="gate its merge"):
        linked_merge.ref_of(Member(name="x", repo=Path("."), base="main"))


def test_status_tag_survives_truncation() -> None:
    text = linked_merge.describe("0123456789abcdef", "x" * 300)
    assert len(text) == 140
    assert linked_merge.tag_of(text) == "0123456789ab"
    assert linked_merge.tag_of("Forge: PASS") is None


def test_reviews_count_the_latest_per_person_at_the_head() -> None:
    reviews = [
        {"user": {"login": "lee"}, "state": "CHANGES_REQUESTED", "commit_id": "old"},
        {"user": {"login": "lee"}, "state": "APPROVED", "commit_id": "h"},
        {"user": {"login": "kim"}, "state": "APPROVED", "commit_id": "old"},
        {"user": {"login": "kim"}, "state": "COMMENTED", "commit_id": "h"},
        {"user": {"login": "dev"}, "state": "APPROVED", "commit_id": "h"},  # the author
        {"user": {"login": "bot[bot]"}, "state": "APPROVED", "commit_id": "h"},
        {"user": {"login": "sam"}, "state": "CHANGES_REQUESTED", "commit_id": "h"},
    ]
    assert linked_merge.review_summary(reviews, "dev", "h") == (("lee",), ("sam",))


# ---------- the hosts, faked; no live calls ----------


class FakeGitHub:
    """Two repos' PRs, reviews, statuses and check runs; records every write."""

    def __init__(self) -> None:
        self.prs: dict[str, dict[str, Any]] = {
            "org/api": self._pr(A1), "org/web": self._pr(B1)}  # fmt: skip
        self.statuses: dict[str, list[dict[str, Any]]] = {}  # sha -> newest first
        self.checks: dict[str, list[dict[str, Any]]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.writes: list[tuple[str, str, Any]] = []

    @staticmethod
    def _pr(head: str) -> dict[str, Any]:
        return {"head": {"sha": head}, "user": {"login": "dev"}, "state": "open",
                "merged": False, "draft": False, "mergeable": True,
                "mergeable_state": "blocked"}  # fmt: skip

    def __call__(self, token: str, method: str, url: str, body: Any = None) -> Any:
        assert url.startswith("https://api.github.com/repos/")
        path = url.split("/repos/", 1)[1].split("?", 1)[0]
        parts = path.split("/")
        repo = "/".join(parts[:2])
        first_page = "page=1" in url or "?" not in url
        if method != "GET":
            self.writes.append((method, path, body))
        if method == "GET" and parts[2] == "pulls" and len(parts) == 4:
            return self.prs[repo]
        if method == "GET" and parts[-1] == "reviews":
            head = self.prs[repo]["head"]["sha"]
            return [{"user": {"login": "rev"}, "state": "APPROVED", "commit_id": head}] \
                if first_page else []  # fmt: skip
        if method == "GET" and parts[-1] == "statuses":
            return self.statuses.get(parts[3], []) if first_page else []
        if method == "GET" and parts[-1] == "check-runs":
            return {"check_runs": self.checks.get(parts[3], [])}
        if method == "GET" and parts[-1] == "comments":
            return self.comments.get(repo, []) if first_page else []
        if method == "POST" and parts[2] == "statuses":
            entry = {**body, "creator": {"login": "github-actions[bot]"}}
            self.statuses.setdefault(parts[3], []).insert(0, entry)
            return {}
        if method == "POST" and parts[-1] == "comments":
            self.comments.setdefault(repo, []).append({"id": len(self.writes), **body})
            return {}
        if method == "PATCH":
            for comments in self.comments.values():
                for c in comments:
                    if str(c["id"]) == parts[-1]:
                        c["body"] = body["body"]
            return {}
        raise AssertionError(f"unexpected {method} {url}")

    def own(self, sha: str) -> dict[str, Any]:
        return next(s for s in self.statuses[sha] if s["context"] == "Forge linked merge")


def _verdict(tmp_path: Path, cs: Changeset) -> str:
    path = tmp_path / "changeset.json"
    path.write_text(cs.model_dump_json())
    return str(path)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    gh = FakeGitHub()
    monkeypatch.setenv("FORGE_GITHUB_TOKEN", "t")
    monkeypatch.setattr(github, "_request", gh)
    return gh


def test_command_sets_success_on_every_member_and_is_idempotent(
    tmp_path: Path, fake: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    verdict = _verdict(tmp_path, _cs({"api": A1, "web": B1}))

    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert fake.own(A1)["state"] == "success" and fake.own(B1)["state"] == "success"
    assert len(fake.comments["org/api"]) == 1 and len(fake.comments["org/web"]) == 1
    first = len(fake.writes)
    assert first == 4  # two statuses, two comments

    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert len(fake.writes) == first  # nothing changed, nothing written
    assert "already up to date" in capsys.readouterr().err


def test_command_red_check_on_one_member_blocks_both(
    tmp_path: Path, fake: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.checks[B1] = [{"name": "test", "status": "completed", "conclusion": "failure"},
                       {"name": "Forge linked merge", "status": "in_progress"}]  # fmt: skip
    fake.statuses[B1] = [{"context": "lint", "state": "success", "creator": {"login": "x"}}]
    verdict = _verdict(tmp_path, _cs({"api": A1, "web": B1}))

    assert cli.main(["linked-merge", verdict]) == 1  # dry run: not ready
    assert fake.writes == []
    assert "Waiting on web (org/web#2): failing: test." in capsys.readouterr().out

    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert fake.own(A1)["state"] == "failure"
    assert "waiting on web (org/web#2): failing: test" in fake.own(A1)["description"]


def test_command_ignores_the_job_running_it(tmp_path: Path, fake: FakeGitHub) -> None:
    fake.checks[A1] = [{"name": "gate / linked", "status": "in_progress"}]
    verdict = _verdict(tmp_path, _cs({"api": A1, "web": B1}))

    assert cli.main(["linked-merge", verdict, "--ignore-check", "gate / linked"]) == 0


def test_command_push_resets_then_merge_alone_is_flagged(tmp_path: Path, fake: FakeGitHub) -> None:
    cs = _cs({"api": A1, "web": B1})
    verdict = _verdict(tmp_path, cs)
    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert fake.own(A1)["state"] == "success"

    fake.prs["org/web"]["head"]["sha"] = B2  # a push to web
    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert fake.own(A1)["state"] == "pending"  # api is reset too
    assert fake.own(B2)["state"] == "pending"
    assert "re-score the set" in fake.own(A1)["description"]

    fake.prs["org/api"].update(state="closed", merged=True)  # someone merges api anyway
    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert fake.own(B2)["state"] == "failure"
    assert "set broken: api (org/api#1)" in fake.own(B2)["description"]
    assert "BROKEN" in fake.comments["org/web"][0]["body"]
    assert "BROKEN" in fake.comments["org/api"][0]["body"]  # said on the merged one too


def test_a_status_forged_by_someone_else_does_not_count(tmp_path: Path, fake: FakeGitHub) -> None:
    cs = _cs({"api": A1, "web": B1})
    states = [_ready("api", A1), _ready("web", B1)]
    tag = linked_merge.evaluate(cs, states).members[0].description
    fake.statuses[A1] = [{"context": "Forge linked merge", "state": "success",
                          "description": tag, "creator": {"login": "mallory"}}]  # fmt: skip
    fake.prs["org/api"].update(state="closed", merged=True)
    provider = linked_merge.GitHubProvider(lambda m, u, b: fake("t", m, u, b))

    state = provider.fetch("api", Ref("github", "org/api", 1))

    assert state.own_status is None
    assert linked_merge.evaluate(cs, [state, _ready("web", B1)]).outcome == "broken"


def test_github_mergeability_mapping(fake: FakeGitHub) -> None:
    provider = linked_merge.GitHubProvider(lambda m, u, b: fake("t", m, u, b))
    ref = Ref("github", "org/api", 1)
    for mergeable, state, want, behind in [
        (True, "clean", True, False), (False, "dirty", False, False),
        (None, "unknown", None, False), (True, "behind", True, True),
        (True, "blocked", True, False),  # blocked can be our own status: judged ourselves
    ]:  # fmt: skip
        fake.prs["org/api"].update(mergeable=mergeable, mergeable_state=state)
        got = provider.fetch("api", ref)
        assert (got.mergeable, got.behind) == (want, behind)


# ---------- GitHub and GitLab in one set ----------

GL_API = "https://gitlab.example.com/api/v4"
GL_PROJECT = f"{GL_API}/projects/grp%2Finfra"


class FakeGitLab:
    def __init__(self) -> None:
        self.mr: dict[str, Any] = {
            "sha": GL1, "state": "opened", "author": {"username": "dev"},
            "detailed_merge_status": "mergeable", "has_conflicts": False,
            "head_pipeline": {"sha": GL1, "status": "success"},
        }  # fmt: skip
        self.statuses: list[dict[str, Any]] = []
        self.notes: list[dict[str, Any]] = []
        self.writes: list[tuple[str, str, Any]] = []

    def __call__(self, client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        assert url.startswith(GL_PROJECT)
        first = "page=1" in url
        if method != "GET":
            self.writes.append((method, url, body))
        if method == "GET" and url.endswith("/approvals"):
            return {"approved_by": [{"user": {"username": "rev"}}]}
        if method == "GET" and "/statuses" in url:
            return self.statuses if first else []
        if method == "GET" and "/notes" in url:
            return self.notes if first else []
        if method == "GET":
            return self.mr
        if method == "POST" and "/statuses/" in url:
            self.statuses.append({"id": len(self.statuses) + 1, "name": body["name"],
                                  "status": body["state"], "description": body["description"],
                                  "author": {"username": "forge-bot"}})  # fmt: skip
            return {}
        if method == "POST" and url.endswith("/notes"):
            self.notes.append({"id": 9, "body": body["body"]})
            return {}
        if method == "PUT":
            self.notes[0]["body"] = body["body"]
            return {}
        raise AssertionError(f"unexpected {method} {url}")


def test_a_set_across_github_and_gitlab(
    tmp_path: Path, fake: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    gl = FakeGitLab()
    monkeypatch.setenv("GITLAB_TOKEN", "t")
    monkeypatch.setenv("GITLAB_API_URL", GL_API)

    def request(client: gitlab.Client, method: str, url: str, body: Any = None) -> Any:
        return gl(client, method, url, body)

    monkeypatch.setattr(gitlab.Client, "request", request)
    verdict = _verdict(tmp_path, _cs({"api": A1, "infra": GL1}, after={"api": ["infra"]}))

    gl.mr["head_pipeline"] = {"sha": GL1, "status": "running"}
    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert fake.own(A1)["state"] == "pending"
    assert "waiting on infra (grp/infra!3): still running: pipeline" in fake.own(A1)["description"]
    assert gl.statuses[-1]["status"] == "pending"

    gl.mr["head_pipeline"] = {"sha": GL1, "status": "success"}
    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert fake.own(A1)["state"] == "success"
    assert gl.statuses[-1]["status"] == "success"
    assert "merge in order infra → api" in gl.statuses[-1]["description"]

    writes = len(gl.writes) + len(fake.writes)
    assert cli.main(["linked-merge", verdict, "--post", "--json"]) == 0
    assert len(gl.writes) + len(fake.writes) == writes  # idempotent on both hosts

    gl.mr["state"] = "merged"  # infra merges first, as the order says
    assert cli.main(["linked-merge", verdict, "--post"]) == 0
    assert fake.own(A1)["state"] == "success"
    assert "merge api next" in fake.own(A1)["description"]


def test_missing_credentials_are_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("FORGE_GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    verdict = _verdict(tmp_path, _cs({"api": A1}))

    assert cli.main(["linked-merge", verdict]) == 2
    assert "FORGE_GITHUB_TOKEN" in capsys.readouterr().err


def test_decision_json_round_trips(tmp_path: Path, fake: FakeGitHub,
                                  capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    verdict = _verdict(tmp_path, _cs({"api": A1, "web": B1}))
    assert cli.main(["linked-merge", verdict, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["outcome"] == "ready" and data["order"] == ["api", "web"]

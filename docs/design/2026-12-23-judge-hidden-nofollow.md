# Hidden files stay inside the judge folder

Status: **built**. December 23, 2026.

## Problem

`forge agent qualify` judges a case by writing the agent's commit into `place/judge` and copying each hidden file in at `case.hidden[].target`. The copy ran `target.parent.mkdir(parents=True, exist_ok=True)` and then `shutil.copy2`, and both follow symlinks. The judged tree is the agent's commit, so the agent decides what sits at those paths:

- a committed symlink at a folder on the way (`tests/hidden -> /some/dir`, or `tests -> ../outside`) made Forge create folders and write the hidden file in `/some/dir`;
- a committed symlink at the hidden file's own path made `copy2` overwrite whatever the link pointed at.

Both writes are Forge's own, as the Forge user, after the sandbox user's processes are gone, so the sandbox doesn't contain them. The hidden check is also left outside the judge folder, where a later agent (the next case, or a rerun) can read it. Reproduced on `main` end to end through `run_case` (an agent that commits `tests/hidden -> <tmp>/outside`): the hidden test landed in `<tmp>/outside`.

Two non-link cases also misbehaved: a plain file where a folder goes stopped the whole run with `FileExistsError`, and a folder at the hidden file's path made `copy2` write *into* it, so the check never saw the hidden file at its path. A suite target with `..` was written outside the judge folder too.

## Fix

`_judge_check` now copies each hidden file with `_place_hidden(judge, target, source)`, which walks the target's path one part at a time from the resolved judge folder:

- A folder link whose real path is a folder inside the judge folder is followed, as a checkout would follow it. Mined suites come from real repos, some of which link folders.
- Any other link, or a file where a folder goes, is removed and a real folder made in its place.
- At the file's own path, whatever is there (file, link or folder) is removed, then the hidden file is copied. The hidden file already won over the agent's own file there; now it also wins over a link or a folder.
- A target that is absolute, holds `..` or is empty raises `RuntimeError`: that is a broken suite, not agent behaviour.

Nothing else in `_judge_check` changes, so the hunk sits apart from #167's change to how the tree is written (`_write_tree`, links made last), which still leaves committed links in the judge tree for this step to meet.

## What can change

- `qualify` reports: a case whose agent committed such a link now judges the hidden file at its real path. `check_exit`, `passed`, the set pass counts and the verdict can change for those cases, and only for them.
- A case whose agent put a file where the hidden file's folder goes used to stop the run; it is now judged.
- Scorecard dimensions, gate levels and `forge score` output don't change: this is only the qualify judge.

## Trade-offs and assumptions

- **Follow inside links, replace the rest.** Replacing every link would be simpler, but would empty a linked test folder the real repo has, failing correct agents. Following inside links keeps that tree as a checkout would see it.
- **No race handling.** The check and the write are separate steps. With a sandbox user, the agent's processes are killed before judging and the judge folder stays Forge's until `sandbox.own`, so nothing can swap a path in between. Without one, the agent already runs as the Forge user, so there is no boundary to protect.
- **The judged tree can differ from the commit at the hidden paths.** That was already true for a plain file there; a link or folder there now gets the same treatment.

## Follow-ups

- The scorecard's tree export (`gitutil.export_tree`, `tarfile` with `filter="data"`) raises on a link that leads out of the tree, so `run_case` stops after judging when an agent commits one. That is separate from this fix and left for its own PR.

# Qualification: don't run programs the agent left in `.git`

Status: **built**. December 23, 2026.

## The bug

`forge agent qualify` hands the case's checkout, `.git` included, to the agent (as the sandbox user when one is given). Once the agent's processes are gone, Forge takes the tree back and runs git in it as itself: `git add -A`, `git status` and `git commit` in `_commit_change`, `git diff` for the patch, `git archive` for the judge's tree, and every git call the scorecard makes.

Git runs programs that the repository's own `.git` names:

- `.git/config`: filter drivers (`filter.<name>.clean` / `.smudge`, chosen per path by attributes), `core.fsmonitor`, diff drivers, `gpg.program` with `commit.gpgsign`, `core.hooksPath`, `include.path` and more;
- `.git/hooks/*` (`pre-commit` and friends on Forge's commit);
- `.git/info/attributes`, which picks a filter or driver for every path without showing in the patch.

So an agent that writes `filter.x.clean = <program>` and `* filter=x` gets `<program>` run by Forge's own `git add -A`, as the Forge user, outside the sandbox. Reproduced on `main` through `run_case`: a clean filter ran 3 times, a smudge filter 9 times (the judge's `git archive` and the scorecard), `core.fsmonitor` twice and a `pre-commit` hook once.

## The fix

Right after `sandbox.reclaim(place)` (the agent is dead and Forge owns the tree again), `_distrust_git_dir` puts the dangerous parts of `.git` back to what Forge wrote:

1. If the checkout or its `.git` is now a symlink, a gitfile or anything but a real directory, the case fails with that reason and Forge runs no git there. A `.git` elsewhere could still be written by the sandbox user.
2. `config` is replaced with the bytes Forge read right after `checkout()`, before the agent ran. It is unlinked first, so a symlinked `config` isn't written through.
3. `hooks` and `info` are emptied, and `commondir` and `config.worktree` removed.

With the repository config back to Forge's own, every filter, diff driver or fsmonitor name the agent can still mention (in a committed `.gitattributes`, say) refers to a driver that isn't defined, so git passes content through unchanged.

## Why this approach

- **`-c` overrides** can only switch off settings whose names Forge knows; filter and diff driver names are the agent's choice.
- **Rebuilding the commit without filters** (`hash-object --no-filters`, `update-index`, `write-tree`, `commit-tree`) would protect the commit only. The patch, the judge's tree and the scorecard would still run git against the agent's config.
- **Resetting the files** protects every git command that follows, Forge's and the scorecard's, without touching them. It's also the narrowest change: one helper and two hunks in `run_case`.

The global and system git configs are left alone: they belong to the Forge user, not the agent. A filter defined there (git-lfs, for example) can still be picked by a committed `.gitattributes`, as for any repository the user runs git in.

## What can change

- Qualification reports: a case whose agent swapped `.git` or the checkout for a link now fails with `the agent replaced … with a link or a file, so it wasn't judged`. Before, Forge used whatever the link pointed to.
- The agent's own repository settings (`.git/config`, `info/exclude`, `info/attributes`) no longer affect the commit Forge makes or the patch it keeps. A path hidden only through `.git/info/exclude` is now committed and shows in `changed_files`.
- No scorecard dimension, score, gate or spec changes.

## Limits

- `.git/objects/info/alternates` is left alone: it can't make git run programs.
- Without a sandbox user, the agent already runs as the Forge user, so this changes nothing there. Such reports don't qualify an agent anyway (`require_isolation`).
- `effort.json` is still read through a symlink (see follow-ups in the PR).

# SARIF URIs: decode percent-escapes before matching changed files

**Status:** proposed · **Area:** Security dimension (`src/forge/sarif.py`)

## Problem

SARIF 2.1.0 stores a result's file as `artifactLocation.uri`, a URI reference, so a
compliant scanner percent-encodes it: CodeQL writes `app/my%20views/handler.py` for
`app/my views/handler.py` and `caf%C3%A9.py` for `café.py`. Forge compared that text with
the changed file names from git as written. A finding in any file whose name has a space,
a non-ASCII letter or another escaped character never matched, so it was counted as
pre-existing: Security scored 0 and the gate passed where a new critical finding should
block. The advisory table showed the escaped form too.

## Change

`sarif._norm` decodes percent-escapes with `urllib.parse.unquote` after removing the
`file://` prefix and before stripping `./`. Text that isn't a valid escape (a bare `%`
from a scanner that writes raw paths) is left as it is, so non-encoding scanners keep
matching.

## What can move

- **Security** score, gate and items: findings on added lines of files with escaped
  characters in their names now count (e.g. 0/PASS → 40/BLOCK for one critical finding).
  `pre_existing` drops by the same number.
- **Advisory findings** table: paths are shown decoded.
- The scorecard fingerprint hashes every dimension's result, so it changes wherever the
  Security result above changes; elsewhere it stays the same.
- Nothing changes for files whose names need no escaping.

## Trade-offs and assumptions

- The merged spec (`spec/scoring/security.v1.md`) says paths are matched "after removing a
  `file://` prefix and a leading `./`". Decoding is how a URI becomes the file path the
  spec matches on, so this reads as a fix, not a scoring change; the spec file is not
  edited. A later spec version can state the decoding explicitly.
- A non-compliant scanner that writes a literal file name containing `%20` (or another
  valid escape) unencoded would now be decoded wrongly. That name is far rarer than spaces
  or non-ASCII names reported by CodeQL.
- Non-ASCII names also depend on the changed-file list being read unquoted from git (open
  PR #71); spaces are never quoted by git, so they are fixed on their own.

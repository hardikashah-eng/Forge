"""CODEOWNERS paths as Forge globs (GitHub, GitLab and Bitbucket use the same pattern style)."""

from __future__ import annotations

# Where GitHub looks for CODEOWNERS, in its order; it uses the first file it finds.
# https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners#codeowners-file-location
LOCATIONS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")


def _with_section_owners(text: str) -> list[str]:
    """The file's lines, with each GitLab section's default owners written onto its entries.

    A GitLab section heading may name default owners (``[Docs] @docs-team``, also optional
    ``^[Docs]`` and ``[Docs][2]`` headings). An entry in that section that names no owners
    of its own has those owners. Headings are left out: they name no path. Entries outside
    a section, or in one without default owners, are returned as they are.
    """
    out: list[str] = []
    defaults: list[str] = []
    for raw in text.splitlines():
        heading = _heading_owners(raw.strip())
        if heading is not None:
            defaults = heading
            continue
        body = raw.split("#", 1)[0].strip()
        if defaults and len(body.replace("\\ ", "\0").split()) == 1:
            raw = f"{body} {' '.join(defaults)}"
        out.append(raw)
    return out


def _heading_owners(line: str) -> list[str] | None:
    """A GitLab section heading's default owners ([] if none), or None if not a heading."""
    rest = line.removeprefix("^")
    end = rest.find("]")
    if not rest.startswith("[") or end < 2:
        return None
    rest = rest[end + 1 :]
    if rest.startswith("["):  # required approvals: [Section][2]
        count, _, rest = rest[1:].partition("]")
        if not count.isdigit():
            return None
    if rest and not rest[0].isspace():
        return None
    return rest.split("#", 1)[0].split()


def globs(text: str) -> list[str]:
    """Every owned path in a CODEOWNERS file, as globs that also cover a directory's files."""
    patterns: list[str] = []
    for line in _with_section_owners(text):
        line = line.split("#", 1)[0].strip()
        parts = fields(line)
        if len(parts) < 2 or line.startswith("["):  # no owner, or a GitLab section
            continue
        pattern = parts[0]
        anchored = pattern.startswith("/") or "/" in pattern.rstrip("/")
        pattern = pattern.strip("/")
        if not anchored:
            pattern = f"**/{pattern}"
        patterns += [pattern, f"{pattern}/**"]
    return patterns


def fields(line: str) -> list[str]:
    """A CODEOWNERS line split on whitespace, except a space escaped with a backslash:
    ``/My\\ Folder/ @team`` is the path ``/My Folder/`` and one owner."""
    return [f.replace("\0", " ") for f in line.replace("\\ ", "\0").split()]

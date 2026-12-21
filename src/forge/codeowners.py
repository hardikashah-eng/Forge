"""CODEOWNERS paths as Forge globs (GitHub, GitLab and Bitbucket use the same pattern style)."""

from __future__ import annotations

# Where GitHub looks for CODEOWNERS, in its order; it uses the first file it finds.
# https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners#codeowners-file-location
LOCATIONS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")


def globs(text: str) -> list[str]:
    """Every owned path in a CODEOWNERS file, as globs that also cover a directory's files."""
    patterns: list[str] = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if len(line.split()) < 2 or line.startswith("["):  # no owner, or a GitLab section
            continue
        pattern = line.split()[0]
        anchored = pattern.startswith("/") or "/" in pattern.rstrip("/")
        pattern = pattern.strip("/")
        if not anchored:
            pattern = f"**/{pattern}"
        patterns += [pattern, f"{pattern}/**"]
    return patterns

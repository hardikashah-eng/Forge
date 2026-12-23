"""JSON over HTTPS for the code-host APIs, refusing any URL outside the API's root."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable
from typing import Any


def request_json(method: str, url: str, root: str, headers: dict[str, str],
                 body: dict[str, Any] | None = None, name: str = "") -> Any:  # fmt: skip
    """Call ``url`` (which must start with ``root``) and return its parsed JSON, or None."""
    if not url.startswith(root):
        raise ValueError(f"refusing to call {url}: not {name or root}")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - fixed root
    for key, value in {"Accept": "application/json", **headers}.items():
        req.add_header(key, value)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - fixed root
        raw = resp.read()
    return json.loads(raw) if raw else None


class PageLimitError(ValueError):
    """A paged list had more items than Forge reads; the caller must not act on a partial list.

    It is a ``ValueError`` so the places that already refuse bad API data (a comment that
    is skipped, ``forge linked-merge``) report it the same way, instead of acting on a list
    with its tail cut off.
    """


def numbered_pages(get: Callable[[str], Any], url: str, limit: int = 50) -> list[Any]:
    """Every item of a list API paged with ``page`` and ``per_page`` (GitHub, GitLab).

    A page with fewer than 100 items is the last. After ``limit`` full pages this reads one
    more: if it still has items, the list is longer than Forge reads and this raises
    ``PageLimitError`` rather than return part of it. Callers look for their own comment or
    the newest review in these lists, and a list cut short looks like one without it.
    """
    sep = "&" if "?" in url else "?"
    items: list[Any] = []
    for page in range(1, limit + 1):
        batch = get(f"{url}{sep}per_page=100&page={page}") or []
        items += batch
        if len(batch) < 100:
            return items
    if get(f"{url}{sep}per_page=100&page={limit + 1}"):
        raise PageLimitError(
            f"{url} lists more than {len(items)} items and Forge reads only the first "
            f"{len(items)}, so it won't act on part of the list"
        )
    return items

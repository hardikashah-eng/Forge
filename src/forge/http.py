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


def numbered_pages(get: Callable[[str], Any], url: str, limit: int = 50) -> list[Any]:
    """Every item of a list API paged with ``page`` and ``per_page`` (GitHub, GitLab)."""
    items: list[Any] = []
    for page in range(1, limit + 1):
        batch = get(f"{url}{'&' if '?' in url else '?'}per_page=100&page={page}")
        if not batch:
            break
        items += batch
    return items

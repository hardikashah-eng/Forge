"""Short-lived GitHub tokens for the gate, so it need not keep a long-lived secret.

Three providers, all returning a :class:`Token`:

``EnvTokenProvider``
    the token the workflow already has (``FORGE_GITHUB_TOKEN`` or ``GITHUB_TOKEN``). Today's
    behaviour; nothing is minted.
``OidcExchangeProvider``
    keyless: asks GitHub Actions for the job's OIDC token and trades it, at a token-exchange
    service the owner runs, for a GitHub App installation token. No App key in the repo.
``AppJwtProvider``
    signs a GitHub App JWT with the App's private key and asks GitHub for an installation
    token. Not keyless: the key is a secret. Needs the optional ``cryptography`` package.

Every minted token asks for the fewest permissions (``GATE_PERMISSIONS`` by default) on one
repository, is checked to carry no more than was asked, and knows when it expires.
:class:`RefreshingTokenSource` mints a new one before the old one runs out.

Tokens never appear in ``repr``, in exceptions or in log lines this module writes. HTTP goes
through a ``Transport`` so tests use a fake one, and time through a ``Clock`` (a fake one in
tests). See docs/github-app-auth.md and docs/design/2026-12-21-github-app-auth.md.
"""

from __future__ import annotations

import base64
import importlib
import importlib.util
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

API = "https://api.github.com"
API_VERSION = "2022-11-28"

# What `forge post` needs: the commit status and the scorecard comment (and reading reviews,
# the PR and statuses for REVIEW approval, which these levels cover).
GATE_PERMISSIONS: Mapping[str, str] = {"pull_requests": "write", "statuses": "write"}

# GitHub allows an App JWT to live at most 10 minutes and advises backdating `iat` by 60
# seconds for clock drift. Forge stays under the limit with a 9-minute lifetime.
JWT_BACKDATE = 60
JWT_LIFETIME = 9 * 60

# Mint a new token when the current one has less than this left.
REFRESH_MARGIN = 5 * 60

DEFAULT_AUDIENCE = "forge-gate"

_LEVELS = frozenset({"read", "write"})
_NAME = re.compile(r"^[a-z][a-z_]{0,63}$")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
# Installation tokens are `ghs_` plus letters, digits and underscores (the stateless format
# is longer); allow JWT-like dots and dashes, never whitespace, so a token can't inject a
# line into $GITHUB_OUTPUT or $GITHUB_ENV.
_TOKEN = re.compile(r"^[A-Za-z0-9_.\-]{20,4096}$")


class AuthError(Exception):
    """A token couldn't be obtained or failed a check. Never carries a token."""


# (method, url, headers, body) -> (status, body)
Transport = Callable[[str, str, Mapping[str, str], bytes | None], tuple[int, bytes]]
Clock = Callable[[], float]


def urllib_transport(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None
) -> tuple[int, bytes]:
    """The real transport: HTTPS only, 30-second timeout, HTTP errors returned as statuses."""
    if not url.startswith("https://"):
        raise AuthError(f"refusing a non-HTTPS URL: {_where(url)}")
    req = urllib.request.Request(url, data=body, method=method)  # noqa: S310 - https only
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - https only
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


@dataclass(frozen=True)
class Token:
    """A GitHub token and what is known about it. ``repr`` never shows the value."""

    value: str = field(repr=False)
    source: str
    expires_at: float | None = None
    permissions: Mapping[str, str] = field(default_factory=dict)

    def needs_refresh(self, now: float, margin: float = REFRESH_MARGIN) -> bool:
        """True when the token expires within ``margin`` seconds (never for unknown expiry)."""
        return self.expires_at is not None and self.expires_at - now <= margin


class TokenProvider(Protocol):
    def token(self) -> Token: ...


def parse_permissions(pairs: list[str] | None) -> dict[str, str]:
    """``["statuses=write", ...]`` to a permissions object; ``GATE_PERMISSIONS`` if empty."""
    if not pairs:
        return dict(GATE_PERMISSIONS)
    out: dict[str, str] = {}
    for pair in pairs:
        name, _, level = pair.partition("=")
        out[name.strip()] = level.strip()
    return check_permissions(out)


def check_permissions(permissions: Mapping[str, str]) -> dict[str, str]:
    """Validate names and levels; an empty request is refused (it would mean 'everything')."""
    if not permissions:
        raise AuthError("ask for at least one permission; none would grant all the App has")
    for name, level in permissions.items():
        if not _NAME.match(name) or level not in _LEVELS:
            raise AuthError(f"bad permission {name}={level} (want name=read or name=write)")
    return dict(permissions)


def _covers(granted: str | None, wanted: str) -> bool:
    return granted == wanted or (granted == "write" and wanted == "read")


def check_granted(asked: Mapping[str, str], granted: Mapping[str, Any]) -> None:
    """The token must have every permission asked for and nothing more (metadata aside)."""
    missing = [f"{k}={v}" for k, v in asked.items() if not _covers(granted.get(k), v)]
    if missing:
        raise AuthError(f"token lacks {', '.join(missing)}; grant it to the App installation")
    extra = sorted(
        f"{k}={v}"
        for k, v in granted.items()
        if k != "metadata" and (k not in asked or (v == "write" and asked[k] == "read"))
    )
    if extra:
        raise AuthError(f"token has more than asked for ({', '.join(extra)}); refusing it")


def _where(url: str) -> str:
    """Scheme, host and path only: queries can carry credentials."""
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def _redact(text: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


def _call(
    transport: Transport,
    method: str,
    url: str,
    bearer: str,
    body: Mapping[str, Any] | None = None,
    expect: tuple[int, ...] = (200,),
    secrets: tuple[str, ...] = (),
) -> Any:
    headers = {
        "Authorization": f"Bearer {bearer}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": "forge-gate",
    }
    data = None
    if body is not None:
        data = json.dumps(body, sort_keys=True).encode()
        headers["Content-Type"] = "application/json"
    status, raw = transport(method, url, headers, data)
    if status not in expect:
        message = ""
        try:
            parsed = json.loads(raw) if raw else {}
            if isinstance(parsed, dict):
                message = str(parsed.get("message", ""))[:200]
        except ValueError:
            pass
        detail = _redact(message, (bearer, *secrets))
        raise AuthError(
            f"{method} {_where(url)} returned {status}{': ' + detail if detail else ''}"
        )
    try:
        return json.loads(raw) if raw else None
    except ValueError as exc:
        raise AuthError(f"{method} {_where(url)} returned a body that isn't JSON") from exc


def _expiry(value: Any) -> float:
    """GitHub's ``expires_at`` (ISO 8601, e.g. ``2026-12-21T10:00:00Z``) as epoch seconds."""
    if not isinstance(value, str):
        raise AuthError("the token response has no expires_at")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError as exc:
        raise AuthError("the token response's expires_at isn't a timestamp") from exc


def _installation_token(data: Any, source: str, asked: Mapping[str, str], now: float) -> Token:
    if not isinstance(data, dict) or not isinstance(data.get("token"), str):
        raise AuthError("the token response has no token")
    value = data["token"]
    if not _TOKEN.match(value):
        raise AuthError("the token response's token has an unexpected format")
    expires = _expiry(data.get("expires_at"))
    if expires <= now:
        raise AuthError("the token response is already expired")
    granted = data.get("permissions")
    if not isinstance(granted, dict):
        raise AuthError("the token response doesn't say what the token may do")
    check_granted(asked, granted)
    return Token(value, source, expires, {str(k): str(v) for k, v in granted.items()})


def _repo_parts(repository: str) -> tuple[str, str]:
    if not _REPO.match(repository):
        raise AuthError(f"bad repository {repository!r} (want owner/name)")
    owner, name = repository.split("/", 1)
    return owner, name


def _api_root(api: str) -> str:
    if not api.startswith("https://"):
        raise AuthError(f"refusing a non-HTTPS API URL: {_where(api)}")
    return api.rstrip("/")


@dataclass
class EnvTokenProvider:
    """The token the job already has. Expiry isn't known, so it is never refreshed."""

    env: Mapping[str, str]
    names: tuple[str, ...] = ("FORGE_GITHUB_TOKEN", "GITHUB_TOKEN")

    def token(self) -> Token:
        for name in self.names:
            value = self.env.get(name, "")
            if value:
                return Token(value, f"env:{name}")
        raise AuthError(f"none of {', '.join(self.names)} is set")


def crypto_available() -> bool:
    """Whether the optional ``cryptography`` package (for App JWTs) can be imported."""
    return importlib.util.find_spec("cryptography") is not None


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _rs256(private_key_pem: bytes, message: bytes) -> bytes:
    """RS256 (RSASSA-PKCS1-v1_5 with SHA-256) through ``cryptography``, imported lazily."""
    try:
        serialization = importlib.import_module("cryptography.hazmat.primitives.serialization")
        hashes = importlib.import_module("cryptography.hazmat.primitives.hashes")
        padding = importlib.import_module("cryptography.hazmat.primitives.asymmetric.padding")
        rsa = importlib.import_module("cryptography.hazmat.primitives.asymmetric.rsa")
    except ImportError as exc:
        raise AuthError(
            "signing an App JWT needs the 'cryptography' package, which Forge doesn't install;"
            " use the OIDC exchange or actions/create-github-app-token instead"
        ) from exc
    try:
        key = serialization.load_pem_private_key(private_key_pem, password=None)
    except (ValueError, TypeError) as exc:
        raise AuthError("the App private key isn't an unencrypted PEM key") from exc
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise AuthError("the App private key must be RSA, 2048 bits or more")
    return bytes(key.sign(message, padding.PKCS1v15(), hashes.SHA256()))


def app_jwt(issuer: str, private_key_pem: bytes, now: float) -> str:
    """A GitHub App JWT: RS256, ``iat`` 60 s in the past, ``exp`` 9 minutes ahead."""
    if not issuer or not re.match(r"^[A-Za-z0-9.]{1,64}$", issuer):
        raise AuthError("the App client ID (or app ID) is missing or malformed")
    header = {"alg": "RS256", "typ": "JWT"}
    claims = {"iat": int(now) - JWT_BACKDATE, "exp": int(now) + JWT_LIFETIME, "iss": issuer}
    signing_input = ".".join(
        _b64url(json.dumps(part, separators=(",", ":"), sort_keys=True).encode())
        for part in (header, claims)
    )
    signature = _rs256(private_key_pem, signing_input.encode("ascii"))
    return f"{signing_input}.{_b64url(signature)}"


@dataclass
class AppJwtProvider:
    """An installation token minted with the App's private key (the non-keyless fallback)."""

    issuer: str  # client ID (GitHub recommends it) or app ID
    private_key_pem: bytes = field(repr=False)
    repository: str
    permissions: Mapping[str, str] = field(default_factory=lambda: dict(GATE_PERMISSIONS))
    installation_id: int | None = None
    api: str = API
    transport: Transport = urllib_transport
    clock: Clock = time.time

    def token(self) -> Token:
        asked = check_permissions(self.permissions)
        owner, name = _repo_parts(self.repository)
        root = _api_root(self.api)
        now = self.clock()
        jwt = app_jwt(self.issuer, self.private_key_pem, now)
        installation = self.installation_id
        if installation is None:
            found = _call(self.transport, "GET", f"{root}/repos/{owner}/{name}/installation", jwt)
            installation = int(found["id"]) if isinstance(found, dict) and "id" in found else 0
            if installation <= 0:
                raise AuthError(f"the App isn't installed on {self.repository}")
        data = _call(
            self.transport,
            "POST",
            f"{root}/app/installations/{installation}/access_tokens",
            jwt,
            {"repositories": [name], "permissions": asked},
            expect=(201,),
        )
        return _checked(self.transport, root, data, "app-jwt", asked, now)


def _checked(
    transport: Transport, root: str, data: Any, source: str, asked: Mapping[str, str], now: float
) -> Token:
    """Check a minted token; revoke it (best effort) if it fails, so nothing broad lingers."""
    try:
        return _installation_token(data, source, asked, now)
    except AuthError:
        value = data.get("token") if isinstance(data, dict) else None
        if isinstance(value, str) and value:
            try:
                revoke(value, transport=transport, api=root)
            except AuthError:
                pass
        raise


@dataclass
class OidcExchangeProvider:
    """Keyless: trade the job's Actions OIDC token for an installation token.

    The exchange service is run by the repository owner and holds the App key. It must
    verify the OIDC token's signature and then apply :func:`check_claims` (or the same
    rules) before minting. Its response has GitHub's shape: ``token``, ``expires_at`` and
    ``permissions``.
    """

    exchange_url: str
    repository: str
    env: Mapping[str, str] = field(repr=False)
    audience: str = DEFAULT_AUDIENCE
    permissions: Mapping[str, str] = field(default_factory=lambda: dict(GATE_PERMISSIONS))
    api: str = API  # where to revoke a token that fails its checks
    transport: Transport = urllib_transport
    clock: Clock = time.time

    def oidc_token(self) -> str:
        """The job's OIDC token for ``audience`` (needs ``permissions: id-token: write``)."""
        url = self.env.get("ACTIONS_ID_TOKEN_REQUEST_URL", "")
        bearer = self.env.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "")
        if not url or not bearer:
            raise AuthError("no Actions OIDC token: give the job `permissions: id-token: write`")
        if not url.startswith("https://"):
            raise AuthError("ACTIONS_ID_TOKEN_REQUEST_URL isn't HTTPS")
        if not re.match(r"^[A-Za-z0-9:/._-]{1,128}$", self.audience):
            raise AuthError("bad OIDC audience")
        sep = "&" if "?" in url else "?"
        query = urllib.parse.urlencode({"audience": self.audience})
        data = _call(self.transport, "GET", f"{url}{sep}{query}", bearer)
        value = data.get("value") if isinstance(data, dict) else None
        if not isinstance(value, str) or value.count(".") != 2:
            raise AuthError("the Actions OIDC response has no token")
        return value

    def token(self) -> Token:
        asked = check_permissions(self.permissions)
        _repo_parts(self.repository)
        if not self.exchange_url.startswith("https://"):
            raise AuthError(f"refusing a non-HTTPS exchange URL: {_where(self.exchange_url)}")
        now = self.clock()
        oidc = self.oidc_token()
        data = _call(
            self.transport,
            "POST",
            self.exchange_url,
            oidc,
            {"repository": self.repository, "permissions": asked},
            expect=(200, 201),
        )
        return _checked(self.transport, _api_root(self.api), data, "oidc-exchange", asked, now)


@dataclass
class RefreshingTokenSource:
    """Hands out the provider's token, minting a new one when it is about to expire."""

    provider: TokenProvider
    clock: Clock = time.time
    margin: float = REFRESH_MARGIN
    _current: Token | None = field(default=None, repr=False)

    def get(self) -> Token:
        current = self._current
        if current is None or current.needs_refresh(self.clock(), self.margin):
            current = self.provider.token()
            self._current = current
        return current


def revoke(token: str, transport: Transport = urllib_transport, api: str = API) -> None:
    """Revoke an installation token (``DELETE /installation/token``, 204)."""
    _call(transport, "DELETE", f"{_api_root(api)}/installation/token", token, expect=(204,))


@dataclass(frozen=True)
class ExchangePolicy:
    """What an exchange service must check on an Actions OIDC token, after its signature.

    The defaults bind the token to Forge's gate: the gate workflow file on the default
    branch, run by ``workflow_run`` (so it comes from the default branch, never from a PR).
    """

    repository: str
    repository_id: str
    audience: str = DEFAULT_AUDIENCE
    workflow_path: str = ".github/workflows/forge-gate.yml"
    default_branch: str = "main"
    events: frozenset[str] = frozenset({"workflow_run"})
    issuer: str = "https://token.actions.githubusercontent.com"
    allowed_permissions: Mapping[str, str] = field(default_factory=lambda: dict(GATE_PERMISSIONS))


def check_claims(claims: Mapping[str, Any], policy: ExchangePolicy, now: float) -> list[str]:
    """Reasons to refuse a (signature-verified) OIDC token; empty means it may be exchanged."""
    ref = f"refs/heads/{policy.default_branch}"
    want_workflow = f"{policy.repository}/{policy.workflow_path}@{ref}"
    reasons: list[str] = []
    if claims.get("iss") != policy.issuer:
        reasons.append("issuer isn't GitHub Actions")
    aud = claims.get("aud")
    if not (aud == policy.audience or (isinstance(aud, list) and policy.audience in aud)):
        reasons.append("audience isn't the gate's")
    exp, nbf = claims.get("exp"), claims.get("nbf", claims.get("iat"))
    if not isinstance(exp, int | float) or exp <= now:
        reasons.append("token expired")
    if isinstance(nbf, int | float) and nbf > now + 60:
        reasons.append("token not valid yet")
    if str(claims.get("repository_id", "")) != policy.repository_id:
        reasons.append("another repository (by ID)")
    if claims.get("repository") != policy.repository:
        reasons.append("another repository (by name)")
    if claims.get("ref") != ref:
        reasons.append(f"not run from {ref}")
    if claims.get("workflow_ref") != want_workflow:
        reasons.append("not the gate workflow on the default branch")
    if claims.get("event_name") not in policy.events:
        reasons.append("not triggered by an allowed event")
    return reasons


def check_requested(requested: Mapping[str, str], policy: ExchangePolicy) -> list[str]:
    """Reasons to refuse the permissions asked for: never more than the policy allows."""
    return [
        f"{k}={v} not allowed"
        for k, v in requested.items()
        if not _covers(policy.allowed_permissions.get(k), v)
    ]

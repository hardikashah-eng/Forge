"""GitHub App auth for the gate: providers, checks and `forge app-token`, with no network."""

from __future__ import annotations

import argparse
import base64
import importlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from forge import ghauth
from forge.commands import app_token

NOW = 1_800_000_000.0  # fixed clock
LATER = "2027-01-15T08:30:00Z"  # after NOW
TOKEN = "ghs_" + "A1b2C3d4" * 5


@dataclass
class FakeTransport:
    """Answers (method, url-prefix) from a table and records every call."""

    routes: dict[tuple[str, str], tuple[int, Any]]
    calls: list[tuple[str, str, dict[str, str], Any]] = field(default_factory=list)

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        self.calls.append((method, url, dict(headers), json.loads(body) if body else None))
        for (m, prefix), (status, payload) in self.routes.items():
            if m == method and url.startswith(prefix):
                return status, json.dumps(payload).encode() if payload is not None else b""
        return 404, b'{"message": "Not Found"}'


def _minted(perms: dict[str, str] | None = None) -> dict[str, Any]:
    granted = {"metadata": "read", **(perms or dict(ghauth.GATE_PERMISSIONS))}
    return {"token": TOKEN, "expires_at": LATER, "permissions": granted}


def _clock() -> float:
    return NOW


OIDC_ENV = {
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://pipelines.example/idtoken?api-version=2.0",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "runner-request-secret",
}
OIDC_JWT = "aaa.bbb.ccc"


def _oidc(transport: FakeTransport, **kw: Any) -> ghauth.OidcExchangeProvider:
    return ghauth.OidcExchangeProvider(
        "https://sts.example/forge", "acme/widgets", OIDC_ENV,
        transport=transport, clock=_clock, **kw,
    )  # fmt: skip


def _oidc_routes(minted: Any, status: int = 200) -> FakeTransport:
    return FakeTransport({
        ("GET", "https://pipelines.example/idtoken"): (200, {"value": OIDC_JWT}),
        ("POST", "https://sts.example/forge"): (status, minted),
        ("DELETE", "https://api.github.com/installation/token"): (204, None),
    })  # fmt: skip


# --- tokens and permissions ---------------------------------------------------------------


def test_token_repr_never_shows_the_value() -> None:
    token = ghauth.Token(TOKEN, "oidc-exchange", NOW + 3600)
    assert TOKEN not in repr(token)
    assert TOKEN not in str(token)


def test_refresh_only_near_expiry_and_never_for_unknown_expiry() -> None:
    token = ghauth.Token(TOKEN, "x", NOW + 3600)
    assert not token.needs_refresh(NOW)
    assert token.needs_refresh(NOW + 3600 - 299)
    assert not ghauth.Token(TOKEN, "env").needs_refresh(NOW + 10**9)


def test_permissions_default_to_the_gate_minimum_and_are_validated() -> None:
    assert ghauth.parse_permissions(None) == {"pull_requests": "write", "statuses": "write"}
    assert ghauth.parse_permissions(["checks=write"]) == {"checks": "write"}
    for bad in (["contents=admin"], ["Contents=read"], ["x"]):
        with pytest.raises(ghauth.AuthError):
            ghauth.parse_permissions(bad)
    with pytest.raises(ghauth.AuthError, match="at least one"):
        ghauth.check_permissions({})


def test_granted_must_match_what_was_asked() -> None:
    asked = {"statuses": "write", "pull_requests": "read"}
    ghauth.check_granted(asked, {"statuses": "write", "pull_requests": "read", "metadata": "read"})
    ghauth.check_granted({"statuses": "read"}, {"statuses": "read"})
    with pytest.raises(ghauth.AuthError, match="lacks statuses=write"):
        ghauth.check_granted(asked, {"statuses": "read", "pull_requests": "read"})
    with pytest.raises(ghauth.AuthError, match="more than asked"):
        ghauth.check_granted(asked, {**asked, "contents": "write"})
    with pytest.raises(ghauth.AuthError, match="more than asked"):
        ghauth.check_granted(asked, {"statuses": "write", "pull_requests": "write"})


def test_env_provider_prefers_forge_token() -> None:
    env = {"GITHUB_TOKEN": "b" * 40, "FORGE_GITHUB_TOKEN": "a" * 40}
    assert ghauth.EnvTokenProvider(env).token().source == "env:FORGE_GITHUB_TOKEN"
    with pytest.raises(ghauth.AuthError):
        ghauth.EnvTokenProvider({}).token()


# --- keyless: OIDC exchange ----------------------------------------------------------------


def test_oidc_exchange_mints_a_scoped_short_lived_token() -> None:
    transport = _oidc_routes(_minted())
    token = _oidc(transport).token()
    assert token.value == TOKEN and token.source == "oidc-exchange"
    assert token.expires_at is not None and token.expires_at > NOW
    (m1, url1, h1, _), (m2, url2, h2, body2) = transport.calls
    assert m1 == "GET" and "audience=forge-gate" in url1 and url1.count("?") == 1
    assert h1["Authorization"] == "Bearer runner-request-secret"
    assert m2 == "POST" and url2 == "https://sts.example/forge"
    assert h2["Authorization"] == f"Bearer {OIDC_JWT}"
    assert body2 == {"repository": "acme/widgets", "permissions": dict(ghauth.GATE_PERMISSIONS)}


def test_oidc_needs_id_token_permission() -> None:
    provider = ghauth.OidcExchangeProvider(
        "https://sts.example/forge", "acme/widgets", {}, transport=_oidc_routes(_minted())
    )
    with pytest.raises(ghauth.AuthError, match="id-token: write"):
        provider.token()


def test_oidc_refuses_plain_http_exchange() -> None:
    transport = _oidc_routes(_minted())
    provider = ghauth.OidcExchangeProvider(
        "http://sts.example/forge", "acme/widgets", OIDC_ENV, transport=transport
    )
    with pytest.raises(ghauth.AuthError, match="non-HTTPS"):
        provider.token()
    assert transport.calls == []  # the OIDC token was never even requested


def test_a_broader_token_is_refused_and_revoked() -> None:
    transport = _oidc_routes(_minted({**ghauth.GATE_PERMISSIONS, "contents": "write"}))
    with pytest.raises(ghauth.AuthError, match="more than asked"):
        _oidc(transport).token()
    method, url, headers, _ = transport.calls[-1]
    assert (method, url) == ("DELETE", "https://api.github.com/installation/token")
    assert headers["Authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize(
    "minted",
    [
        {"token": TOKEN, "expires_at": "2020-01-01T00:00:00Z", "permissions": {}},
        {"token": "ghs_x\nFOO=bar" + "a" * 20, "expires_at": LATER, "permissions": {}},
        {"token": TOKEN, "permissions": dict(ghauth.GATE_PERMISSIONS)},
        {"expires_at": LATER},
    ],
)
def test_bad_exchange_responses_are_refused(minted: dict[str, Any]) -> None:
    with pytest.raises(ghauth.AuthError):
        _oidc(_oidc_routes(minted)).token()


def test_errors_never_carry_a_token() -> None:
    echo = {"message": f"denied for {OIDC_JWT} / runner-request-secret"}
    with pytest.raises(ghauth.AuthError) as info:
        _oidc(_oidc_routes(echo, status=403)).token()
    text = str(info.value)
    assert "403" in text and OIDC_JWT not in text
    assert "?" not in text  # no query strings in messages


def test_refreshing_source_mints_again_before_expiry() -> None:
    now = [NOW]
    transport = _oidc_routes(_minted())
    source = ghauth.RefreshingTokenSource(_oidc(transport), clock=lambda: now[0])
    first = source.get()
    assert source.get() is first and len(transport.calls) == 2
    assert first.expires_at is not None
    now[0] = first.expires_at - 60  # inside the 5-minute margin
    source.get()
    assert len(transport.calls) == 4


# --- the exchange service's binding rules ---------------------------------------------------

POLICY = ghauth.ExchangePolicy(repository="acme/widgets", repository_id="42")
GOOD = {
    "iss": "https://token.actions.githubusercontent.com",
    "aud": "forge-gate",
    "exp": NOW + 300,
    "iat": NOW - 5,
    "repository": "acme/widgets",
    "repository_id": "42",
    "ref": "refs/heads/main",
    "workflow_ref": "acme/widgets/.github/workflows/forge-gate.yml@refs/heads/main",
    "event_name": "workflow_run",
}


def test_the_gate_workflow_on_main_may_exchange() -> None:
    assert ghauth.check_claims(GOOD, POLICY, NOW) == []
    assert ghauth.check_requested(dict(ghauth.GATE_PERMISSIONS), POLICY) == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"ref": "refs/heads/agent/patch"}, "not run from"),
        ({"workflow_ref": "acme/widgets/.github/workflows/evil.yml@refs/heads/main"},
         "not the gate workflow"),
        ({"workflow_ref": "acme/widgets/.github/workflows/forge-gate.yml@refs/heads/x"},
         "not the gate workflow"),
        ({"event_name": "pull_request"}, "event"),
        ({"repository_id": "43"}, "by ID"),
        ({"aud": "https://github.com/acme"}, "audience"),
        ({"exp": NOW - 1}, "expired"),
        ({"iss": "https://evil.example"}, "issuer"),
    ],
)  # fmt: skip
def test_other_branches_workflows_and_repos_are_refused(
    change: dict[str, Any], reason: str
) -> None:
    reasons = ghauth.check_claims({**GOOD, **change}, POLICY, NOW)
    assert any(reason in r for r in reasons), reasons


def test_the_service_never_grants_more_than_the_policy() -> None:
    assert ghauth.check_requested({"contents": "write"}, POLICY) == ["contents=write not allowed"]


# --- non-keyless fallback: App JWT -----------------------------------------------------------


def _crypto(name: str) -> Any:
    """A ``cryptography`` submodule, imported dynamically: it's optional (not a Forge
    dependency), so neither the tests nor mypy may require it."""
    pytest.importorskip("cryptography", reason="optional: App JWT signing needs cryptography")
    return importlib.import_module(f"cryptography.hazmat.primitives.{name}")


def _rsa_pem() -> tuple[bytes, Any]:
    serialization = _crypto("serialization")
    key = _crypto("asymmetric.rsa").generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    return bytes(pem), key.public_key()


def _b64decode(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def test_app_jwt_has_githubs_claims_and_verifies() -> None:
    pem, public = _rsa_pem()
    hashes, padding = _crypto("hashes"), _crypto("asymmetric.padding")

    jwt = ghauth.app_jwt("Iv23liABC", pem, NOW)
    header, claims, signature = jwt.split(".")
    assert json.loads(_b64decode(header)) == {"alg": "RS256", "typ": "JWT"}
    body = json.loads(_b64decode(claims))
    assert body == {"iat": int(NOW) - 60, "exp": int(NOW) + 540, "iss": "Iv23liABC"}
    assert body["exp"] - body["iat"] <= 600  # GitHub's 10-minute maximum
    public.verify(_b64decode(signature), f"{header}.{claims}".encode(),
                  padding.PKCS1v15(), hashes.SHA256())  # fmt: skip


def test_app_provider_finds_the_installation_and_scopes_the_token() -> None:
    pem, _ = _rsa_pem()
    transport = FakeTransport({
        ("GET", "https://api.github.com/repos/acme/widgets/installation"): (200, {"id": 77}),
        ("POST", "https://api.github.com/app/installations/77/access_tokens"): (201, _minted()),
    })  # fmt: skip
    token = ghauth.AppJwtProvider(
        "Iv23liABC", pem, "acme/widgets", transport=transport, clock=_clock
    ).token()
    assert token.source == "app-jwt" and token.value == TOKEN
    _, _, headers, body = transport.calls[1]
    assert headers["Authorization"].startswith("Bearer ey")  # the JWT, not a token
    assert body == {"repositories": ["widgets"], "permissions": dict(ghauth.GATE_PERMISSIONS)}


def test_app_provider_rejects_a_non_key() -> None:
    pytest.importorskip("cryptography")
    provider = ghauth.AppJwtProvider("Iv23liABC", b"not a key", "acme/widgets",
                                     transport=FakeTransport({}), clock=_clock)  # fmt: skip
    with pytest.raises(ghauth.AuthError, match="PEM"):
        provider.token()


def test_app_signing_fails_cleanly_without_cryptography(monkeypatch: pytest.MonkeyPatch) -> None:
    real = importlib.import_module

    def no_crypto(name: str, package: str | None = None) -> Any:
        if name.startswith("cryptography"):
            raise ImportError(name)
        return real(name, package)

    monkeypatch.setattr(importlib, "import_module", no_crypto)
    with pytest.raises(ghauth.AuthError, match="cryptography"):
        ghauth.app_jwt("Iv23liABC", b"-----BEGIN RSA PRIVATE KEY-----", NOW)


def test_revoke_uses_the_token_itself() -> None:
    transport = FakeTransport(
        {("DELETE", "https://api.github.com/installation/token"): (204, None)}
    )
    ghauth.revoke(TOKEN, transport=transport)
    assert transport.calls[0][2]["Authorization"] == f"Bearer {TOKEN}"


# --- forge app-token -----------------------------------------------------------------------


def _args(**kw: Any) -> argparse.Namespace:
    base: dict[str, Any] = {
        "command": "app-token", "mode": "oidc", "repository": None, "permission": None,
        "exchange_url": None, "audience": "forge-gate", "client_id": None,
        "installation_id": None, "output_name": "token", "to_env": False, "revoke": False,
    }  # fmt: skip
    return argparse.Namespace(**{**base, **kw})


def test_publish_masks_then_writes_the_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    env = {"GITHUB_ACTIONS": "true", "GITHUB_OUTPUT": str(out)}
    app_token.publish(ghauth.Token(TOKEN, "oidc-exchange", NOW + 3600), env, "token", False)
    assert capsys.readouterr().out == f"::add-mask::{TOKEN}\n"
    assert out.read_text() == f"token={TOKEN}\ntoken_expires_at={int(NOW) + 3600}\n"


def test_publish_to_env_sets_forge_github_token(tmp_path: Path) -> None:
    target = tmp_path / "env"
    env = {"GITHUB_ACTIONS": "true", "GITHUB_ENV": str(target)}
    app_token.publish(ghauth.Token(TOKEN, "x", NOW + 3600), env, "token", True)
    assert target.read_text() == f"FORGE_GITHUB_TOKEN={TOKEN}\n"


def test_publish_refuses_outside_actions(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(ghauth.AuthError, match="not in GitHub Actions"):
        app_token.publish(ghauth.Token(TOKEN, "x"), {}, "token", False)
    with pytest.raises(ghauth.AuthError, match="GITHUB_OUTPUT"):
        app_token.publish(ghauth.Token(TOKEN, "x"), {"GITHUB_ACTIONS": "true"}, "token", False)
    assert TOKEN not in capsys.readouterr().out


def test_provider_configuration() -> None:
    env = {"GITHUB_REPOSITORY": "acme/widgets", "FORGE_TOKEN_EXCHANGE_URL": "https://sts.x/f"}
    oidc = app_token.provider(_args(), env)
    assert isinstance(oidc, ghauth.OidcExchangeProvider)
    assert oidc.repository == "acme/widgets" and oidc.exchange_url == "https://sts.x/f"
    with pytest.raises(ghauth.AuthError, match="exchange-url"):
        app_token.provider(_args(), {"GITHUB_REPOSITORY": "acme/widgets"})
    with pytest.raises(ghauth.AuthError, match="FORGE_APP_PRIVATE_KEY"):
        app_token.provider(_args(mode="app-key"), env)
    app = app_token.provider(
        _args(mode="app-key", client_id="Iv1"), {**env, "FORGE_APP_PRIVATE_KEY": "a\\nb"}
    )
    assert isinstance(app, ghauth.AppJwtProvider) and app.private_key_pem == b"a\nb"
    assert "a\nb" not in repr(app)


def test_cli_reports_errors_without_a_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("FORGE_TOKEN_EXCHANGE_URL", raising=False)
    assert app_token.run(_args(repository="acme/widgets")) == 2
    assert "exchange-url" in capsys.readouterr().err
    assert app_token.run(argparse.Namespace(command="score")) is None


def test_the_command_is_registered() -> None:
    from forge import cli

    args = cli._parser().parse_args(["app-token", "--mode", "oidc", "--permission",
                                          "statuses=write"])  # fmt: skip
    assert args.command == "app-token" and args.permission == ["statuses=write"]

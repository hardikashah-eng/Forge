"""``forge app-token``: mint a short-lived GitHub App installation token for the gate.

In a GitHub Actions step it writes the token to ``$GITHUB_OUTPUT`` (or ``$GITHUB_ENV`` as
``FORGE_GITHUB_TOKEN``) after masking it, and never prints it. ``--revoke`` revokes the
token in ``FORGE_GITHUB_TOKEN`` at the end of the job. See docs/github-app-auth.md.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from forge import ghauth

KEY_ENV = "FORGE_APP_PRIVATE_KEY"  # a secret; never a command-line argument


def add_parsers(sub: Any) -> None:
    """Register ``forge app-token``."""
    p = sub.add_parser(
        "app-token", help="Mint (or revoke) a short-lived GitHub App token for the gate"
    )
    p.add_argument("--mode", choices=["oidc", "app-key"], default="oidc",
                   help="oidc: keyless exchange (default); app-key: sign with the key")  # fmt: skip
    p.add_argument("--repository", help="owner/name (default: $GITHUB_REPOSITORY)")
    p.add_argument("--permission", action="append", metavar="NAME=LEVEL",
                   help="repeatable; default pull_requests=write and statuses=write")  # fmt: skip
    p.add_argument("--exchange-url", help="oidc: the token-exchange service "
                   "(default: $FORGE_TOKEN_EXCHANGE_URL)")  # fmt: skip
    p.add_argument("--audience", default=ghauth.DEFAULT_AUDIENCE, help="oidc: token audience")
    p.add_argument("--client-id", help="app-key: App client ID (default: $FORGE_APP_CLIENT_ID)")
    p.add_argument("--installation-id", type=int, help="app-key: skip the lookup")
    p.add_argument("--output-name", default="token", help="name in $GITHUB_OUTPUT")
    p.add_argument("--to-env", action="store_true",
                   help="write FORGE_GITHUB_TOKEN to $GITHUB_ENV instead of an output")  # fmt: skip
    p.add_argument("--revoke", action="store_true",
                   help="revoke the token in FORGE_GITHUB_TOKEN and exit")  # fmt: skip


def provider(args: argparse.Namespace, env: Mapping[str, str]) -> ghauth.TokenProvider:
    """The provider ``args`` asks for, configured from arguments and the environment."""
    repository = args.repository or env.get("GITHUB_REPOSITORY", "")
    permissions = ghauth.parse_permissions(args.permission)
    api = env.get("GITHUB_API_URL") or ghauth.API
    if args.mode == "app-key":
        key = env.get(KEY_ENV, "")
        if not key:
            raise ghauth.AuthError(f"--mode app-key needs the App private key in ${KEY_ENV}")
        if not ghauth.crypto_available():
            raise ghauth.AuthError("--mode app-key needs the optional 'cryptography' package")
        issuer = args.client_id or env.get("FORGE_APP_CLIENT_ID", "")
        return ghauth.AppJwtProvider(
            issuer, key.replace("\\n", "\n").encode(), repository, permissions,
            args.installation_id, api,
        )  # fmt: skip
    exchange = args.exchange_url or env.get("FORGE_TOKEN_EXCHANGE_URL", "")
    if not exchange:
        raise ghauth.AuthError("--mode oidc needs --exchange-url or $FORGE_TOKEN_EXCHANGE_URL")
    return ghauth.OidcExchangeProvider(exchange, repository, env, args.audience, permissions, api)


def publish(token: ghauth.Token, env: Mapping[str, str], output_name: str, to_env: bool) -> str:
    """Mask the token, then append it to $GITHUB_OUTPUT or $GITHUB_ENV. Returns the file used.

    Refuses outside GitHub Actions: the token is never printed to the log or stdout.
    """
    if env.get("GITHUB_ACTIONS") != "true":
        raise ghauth.AuthError("not in GitHub Actions; refusing to write a token anywhere")
    target = env.get("GITHUB_ENV" if to_env else "GITHUB_OUTPUT", "")
    if not target:
        raise ghauth.AuthError("no $GITHUB_OUTPUT or $GITHUB_ENV file to write the token to")
    if not output_name.replace("_", "").replace("-", "").isalnum():
        raise ghauth.AuthError("bad --output-name")
    # The runner masks the value in all later log output once it sees this command.
    print(f"::add-mask::{token.value}", flush=True)
    key = "FORGE_GITHUB_TOKEN" if to_env else output_name
    lines = [f"{key}={token.value}"]
    if token.expires_at is not None and not to_env:
        lines.append(f"{output_name}_expires_at={int(token.expires_at)}")
    with Path(target).open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return target


def run(args: argparse.Namespace) -> int | None:
    """Run ``forge app-token``; None for other commands."""
    if args.command != "app-token":
        return None
    env = os.environ
    try:
        if args.revoke:
            value = env.get("FORGE_GITHUB_TOKEN", "")
            if not value:
                print("forge: nothing to revoke (FORGE_GITHUB_TOKEN is empty)", file=sys.stderr)
                return 0
            ghauth.revoke(value, api=env.get("GITHUB_API_URL") or ghauth.API)
            print("forge: token revoked", file=sys.stderr)
            return 0
        token = provider(args, env).token()
        publish(token, env, args.output_name, args.to_env)
    except ghauth.AuthError as exc:
        print(f"forge: app-token: {exc}", file=sys.stderr)
        return 2
    granted = ", ".join(f"{k}={v}" for k, v in sorted(token.permissions.items()))
    print(f"forge: {token.source} token for {args.repository or env.get('GITHUB_REPOSITORY')}"
          f" ({granted}), expires at {int(token.expires_at or 0)}", file=sys.stderr)  # fmt: skip
    return 0

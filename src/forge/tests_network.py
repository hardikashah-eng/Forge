"""The sandbox's network options, shared by every command that runs a PR's tests.

``forge tests run`` has had these since FRG-17. ``forge mutate`` and
``forge coverage-map`` run the same PR code (once per mutant, or once with a tracer), so
they take the same options with the same safe defaults: the tests get no network, setup
reaches the runner's package indexes only, and a machine that can't isolate refuses a
``--sandbox-user`` run and marks any other run untrusted. See docs/sandbox-mutate.md.

It also re-exports the policy and record types, so modules can name them with one
import.
"""

from __future__ import annotations

import argparse

from forge.netiso import NetworkPolicy, SandboxRecord

__all__ = [
    "NetworkPolicy",
    "SandboxRecord",
    "add_network_options",
    "network_policy",
    "seal_payload",
]


def add_network_options(parser: argparse.ArgumentParser) -> None:
    """Add ``--network``, ``--setup-network``, ``--setup-allow-host`` and
    ``--network-fallback`` to a command that runs PR code."""
    parser.add_argument(
        "--network",
        choices=["isolated", "open"],
        default="isolated",
        help="isolated (default): the tests run with no network; open: the old behaviour",
    )
    parser.add_argument(
        "--setup-network",
        choices=["allowlist", "none", "open"],
        default="allowlist",
        help="setup's network: package indexes only (default), none, or open",
    )
    parser.add_argument(
        "--setup-allow-host",
        action="append",
        default=[],
        metavar="HOST",
        help="another host setup may reach on port 443 (*.example.com: its subdomains)",
    )
    parser.add_argument(
        "--network-fallback",
        choices=["auto", "refuse", "warn"],
        default="auto",
        help="with no namespace: refuse, or run as untrusted evidence (warn); "
        "auto refuses with --sandbox-user and warns without",
    )


def network_policy(args: argparse.Namespace) -> NetworkPolicy:
    """The policy the options above describe."""
    return NetworkPolicy(
        tests="none" if args.network == "isolated" else "open",
        setup=args.setup_network,
        extra_hosts=list(args.setup_allow_host),
        fallback=args.network_fallback,
    )


def seal_payload(payload: dict[str, object]) -> None:
    """Prepare a dumped ``sandbox`` record for an evidence fingerprint, in place.

    No record (evidence from before it existed) seals as before; the hosts setup
    contacted or was denied are observations, like timings, not configuration.
    """
    record = payload.get("sandbox")
    if record is None:
        payload.pop("sandbox", None)
    elif isinstance(record, dict):
        for seen in ("hosts_contacted", "hosts_denied"):
            record.pop(seen, None)

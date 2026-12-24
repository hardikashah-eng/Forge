"""The sandbox shim's command line: every malformed one exits 125 with one line.

``forge.netshim`` promises that exit status 125 means "the shim refused or failed; the
command never ran". A bad ``--relay`` value used to escape as a traceback (IndexError,
or OverflowError from ``bind``), and an unknown option, such as a misspelt ``--check``,
was skipped, so the command ran without the isolation check.
"""

from __future__ import annotations

import signal
import subprocess
from pathlib import Path

import pytest

from forge import netiso, netshim


class _Child:
    def wait(self) -> int:
        return 0

    def send_signal(self, signum: int) -> None:
        pass


@pytest.fixture
def shim(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[object]]:
    """Loopback up, only ``lo`` visible, no real relay or child; records what ran."""
    seen: dict[str, list[object]] = {"relay": [], "ran": []}
    monkeypatch.setattr(netshim, "loopback_up", lambda: True)
    monkeypatch.setattr(netshim, "interfaces", lambda proc_net_dev="": ["lo"])
    monkeypatch.setattr(
        netshim, "start_relay", lambda port, target: seen["relay"].append((port, target))
    )

    def popen(command: list[str], **_kw: object) -> _Child:
        seen["ran"].append(command)
        return _Child()

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(signal, "signal", lambda *_a: None)
    return seen


BAD = {
    "relay-without-value": ["--relay", "--", "true"],
    "relay-then-check": ["--relay", "--check", "--", "true"],
    "port-too-big": ["--relay", "70000=/tmp/r.sock", "--", "true"],
    "port-zero": ["--relay", "0=/tmp/r.sock", "--", "true"],
    "port-negative": ["--relay", "-1=/tmp/r.sock", "--", "true"],
    "port-not-ascii": ["--relay", "\u00b2=/tmp/r.sock", "--", "true"],
    "no-equals": ["--relay", "3128", "--", "true"],
    "no-socket": ["--relay", "3128=", "--", "true"],
    "misspelt-check": ["--chek", "--", "true"],
    "stray-word": ["--check", "stray", "--", "true"],
    "check-twice": ["--check", "--check", "--", "true"],
    "relay-twice": ["--relay", "1=/a", "--relay", "2=/b", "--", "true"],
}


@pytest.mark.parametrize("argv", BAD.values(), ids=BAD.keys())
def test_a_malformed_command_line_exits_125_and_runs_nothing(
    argv: list[str], shim: dict[str, list[object]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert netshim.main(list(argv)) == netshim.SHIM_FAILED
    assert shim["ran"] == []
    assert shim["relay"] == []
    err = capsys.readouterr().err
    assert err.startswith("forge-netshim: ")
    assert err.count("\n") == 1


def test_an_out_of_range_port_never_reaches_bind(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the real relay, bind() raised OverflowError past the shim's error handling."""
    monkeypatch.setattr(netshim, "loopback_up", lambda: True)
    assert netshim.main(["--relay", "70000=/tmp/r.sock", "--", "true"]) == netshim.SHIM_FAILED
    assert "1-65535" in capsys.readouterr().err


def test_the_command_line_netiso_builds_still_runs(
    shim: dict[str, list[object]], tmp_path: Path
) -> None:
    sock = tmp_path / "forge=relay" / "r.sock"  # an "=" in the path stays in the path
    full = netiso.shim_command([], sock, ["pytest", "-q", "--", "x"])
    argv = full[full.index(str(netiso.SHIM)) + 1 :]
    assert netshim.main(argv) == 0
    assert shim["relay"] == [(netiso.RELAY_PORT, str(sock))]
    assert shim["ran"] == [["pytest", "-q", "--", "x"]]


def test_no_options_and_check_alone_still_run(shim: dict[str, list[object]]) -> None:
    assert netshim.main(["--", "true"]) == 0
    assert netshim.main(["--check", "--", "true"]) == 0
    assert shim["ran"] == [["true"], ["true"]]
    assert shim["relay"] == []

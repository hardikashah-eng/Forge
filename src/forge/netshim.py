"""First process inside the sandbox's network namespace (standard library only).

``forge.netiso`` starts this file as ``python -I -S netshim.py [options] -- command…``
right after ``unshare --net`` (or ``bwrap --unshare-net``), so it never imports Forge or
anything from the PR's tree. It:

1. brings the namespace's own loopback up, so tests can still use ``127.0.0.1`` (a
   private loopback: the host's listeners aren't on it);
2. with ``--check``, refuses to run anything if the namespace has an interface other
   than loopback (the isolation isn't what Forge recorded);
3. with ``--relay PORT=SOCKET``, listens on ``127.0.0.1:PORT`` inside the namespace and
   relays each connection to a Unix socket outside it, where Forge's package-index proxy
   decides which hosts setup may reach;
4. runs the command with no inherited file descriptors beyond 0-2 and returns its exit
   status.

Exit status 125 means the shim itself refused or failed; the command never ran.
"""

from __future__ import annotations

import fcntl
import signal
import socket
import struct
import subprocess
import sys
import threading

SHIM_FAILED = 125
_SIOCGIFFLAGS = 0x8913
_SIOCSIFFLAGS = 0x8914
_IFF_UP = 0x1


def interfaces(proc_net_dev: str = "/proc/self/net/dev") -> list[str]:
    """Names of the network interfaces this process can see."""
    with open(proc_net_dev, encoding="ascii") as f:
        lines = f.read().splitlines()[2:]
    return sorted(line.split(":", 1)[0].strip() for line in lines if ":" in line)


def loopback_up() -> bool:
    """Bring ``lo`` up in this namespace; True if it is up afterwards."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        name = struct.pack("16sH", b"lo", 0)
        try:
            flags = struct.unpack("16sH", fcntl.ioctl(s.fileno(), _SIOCGIFFLAGS, name))[1]
            if flags & _IFF_UP:
                return True
            fcntl.ioctl(s.fileno(), _SIOCSIFFLAGS, struct.pack("16sH", b"lo", flags | _IFF_UP))
        except OSError:
            return False
    return True


def _pump(src: socket.socket, dst: socket.socket) -> None:
    """Copy ``src`` to ``dst`` until ``src`` ends, then pass that end on as a half-close.

    A peer that shuts down only its write side (``nc -N``, a client that sends its
    request and then ``shutdown(SHUT_WR)``) still reads the reply, so the other
    direction keeps running. Only an error tears both directions down.
    """
    try:
        while data := src.recv(65536):
            dst.sendall(data)
        dst.shutdown(socket.SHUT_WR)
    except OSError:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _relay_connection(client: socket.socket, upstream: socket.socket) -> None:
    """Pump both directions of one relayed connection, then close both sockets."""
    replies = threading.Thread(target=_pump, args=(upstream, client), daemon=True)
    replies.start()
    try:
        _pump(client, upstream)
        replies.join()
    finally:
        client.close()
        upstream.close()


def _serve_relay(listener: socket.socket, target: str) -> None:
    while True:
        try:
            client, _ = listener.accept()
        except OSError:
            return
        upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            upstream.connect(target)
        except OSError:
            client.close()
            upstream.close()
            continue
        threading.Thread(target=_relay_connection, args=(client, upstream), daemon=True).start()


def start_relay(port: int, target: str) -> socket.socket:
    """Listen on 127.0.0.1:port and relay every connection to the Unix socket ``target``."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", port))
    listener.listen(64)
    threading.Thread(target=_serve_relay, args=(listener, target), daemon=True).start()
    return listener


def _fail(message: str) -> int:
    print(f"forge-netshim: {message}", file=sys.stderr)
    return SHIM_FAILED


def main(argv: list[str]) -> int:
    """Parse ``[--check] [--relay PORT=SOCKET] -- command…`` and run the command."""
    if "--" not in argv:
        return _fail("usage: netshim.py [--check] [--relay PORT=SOCKET] -- command...")
    split = argv.index("--")
    options, command = argv[:split], argv[split + 1 :]
    if not command:
        return _fail("no command")
    lo = loopback_up()
    if "--check" in options:
        try:
            extra = [name for name in interfaces() if name != "lo"]
        except OSError as e:
            return _fail(f"can't list interfaces: {e}")
        if extra:
            return _fail(f"the network namespace has interfaces besides lo: {extra}")
    if "--relay" in options:
        port_s, _, target = options[options.index("--relay") + 1].partition("=")
        if not lo:
            return _fail("loopback is down, so the setup proxy can't be reached")
        try:
            start_relay(int(port_s), target)
        except (OSError, ValueError) as e:
            return _fail(f"can't start the setup proxy relay: {e}")
    try:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, close_fds=True)  # noqa: S603 - Forge's own command line
    except OSError as e:
        return _fail(f"can't start {command[0]}: {e}")

    def forward(signum: int, _frame: object) -> None:
        child.send_signal(signum)

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, forward)
    code = child.wait()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

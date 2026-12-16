"""agent-notify: show tmux-agent-sidebar notifications from another Mac here.

The mini's sidebar runs `agent-notify-forward` (via the local sidebar patch
0014, `@sidebar_notification_command`) with terminal-notifier's arguments.
While the laptop's interactive ssh session to the mini is connected, an ssh
`RemoteForward` makes `~/.ssh/agent-notify.sock` on the mini reach a launchd
socket on the laptop, where `agent-notify-receive` runs terminal-notifier.
Without a live tunnel the forwarder runs the real terminal-notifier, exactly
as before. A click runs `agent-notify-focus` on the mini over ssh.

Design: ~/.dotfiles/docs/superpowers/specs/2026-12-16-remote-agent-notifications-design.md
Tests:  cd ~/.dotfiles && /usr/bin/python3 -m unittest discover -s tests -v

Runs on /usr/bin/python3 (3.9), stdlib only.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import socket
import sys
import time
from dataclasses import dataclass
from typing import Callable, Optional

PROTOCOL = 1
# How long the forwarder waits for the laptop's `ok` before falling back. The
# sidebar kills the notifier after 3 s, and the fallback needs time too.
ACK_TIMEOUT = 1.2
NOTIFIER_NAME = "terminal-notifier"
TMUX = "/opt/homebrew/bin/tmux"  # absolute: click commands and ssh commands get a bare PATH
GHOSTTY_BUNDLE = "com.mitchellh.ghostty"

# Flags of terminal-notifier that take no value; every other flag takes one.
_VALUELESS_FLAGS = {"-ignoreDnD"}
_PANE_IN_EXECUTE = re.compile(r"switch-client -t (%[0-9]+)")


@dataclass(frozen=True)
class Notification:
    title: str
    message: str
    group: str
    pane: str
    sound: Optional[str] = None
    ignore_dnd: bool = False


def socket_path() -> str:
    """The mini's end of the ssh forward. Expanded at call time."""
    return os.path.join(os.path.expanduser("~"), ".ssh", "agent-notify.sock")


# --- click helpers (both sides) ----------------------------------------------
#
# terminal-notifier runs a click's `-execute` as itself. 1Password's ssh agent
# never signs for it (ssh hangs 60 s, then fails) and macOS won't let it send
# Apple events to System Events, so it cannot raise a window. The local tmux
# server runs under Ghostty, which has both, so clicks hand their work to it
# with `run-shell -b` and return at once. All output is discarded: run-shell
# would otherwise show it in a pane.


def _via_local_tmux(steps: str) -> str:
    inner = "{ " + steps + "; } >/dev/null 2>&1; true"
    return f"{TMUX} run-shell -b {shlex.quote(inner)} >/dev/null 2>&1"


def _raise_and_activate(window_clause: str) -> str:
    """Raise the Ghostty window matching `whose name <window_clause>`, then
    bring Ghostty forward (activation alone shows the last-used window)."""
    script = (
        'tell application "System Events" to tell process "ghostty" to '
        f'perform action "AXRaise" of (first window whose name {window_clause})'
    )
    return f"/usr/bin/osascript -e {shlex.quote(script)}; /usr/bin/open -b {GHOSTTY_BUNDLE}"


def local_raise_command(host: str) -> str:
    """Raise this machine's own tmux window. tmux titles windows
    `#{host_short}: #S` (set-titles in tmux.conf)."""
    return _via_local_tmux(_raise_and_activate(f'starts with "{host}: "'))


def add_local_raise(argv: list[str], host: str) -> list[str]:
    """terminal-notifier argv with the local raise appended to `-execute`.
    The sidebar's own click only activates Ghostty, which shows whichever
    window was used last."""
    out = list(argv)
    if not _SAFE_NAME.fullmatch(host):
        return out
    for i, arg in enumerate(out[:-1]):
        if arg == "-execute":
            out[i + 1] = f"{out[i + 1]}; {local_raise_command(host)}"
            break
    return out


# --- forwarder (mini) --------------------------------------------------------


def parse_notifier_args(argv: list[str]) -> Optional[Notification]:
    """Read the sidebar's terminal-notifier argv. `None` if it names no pane."""
    values: dict[str, str] = {}
    flags: set[str] = set()
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in _VALUELESS_FLAGS:
            flags.add(arg)
            i += 1
        elif arg.startswith("-") and i + 1 < len(argv):
            values[arg] = argv[i + 1]
            i += 2
        else:
            i += 1
    match = _PANE_IN_EXECUTE.search(values.get("-execute", ""))
    if not match:
        return None
    return Notification(
        title=values.get("-title", ""),
        message=values.get("-message", ""),
        group=values.get("-group", ""),
        pane=match.group(1),
        sound=values.get("-sound"),
        ignore_dnd="-ignoreDnD" in flags,
    )


def encode_message(n: Notification, host: str, ts: int) -> bytes:
    payload = {
        "v": PROTOCOL,
        "host": host,
        "ts": ts,
        "title": n.title,
        "message": n.message,
        "group": n.group,
        "pane": n.pane,
        "sound": n.sound,
        "ignore_dnd": n.ignore_dnd,
    }
    return (json.dumps(payload) + "\n").encode()


def forward(n: Notification, host: str, path: str, timeout: float = ACK_TIMEOUT) -> bool:
    """Send `n` through the tunnel. True only if the laptop answered `ok`."""
    deadline = time.monotonic() + timeout
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(path)
            sock.sendall(encode_message(n, host, int(time.time())))
            reply = b""
            while not reply.endswith(b"\n"):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                sock.settimeout(remaining)
                chunk = sock.recv(256)
                if not chunk:
                    return False
                reply += chunk
            return reply == b"ok\n"
    except (OSError, socket.timeout):
        return False


def find_real_notifier(path_env: str, self_path: str) -> Optional[str]:
    """First terminal-notifier on `path_env` that is not this forwarder."""
    me = os.path.realpath(self_path)
    for directory in path_env.split(os.pathsep):
        if not directory:
            continue
        candidate = os.path.join(directory, NOTIFIER_NAME)
        if (
            os.path.isfile(candidate)
            and os.access(candidate, os.X_OK)
            and os.path.realpath(candidate) != me
        ):
            return candidate
    return None


def forward_main(argv: list[str]) -> int:
    n = parse_notifier_args(argv)
    if n is not None and forward(n, socket.gethostname().split(".")[0], socket_path()):
        return 0
    real = find_real_notifier(os.environ.get("PATH", ""), sys.argv[0])
    if real is None:
        return 1
    argv = add_local_raise(argv, socket.gethostname().split(".")[0])
    os.execv(real, [real] + argv)
    return 1  # not reached


# --- receiver (laptop) -------------------------------------------------------

MAX_AGE = 60  # seconds; older messages were buffered while the laptop slept
MAX_LINE = 65536
TERMINAL_NOTIFIER = "/opt/homebrew/bin/terminal-notifier"
HOSTS_PATH = "~/.ssh/agent-notify-hosts"
# Relative to the remote home, where a non-interactive ssh command starts.
FOCUS_HELPER = ".dotfiles/bin/agent-notify-focus"

_SAFE_NAME = re.compile(r"[A-Za-z0-9._-]+")
_SAFE_WINDOW_MATCH = re.compile(r"[A-Za-z0-9._ -]+")
# Validators use fullmatch: `$` would also accept a trailing "\n".
_PANE = re.compile(r"%[0-9]+")
_SOUND = re.compile(r"[A-Za-z]+")
_GROUP_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


@dataclass(frozen=True)
class HostConfig:
    name: str
    ssh_alias: str
    window_match: str


def load_hosts(path: str) -> dict[str, HostConfig]:
    """Allowlist: lines `<host> <ssh-alias> <window-match...>`. Unsafe lines are skipped."""
    hosts: dict[str, HostConfig] = {}
    try:
        with open(os.path.expanduser(path)) as fh:
            lines = fh.read().splitlines()
    except OSError:
        return hosts
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 2)
        if len(parts) != 3:
            continue
        name, alias, window = parts
        if _SAFE_NAME.fullmatch(name) and _SAFE_NAME.fullmatch(alias) and _SAFE_WINDOW_MATCH.fullmatch(window):
            hosts[name] = HostConfig(name, alias, window)
    return hosts


def decode_message(
    line: bytes, hosts: dict[str, HostConfig], now: float
) -> tuple[Notification, HostConfig]:
    """Validate one wire message. Raises ValueError(<short reason>)."""
    try:
        d = json.loads(line)
    except ValueError:
        raise ValueError("bad-json") from None
    if not isinstance(d, dict):
        raise ValueError("bad-json")
    if d.get("v") != PROTOCOL:
        raise ValueError("bad-version")
    host = hosts.get(d.get("host")) if isinstance(d.get("host"), str) else None
    if host is None:
        raise ValueError("unknown-host")
    ts = d.get("ts")
    if not isinstance(ts, (int, float)) or isinstance(ts, bool) or abs(now - ts) > MAX_AGE:
        raise ValueError("stale")
    pane = d.get("pane")
    if not isinstance(pane, str) or not _PANE.fullmatch(pane):
        raise ValueError("bad-pane")
    title, message, group = d.get("title"), d.get("message"), d.get("group")
    if not all(isinstance(v, str) for v in (title, message, group)):
        raise ValueError("bad-field")
    sound = d.get("sound")
    if not isinstance(sound, str) or not _SOUND.fullmatch(sound):
        sound = None
    ignore_dnd = d.get("ignore_dnd") is True
    group = _GROUP_UNSAFE.sub("-", group) or pane[1:]
    n = Notification(
        title=title,
        message=message,
        group=f"{host.name}-{group}",
        pane=pane,
        sound=sound,
        ignore_dnd=ignore_dnd,
    )
    return n, host


def build_click_command(host: HostConfig, pane: str) -> str:
    """Shell command terminal-notifier runs on click. Built only from the
    allowlist and a validated pane id, never from received text."""
    remote = shlex.quote(f"{FOCUS_HELPER} {pane}")
    ssh = (
        "/usr/bin/ssh -o ClearAllForwardings=yes -o BatchMode=yes -o ConnectTimeout=5 "
        f"{host.ssh_alias} {remote}"
    )
    window = 'contains "' + host.window_match + '"'
    return _via_local_tmux(f"{ssh}; {_raise_and_activate(window)}")


def build_notifier_argv(
    n: Notification, host: HostConfig, click: str, notifier: str = TERMINAL_NOTIFIER
) -> list[str]:
    argv = [
        notifier,
        "-title", n.title,
        "-subtitle", host.name,
        "-message", n.message,
        "-group", n.group,
        "-execute", click,
    ]
    if n.ignore_dnd:
        argv.append("-ignoreDnD")
    if n.sound:
        argv.extend(["-sound", n.sound])
    return argv


def receive_main(stdin, stdout, hosts_path: str = HOSTS_PATH, notifier: str = TERMINAL_NOTIFIER) -> int:
    """Handle one connection (launchd inetd mode: the socket is stdin/stdout).
    Replies `ok` or `err <reason>`. Always returns 0 so launchd never throttles."""
    import subprocess

    def reply(text: str) -> int:
        stdout.write((text + "\n").encode())
        stdout.flush()
        return 0

    line = stdin.readline(MAX_LINE + 1)
    if len(line) > MAX_LINE or not line.endswith(b"\n"):
        return reply("err too-long")
    try:
        n, host = decode_message(line, load_hosts(hosts_path), time.time())
    except ValueError as err:
        return reply(f"err {err}")
    argv = build_notifier_argv(n, host, build_click_command(host, n.pane), notifier)
    try:
        result = subprocess.run(
            argv, timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.TimeoutExpired):
        return reply("err notifier")
    return reply("ok" if result.returncode == 0 else "err notifier")


# --- focus helper (mini) -----------------------------------------------------

_MAX_ANCESTRY = 64


@dataclass(frozen=True)
class Client:
    pid: int
    tty: str
    activity: int


def pick_client(
    clients: list[Client],
    owner_pids: set[int],
    parent_of: Callable[[int], Optional[int]],
) -> Optional[str]:
    """The tty of the tmux client attached through the ssh session that owns
    the tunnel socket (the laptop's), else the most recently active client."""
    for client in clients:
        pid: Optional[int] = client.pid
        for _ in range(_MAX_ANCESTRY):
            if pid is None or pid <= 1:
                break
            if pid in owner_pids:
                return client.tty
            pid = parent_of(pid)
    if not clients:
        return None
    return max(clients, key=lambda c: c.activity).tty


def socket_owner_pids(path: str) -> set[int]:
    """Pids of this user's processes holding the Unix socket bound at `path`."""
    import subprocess

    try:
        out = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-a", "-U", "-u", str(os.getuid()), "-F", "pn"],
            capture_output=True, text=True, timeout=5,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return set()
    wanted = {path, os.path.realpath(path)}
    pids: set[int] = set()
    current: Optional[int] = None
    for line in out.splitlines():
        if line.startswith("p"):
            current = int(line[1:]) if line[1:].isdigit() else None
        elif line.startswith("n") and current is not None and line[1:] in wanted:
            pids.add(current)
    return pids


def _parent_pid(pid: int) -> Optional[int]:
    import subprocess

    try:
        out = subprocess.run(
            ["/bin/ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return int(out) if out.isdigit() else None


def focus_main(argv: list[str]) -> int:
    """`agent-notify-focus %N`: switch the laptop's tmux client to pane %N."""
    import subprocess

    if len(argv) != 1 or not _PANE.fullmatch(argv[0]):
        return 2
    pane = argv[0]
    listed = subprocess.run(
        [TMUX, "list-clients", "-F", "#{client_pid} #{client_tty} #{client_activity}"],
        capture_output=True, text=True,
    )
    if listed.returncode != 0:
        return 1
    clients = []
    for line in listed.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0].isdigit() and parts[2].isdigit():
            clients.append(Client(int(parts[0]), parts[1], int(parts[2])))
    tty = pick_client(clients, socket_owner_pids(socket_path()), _parent_pid)
    if tty is None:
        return 1
    switched = subprocess.run([TMUX, "switch-client", "-c", tty, "-t", pane])
    return 0 if switched.returncode == 0 else 1

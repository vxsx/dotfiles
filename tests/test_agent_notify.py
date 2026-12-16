"""Tests for bin/agent_notify.py: forwarding tmux-agent-sidebar notifications
from the mini to the laptop over an ssh-forwarded Unix socket.

Run: cd ~/.dotfiles && /usr/bin/python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"
sys.path.insert(0, str(BIN))

import agent_notify as an  # noqa: E402

SIDEBAR_ARGV = [
    "-title", "repo (main) / claude",
    "-message", "Done",
    "-execute", "'/opt/homebrew/bin/tmux' switch-client -t %12; /usr/bin/open -b com.mitchellh.ghostty",
    "-group", "repo-main-claude",
    "-ignoreDnD",
    "-sound", "Glass",
]

FAKE_NOTIFIER = '#!/bin/sh\nfor a in "$@"; do printf \'%s\\n\' "$a"; done > "$FAKE_OUT"\n'


def make_executable(path: Path, body: str) -> Path:
    path.write_text(body)
    path.chmod(0o755)
    return path


class SocketServer:
    """Accepts one connection on a Unix socket and hands it to `handler`."""

    def __init__(self, path: str, handler):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(1)
        self.handler = handler
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        conn, _ = self.sock.accept()
        with conn:
            self.handler(conn)

    def close(self):
        self.thread.join(timeout=5)
        self.sock.close()


def read_line(conn: socket.socket) -> bytes:
    data = b""
    while not data.endswith(b"\n"):
        chunk = conn.recv(4096)
        if not chunk:
            break
        data += chunk
    return data


class ParseNotifierArgsTest(unittest.TestCase):
    def test_parse_notifier_args_reads_sidebar_argv(self):
        self.assertEqual(
            an.parse_notifier_args(SIDEBAR_ARGV),
            an.Notification(
                title="repo (main) / claude", message="Done", group="repo-main-claude",
                pane="%12", sound="Glass", ignore_dnd=True,
            ),
        )

    def test_parse_tolerates_reordered_and_unknown_flags(self):
        n = an.parse_notifier_args([
            "-sound", "Glass", "-foo", "bar", "-group", "g", "-message", "m",
            "-title", "t", "-execute", "x switch-client -t %3",
        ])
        self.assertEqual(
            (n.pane, n.title, n.message, n.group, n.sound, n.ignore_dnd),
            ("%3", "t", "m", "g", "Glass", False),
        )

    def test_parse_returns_none_without_pane(self):
        self.assertIsNone(an.parse_notifier_args(["-title", "t", "-message", "m"]))


class ForwardTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "s.sock")
        self.n = an.parse_notifier_args(SIDEBAR_ARGV)

    def timed_forward(self):
        start = time.monotonic()
        ok = an.forward(self.n, "h", self.path)
        return ok, time.monotonic() - start

    def test_forward_returns_true_on_ok(self):
        received = {}

        def handler(conn):
            received.update(json.loads(read_line(conn)))
            conn.sendall(b"ok\n")

        server = SocketServer(self.path, handler)
        ok, _ = self.timed_forward()
        server.close()
        self.assertTrue(ok)
        self.assertEqual(received["v"], 1)
        self.assertEqual(received["host"], "h")
        self.assertEqual(received["pane"], "%12")
        self.assertEqual(received["title"], "repo (main) / claude")
        self.assertEqual(received["group"], "repo-main-claude")
        self.assertEqual(received["sound"], "Glass")
        self.assertIs(received["ignore_dnd"], True)
        self.assertIsInstance(received["ts"], int)

    def test_forward_false_when_socket_missing(self):
        ok, elapsed = self.timed_forward()
        self.assertFalse(ok)
        self.assertLess(elapsed, 0.2)

    def test_forward_false_on_stale_socket_file(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(self.path)
        s.close()
        self.assertTrue(os.path.exists(self.path))
        ok, elapsed = self.timed_forward()
        self.assertFalse(ok)
        self.assertLess(elapsed, 0.2)

    def test_forward_false_when_listener_never_answers(self):
        server = SocketServer(self.path, lambda conn: time.sleep(an.ACK_TIMEOUT + 0.5))
        ok, elapsed = self.timed_forward()
        server.close()
        self.assertFalse(ok)
        self.assertGreaterEqual(elapsed, an.ACK_TIMEOUT)
        self.assertLess(elapsed, an.ACK_TIMEOUT + 0.3)

    def test_forward_false_on_err_reply(self):
        def handler(conn):
            read_line(conn)
            conn.sendall(b"err unknown-host\n")

        server = SocketServer(self.path, handler)
        ok, _ = self.timed_forward()
        server.close()
        self.assertFalse(ok)


class FindRealNotifierTest(unittest.TestCase):
    def test_find_real_notifier_skips_self(self):
        root = Path(tempfile.mkdtemp())
        self_path = make_executable(root / "agent-notify-forward", "#!/bin/sh\n")
        dir_a, dir_b = root / "a", root / "b"
        dir_a.mkdir()
        dir_b.mkdir()
        (dir_a / "terminal-notifier").symlink_to(self_path)
        make_executable(dir_b / "terminal-notifier", "#!/bin/sh\n")
        self.assertEqual(
            an.find_real_notifier(f"{dir_a}:{dir_b}", str(self_path)),
            f"{dir_b}/terminal-notifier",
        )
        self.assertIsNone(an.find_real_notifier(str(dir_a), str(self_path)))


class ForwardMainTest(unittest.TestCase):
    def run_forwarder(self, path_dirs):
        home = tempfile.mkdtemp()
        out = os.path.join(tempfile.mkdtemp(), "argv")
        env = {"HOME": home, "PATH": ":".join(path_dirs + ["/usr/bin", "/bin"]), "FAKE_OUT": out}
        start = time.monotonic()
        proc = subprocess.run(
            [str(BIN / "agent-notify-forward")] + SIDEBAR_ARGV,
            env=env, capture_output=True, timeout=10,
        )
        return proc, out, time.monotonic() - start

    def test_forward_main_execs_real_notifier_without_tunnel(self):
        fake_dir = Path(tempfile.mkdtemp())
        make_executable(fake_dir / "terminal-notifier", FAKE_NOTIFIER)
        proc, out, _ = self.run_forwarder([str(fake_dir)])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        expected = an.add_local_raise(SIDEBAR_ARGV, socket.gethostname().split(".")[0])
        self.assertEqual(Path(out).read_text().splitlines(), expected)

    def test_forward_main_exits_1_without_any_notifier(self):
        proc, out, elapsed = self.run_forwarder([tempfile.mkdtemp()])
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertFalse(os.path.exists(out))
        self.assertLess(elapsed, 1.0)




class LocalRaiseTest(unittest.TestCase):
    def test_local_raise_command_raises_this_hosts_window_via_tmux(self):
        argv = shlex.split(an.local_raise_command("mirrodin"))
        self.assertEqual(argv[:3], ["/opt/homebrew/bin/tmux", "run-shell", "-b"])
        self.assertEqual(argv[4:], [">/dev/null", "2>&1"])
        self.assertEqual(
            argv[3],
            "{ /usr/bin/osascript -e 'tell application \"System Events\" to tell process \"ghostty\" to "
            "perform action \"AXRaise\" of (first window whose name starts with \"mirrodin: \")'; "
            "/usr/bin/open -b com.mitchellh.ghostty; } >/dev/null 2>&1; true",
        )

    def test_add_local_raise_appends_to_execute_only(self):
        out = an.add_local_raise(SIDEBAR_ARGV, "mirrodin")
        i = SIDEBAR_ARGV.index("-execute")
        self.assertEqual(out[i + 1], SIDEBAR_ARGV[i + 1] + "; " + an.local_raise_command("mirrodin"))
        self.assertEqual(out[: i + 1] + out[i + 2 :], SIDEBAR_ARGV[: i + 1] + SIDEBAR_ARGV[i + 2 :])
        self.assertEqual(subprocess.run(["/bin/sh", "-n", "-c", out[i + 1]]).returncode, 0)

    def test_add_local_raise_leaves_argv_alone_without_execute_or_with_unsafe_host(self):
        no_exec = ["-title", "t", "-message", "m"]
        self.assertEqual(an.add_local_raise(no_exec, "mirrodin"), no_exec)
        self.assertEqual(an.add_local_raise(SIDEBAR_ARGV, 'a"; rm -rf ~'), SIDEBAR_ARGV)

# --- receiver (laptop) -------------------------------------------------------

H = an.HostConfig("mini", "mini", "mini")
HOSTS = {"mini": H}


def msg(now: float, **overrides) -> bytes:
    d = dict(v=1, host="mini", ts=int(now), title="t", message="m",
             group="repo-main-claude", pane="%12", sound="Glass", ignore_dnd=True)
    d.update(overrides)
    return (json.dumps(d) + "\n").encode()


class LoadHostsTest(unittest.TestCase):
    def test_load_hosts_parses_lines_and_skips_comments_and_unsafe(self):
        path = Path(tempfile.mkdtemp()) / "hosts"
        path.write_text("# c\n\nmini mini ssh mini\nevil dom;rm x\nbad alias win\"dow\n")
        self.assertEqual(
            an.load_hosts(str(path)),
            {"mini": an.HostConfig("mini", "mini", "ssh mini")},
        )

    def test_load_hosts_missing_file_is_empty(self):
        self.assertEqual(an.load_hosts(os.path.join(tempfile.mkdtemp(), "nope")), {})


class DecodeMessageTest(unittest.TestCase):
    def test_decode_accepts_valid_message(self):
        now = time.time()
        n, h = an.decode_message(msg(now), HOSTS, now)
        self.assertEqual(
            (n.title, n.message, n.group, n.sound, n.pane, n.ignore_dnd, h),
            ("t", "m", "mini-repo-main-claude", "Glass", "%12", True, H),
        )

    def test_decode_sanitizes_group_and_drops_unsafe_sound(self):
        now = time.time()
        n, _ = an.decode_message(msg(now, group="repo/../x y", sound="Glass; x"), HOSTS, now)
        self.assertEqual((n.group, n.sound), ("mini-repo-..-x-y", None))

    def test_decode_empty_group_falls_back_to_pane(self):
        now = time.time()
        n, _ = an.decode_message(msg(now, group=""), HOSTS, now)
        self.assertEqual(n.group, "mini-12")

    def test_decode_rejects_unknown_host(self):
        now = time.time()
        with self.assertRaises(ValueError):
            an.decode_message(msg(now, host="ipad"), HOSTS, now)

    def test_decode_rejects_bad_pane(self):
        now = time.time()
        for pane in ("%1; rm -rf ~", "%12\n", "12"):
            with self.assertRaises(ValueError, msg=repr(pane)):
                an.decode_message(msg(now, pane=pane), HOSTS, now)

    def test_decode_drops_sound_with_trailing_newline(self):
        now = time.time()
        n, _ = an.decode_message(msg(now, sound="Glass\n"), HOSTS, now)
        self.assertIsNone(n.sound)

    def test_decode_rejects_stale_or_future_ts(self):
        now = time.time()
        for ts in (now - 61, now + 61):
            with self.assertRaises(ValueError):
                an.decode_message(msg(now, ts=int(ts)), HOSTS, now)

    def test_decode_rejects_wrong_version_and_garbage(self):
        now = time.time()
        for line in (msg(now, v=2), b"not json\n", b"[]\n", msg(now, title=5)):
            with self.assertRaises(ValueError, msg=line):
                an.decode_message(line, HOSTS, now)


class BuildCommandsTest(unittest.TestCase):
    def test_build_click_command_runs_inside_local_tmux(self):
        # The click runs as terminal-notifier, which 1Password won't sign for and
        # macOS won't let raise windows; the local tmux server runs under Ghostty.
        argv = shlex.split(an.build_click_command(H, "%12"))
        self.assertEqual(argv[:3], ["/opt/homebrew/bin/tmux", "run-shell", "-b"])
        self.assertEqual(argv[4:], [">/dev/null", "2>&1"])
        self.assertEqual(
            argv[3],
            "{ /usr/bin/ssh -o ClearAllForwardings=yes -o BatchMode=yes -o ConnectTimeout=5 mini "
            "'.dotfiles/bin/agent-notify-focus %12'; "
            "/usr/bin/osascript -e 'tell application \"System Events\" to tell process \"ghostty\" to "
            "perform action \"AXRaise\" of (first window whose name contains \"mini\")'; "
            "/usr/bin/open -b com.mitchellh.ghostty; } >/dev/null 2>&1; true",
        )

    def test_build_click_command_is_valid_shell(self):
        cmd = an.build_click_command(H, "%12")
        for script in (cmd, shlex.split(cmd)[3]):
            self.assertEqual(subprocess.run(["/bin/sh", "-n", "-c", script]).returncode, 0, script)

    def test_build_notifier_argv_passes_text_verbatim(self):
        nasty = 'say "hi" $(touch /tmp/x) `id`\nline2 \U0001f4a5'
        argv = an.build_notifier_argv(an.Notification(nasty, nasty, "mini-g", "%1"), H, "CLICK", "/n")
        self.assertEqual(argv, [
            "/n", "-title", nasty, "-subtitle", "mini", "-message", nasty,
            "-group", "mini-g", "-execute", "CLICK",
        ])

    def test_build_notifier_argv_appends_dnd_and_sound(self):
        n = an.Notification("t", "m", "mini-g", "%1", sound="Glass", ignore_dnd=True)
        self.assertEqual(an.build_notifier_argv(n, H, "CLICK", "/n")[-3:], ["-ignoreDnD", "-sound", "Glass"])


class ReceiveMainTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.hosts = self.dir / "hosts"
        self.hosts.write_text("mini mini mini\n")
        self.out = self.dir / "argv"

    def notifier(self, exit_code: int) -> str:
        body = f'#!/bin/sh\nfor a in "$@"; do printf \'%s\\n\' "$a"; done > "{self.out}"\nexit {exit_code}\n'
        return str(make_executable(self.dir / "fake-notifier", body))

    def receive(self, line: bytes, exit_code: int = 0) -> bytes:
        import io
        stdout = io.BytesIO()
        rc = an.receive_main(io.BytesIO(line), stdout, str(self.hosts), self.notifier(exit_code))
        self.assertEqual(rc, 0)
        return stdout.getvalue()

    def test_receive_main_runs_notifier_and_replies_ok(self):
        self.assertEqual(self.receive(msg(time.time())), b"ok\n")
        argv = self.out.read_text().splitlines()
        self.assertIn("-subtitle", argv)
        self.assertEqual(argv[argv.index("-subtitle") + 1], "mini")

    def test_receive_main_replies_err_when_notifier_fails(self):
        self.assertTrue(self.receive(msg(time.time()), exit_code=1).startswith(b"err "))

    def test_receive_main_rejects_without_running_notifier(self):
        self.assertTrue(self.receive(msg(time.time(), host="ipad")).startswith(b"err "))
        self.assertFalse(self.out.exists())

    def test_receive_main_rejects_oversized_line(self):
        self.assertTrue(self.receive(b"x" * (an.MAX_LINE + 1)).startswith(b"err "))
        self.assertFalse(self.out.exists())



# --- focus helper (mini) -----------------------------------------------------

TREE = {300: 200, 200: 100, 100: 1, 310: 210, 210: 110, 110: 1}  # pid -> ppid
LAPTOP = an.Client(300, "/dev/ttys000", 10)
IPAD = an.Client(310, "/dev/ttys008", 99)


class PickClientTest(unittest.TestCase):
    def test_pick_client_prefers_the_tunnel_owners_client(self):
        self.assertEqual(an.pick_client([LAPTOP, IPAD], {100}, TREE.get), "/dev/ttys000")

    def test_pick_client_falls_back_to_most_recent(self):
        self.assertEqual(an.pick_client([LAPTOP, IPAD], set(), TREE.get), "/dev/ttys008")

    def test_pick_client_none_without_clients(self):
        self.assertIsNone(an.pick_client([], {100}, TREE.get))

    def test_pick_client_survives_a_parent_loop(self):
        self.assertEqual(an.pick_client([an.Client(5, "/dev/t", 1)], {100}, {5: 6, 6: 5}.get), "/dev/t")


class SocketOwnerTest(unittest.TestCase):
    def test_socket_owner_pids_finds_this_process(self):
        path = os.path.join(tempfile.mkdtemp(), "owner.sock")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.bind(path)
            s.listen(1)
            self.assertIn(os.getpid(), an.socket_owner_pids(path))

    def test_socket_owner_pids_empty_for_missing_socket(self):
        self.assertEqual(an.socket_owner_pids(os.path.join(tempfile.mkdtemp(), "none.sock")), set())


class FocusMainTest(unittest.TestCase):
    def test_focus_main_rejects_bad_pane(self):
        self.assertEqual(an.focus_main(["%1;id"]), 2)
        self.assertEqual(an.focus_main([]), 2)


if __name__ == "__main__":
    unittest.main()

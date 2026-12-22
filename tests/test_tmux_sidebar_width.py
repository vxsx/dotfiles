"""Tests for bin/tmux-sidebar-width: the agent sidebar keeps @sidebar_width when
the window changes size, and the other columns do not drift.

The hooks under test are the real ones, cut out of tmux.conf and loaded into a
throwaway tmux server (own socket, own config); the running tmux is not touched.

Run: cd ~/.dotfiles && /usr/bin/python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import fcntl
import importlib.machinery
import importlib.util
import os
import pty
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "tmux-sidebar-width"
TMUX = shutil.which("tmux")


def load_script():
    loader = importlib.machinery.SourceFileLoader("tmux_sidebar_width", str(SCRIPT))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class Rebalance(unittest.TestCase):
    def setUp(self):
        self.rebalance = load_script().rebalance

    def test_surplus_is_shared_by_the_other_columns(self):
        self.assertEqual(self.rebalance([72, 113, 114], 0, 34), [34, 132, 133])

    def test_shortfall_is_taken_from_the_other_columns(self):
        self.assertEqual(self.rebalance([1, 92, 94], 0, 34), [34, 76, 77])

    def test_sidebar_on_the_right(self):
        self.assertEqual(self.rebalance([113, 114, 72], 2, 34), [132, 133, 34])

    def test_no_column_is_squeezed_away(self):
        self.assertEqual(self.rebalance([10, 1, 9], 0, 34), [18, 1, 1])


@unittest.skipUnless(TMUX, "tmux not installed")
class Hooks(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sbw", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.sock = os.path.join(self.dir, "s")
        self.env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        self.env["TERM"] = "xterm-256color"
        conf = (ROOT / "tmux.conf").read_text()
        block = re.search(r"^# >>> sidebar width\n.*?^# <<< sidebar width\n", conf, re.S | re.M)
        self.assertIsNotNone(block, "sidebar width hooks missing from tmux.conf")
        hooks = os.path.join(self.dir, "hooks.conf")
        Path(hooks).write_text(block.group(0).replace("~/.dotfiles", str(ROOT)))
        self.tmux("new-session", "-d", "-s", "t", "-x", "189", "-y", "25", "sleep 60")
        self.addCleanup(self.tmux, "kill-server")
        self.tmux("set", "-g", "window-size", "latest")
        self.tmux("set", "-g", "@sidebar_width", "34")
        self.tmux("source-file", hooks)

    def tmux(self, *args):
        return subprocess.run([TMUX, "-S", self.sock, "-f", "/dev/null", *args], env=self.env,
                              capture_output=True, text=True).stdout.strip()

    def sidebar(self, *where):
        pane = self.tmux("split-window", *(where or ("-hfb",)), "-l", "34", "-t", "t:0",
                         "-P", "-F", "#{pane_id}", "sleep 60")
        self.tmux("set", "-p", "-t", pane, "@pane_role", "sidebar")
        return pane

    def attach(self, cols, rows):
        """A real client on its own terminal."""
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(TMUX, [TMUX, "-S", self.sock, "attach", "-t", "t"], self.env)
        threading.Thread(target=self.drain, args=(fd,), daemon=True).start()
        self.client = (pid, fd)
        self.addCleanup(self.detach, pid)
        self.screen(cols, rows)

    @staticmethod
    def drain(fd):
        try:
            while os.read(fd, 65536):
                pass
        except OSError:
            pass

    @staticmethod
    def detach(pid):
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)

    def screen(self, cols, rows):
        """Move the client to a screen of this size and let the hooks settle."""
        pid, fd = self.client
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        os.kill(pid, signal.SIGWINCH)
        self.wait(lambda: self.tmux("display", "-p", "-t", "t:0", "#{window_width}") == str(cols))
        self.settle()

    def wait(self, ok):
        end = time.monotonic() + 5
        while not ok():
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.02)

    def settle(self):
        last, since = None, time.monotonic()
        while time.monotonic() - since < 0.3:
            now = self.widths()
            if now != last:
                last, since = now, time.monotonic()
            time.sleep(0.03)

    def widths(self):
        return [int(w) for w in self.tmux("list-panes", "-t", "t:0", "-F", "#{pane_width}").split()]

    def zoomed(self):
        return self.tmux("display", "-p", "-t", "t:0", "#{window_zoomed_flag}") == "1"

    def two_columns(self):
        self.tmux("split-window", "-h", "-t", "t:0", "sleep 60")
        self.tmux("select-layout", "-t", "t:0", "even-horizontal")

    def test_width_is_kept_and_columns_do_not_drift(self):
        self.two_columns()
        self.sidebar()
        self.attach(301, 74)
        for _ in range(3):
            for cols, rows in ((301, 74), (189, 26), (120, 40)):
                self.screen(cols, rows)
                side, left, right = self.widths()
                self.assertEqual(side, 34, cols)
                self.assertLessEqual(abs(left - right), 2, cols)

    def test_uneven_columns_come_back(self):
        self.two_columns()
        self.sidebar()
        self.tmux("resize-pane", "-t", "t:0.1", "-x", "50")
        before = self.widths()
        self.attach(189, 26)
        for _ in range(3):
            self.screen(301, 74)
            self.assertEqual(self.widths()[0], 34)
            self.screen(189, 26)
        after = self.widths()
        self.assertEqual(after[0], 34)
        self.assertLessEqual(abs(after[1] - before[1]), 3, (before, after))

    def test_stacked_panes_next_to_the_sidebar(self):
        self.two_columns()
        self.tmux("split-window", "-v", "-t", "t:0.0", "sleep 60")
        self.sidebar()
        self.attach(301, 74)
        self.assertEqual(self.widths(), [34, 132, 132, 133])

    def test_grid_next_to_the_sidebar(self):
        for _ in range(3):
            self.tmux("split-window", "-h", "-t", "t:0", "sleep 60")
        self.tmux("select-layout", "-t", "t:0", "tiled")
        self.sidebar()
        self.attach(301, 74)
        self.assertEqual(self.widths()[0], 34)

    def test_sidebar_on_the_right(self):
        self.two_columns()
        self.sidebar("-hf")
        self.attach(301, 74)
        self.assertEqual(self.widths()[2], 34)

    def test_zoom_survives_and_width_is_right_after_it(self):
        self.two_columns()
        self.sidebar()
        self.attach(301, 74)
        self.tmux("resize-pane", "-Z", "-t", "t:0.1")
        self.screen(189, 26)
        self.assertTrue(self.zoomed())
        self.tmux("resize-pane", "-Z", "-t", "t:0.1")
        self.wait(lambda: self.widths()[0] == 34)
        self.assertFalse(self.zoomed())

    def test_window_without_a_sidebar_is_left_alone(self):
        self.two_columns()
        self.attach(301, 74)
        self.assertEqual(self.widths(), [150, 150])


if __name__ == "__main__":
    unittest.main()

"""systemd's notify protocol: agentcake/sd_notify.py, and `agentcake serve` under it.

    python3 -I -m unittest discover -s tests -p test_sd_notify.py -v      (from the AgentCake folder)

A state arrives at a stand-in for systemd's notify socket; nothing is sent without one; the watchdog interval is half
of WATCHDOG_USEC, for this process only. A real `serve` in server mode tells the stand-in that it is ready, then that
it is alive, answers /api/health with its memory, and ends with exit status 0 on SIGTERM. Every run uses a scratch
CAKE_HOME.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from agentcake import sd_notify  # noqa: E402
from agentcake.datafiles import load  # noqa: E402
from cake_server import AGENTCAKE, START_TIMEOUT_S, free_port, http  # noqa: E402

UNIX_ONLY = "AF_UNIX datagram sockets and SIGTERM: systemd's"


def scratch_home(test):
    home = tempfile.mkdtemp(prefix="agentcake-sd-notify-")
    test.addCleanup(shutil.rmtree, home, True)
    patcher = mock.patch.dict(os.environ, {"CAKE_HOME": home})
    patcher.start()
    test.addCleanup(patcher.stop)
    return home


@unittest.skipIf(os.name == "nt", UNIX_ONLY)
class Notify(unittest.TestCase):
    """sd_notify.py against a stand-in for systemd's notify socket."""

    def socket_named(self):
        folder = tempfile.mkdtemp(prefix="cake-sd-", dir="/tmp")  # an AF_UNIX path has at most 104 bytes on macOS
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "notify")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sock.bind(path)
        sock.settimeout(START_TIMEOUT_S)
        self.addCleanup(sock.close)
        return path, sock

    def test_a_state_arrives(self):
        path, sock = self.socket_named()
        with mock.patch.dict(os.environ, {"NOTIFY_SOCKET": path}):
            self.assertTrue(sd_notify.notify("READY=1"))
        self.assertEqual(b"READY=1", sock.recv(64))

    def test_without_systemd_nothing_is_sent(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(sd_notify.notify("READY=1"))
        with mock.patch.dict(os.environ, {"NOTIFY_SOCKET": "/nonexistent/notify"}):
            self.assertFalse(sd_notify.notify("READY=1"))

    def test_watchdog_interval(self):
        cases = (({"WATCHDOG_USEC": "120000000"}, 60.0), ({"WATCHDOG_USEC": "0"}, None), ({}, None),
                 ({"WATCHDOG_USEC": "x"}, None), ({"WATCHDOG_USEC": "4000000", "WATCHDOG_PID": "1"}, None),
                 ({"WATCHDOG_USEC": "4000000", "WATCHDOG_PID": str(os.getpid())}, 2.0))
        for env, expected in cases:
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(expected, sd_notify.watchdog_s(), env)

    def test_serve_says_ready_then_alive_and_ends_cleanly(self):
        path, sock = self.socket_named()
        home = scratch_home(self)
        port, public = free_port(), free_port()
        env = dict(os.environ, CAKE_HOME=home, CAKE_PORT=str(port), NOTIFY_SOCKET=path, WATCHDOG_USEC="2000000")
        for key, value in (("lists_auto_update", "false"), ("public_listen", f"127.0.0.1:{public}")):
            subprocess.run(AGENTCAKE + ["config", "set", key, value], env=env, capture_output=True, check=True)
        process = subprocess.Popen(AGENTCAKE + ["serve"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8")
        self.addCleanup(lambda: process.poll() is None and process.kill())
        said = [sock.recv(64), sock.recv(64), sock.recv(64)]
        self.assertEqual([b"READY=1", b"WATCHDOG=1", b"WATCHDOG=1"], said)
        status, _, body = http(f"http://127.0.0.1:{port}/api/health")
        memory = json.loads(body)["memory"]
        self.assertEqual({"used_bytes", "limit_bytes", "restarts", "reclaim", "hold"}, set(memory))
        self.assertIsNone(memory["hold"])
        process.send_signal(signal.SIGTERM)
        output, _ = process.communicate(timeout=START_TIMEOUT_S)
        self.assertEqual(0, process.returncode, output)
        self.assertNotIn("Traceback", output)
        mark = os.path.join(home, load("data/liveness.json")["loop"]["work_file"])  # restart_loop.py
        self.assertFalse(os.path.exists(mark), "a stop of its own leaves no mark of a stop it did not record")


if __name__ == "__main__":
    unittest.main()

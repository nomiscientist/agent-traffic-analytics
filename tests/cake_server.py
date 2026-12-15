"""A real `agentcake serve` for the server-mode tests, and the small helpers they share.

CakeServer starts one in a scratch CAKE_HOME, its local page and public listener on free ports of 127.0.0.1, with the
settings SERVER.md tells `agentcake config set` to make, written the way that command writes them (config.coerce,
config.save_user) in one go: a command per key cost a Python start each. test_server_docs.py runs SERVER.md's own
commands. A test never opens a port to the network, so the public listener
binds 127.0.0.1 here where a server binds 0.0.0.0; the code path is the same. test_server_mode.py runs the listeners,
test_server_docs.py reads SERVER.md and the deploy files; documented_public_routes() is the one reading of SERVER.md's
table of what the public listener answers that both use. pages_stub() stands in for the compiled local pages
($CAKE_WEB_DIR): the Python tests never build web/, and a real `agentcake serve` answers / with them.

free_port() lets its port go before serve binds it, so another socket can take it in between (a client's ephemeral
port, another server), and two ports found one after the other can be the same: serve then ends with the bind's error
(GitHub's ubuntu 3.11, 12/7). start_serving() starts it again on other ports then, START_ATTEMPTS times at most.
While serve comes up, a request waits ASK_S at most: a socket that took its port first may take the request and never
answer, and the serve that ended meanwhile is seen at the next try.

On GitHub's Windows machines the file system stalls now and then, for half a minute to a few minutes (12/7): every
test that writes files takes 10 to 100 times as long meanwhile, and a serve, which writes its data folder as it starts,
did not answer within 10 s (a start takes 0.5 to 1.7 s there). So a start may take START_WAIT_S. CakeServer runs serve
under a watch on its threads (WATCHED, serve_watch.py): a thread of serve's own takes the stacks of serve's threads
every THREADS_EVERY_S with sys._current_frames(), under the GIL, and another writes them to a file, so a stalled file
system holds up that writing alone, not serve and not the taking. threads() is the stacks written last: the error of a
serve that did not answer in time names where its threads were, how long after serve started and how long before the
error they were taken, and how serve ended if it had. The file is made before serve runs, and a test waits
WRITE_WAIT_S at most for stacks to be written. faulthandler's own watchdog (dump_traceback_later) read the threads
without the GIL: a request's thread that ended meanwhile crashed serve on Windows and left the watchdog spinning on
macOS (12/13). A serve that crashed (crashed()) is an error once it is removed.
"""
import errno
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from agentcake import config, locks  # noqa: E402  (needs the repository first)
import temp_folders  # noqa: E402

MAIN = os.path.join(ROOT, "agentcake", "__main__.py")
AGENTCAKE = [sys.executable, "-I", MAIN]  # what bin/agentcake runs
# serve as AGENTCAKE runs it, under a watch on its threads (the module docstring). Its arguments: the file the watch
# writes their stacks to, every how many seconds it takes them, __main__.py, then the command line
WATCHED = [sys.executable, "-I", os.path.join(ROOT, "tests", "serve_watch.py")]
TAKEN_AT = re.compile(r"Timeout \((\d+\.\d+)\)!\n")  # the line before stacks, with when taken (serve_watch.MARK)
THREADS_EVERY_S = 2
SERVER_MD = os.path.join(ROOT, "SERVER.md")
PREFIX = "/cake"  # the path_prefix SERVER.md uses
SITE_KEY = "ck_servermode"
START_TIMEOUT_S = 10
START_WAIT_S = 60  # how long a serve may take to answer as it starts (the module docstring: a stalled file system)
# How long a test waits for the watch's file to hold stacks the watch took (threads()): a stalled file system holds up
# their writing for half a minute to a few minutes (the module docstring); a write that goes through holds them at once
WRITE_WAIT_S = 300
START_ATTEMPTS = 5
ASK_S = 2  # the most a request waits while serve comes up (at most START_WAIT_S in all)
# The last line of a serve that ended because another socket held an address it was to bind: EADDRINUSE, and on
# Windows WSAEADDRINUSE, or WSAEACCES for an address held exclusively (or reserved for Hyper-V)
TAKEN = (f"[Errno {errno.EADDRINUSE}]", "[WinError 10048]", "[WinError 10013]")
# How often a test asks whether a server it started answers yet, and how often a test server running in a thread looks
# for shutdown() (serve_forever's poll_interval): with the default 0.5 s every stop waited about that long.
POLL_S = 0.01
OWNER_LOCK = "owner.lock"  # the name of a data folder's owner.lock (paths.owner_lock_file)
NOT_RUNNING = 1  # `agentcake status`'s exit when no cake answers (cli.py); 2 is a usage error
CONNECT_TIMEOUT_S = 5  # 127.0.0.1 takes or refuses a connection at once, but Windows refuses after ~2 s of retries


def stored_files(home):
    """(name, content) of every file in a cake's data folder, as another process reads them while its server runs:
    owner.lock past the bytes Windows locks in it while a server holds it (agentcake/locks.py), which no other process
    can read there; that file holds the holder's process id, no data."""
    for folder, _, files in os.walk(home):
        for name in files:
            with open(os.path.join(folder, name), "rb") as f:
                if folder == home and name == OWNER_LOCK:
                    f.seek(locks.LOCKED_BYTES)
                yield name, f.read()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PortTaken(RuntimeError):
    """serve ended at once: another socket held one of the ports it was to bind."""


def serve_exited(output):
    """The error for a serve that ended by itself, output what it printed: PortTaken when its last line is a bind's
    refusal of an address in use (TAKEN)."""
    last = output.rstrip().rpartition("\n")[2]
    return (PortTaken if any(sign in last for sign in TAKEN) else RuntimeError)("agentcake serve exited: " + output)


def not_answering(process, last="", threads=""):
    """The error for a serve that did not answer in time, with the last try's error or answer (last), what it printed
    until it was stopped here and where its threads were (threads, CakeServer.threads())."""
    process.terminate()
    output, _ = process.communicate(timeout=START_TIMEOUT_S)
    tried = f" (the last try: {last})" if last else ""
    where = f"\nWhere its threads were: {threads}" if threads else ""
    return RuntimeError(f"agentcake serve did not answer within {START_WAIT_S} s{tried}: " + (output or "") + where)


WINDOWS = os.name == "nt"
CRASH_SIGNALS = tuple(getattr(signal, name) for name in ("SIGSEGV", "SIGBUS", "SIGILL", "SIGFPE", "SIGABRT", "SIGTRAP",
                                                          "SIGSYS") if hasattr(signal, name))  # those this OS has
SYSTEM_ERROR = 0xC0000000  # the top four bits of a Windows exit code that is one of the system's errors (an NTSTATUS)
CTRL_C_EXIT = 0xC000013A  # the NTSTATUS error a Ctrl+C ends a process with: a stop, not a crash
BREAKPOINT = 0x80000003  # the NTSTATUS of a breakpoint that nothing handled (a warning's, not an error's)


def crashed(code):
    """Whether serve's exit code (Popen.returncode; None while it runs) says that it crashed: on Windows one of the
    system's errors other than a Ctrl+C's, or a breakpoint that nothing handled; elsewhere one of CRASH_SIGNALS."""
    if code is None:
        return False
    if WINDOWS:
        return (code & 0xF0000000 == SYSTEM_ERROR and code != CTRL_C_EXIT) or code == BREAKPOINT
    return code < 0 and -code in CRASH_SIGNALS


def exit_text(code):
    """serve's exit code as the system gives it: "signal 11", "exit code 3221225477, 0xc0000005", "exit code 1"."""
    if code < 0:
        return f"signal {-code}"
    return f"exit code {code}, {code:#x}" if code > 0xFFFF else f"exit code {code}"


def start_serving(start):
    """start(), which finds its ports with free_port() and waits until serve answers, again while it raises
    PortTaken, START_ATTEMPTS times at most; the last PortTaken goes on."""
    for attempt in range(1, START_ATTEMPTS + 1):
        try:
            return start()
        except PortTaken:
            if attempt == START_ATTEMPTS:
                raise


def http(url, body=None, headers=None, method=None, timeout=START_TIMEOUT_S):
    """(status, headers, body) of one request; an HTTP error status is returned, not raised."""
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        with error:
            return error.code, dict(error.headers), error.read()


def pages_stub():
    """A new folder holding an index.html, for $CAKE_WEB_DIR: what / answers when the pages are built. The caller
    deletes it (CakeServer.remove() does)."""
    folder = tempfile.mkdtemp(prefix="agentcake-pages-")
    try:
        with open(os.path.join(folder, "index.html"), "w", encoding="utf-8") as f:
            f.write("<!doctype html><title>pages</title>")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def run_cli(env, *args):
    return subprocess.run(AGENTCAKE + list(args), env=env, capture_output=True, text=True, encoding="utf-8")


def stop_cake(env, wait_s=START_TIMEOUT_S):
    """`agentcake stop` of the background cake a test started in env, again until it has stopped or none runs, for
    up to wait_s, each stop given wait_s too: stop asks only a server that answers, and one still coming up does not
    answer yet. Then no cake may answer on env's port (`agentcake status` says not running, its exit 1: another exit
    is the command's own error) and nothing may accept a connection there (a server whose health fails a moment still
    listens): a stop that found no pid file says the cake was not running while one still may. A cake still running
    then fails the test, whose cleanup this is, rather than run on unnoticed. env names the port: a test's cake is on a
    free port of its own, never the default."""
    deadline, port = time.monotonic() + wait_s, int(env["CAKE_PORT"])
    while True:
        done = subprocess.run(AGENTCAKE + ["stop"], env=env, capture_output=True, encoding="utf-8", timeout=wait_s)
        if done.returncode == 0 and subprocess.run(AGENTCAKE + ["status"], env=env, capture_output=True,
                                                  encoding="utf-8", timeout=wait_s).returncode == NOT_RUNNING \
                and not listening(port):
            return
        if time.monotonic() >= deadline:
            raise AssertionError("the test's cake did not stop: " + done.stdout + done.stderr)
        time.sleep(POLL_S)


def this_checkouts_server(command):
    """Whether a command line (test_processes.command_of) runs this checkout's server as start runs it: this checkout's
    agentcake/__main__.py as a whole argument (another checkout's path may end with this one's), then _serve. ps prints
    one line (Codex's sixth review: a suffix of the line took another checkout's server for this one's)."""
    script = os.path.join(ROOT, "agentcake", "__main__.py")
    return bool(command) and command.rstrip("\n").endswith(f" {script} _serve")


def listening(port):
    """Whether anything accepts a connection on 127.0.0.1's port (no request is sent): only a refused connection says
    nothing listens. A connection timed out (a full backlog) or forbidden says nothing of the kind, and a stop that
    took it for no listener could leave a cake running (Codex's sixth review)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=CONNECT_TIMEOUT_S):
            return True
    except ConnectionRefusedError:
        return False
    except OSError:
        return True


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def documented_public_routes(markdown):
    """(method, path) of each row of SERVER.md's table of what the public listener answers."""
    return set(re.findall(r"^\|\s*(GET|POST)\s*\|\s*`([^`]+)`", markdown, re.M))


class CakeServer:
    """One `agentcake serve` in a scratch CAKE_HOME, its local page and public listener on free ports of 127.0.0.1
    (others while another socket took one first, start_serving()). One that does not come up, at whatever step, is
    removed before its error goes on (stopped, its output pipe closed, its folders deleted): the test never gets it to
    remove."""

    def __init__(self, trust_lb, settings=()):
        """settings: more (key, value) pairs to set, after the server-mode ones."""
        self.home = self.pages = self.watch = self.process = self.started = None
        try:
            self.home = tempfile.mkdtemp(prefix="agentcake-server-mode-")
            self.pages = pages_stub()
            self.watch = tempfile.mkdtemp(prefix="agentcake-serve-threads-")  # threads(): not in the data folder
            self.env = dict(os.environ, CAKE_HOME=self.home, CAKE_WEB_DIR=self.pages)
            self.env.pop("CAKE_PORT", None)
            start_serving(lambda: self.start(trust_lb, settings))
        except BaseException as error:  # the error that stopped the start goes on, a cleanup's noted on it
            try:
                self.remove()
            except BaseException as also:
                error.add_note(f"then, cleaning up: {also!r}")
            raise

    def start(self, trust_lb, settings=()):
        """serve on two ports free_port() finds, written to its settings first with the more settings given, until both
        listeners answer."""
        self.local_port, self.public_port = free_port(), free_port()
        self.local = f"http://127.0.0.1:{self.local_port}"
        self.public = f"http://127.0.0.1:{self.public_port}{PREFIX}"
        # lists_auto_update off: a test never goes online, and a server without a city database would download
        # one at its first monthly check, minutes after it starts (agentcake/updates.py)
        settings = (("port", self.local_port), ("public_listen", f"127.0.0.1:{self.public_port}"),
                    ("path_prefix", PREFIX), ("trust_lb", str(trust_lb).lower()), ("site_key", SITE_KEY),
                    ("lists_auto_update", "false")) + tuple(settings)
        with mock.patch.dict(os.environ, {"CAKE_HOME": self.home}):
            config.save_user(**{key: config.coerce(key, str(value)) for key, value in settings})
        # The watch's file is there before serve runs: the watch only adds to it, from serve's process, where a stalled
        # file system may hold up its opening for longer than serve takes to answer
        with open(self.threads_file(), "w", encoding="utf-8"):
            pass
        self.started = time.time()  # when serve started (threads()), by the clock of the watch's times
        self.process = subprocess.Popen(WATCHED + [self.threads_file(), str(THREADS_EVERY_S), MAIN, "serve"],
                                        env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding="utf-8")
        temp_folders.started(self.process)  # one still running when the run ends fails it (tests/temp_folders.py)
        self.wait_until_both_listeners_answer()

    def wait_until_both_listeners_answer(self):
        """Until both listeners answer 200, START_WAIT_S at most, each request ASK_S at most (the module
        docstring); a serve that ended raises serve_exited()."""
        deadline, last = time.monotonic() + START_WAIT_S, ""
        while (left := deadline - time.monotonic()) > 0:
            if self.process.poll() is not None:
                output = self.process.stdout.read()
                self.process.stdout.close()
                raise serve_exited(output)
            try:
                public = http(self.public + "/healthz", timeout=min(ASK_S, left))[0]
                local = http(self.local + "/api/health", timeout=min(ASK_S, left))[0] if public == 200 else None
                if public == local == 200:
                    return
                last = f"/healthz answered {public}" if public != 200 else f"/api/health answered {local}"
            except OSError as error:  # not listening yet, or a socket that took the port first answers nothing
                last = f"{type(error).__name__}: {error}"
            time.sleep(POLL_S)
        raise not_answering(self.process, last, self.threads())

    def threads_file(self):
        return os.path.join(self.watch, "threads.txt")

    def threads(self):
        """The stacks of serve's threads that its watch wrote last, with how long after serve started and how long
        before this the watch took them, after how serve ended if it had (exit_text()); or why there are none. The
        watch takes them every THREADS_EVERY_S, and a stalled file system holds up their writing alone: the stacks
        written last may have been taken long before this."""
        code = None if self.process is None else self.process.poll()
        ended = "" if code is None else f"serve had ended ({exit_text(code)}); "
        try:
            with open(self.threads_file(), encoding="utf-8", errors="replace") as f:
                parts = TAKEN_AT.split(f.read())  # what came first, then each time's when and what came after it
        except OSError as error:
            return f"{ended}none ({error})"
        if len(parts) < 3:
            return f"{ended}none written yet"
        taken = float(parts[-2])  # rounded to the millisecond: a read at once may come a hair before it, never less
        after, age = max(0.0, taken - self.started), max(0.0, time.time() - taken)
        return f"{ended}{after:.0f} s after serve started, taken {age:.1f} s before this,\n{parts[-1]}"

    def stop(self):
        """Ends the server and returns everything it printed."""
        self.process.terminate()
        output, _ = self.process.communicate(timeout=START_TIMEOUT_S)
        return output

    def remove(self):
        """Stops the server, closes its output pipe and deletes its folders, each step even when one before it failed:
        the first error goes on, with any later one noted on it. A server stop() does not end in time is killed. A
        serve that crashed (crashed()), by itself or as it stopped, is an error, with its exit code and where its
        threads were: the traces a crash leaves. A folder is tried again for a moment on Windows, where another program
        may still hold a file in it (temp_folders.delete()); one still there is not this call's error, but the run's
        check (tests/temp_folders.py) fails the run when it ends, naming the folder."""
        errors = []
        if self.process is not None and self.process.poll() is None:
            try:
                self.stop()
            except BaseException as error:
                errors.append(error)
                try:
                    self.process.kill()
                    self.process.wait(timeout=START_TIMEOUT_S)
                except BaseException as also:
                    errors.append(also)
        if self.process is not None and crashed(self.process.returncode):  # terminate() and kill() give no crash's
            errors.append(RuntimeError(f"agentcake serve crashed while the tests used it: {self.threads()}"))
        if self.process is not None:
            try:
                self.process.stdout.close()  # stop() closed it; a server that ended by itself left it open
            except BaseException as error:
                errors.append(error)
            if self.process.poll() is not None:
                temp_folders.stopped(self.process)
        for folder in (self.home, self.pages, self.watch):
            if folder is not None:
                temp_folders.delete(folder)
        for later in errors[1:]:
            errors[0].add_note(f"then, cleaning up: {later!r}")
        if errors:
            raise errors[0]

    def database(self):
        return sqlite3.connect(os.path.join(self.home, "cake.db"))

    def net_of(self, session_id):
        """sessions.net of one session: the network facts collect kept, or None."""
        con = self.database()
        try:
            row = con.execute("SELECT net FROM sessions WHERE id=?", (session_id,)).fetchone()
        finally:
            con.close()
        if row is None:
            raise AssertionError(f"session {session_id} was not recorded")
        return json.loads(row[0]) if row[0] else None

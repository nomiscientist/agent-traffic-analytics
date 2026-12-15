"""Running cake in the background: `stop`, and running(), the health check behind `status` (`start` is
start_command.py).

stop() asks the server to end and returns once it has exited, waiting up to stop_wait_s (it used to say "stopped" right
after asking, while the server still ran for about half a second, so a start straight after could find the port taken).
A pid file this account cannot read, or one that holds no process id, stops it, with what to do: make it readable;
delete it when status finds no cake, else write there the id status shows. A pid file whose process has ended (the
computer restarted, the server crashed) is removed, only while it still names that process: a start since may have
written another, and another stop may have removed it. Windows does not remove a file another process has open (another
stop reading it): the file is left, and the next stop finds that its process has ended. A live process is asked only
when the AgentCake answering on the local page keeps its data in this $CAKE_HOME and has the pid file's id (its
/api/health says both, and that it is ok): after a restart the id may be another program's, which stop used to end. One
that does not answer so is left alone and reported, with how to see what it is, and its pid file is kept, as it may be
the server on another port; what the person's look shows to be AgentCake is waited for, or found on its port, or, never
answering, ended by the person (kill; taskkill on Windows), and stop runs again. Where no connection to the local page
is allowed at all (an AI tool's sandbox, a firewall, or no route to 127.0.0.1, as doctor tells it from nothing
listening, by a connection alone: blocked()), stop says what to do in each case: run it in the person's own terminal, or
allow the connection there. An AgentCake of this folder from before 0.6.5 names no id in its health: only an answer that
is ok and names a release before 0.6.5 (a number too long for Python to read is none) is taken for one, and on macOS and
Linux its server gets SIGTERM once the process cake.pid names runs AgentCake's server, by its command line
(processes.serves, data/processes.json), as Debian's start-stop-daemon checks a process before it signals it, and is
left alone otherwise. On macOS and Linux stop asks with SIGTERM. On Windows os.kill ends a process at once
(TerminateProcess), with no cleanup, and would end whatever program has the id once the server has ended and the id
passed on. So there stop asks the server itself, as `jupyter server stop` does: POST /api/stop on the local page's own
address (api/stop.py), with that id, which the server checks again is its own and answers with. The server is held from
before it is checked until it has ended (processes.held), as Windows may give the id of an ended process to the next
program it starts. Only that answer says the server took the request, exactly {"pid": <id>} with 200: one that names
another id, or the id beside anything else, comes from another process, as a 409 does, and nothing is waited for; a
refusal of the server's own (one still starting, a server error) is named, with a second stop, and taskkill should it
refuse again; a request that never reached it (its connection refused, or cut off while it went out: urllib's URLError),
or whose answer was lost or cut short on the way back, may not have been taken: stop waits for an end that may come all
the same (the server ending as it answered, or another stop's request), and else says it was not stopped and why, and to
stop again, naming no command that ends it. A server that has not exited in time keeps its pid file and is named for
kill -9, or on Windows for taskkill when stop held it all along and it answered. On macOS and Linux kill -9 is named
only for an id that runs AgentCake's server both just after SIGTERM and at the end of the wait: one that ran it then and
runs another program by the end passed on as the server ended (stop says it stopped, and never names that program's id),
and any other may be another program's (the server may have exited at once and its id passed on before the first look,
or ps may not say): stop says it cannot tell, and names kill -9 only for what ps then shows the person to be AgentCake,
the pid file to delete otherwise. One this user may not open on Windows is not held (another user's, or an elevated
one): its id may have passed to another program by then, so stop says it cannot tell whether the server has exited, and
names no id: a stop run as administrator can hold it, and says what it is. A second stop as this user is no way to wait
longer: by then the server's page is gone. On Windows only this folder's own names are looked at in a health answer
(local_answers.py says why).

running() returns the /api/health answer of the server on the configured port, or None; running_here() says whether that
server keeps its data in this $CAKE_HOME, which `migrate`, `delete` and stop must know (they write the same files):
`delete` sends the process id of the answer with its request.
ask() posts to the running cake as this computer's own page does (`delete` asks it to delete that way). Both ask the
local page directly, never through a proxy (urllib takes HTTP_PROXY, and on Windows the system's proxy, for 127.0.0.1
too), and take a redirect as the answer, never as another address to ask: whatever listens on the port could send the
health check elsewhere, or turn the request into a GET (302).
"""
import http.client
import json
import os
import signal
import urllib.error
import urllib.request
from http import HTTPStatus

from agentcake import local_answers, locks, paths, processes
from agentcake.api import stop as stop_api
from agentcake.config import base_url, load_cfg
from agentcake.responses import JSON
from agentcake.wording import text

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is the answer (an HTTPError), as in register.py: never a second address to ask, nor one to read
    (urllib reads the address before redirect_request, and one no URL can have is a ValueError there)."""

    def http_error_302(self, req, fp, code, msg, headers):
        return None  # no handler takes it, so urllib raises HTTPError with its status

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)  # the local page itself


class ErrorAnswer(Exception):
    """The running cake answered with an error: .status, and its own words (or the status) as the message."""

    def __init__(self, status, said):
        super().__init__(said)
        self.status = status


def running(c=None):
    c = c or load_cfg()
    try:
        with DIRECT.open(base_url(c) + "/api/health", timeout=c["health_timeout_s"]) as r:
            return local_answers.read(r)
    except urllib.error.HTTPError as error:  # an error answer or a redirect: no cake's health, its body not read
        error.close()
        return None
    except Exception:
        return None


def blocked(c):
    """doctor.connect's Reach where no connection to the local page is allowed here (BLOCKED: an AI tool's sandbox, a
    firewall or security software, no route), else None: start's wait and stop look once the page did not answer, as
    each look may take seconds. doctor is imported here: it imports much that start and stop need no more."""
    from agentcake.doctor import BLOCKED, connect
    reach = connect(c)
    return reach if reach and reach.problem == BLOCKED else None


def running_here(c=None):
    """Whether a cake answers on the configured port (of c, the settings read once) with this data folder: another
    folder's cake is not this one, and neither is an answer that names no folder."""
    return local_answers.here(running(c))


def ask(base, route, payload, timeout):
    """The running cake's JSON answer to POST route with payload, sent as this computer's own page sends it;
    ErrorAnswer for an answer that is an error, a redirect, or another success than 200 (AgentCake answers 200),
    OSError when it could not be asked (refused, reset, timed out) or its answer was cut short: inside its body, or
    before a length that says so (urllib reads an empty body, which is no JSON)."""
    request = urllib.request.Request(base + route, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": JSON, "Origin": base, "Accept": JSON})
    try:
        with DIRECT.open(request, timeout=timeout) as response:
            if response.status != HTTPStatus.OK:
                raise ErrorAnswer(response.status, f"HTTP {response.status}")
            return local_answers.read(response)
    except urllib.error.HTTPError as error:
        raise ErrorAnswer(error.code, local_answers.said(error) or f"HTTP {error.code}") from error
    except (http.client.HTTPException, ValueError) as error:  # IncompleteRead; one cut short (no JSON) or too long
        raise ConnectionError(f"{type(error).__name__}: {error}") from error


def held_elsewhere():
    """locks.Owned when another process holds owner.lock, else None: a server of this folder (one holds it while it
    runs), such as one that took it before the server this start started, which waited for it in vain and ended, and
    has yet to listen (setting up a big database); a deletion. None too where it cannot be tried (a disk too full for
    the lock file): no other process is known to hold it."""
    try:
        with locks.owner(0):  # tried once; free, it is this process's for that moment only
            return None
    except locks.Owned as owned:
        return owned
    except OSError:  # it could not be tried: start says its server did not start, which went out as a traceback
        return None


def stop():
    c = load_cfg()
    try:
        pid = processes.read_pid(paths.pid_file())
    except FileNotFoundError:
        print(text("was_not_running")); return 0
    except OSError as error:  # this account may not read it (another user's file; on Windows, one held open)
        print(text("stop_pid_unreadable", file=paths.tilde(paths.pid_file()), error=error.strerror or error))
        return 1
    except ValueError:  # it holds no process id: status says whether a cake runs, and which id it has
        print(text("stop_pid_invalid", file=paths.tilde(paths.pid_file()), launcher=paths.launcher())); return 1
    with processes.held(pid) as held:  # on Windows only
        if not processes.alive(pid):  # it ended without stop (a restart, a crash); its id may be another program's
            return _was_not_running(pid)
        health = running(c)  # where the request goes too, on Windows: the settings are read once
        if local_answers.older(health) and not paths.windows():  # an AgentCake from before 0.6.5
            return _stop_older(c, pid, health)
        if not (local_answers.here(health) and local_answers.answers_as(health, pid)):
            print(_not_checked(c, pid, health)); return 1
        if not paths.windows():
            return _signal_to_stop(c, pid)
        return _ask_to_stop(c, pid, held)


def _stop_older(c, pid, health):
    """macOS and Linux: SIGTERM to the process cake.pid names once it runs AgentCake's server (processes.serves, the
    module docstring); else nothing is stopped, and stop says how to look, and, where the process is another program,
    how to find the server that answers on the port and that cake.pid is then to go."""
    if processes.serves(pid):
        return _signal_to_stop(c, pid)
    print(text("stop_older_running", version=health["version"], port=c["port"], pid=pid,
               pid_file=paths.tilde(paths.pid_file())))
    return 1


def _signal_to_stop(c, pid):
    """macOS and Linux: SIGTERM to the server the pid file names. What its id runs just after (processes.serves) tells
    an id that passed to another program as the server ended from the server still running, once the wait is over."""
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:  # it ended since it answered
        return _was_not_running(pid)
    except PermissionError as error:  # a sandbox (an AI tool's) that forbids signals, or another user's server
        print(text("stop_not_allowed", pid=pid, error=error.strerror, launcher=paths.launcher())); return 1
    return _stopped(c, pid, held=False, served=processes.serves(pid))


def _ask_to_stop(c, pid, held):
    """Windows: POST /api/stop with the pid file's id, which the server checks again is its own and answers with
    ({"pid": <id>}); held, whether stop holds the process (processes.held). Only that answer with 200, and nothing
    beside the id, says it took the request; another success or a redirect is another program's answer, as a 409 is. A
    refusal of the server's own (one still starting, a server error) says to stop again, and names taskkill should it
    refuse again: it was asked, and answered as that id."""
    try:
        answer = ask(base_url(c), stop_api.ROUTE, {"pid": pid}, c["health_timeout_s"])
    except ErrorAnswer as refused:  # 409, a redirect or another success: another process than the pid file names
        if refused.status == HTTPStatus.CONFLICT or refused.status < HTTPStatus.BAD_REQUEST:
            print(_unsure(c, pid)); return 1
        print(text("stop_refused", pid=pid, error=refused, log=paths.tilde(paths.log_file()))); return 1
    except OSError as unanswered:  # never sent (urllib's URLError: refused, reset or timed out as it went), or its
        return _unasked(c, pid, getattr(unanswered, "reason", unanswered))  # answer lost or cut short on the way back
    if not local_answers.acknowledges(answer, pid):  # another process's answer, as a 409 is
        print(_unsure(c, pid)); return 1
    return _stopped(c, pid, held)


def _unasked(c, pid, reason):
    """Windows: the server did not say that it took the request to stop: it never reached it, or its answer was lost.
    It may end all the same (it ended as it answered, or another stop asked it and its listener closed first), which
    stop waits for; else stop says why it was not stopped and to stop again, and names no command that ends a server
    that may never have been asked."""
    if processes.wait_exit(pid, c["stop_wait_s"], c["stop_poll_s"]):
        return _gone(pid, "stopped")
    print(text("stop_unanswered", pid=pid, error=getattr(reason, "strerror", None) or reason)); return 1


def _not_checked(c, pid, health):
    """Why stop leaves the live process pid alone: where no connection to the local page is allowed at all (an AI
    tool's sandbox, a firewall, or no route: doctor.connect's BLOCKED), what to do in each case; where the cake that
    answers has its id but another folder (local_answers.elsewhere), that folder, and the pid file to delete only while
    owner.lock is free: one held by another process may be that cake's, of this folder by another name (on Windows its
    8.3 name, a SUBST drive, a junction); else no cake of this folder with this id answers, and the process may be
    another program."""
    if health is None:
        refused = blocked(c)
        if refused:
            return text("stop_blocked", pid=pid, base=base_url(c), error=refused.error, launcher=paths.launcher())
    if local_answers.elsewhere(health, pid):
        entry = "stop_other_folder_held" if held_elsewhere() else "stop_other_folder"
        return text(entry, pid=pid, pid_file=paths.tilde(paths.pid_file()), launcher=paths.launcher(),
                    other=paths.tilde(local_answers.folder(health)), folder=paths.tilde(paths.home()))
    return _unsure(c, pid)


def _unsure(c, pid):
    """What stop says of a live process that the cake on the port does not name as its own: on Windows, of one this
    account may not open (processes.denied), the look and the end for a terminal run as administrator, and the pid
    file in full: there ~ may be another account's (a standard account's terminal run as administrator)."""
    denied = processes.denied(pid)
    pid_file = paths.pid_file() if denied else paths.tilde(paths.pid_file())
    return text("stop_unsure_denied" if denied else "stop_unsure_running", pid=pid, pid_file=pid_file, port=c["port"])


def _stopped(c, pid, held, served=None):
    """Once process pid, asked to stop, has exited: its pid file removed, and the exit code. served: on macOS and
    Linux, whether its id ran AgentCake's server just after SIGTERM (processes.serves). At the end of the wait an id
    that ran it then and runs another program now passed on as the server ended; kill -9 is named for one that runs it
    at both looks, and any other id may be another program's by now: the person looks with ps (the module
    docstring)."""
    if processes.wait_exit(pid, c["stop_wait_s"], c["stop_poll_s"]):
        return _gone(pid, "stopped")
    log = paths.tilde(paths.log_file())
    if paths.windows():  # held: still the server, which answered (taskkill, in its Windows words); else unknown
        print(text("did_not_stop", pid=pid, seconds=c["stop_wait_s"], log=log) if held else
              text("stop_unconfirmed", log=log, launcher=paths.launcher())); return 1
    now = processes.serves(pid)
    if served and now is False:
        return _gone(pid, "stopped")
    print(text("did_not_stop" if served and now else "stop_exit_unknown", pid=pid, seconds=c["stop_wait_s"], log=log,
               pid_file=paths.tilde(paths.pid_file())))
    return 1


def _was_not_running(pid):
    return _gone(pid, "was_not_running")


def _gone(pid, entry):
    """Process pid has ended: its pid file removed, entry printed, exit code 0."""
    forget_pid(pid)
    print(text(entry)); return 0


def forget_pid(pid):
    """Removes cake.pid while it names pid: a start since may have written its own server's id, and another stop may
    have removed it already; one Windows will not remove is left (the module docstring)."""
    try:
        if processes.read_pid(paths.pid_file()) == pid:
            os.remove(paths.pid_file())
    except (OSError, ValueError):
        pass

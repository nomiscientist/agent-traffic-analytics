"""What the pages' first answers would otherwise wait for, made when `serve` starts, in a thread of its own: the time
zones zoneinfo knows (timezone.warm: listing them opens every file of the database, some 600) and the agent and network
lists in use (lists.current: parsing them is the slow part). Each is made once a process and kept; without this, the
first answer that needed one made it, and GET /api/settings needs both (it names this computer's zone and shows the
lists' age), as every page's top bar asks for it once: on a server whose disk has not read those files since it
started, its first answer waited for hundreds of reads. Gunicorn's preload and Django's AppConfig.ready do such work
before the server answers at all; here it runs beside the first answers, so that serve answers at once, and an answer
that comes meanwhile waits for the part being made instead of making it again (timezone._names' lock, lists.current's).

    start()   start the warm-up and give back its thread, at once: a daemon thread, which never holds serve's end up

A failure ends that part only: what was not made is made by the first answer that needs it, as before. One that
lists._read raises (ListsError, OSError, MemoryError: lists this computer cannot read or hold) is left unprinted to that
answer, which meets it again and says so; listing the zones raises none of them but MemoryError, as zoneinfo passes
over a file it cannot read. Any other failure is printed (cake.log keeps it).
"""
import threading
import traceback

from agentcake import timezone
from agentcake.detect import lists


def start():
    thread = threading.Thread(target=_warm, name="cake-warm", daemon=True)
    thread.start()
    return thread


def _warm():
    for make in (timezone.warm, lists.current):
        try:
            make()
        except (lists.ListsError, OSError, MemoryError):  # the lists' own failure: the first answer meets it again
            continue
        except Exception:  # an unforeseen failure: printed, and the first answer that needs it tries again
            traceback.print_exc()

"""How serve() ends: SIGINT and SIGTERM (stop_on_signals), and POST /api/stop, which `agentcake stop` sends on Windows
(api/stop.py), stop its listeners (stop_serving). server.py runs the listeners and imports these two."""
import signal
import threading

from agentcake import judge_stops, restart_loop


def stop_on_signals(listeners):
    """SIGINT (Ctrl+C) and SIGTERM (systemd, `agentcake stop`, a container's stop: there Python is PID 1, which gets no
    default action for SIGTERM) end serve() cleanly instead of with a KeyboardInterrupt traceback."""
    def on_signal(signum, frame):
        stop_serving(listeners)

    for stop_signal in (signal.SIGINT, signal.SIGTERM):
        signal.signal(stop_signal, on_signal)


def stop_serving(listeners, answering=None, answer_wait_s=None):
    """Ends serve(), on a signal or when POST /api/stop asks. shutdown() waits for serve_forever() to return, so it
    runs in threads of its own: never in a signal handler on the main thread, nor in the thread that answers the
    request. That thread, answering, first has up to answer_wait_s to send its answer and end: serve() returns as soon
    as serve_forever() does, the process then ends, and a request's thread is a daemon thread (Listener) that would
    end with it, its answer unsent. `agentcake stop` closes its connection with the answer, which ends the thread.
    answer_wait_s is health_timeout_s, a setting: a join longer than threading.TIMEOUT_MAX is an OverflowError. A stop
    serve makes itself is no restart for the guard against restart loops to count: the mark of the young background
    work goes for good (restart_loop.unmark). A judgement under way then, or begun later, was cut short by no
    judgement's doing unless the memory watch restarted serve meanwhile (judge_stops.stopping)."""
    restart_loop.unmark()
    judge_stops.stopping()

    def stop(listener):
        if answering is not None:
            answering.join(min(answer_wait_s, threading.TIMEOUT_MAX))
        listener.shutdown()

    for listener in listeners:
        threading.Thread(target=stop, args=(listener,), daemon=True).start()

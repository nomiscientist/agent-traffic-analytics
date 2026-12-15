"""A stand-in for serve, for tests/test_judge_stops.py: it starts as serve does for the guard against a judgement that
keeps stopping it (judge_stops.settle, which maintenance.start calls first), then judges one session, as an imported
log's lines have it judged (judging.on_log_lines), and ends as the test asks.

    python3 -I -X utf8 tests/judge_stops_child.py <how> <session id> <now, ms> <memory limit in bytes, or none>

how: memory   the memory watch restarts serve while the judgement reads (liveness.restart: its line, restarts.json,
              stop_serving), and the process ends before the judgement does, as serve's end leaves its daemon threads
     stalled  the same, for a listener that stopped answering
     write    the memory watch restarts serve while the judgement writes its verdict
     late     the memory watch decides to restart serve, and a judgement that begins after its decision is cut short
     done     the memory watch decides to restart serve while the judgement reads, and the judgement ends, its verdict
              written, before the process does
     stop     serve stops itself for no restart (agentcake stop, systemd's stop, Ctrl+C) while the judgement reads
     kill     the system ends it while the judgement reads (as the OOM killer does): it prints JUDGING and waits for
              the test to kill it
     fail     the judgement fails on the session's data (an error: judging.FAILED)
     judge    the judgement ends with its verdict
     round    a maintenance round (judging.tick) instead of one session's judgement: it prints how many it judged
The memory limit is the one process_memory gives (on Linux its cgroup's; none: off Linux), and the guard's clock is
the given moment (judge_stops.now_ms). It ends itself after DEADLINE_S whatever happens: a helper never outlives its
test.
"""
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import cake_home  # noqa: E402,F401  (the test's scratch folder, never ~/.cake)
from agentcake import judge_stops, judging, liveness, process_memory, serve_stop  # noqa: E402
from agentcake.detect import verdict  # noqa: E402
from agentcake.units import BYTES_PER_MB  # noqa: E402

DEADLINE_S = 60
JUDGING = "JUDGING"
USED_MB, LIMIT_MB = 480, 600  # what the memory watch says it saw: restart_share of the limit


def memory(*args, **kwargs):
    liveness.restart(liveness.MEMORY, {"used": USED_MB, "limit": LIMIT_MB, "used_bytes": USED_MB * BYTES_PER_MB,
                                       "limit_bytes": LIMIT_MB * BYTES_PER_MB}, [])
    os._exit(liveness.settings()["exit_status"])


def stalled(*args, **kwargs):
    liveness.restart(liveness.STALLED, {"address": "127.0.0.1:7878", "seconds": 60}, [])
    os._exit(liveness.settings()["exit_status"])


def late(*args, **kwargs):
    os._exit(liveness.settings()["exit_status"])


def stop(*args, **kwargs):
    serve_stop.stop_serving([])
    os._exit(0)


def kill(*args, **kwargs):
    print(JUDGING, flush=True)
    threading.Event().wait(DEADLINE_S)
    os._exit(3)


def fail(*args, **kwargs):
    raise ValueError("a judgement that fails on the session's data")


def main(how, session_id, now_ms, limit):
    deadline = threading.Timer(DEADLINE_S, os._exit, (3,))
    deadline.daemon = True
    deadline.start()
    process_memory.limit_bytes = lambda: None if limit == "none" else int(limit)
    judge_stops.now_ms = lambda: now_ms
    judge_stops.settle()
    if how == "round":
        print(judging.tick(now_ms), flush=True)
        os._exit(0)
    if how == "late":
        judge_stops.stopping(liveness.MEMORY)
    if how == "write":
        judging._write = memory
    if how == "done":
        judged = verdict.judge
        verdict.judge = lambda *args, **kwargs: (judge_stops.stopping(liveness.MEMORY), judged(*args, **kwargs))[1]
        judging.on_log_lines([session_id], now_ms)
        os._exit(liveness.settings()["exit_status"])
    ends = {"memory": memory, "stalled": stalled, "late": late, "stop": stop, "kill": kill, "fail": fail}
    if how in ends:
        verdict.judge = ends[how]
    judging.on_log_lines([session_id], now_ms)
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4])

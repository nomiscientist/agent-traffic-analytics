"""The soft step before `agentcake serve` restarts for memory: agentcake/memory_reclaim.py, and liveness.Watch's use.

    python3 -I -m unittest discover -s tests -p test_liveness_reclaim.py -v      (from the AgentCake folder)

At reclaim_share of the limit, serve's watch first frees what it can: it forgets the browser names it keeps for
User-Agents, collects Python's garbage, and has glibc's malloc give its free memory back to the system. It does so at
most once every reclaim_every_s, and at restart_share every round, whenever the last one was: it restarts only when its
memory is still that high after a reclaim (or when it cannot read its memory again: the first reading stands). A
listener that stops answering restarts serve after probe_failures rounds all the same. A reclaim runs in a thread of its
own, which the round waits for at most reclaim_wait_s: one that never returns (its line in a log no one reads, say)
does not hold the watch, and no other starts beside it; with no thread to be had, there is no reclaim and the round
still makes its checks. A reclaim that fails is said in the log, and the round goes on. Each reclaim writes one line in
the log, with the memory before and after; the last one is in /api/health's memory, in its contract's shape. Without
glibc (another C library, or not Linux), the trim does nothing and the rest still runs. The restart and the stall are
test_liveness.py's. Every run uses a scratch CAKE_HOME.
"""
import contextlib
import gc
import io
import os
import sys
import threading
import time
import unittest
import weakref
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from api_client import Client, contract_problems  # noqa: E402
import cake_home  # noqa: E402
from agentcake import config, liveness, memory_reclaim, process_memory, server, web_device  # noqa: E402
from cake_server import START_TIMEOUT_S  # noqa: E402
from test_liveness import serving  # noqa: E402

MB = 1024 * 1024
LIMIT = 600 * MB
FAST = dict(liveness.settings(), check_s=0.05, probe_timeout_s=0.5, probe_failures=3, stop_wait_s=0.2, line_wait_s=0.2,
            reclaim_share=0.7, restart_share=0.8, reclaim_every_s=600, reclaim_wait_s=0.2)
PATIENT = dict(FAST, reclaim_wait_s=START_TIMEOUT_S)  # the real reclaim, however busy the machine: its reads in turn
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.{n}.0 "
      "Safari/537.36")


def share(part):
    return int(part * LIMIT)


class Readings:
    """A stand-in for the watch's memory: the given readings of its own memory in turn, the last one again and again,
    each with LIMIT. The watch reads it at the start of a round and again after a reclaim; a reclaim reads it before
    and after."""

    def __init__(self, *used):
        self.used, self.read = list(used), 0

    def __call__(self):
        found = self.used[min(self.read, len(self.used) - 1)]
        self.read += 1
        return found, LIMIT


def forget_last(test):
    memory_reclaim._last.clear()  # this process's last reclaim: none yet, whichever tests ran before
    test.addCleanup(memory_reclaim._last.clear)


class Round(unittest.TestCase):
    """One check at a time, with a stand-in memory, reclaim and clock, and a listener that answers."""

    def watch(self, memory, clock=None, answers=True, cfg=PATIENT):
        self.reclaims = []
        listener = mock.Mock(server_address=("127.0.0.1", 7000))
        return liveness.Watch([listener], probe=lambda addresses, timeout: answers, memory=memory, cfg=cfg,
                              clock=clock or (lambda: 0), reclaim=lambda: self.reclaims.append(True))

    def test_under_the_reclaim_share_nothing_is_freed(self):
        self.assertEqual(liveness.OK, self.watch(Readings(share(0.69))).round())
        self.assertEqual([], self.reclaims)

    def test_at_the_reclaim_share_memory_is_freed_once_an_interval(self):
        now = [0]
        watch = self.watch(Readings(share(0.72)), clock=lambda: now[0])
        self.assertEqual(liveness.OK, watch.round())
        self.assertEqual(1, len(self.reclaims))
        now[0] = FAST["reclaim_every_s"] - FAST["check_s"]
        self.assertEqual(liveness.OK, watch.round())
        self.assertEqual(1, len(self.reclaims), "not again within reclaim_every_s")
        now[0] = FAST["reclaim_every_s"]
        self.assertEqual(liveness.OK, watch.round())
        self.assertEqual(2, len(self.reclaims))

    def test_no_restart_when_a_reclaim_brings_memory_under(self):
        memory = Readings(share(0.85), share(0.6))
        self.assertEqual(liveness.OK, self.watch(memory).round())
        self.assertEqual((1, 2), (len(self.reclaims), memory.read))  # read again after the reclaim

    def test_a_restart_when_memory_is_still_over_after_a_reclaim(self):
        found = self.watch(Readings(share(0.85), share(0.84))).round()
        self.assertEqual(1, len(self.reclaims))
        self.assertEqual((liveness.RESTART, liveness.MEMORY), found[:2])
        self.assertEqual(share(0.84), found[2]["used_bytes"])  # the memory after the reclaim

    def test_at_the_restart_share_memory_is_freed_again_first_within_the_interval(self):
        now = [0]
        watch = self.watch(Readings(share(0.72), share(0.71), share(0.81)), clock=lambda: now[0])
        self.assertEqual(liveness.OK, watch.round())
        now[0] = FAST["check_s"]
        self.assertEqual((liveness.RESTART, liveness.MEMORY), watch.round()[:2])
        self.assertEqual(2, len(self.reclaims), "a reclaim before each restart for memory")

    def test_within_the_interval_one_that_brings_memory_under_the_restart_share_keeps_serve(self):
        now = [0]
        watch = self.watch(Readings(share(0.72), share(0.65), share(0.85), share(0.75)), clock=lambda: now[0])
        self.assertEqual(liveness.OK, watch.round())
        now[0] = FAST["check_s"]
        self.assertEqual(liveness.OK, watch.round())
        self.assertEqual(2, len(self.reclaims))

    def test_memory_unknown_is_never_freed(self):
        for memory in ((None, None), (share(0.9), None), (None, LIMIT)):
            self.assertEqual(liveness.OK, self.watch(lambda memory=memory: memory).round())
            self.assertEqual([], self.reclaims, memory)

    def test_memory_that_cannot_be_read_after_a_reclaim_leaves_the_first_reading(self):
        found = self.watch(Readings(share(0.85), None)).round()
        self.assertEqual((liveness.RESTART, liveness.MEMORY), found[:2])
        self.assertEqual(share(0.85), found[2]["used_bytes"])

    def test_a_reclaim_that_never_returns_does_not_hold_the_watch(self):
        released = threading.Event()  # what the reclaim waits for: its line in a log no one reads, say
        self.addCleanup(released.set)
        watch = self.watch(Readings(share(0.85)), cfg=FAST)
        watch.reclaim = lambda: (self.reclaims.append(True), released.wait())
        found = []
        checking = threading.Thread(target=lambda: found.extend([watch.round(), watch.round()]), daemon=True)
        checking.start()
        checking.join(2 * FAST["reclaim_wait_s"] + START_TIMEOUT_S)
        self.assertEqual(2, len(found), "a round waited for the reclaim")
        self.assertEqual([(liveness.RESTART, liveness.MEMORY)] * 2, [answer[:2] for answer in found])
        self.assertEqual(1, len(self.reclaims), "none starts beside one that still runs")

    def test_with_no_thread_to_be_had_the_round_still_makes_its_checks(self):
        for error in (RuntimeError("can't start new thread"), MemoryError()):
            class NoThread:
                def __init__(self, *args, **kwargs):
                    pass

                def start(self, error=error):
                    raise error
            with mock.patch.object(liveness.threading, "Thread", NoThread):
                found = self.watch(Readings(share(0.85))).round()
                self.assertEqual((liveness.RESTART, liveness.MEMORY), found[:2], error)
                self.assertEqual([], self.reclaims, error)
                now = [0]
                watch = self.watch(Readings(share(0.75)), clock=lambda: now[0], answers=False)
                found = [watch.round() for _ in range(FAST["probe_failures"])]
                self.assertEqual((liveness.RESTART, liveness.STALLED), found[-1][:2], error)
            self.assertEqual([], self.reclaims, error)

    def test_a_listener_that_stops_answering_restarts_serve_all_the_same(self):
        now = [0]
        watch = self.watch(Readings(share(0.75)), clock=lambda: now[0], answers=False)
        found = []
        for _ in range(FAST["probe_failures"]):
            found.append(watch.round())
            now[0] += FAST["check_s"] + FAST["probe_timeout_s"]
        self.assertEqual([liveness.MISSED] * (FAST["probe_failures"] - 1), found[:-1])
        self.assertEqual((liveness.RESTART, liveness.STALLED), found[-1][:2])
        self.assertEqual(1, len(self.reclaims))

    def failing(self, memory, now):
        self.reclaims = []
        # its thread fails on purpose, and Python's own hook says so in the log, as it does in serve's
        hook = mock.patch.object(threading, "excepthook", threading.__excepthook__)
        hook.start()
        self.addCleanup(hook.stop)

        def reclaim():
            self.reclaims.append(True)
            raise MemoryError()
        listener = mock.Mock(server_address=("127.0.0.1", 7000))
        return liveness.Watch([listener], probe=lambda addresses, timeout: True, memory=memory, cfg=PATIENT,
                              clock=lambda: now[0], reclaim=reclaim)

    def test_a_reclaim_that_fails_is_said_and_the_round_goes_on(self):
        with contextlib.redirect_stderr(io.StringIO()) as said:
            found = self.failing(Readings(share(0.85)), [0]).round()
        self.assertEqual((liveness.RESTART, liveness.MEMORY), found[:2])
        self.assertIn("MemoryError", said.getvalue())

    def test_a_reclaim_that_fails_waits_the_interval_too(self):
        now = [0]
        watch = self.failing(Readings(share(0.72)), now)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(liveness.OK, watch.round())
            now[0] = FAST["check_s"]
            self.assertEqual(liveness.OK, watch.round())
        self.assertEqual(1, len(self.reclaims))


class Said(unittest.TestCase):
    """The watch's own reclaim (memory_reclaim.reclaim on the watch's memory) and its line in the log."""

    def setUp(self):
        forget_last(self)

    def round(self, memory, cfg=PATIENT):
        listener = mock.Mock(server_address=("127.0.0.1", 7000))
        watch = liveness.Watch([listener], probe=lambda addresses, timeout: True, memory=memory, cfg=cfg)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            found = watch.round()
        return found, said.getvalue()

    def test_each_reclaim_writes_one_line_with_the_memory_before_and_after(self):
        found, said = self.round(Readings(share(0.72), share(0.72), share(0.6)))
        self.assertEqual(liveness.OK, found)
        self.assertIn("used 432 MB of the 600 MB it may use", said)
        self.assertIn("now uses 360 MB", said)
        self.assertEqual(1, len(said.strip().splitlines()))
        self.assertEqual(share(0.6), memory_reclaim.last()["after_bytes"])

    def test_a_reclaim_whose_memory_cannot_be_read_writes_no_line(self):
        found, said = self.round(Readings(share(0.72), share(0.72), None))
        self.assertEqual(liveness.OK, found)  # memory unknown after it: left alone
        self.assertEqual("", said)
        self.assertIsNone(memory_reclaim.last())

    def test_a_line_that_never_returns_does_not_hold_the_watch(self):
        written = threading.Event()  # a log no one reads: the write waits for ever
        self.addCleanup(written.set)
        found = []
        with mock.patch.object(liveness, "_say", side_effect=lambda line: written.wait()):
            checking = threading.Thread(target=lambda: found.append(
                self.round(Readings(share(0.85), share(0.85), share(0.84)), FAST)[0]), daemon=True)
            checking.start()
            checking.join(FAST["reclaim_wait_s"] + START_TIMEOUT_S)
        self.assertEqual(1, len(found), "the round waited for its line")
        self.assertEqual((liveness.RESTART, liveness.MEMORY), found[0][:2])
        self.assertEqual(share(0.84), memory_reclaim.last()["after_bytes"])  # kept, said or not


class Reclaim(unittest.TestCase):
    """memory_reclaim.reclaim(): what it frees, and its record."""

    def setUp(self):
        cake_home.scratch(self.addCleanup)
        forget_last(self)

    def test_it_forgets_the_user_agents_kept_and_collects_garbage(self):
        for n in range(3):
            web_device.describe(UA.format(n=n))
        self.assertGreater(web_device._kept.cache_info().currsize, 0)

        class Node:
            pass
        cycle = Node()
        cycle.other = Node()
        cycle.other.other = cycle  # garbage only a collection frees
        gone = weakref.ref(cycle)
        del cycle
        gc.disable()  # no collection but the reclaim's
        self.addCleanup(gc.enable)
        memory_reclaim.reclaim(Readings(share(0.72), share(0.6)))
        self.assertEqual(0, web_device._kept.cache_info().currsize)
        self.assertIsNone(gone())

    def test_its_record(self):
        record = memory_reclaim.reclaim(Readings(share(0.72), share(0.6)))
        self.assertEqual((share(0.72), share(0.6), LIMIT), (record["before_bytes"], record["after_bytes"],
                                                            record["limit_bytes"]))
        self.assertLessEqual(abs(record["at_ms"] - liveness.now_ms()), START_TIMEOUT_S * 1000)
        self.assertGreaterEqual(record["took_ms"], 0)
        self.assertIs(record, memory_reclaim.last())

    def test_memory_that_cannot_be_read_leaves_no_record(self):
        for used in ((None, share(0.6)), (share(0.72), None)):
            self.assertIsNone(memory_reclaim.reclaim(Readings(*used)))
        self.assertIsNone(memory_reclaim.last())

    def test_the_last_reclaim_is_in_health_in_the_contracts_shape(self):
        config.save_user(site_key="ck_reclaim", disk_min_free_mb=0)
        self.assertIsNone(Client().get("/api/health").body["memory"]["reclaim"])
        memory_reclaim.reclaim(Readings(share(0.72), share(0.6)))
        memory_reclaim.reclaim(Readings(share(0.74), share(0.61)))
        body = Client().get("/api/health").body
        self.assertEqual([], contract_problems(body, "health"))
        self.assertEqual(share(0.61), body["memory"]["reclaim"]["after_bytes"])  # the last one only

    def test_without_glibc_the_trim_does_nothing_and_the_rest_still_runs(self):
        class OtherLibc:  # musl and other C libraries: no malloc_trim
            pass
        with mock.patch.object(process_memory, "_linux", return_value=True), \
                mock.patch.object(process_memory, "_libc", return_value=OtherLibc()):
            self.assertIsNone(process_memory.trim())
            web_device.describe(UA.format(n=7))
            record = memory_reclaim.reclaim(Readings(share(0.72), share(0.7)))
        self.assertEqual(0, web_device._kept.cache_info().currsize)
        self.assertEqual(share(0.7), record["after_bytes"])

    def test_off_linux_the_trim_does_nothing(self):
        with mock.patch.object(process_memory, "_linux", return_value=False), \
                mock.patch.object(process_memory, "_libc", side_effect=AssertionError("no C library is asked")):
            self.assertIsNone(process_memory.trim())

    @unittest.skipUnless(sys.platform.startswith("linux"), "malloc_trim is glibc's, on Linux")
    def test_with_glibc_the_trim_gives_back_what_malloc_holds_free(self):
        import platform
        if platform.libc_ver()[0] != "glibc":
            self.skipTest("another C library: test_without_glibc_the_trim_does_nothing_and_the_rest_still_runs")
        blocks = [bytearray(64 * 1024) for _ in range(256)]  # 16 MiB in blocks under glibc's mmap threshold
        del blocks[::2]  # 8 MiB of them freed, between blocks still in use: malloc keeps them in its heap
        self.assertTrue(process_memory.trim())  # it found whole free pages to give back


class Loop(unittest.TestCase):
    """The watch's loop with a real listener and its own reclaim: one that frees enough keeps serve running, one that
    does not ends it, both in the log."""

    def setUp(self):
        cake_home.scratch(self.addCleanup)
        self.addCleanup(liveness._restarted.clear)
        forget_last(self)
        patches = [mock.patch.object(liveness, "settings", return_value=FAST),
                   mock.patch.object(liveness, "_end_after"), mock.patch.object(liveness.sd_notify, "notify")]
        self.notify = [patch.start() for patch in patches][2]
        for patch in patches:
            self.addCleanup(patch.stop)

    def run_loop(self, memory, until):
        """The loop until until() or its end, with the watch's own reclaim; its lines in the log."""
        listener = serving(self, server.LocalHandler)
        stop, log = threading.Event(), io.StringIO()
        watch = liveness.Watch([listener], memory=memory, cfg=PATIENT)
        thread = threading.Thread(target=liveness._loop, args=(watch, [listener], stop, None), daemon=True)
        with contextlib.redirect_stderr(log):
            thread.start()
            deadline = time.monotonic() + START_TIMEOUT_S
            while not until() and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(FAST["check_s"])
            stop.set()
            thread.join(START_TIMEOUT_S)
        self.assertFalse(thread.is_alive())
        return log.getvalue()

    def test_a_reclaim_that_frees_enough_keeps_serve_running(self):
        said = self.run_loop(Readings(share(0.85), share(0.85), share(0.6)),
                             until=lambda: self.notify.call_count >= 3)
        self.assertIsNone(liveness.restart_status())
        self.assertEqual({"WATCHDOG=1"}, {call.args[0] for call in self.notify.call_args_list})
        self.assertIn("used 510 MB of the 600 MB it may use", said)
        self.assertEqual(share(0.6), liveness.status()["reclaim"]["after_bytes"])

    def test_one_that_does_not_ends_serve_after_saying_both(self):
        said = self.run_loop(Readings(share(0.85), share(0.85), share(0.84)),
                             until=lambda: liveness.restart_status() is not None)
        self.assertEqual(FAST["exit_status"], liveness.restart_status())
        self.assertLess(said.index("now uses 504 MB"), said.index("uses 504 MB of memory, near the 600 MB"))
        self.assertEqual(share(0.84), liveness.restarts()[-1]["used_bytes"])


if __name__ == "__main__":
    unittest.main()

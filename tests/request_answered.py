"""A round run while another thread answers a GET (store.serving()), for the tests of the rounds that give way to the
pages between two sessions (visit_time.refresh, visit_intent.refresh): until the request ends, or the round's deadline
(past_a_request), never within a request of its own, without telling a request a loop's turn waits for it (told), and
without working out again a session that request kept meanwhile (kept_meanwhile)."""
import threading
import time
import unittest
from unittest import mock

from agentcake import store

WAIT_S = 10  # a test's longest wait for a thread: a failure, not a hang
WHILE_S = 0.3  # how long the request goes on once the round waits for it, or has read a session


def while_answered(test: unittest.TestCase, module, round_):
    """(sessions module._read read while the request was being answered, what round_() returned once it had ended)."""
    begun, end, waits, done = threading.Event(), threading.Event(), threading.Event(), []
    after_waiting = store.LOCK.after_waiting

    def request():
        with store.serving():
            begun.set()
            end.wait(WAIT_S)

    def waiting(*args, **kwargs):  # the round waits for the requests being answered now (store.Lock.after_waiting)
        waits.set()
        return after_waiting(*args, **kwargs)

    page = threading.Thread(target=request, daemon=True)
    page.start()
    test.assertTrue(begun.wait(WAIT_S))
    with mock.patch.object(module, "_read", wraps=module._read) as read, \
            mock.patch.object(store.LOCK, "after_waiting", waiting):
        worker = threading.Thread(target=lambda: done.append(round_()), daemon=True)
        worker.start()
        deadline = time.monotonic() + WAIT_S
        while not (waits.is_set() or read.call_count) and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(WHILE_S)
        meanwhile = read.call_count
        end.set()
        page.join(WAIT_S)
        worker.join(WAIT_S)
    test.assertFalse(worker.is_alive(), "the round goes on once the request has ended")
    return meanwhile, done[0]



class Held:
    """A request being answered on a thread of its own (store.serving()) until end() or the test's end: during() once
    a round (a thread passed to watch) waits for the requests being answered (store.Lock.after_waiting)."""

    def __init__(self, test: unittest.TestCase, during=lambda: None):
        self.during, self.rounds = during, []
        self.begun, self.waits, self.ended = threading.Event(), threading.Event(), threading.Event()
        wait_for = store.LOCK._changed.wait_for

        def watched(predicate, timeout=None):  # a round's wait, once it has asked
            if threading.current_thread() in self.rounds:
                self.waits.set()
            return wait_for(predicate, timeout)

        self.page = threading.Thread(target=self.request, daemon=True)
        test.addCleanup(self.end)
        patch = mock.patch.object(store.LOCK._changed, "wait_for", watched)
        patch.start()
        test.addCleanup(patch.stop)
        self.page.start()
        test.assertTrue(self.begun.wait(WAIT_S))

    def request(self):
        with store.serving():
            self.begun.set()
            while not self.ended.is_set():
                if self.waits.wait(0.01):
                    self.during()
                    break
            self.ended.wait(WAIT_S)

    def watch(self, thread):
        self.rounds.append(thread)

    def end(self):
        self.ended.set()
        self.page.join(WAIT_S)


def run(round_, within_a_request=False):
    """A thread that runs round_() (within serving() of its own if within_a_request) and keeps what it returned
    (.done), not started."""
    done = []

    def target():
        if within_a_request:
            with store.serving():
                done.append(round_())
        else:
            done.append(round_())

    worker = threading.Thread(target=target, daemon=True)
    worker.done = done
    return worker


def past_a_request(test: unittest.TestCase, module, round_, reads, within_a_request=False):
    """(sessions module._read read while another request was being answered, what round_() returned once it had
    ended): round_ runs on a thread of its own (within a request of its own if within_a_request), and the request goes
    on until it has read as many as reads, or WAIT_S has passed. Its write may wait for the request (store.in_turn)."""
    held = Held(test)
    with mock.patch.object(module, "_read", wraps=module._read) as read:
        worker = run(round_, within_a_request)
        held.watch(worker)
        worker.start()
        deadline = time.monotonic() + WAIT_S
        while read.call_count < reads and time.monotonic() < deadline:
            time.sleep(0.01)
        test.assertTrue(held.page.is_alive(), "the request is still being answered")
        meanwhile = read.call_count
        held.end()
        worker.join(WAIT_S)
    test.assertFalse(worker.is_alive(), "the round ends once the request has")
    return meanwhile, worker.done[0]


def told(test: unittest.TestCase, round_):
    """What store.loop_in_turn() tells a request the round waits for, while a loop's item holds store.LOCK in its turn
    (store.in_turn), and what round_() returned once both had ended."""
    item, end_item, said = threading.Event(), threading.Event(), []
    loop = threading.Thread(target=lambda: store.in_turn(lambda con: (item.set(), end_item.wait(WAIT_S))),
                            daemon=True)
    test.addCleanup(loop.join, WAIT_S)
    test.addCleanup(end_item.set)
    loop.start()
    test.assertTrue(item.wait(WAIT_S), "the loop's item holds the lock")
    held = Held(test, lambda: (said.append(store.loop_in_turn()), held.ended.set()))
    worker = run(round_)
    held.watch(worker)
    worker.start()
    held.page.join(WAIT_S)  # it has said and ended, or waited in vain
    end_item.set()
    worker.join(WAIT_S)
    test.assertFalse(worker.is_alive(), "the round goes on once the request and the loop's item have ended")
    return said, worker.done[0]


def kept_meanwhile(test: unittest.TestCase, round_, keep):
    """What round_() returned, run while a request is being answered that keeps what a page keeps (keep()) once the
    round waits for it, then ends."""
    held = Held(test, lambda: (keep(), held.ended.set()))
    worker = run(round_)
    held.watch(worker)
    worker.start()
    worker.join(WAIT_S)
    test.assertFalse(worker.is_alive(), "the round goes on once the request has ended")
    test.assertTrue(held.ended.is_set(), "the request kept it while the round waited")
    return worker.done[0]

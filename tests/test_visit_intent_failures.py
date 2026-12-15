"""A session whose likely intent a round could not read (agentcake/visit_intent.py): for want of this computer's
memory or files, it is read again after failure_wait's wait, longer each time in a row, its first failure alone logged;
one whose own data fails (a verdict detail that is no text) waits for that data to change and is logged, also after a
failure of this computer's.

    python3 -I -m unittest discover -s tests -p test_visit_intent_failures.py -v      (from the AgentCake folder)

failure_wait.clock is moved by hand: nothing sleeps.
"""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_remembered_failures import LOGGED, WAIT, Clock, too_many_open_files, waits  # noqa: E402
from test_visit_intent import FIRST, S, T0, IntentCase, click  # noqa: E402
from agentcake import visit_intent  # noqa: E402


class TheLikelyIntent(IntentCase):
    def setUp(self):
        super().setUp()
        self.clock = Clock(self)
        self.shop_visit()

    def refresh(self):
        return visit_intent.refresh(time.monotonic() + 60)

    def test_a_session_a_round_could_not_read_for_want_of_files_is_read_again_after_a_wait(self):
        with mock.patch.object(visit_intent, "facts", side_effect=too_many_open_files), LOGGED:
            self.assertEqual(self.refresh(), 1)
        self.assertIsNone(self.kept())
        self.clock.move(WAIT["first_s"] - 1)
        self.assertEqual(self.refresh(), 0, "not before the wait is over")
        self.clock.move(1)
        self.assertEqual(self.refresh(), 1, "read again once it is over")
        self.assertEqual(self.kept(), "shopping")

    def test_while_it_keeps_failing_each_wait_is_longer_and_the_log_tells_it_once(self):
        with mock.patch.object(visit_intent, "facts", side_effect=MemoryError()), LOGGED as logged:
            self.assertEqual(self.refresh(), 1)
            for wait in waits(4):
                self.clock.move(wait - 1)
                self.assertEqual(self.refresh(), 0, f"not before {wait} s")
                self.clock.move(1)
                self.assertEqual(self.refresh(), 1, f"again after {wait} s")
        self.assertEqual(logged.call_count, 1, "a failure that repeats is written to the log once")

    def test_a_failure_of_its_data_after_one_of_this_computers_is_logged(self):
        with mock.patch.object(visit_intent, "facts", side_effect=MemoryError()), LOGGED as logged:
            self.assertEqual(self.refresh(), 1)
        self.clock.move(WAIT["first_s"])
        with mock.patch.object(visit_intent, "facts", side_effect=ValueError("no text")), LOGGED as logged:
            self.assertEqual(self.refresh(), 1)
            self.clock.move(WAIT["most_s"] * 12)
            self.assertEqual(self.refresh(), 0, "then it waits for its data to change")
        self.assertEqual(logged.call_count, 1, "a failure of another kind is logged")

    def test_one_whose_own_data_fails_waits_until_it_changes(self):
        with mock.patch.object(visit_intent, "facts", side_effect=ValueError("a verdict detail that is no text")), \
                LOGGED:
            self.assertEqual(self.refresh(), 1)
            self.clock.move(WAIT["most_s"] * 12)
            self.assertEqual(self.refresh(), 0, "the same data fails the same way")
            self.view(FIRST, 3, T0 + 5 * S, "/checkout", [click(T0 + 6 * S)])  # the session changes: a new revision
            self.assertEqual(self.refresh(), 1, "read again once its data changed")


if __name__ == "__main__":
    unittest.main()

"""agentcake/visit_intent.py and schema.sql: what a judgement makes stale of a visit's likely intent.

    python3 -I -m unittest discover -s tests -p test_visit_intent_judged.py -v      (from the AgentCake folder)

A tab session judged into another verdict makes the intent stale: each column of the verdict judging._write writes,
changed alone, does (read from a real judgement's statement, so a column it writes later is held to this too), but the
moment it judged and the judge's version. A tab judged again into the same verdict, by the same judge or another one
(after an upgrade that changed the judge every session is judged again), leaves the intent kept, with its revision,
and it is not computed again. The other writes that make it stale: test_visit_intent_changes.py.
"""
import os
import re
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_api_tabs import FIRST, T0, VISIT  # noqa: E402
from test_judging import S  # noqa: E402
from test_visit_intent_changes import ChangesCase  # noqa: E402
from agentcake import intent, judging, visit_intent  # noqa: E402


def verdict_columns(con):
    """The columns of the sessions row a judgement of FIRST writes, as each UPDATE sessions statement of it names them
    (the trace has each with its values written in: their text is no part of what is read). Rolled back."""
    statements = []
    con.set_trace_callback(statements.append)
    try:
        judging.rejudge(con, FIRST, T0 + 600 * S)
    finally:
        con.set_trace_callback(None)
    con.rollback()
    columns = set()
    for sql in statements:
        sql = re.sub(r"'(?:[^']|'')*'", "?", sql)  # each text written: '' is a ' within one
        if re.match(r"\s*UPDATE\s+sessions\s+SET\s", sql, re.IGNORECASE):
            assignments = re.split(r"\sWHERE\s", re.split(r"\sSET\s", sql, maxsplit=1, flags=re.IGNORECASE)[1],
                                   maxsplit=1, flags=re.IGNORECASE)[0]
            columns |= {re.match(r"\s*(\w+)\s*=", part).group(1) for part in top_level(assignments)}
    return sorted(columns)


def top_level(assignments):
    """The parts of a SET clause between the commas outside parentheses (a value may be a call of several)."""
    parts, depth, start = [], 0, 0
    for at, char in enumerate(assignments):
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char == "," and not depth:
            parts.append(assignments[start:at])
            start = at + 1
    return parts + [assignments[start:]]


class AJudgementIntoAnotherVerdict(ChangesCase):
    def test_each_part_of_a_tabs_verdict_it_writes_makes_it_stale(self):
        """Every column of the sessions row judging._write writes but the moment it judged and the judge's version
        (read from a real judgement's statement, so a column it writes later is held to this too), each changed
        alone, as another judge's verdict may change it."""
        self.home_visit()
        written = self.verdict_columns()
        self.assertIn("verdict_detail", written)
        for column in sorted(set(written) - {"judged_ms", "model_version"}):
            with self.subTest(column):
                self.detail()
                self.assertIsNotNone(self.kept_row()[2], "kept")
                (was,) = self.con.execute(f"SELECT {column} FROM sessions WHERE id=?", (FIRST,)).fetchone()
                self.con.execute(f"UPDATE sessions SET {column} = COALESCE({column}, 0) || 'x' WHERE id=?", (FIRST,))
                self.con.commit()
                self.assertIsNone(self.kept_row()[2], "stale")
                self.con.execute(f"UPDATE sessions SET {column} = ? WHERE id=?", (was, FIRST))  # for the next one
                self.con.commit()

    def verdict_columns(self):
        """The columns of the sessions row a judgement of FIRST writes, as each of its UPDATE statements names them."""
        return verdict_columns(self.con)


class AJudgementThatChangesNothingItRestsOn(ChangesCase):
    """A tab judged again into the same verdict, by the same judge or another one (after an upgrade that changed the
    judge every session is judged again): its sessions row gets a new judged_ms and model_version and nothing else of
    what the intent reads, so the intent kept stays kept, with its revision, and is not computed again."""

    def test_a_tab_judged_again_into_the_same_verdict_keeps_it(self):
        self.home_visit()
        judging.rejudge(self.con, FIRST, T0 + 600 * S)
        self.con.commit()
        self.detail()
        kept = self.kept_row(), self.revision()
        self.assertIsNotNone(kept[0][2], "kept")
        judging.rejudge(self.con, FIRST, T0 + 1200 * S)
        self.con.commit()
        self.assertEqual((self.kept_row(), self.revision()), kept)
        with mock.patch.object(intent, "decide", side_effect=AssertionError("computed again")):
            self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 0)
            self.detail()

    def test_a_later_judge_that_gives_the_same_verdict_keeps_it(self):
        """Its statement writes every column of the verdict, as judging._write does, each one as it was: the triggers
        on them run, and find nothing changed."""
        self.home_visit()
        self.detail()
        kept = self.kept_row(), self.revision()
        same = ", ".join(f"{column} = {column}" for column in verdict_columns(self.con)
                         if column not in ("judged_ms", "model_version"))
        self.assertIn("verdict_class = verdict_class", same)
        self.con.execute(f"UPDATE sessions SET {same}, judged_ms = judged_ms + 1000, model_version = 'a later judge' "
                         "WHERE id=?", (FIRST,))
        self.con.commit()
        self.assertEqual((self.kept_row(), self.revision()), kept)

    def revision(self):
        return self.con.execute("SELECT intent_rev FROM visits WHERE id=?", (VISIT,)).fetchone()[0]


if __name__ == "__main__":
    unittest.main()

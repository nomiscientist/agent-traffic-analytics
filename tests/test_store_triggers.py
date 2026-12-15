"""Opening a database an older AgentCake set up: agentcake/store.py's db() runs schema.sql again, and each trigger
that changed since is made anew.

    python3 -I -m unittest discover -s tests -p test_store_triggers.py -v      (from the AgentCake folder)

CREATE TRIGGER IF NOT EXISTS leaves a trigger of the same name as an older cake made it, so schema.sql drops each one
that changed before it creates it, and drops each one it no longer has: a database 0.6.7's candidates set up (a tab's
judged_ms alone made its visit's likely intent and active time stale, and every new intent revision the time) ends up
with the triggers and views of a new database, word for word. The columns, tables and indexes: test_store.py.

The set-up is one transaction: another connection sees the database as it was at every statement of it (between a
changed trigger's drop and its creation an upload's intent_upload had no intent_mark to write through, and a tab's new
verdict marked nothing), and a set-up cut short leaves the database as it was, to be set up when it is next opened.
Another set-up, or a writer, that changes the tables between this one's reading them and its transaction makes it
read them again: it never adds a column twice.
"""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
import cake_home  # noqa: E402
from agentcake import paths, store  # noqa: E402  (needs the path above)
from test_store import change_file, layout  # noqa: E402

# The visits triggers 0.6.7's candidates set a database up with, which this cake makes anew: a tab's judged_ms alone,
# and a new merged verdict, made the intent and the time stale, every new intent revision the time (time_visit_changed);
# no time_rev, no intent_only_changed
CANDIDATE_067 = (
    "DROP TRIGGER intent_mark", "DROP TRIGGER intent_only_mark", "DROP TRIGGER intent_visit_merged",
    "DROP TRIGGER intent_tab_changed", "DROP TRIGGER intent_tab_judged", "DROP VIEW intent_only_changed",
    "ALTER TABLE visits DROP COLUMN time_rev",
    """CREATE TRIGGER IF NOT EXISTS intent_mark INSTEAD OF INSERT ON intent_changed WHEN NEW.visit_id IS NOT NULL BEGIN
    UPDATE intent_revision SET value = value + 1;
    UPDATE visits SET intent_basis = NULL, intent_rev = (SELECT value FROM intent_revision) WHERE id = NEW.visit_id;
    END""",
    """CREATE TRIGGER IF NOT EXISTS intent_visit_merged AFTER UPDATE OF verdict_class ON visits
    WHEN OLD.verdict_class IS NOT NEW.verdict_class BEGIN INSERT INTO intent_changed VALUES (NEW.id); END""",
    """CREATE TRIGGER IF NOT EXISTS intent_tab_changed AFTER UPDATE OF judged_ms, verdict_class, origin, url,
    replay_freed_ms ON sessions WHEN OLD.judged_ms IS NOT NEW.judged_ms OR OLD.verdict_class IS NOT NEW.verdict_class
    OR OLD.origin IS NOT NEW.origin OR OLD.url IS NOT NEW.url OR OLD.replay_freed_ms IS NOT NEW.replay_freed_ms BEGIN
    INSERT INTO intent_changed SELECT visit_id FROM session_web WHERE session_id = NEW.id; END""",
    """CREATE TRIGGER IF NOT EXISTS time_visit_changed AFTER UPDATE OF intent_rev ON visits
    WHEN OLD.intent_rev IS NOT NEW.intent_rev AND NEW.time_basis IS NOT NULL BEGIN
    UPDATE visits SET time_basis = NULL WHERE id = NEW.id; END""")


def definitions(con):
    """Every trigger and view of the database as SQLite keeps it (its CREATE statement)."""
    return sorted(con.execute("SELECT type, name, sql FROM sqlite_master WHERE type IN ('trigger', 'view')"))


class ChangedTriggers(unittest.TestCase):
    def setUp(self):
        cake_home.scratch(self.addCleanup)

    def upgraded(self):
        """db() on the database as it is now (an older cake's), then its layout; it is marked as set up."""
        con = store.db()
        self.addCleanup(con.close)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], store.SCHEMA_VERSION)
        return layout(con)

    def new_layout(self):
        return self.in_a_new_database(layout)

    def test_a_database_a_067_candidate_set_up_gets_the_triggers_that_changed(self):
        """CREATE TRIGGER IF NOT EXISTS leaves a trigger of the same name as it was: each one that changed is made anew,
        and one this cake no longer has is dropped, so every trigger and view reads as a new database's."""
        before = {table: tuple(column for column in added if column[0] != "time_rev")
                  for table, added in store.ADDED_COLUMNS.items()}
        version = store.schema_version(store.SCHEMA, before)
        self.assertNotEqual(version, store.SCHEMA_VERSION)
        store.db().close()
        change_file(*CANDIDATE_067, f"PRAGMA user_version = {version}")
        self.assertIn(("trigger", "time_visit_changed"), self.layout_now()[1], "as a candidate set it up")
        upgraded = self.upgraded()
        self.assertEqual(upgraded, self.new_layout())
        self.assertIn("time_rev", upgraded[0]["visits"])
        con = store.db()
        try:
            self.assertEqual(definitions(con), self.in_a_new_database(definitions))
        finally:
            con.close()

    def test_another_connection_sees_the_database_as_it_was_until_the_set_up_is_done(self):
        """Read by another connection as each statement of the set-up starts (the COMMIT last), the database is the
        candidate's: its columns, indexes, triggers and views, word for word, and its version."""
        candidate = self.candidate()
        seen, failed = [], []

        def look(statement):
            try:
                seen.append((statement.split("\n")[0][:60], self.now()))
            except Exception as error:  # an error in a trace callback is not raised to the set-up: kept for the test
                failed.append(repr(error))

        con = sqlite3.connect(paths.db_file())
        self.addCleanup(con.close)
        con.set_trace_callback(look)
        store._set_up(con)
        con.set_trace_callback(None)
        self.assertEqual(failed, [])
        self.assertGreater(len(seen), 50, "a statement of every trigger, table and index")
        for statement, found in seen:
            self.assertEqual(found, candidate, f"as {statement!r} starts")
        self.assertEqual(self.now(), self.in_a_new_database(self.read), "set up")

    def test_a_set_up_cut_short_leaves_the_database_as_it_was(self):
        """A statement of schema.sql that fails, the last one: the opening raises and the database is the candidate's,
        neither a column added nor a trigger changed, at its version, so the next opening sets it up."""
        candidate = self.candidate()
        with mock.patch.object(store, "SCHEMA", store.SCHEMA + "\nINSERT INTO no_such_table VALUES (1);\n"):
            with self.assertRaises(sqlite3.OperationalError):
                store.db()
        self.assertEqual(self.now(), candidate)
        self.upgraded()
        self.assertEqual(self.now(), self.in_a_new_database(self.read))

    def test_a_set_up_finished_by_another_connection_after_this_one_read_the_tables_is_not_done_again(self):
        """Another set-up of this version commits after this one read the columns and before its transaction (a
        process that locks.owner does not keep out): the column it would add is there, and the set-up stands."""
        self.candidate()
        self.assertTrue(self.raced(lambda other: store._set_up(other)))
        self.assertEqual(self.now(), self.in_a_new_database(self.read))

    def test_a_set_up_reads_the_tables_again_when_another_writer_changed_them_meanwhile(self):
        """Another writer adds the column this set-up would add, after it read the columns: it reads them again (the
        version is not yet this one's), and the database is set up as a new one is."""
        self.candidate()
        (typ,) = (typ for column, typ in store.ADDED_COLUMNS["visits"] if column == "time_rev")
        self.assertTrue(self.raced(lambda other: other.execute(f"ALTER TABLE visits ADD COLUMN time_rev {typ}")))
        self.assertEqual(self.now(), self.in_a_new_database(self.read))

    def test_a_set_up_that_fails_leaves_no_transaction_open(self):
        """Its connection is left as it was before the set-up: a retry, or the caller, begins a transaction anew."""
        self.candidate()
        con = sqlite3.connect(paths.db_file())
        self.addCleanup(con.close)
        with mock.patch.object(store, "SCHEMA", store.SCHEMA + "\nINSERT INTO no_such_table VALUES (1);\n"):
            with self.assertRaises(sqlite3.OperationalError):
                store._set_up_once(con, 5)
        self.assertFalse(con.in_transaction)

    def raced(self, meanwhile):
        """store._set_up_once on a connection whose first script (the set-up's transaction) begins only after
        meanwhile(another connection) has committed: whether it ended set up."""
        path, done = paths.db_file(), []

        class Raced(sqlite3.Connection):
            def executescript(self, script):
                if not done:
                    done.append(True)
                    other = sqlite3.connect(path)
                    try:
                        meanwhile(other)
                        other.commit()
                    finally:
                        other.close()
                return super().executescript(script)

        con = sqlite3.connect(path, factory=Raced)
        self.addCleanup(con.close)
        store._set_up_once(con, 5)
        self.assertEqual(done, [True])
        return store._is_set_up(con)

    def candidate(self):
        """The database as a 0.6.7 candidate set it up (CANDIDATE_067), read (read)."""
        before = {table: tuple(column for column in added if column[0] != "time_rev")
                  for table, added in store.ADDED_COLUMNS.items()}
        store.db().close()
        change_file(*CANDIDATE_067, f"PRAGMA user_version = {store.schema_version(store.SCHEMA, before)}")
        return self.now()

    @staticmethod
    def read(con):
        """The columns, tables, indexes, triggers and views of a database, word for word, and its version."""
        return layout(con), definitions(con), con.execute("PRAGMA user_version").fetchone()[0]

    def now(self):
        """read() of the database file, by a connection of its own."""
        con = sqlite3.connect(paths.db_file())
        try:
            return self.read(con)
        finally:
            con.close()

    def layout_now(self):
        con = sqlite3.connect(paths.db_file())
        try:
            return layout(con)
        finally:
            con.close()

    def in_a_new_database(self, read):
        """read(con) of a database set up anew, in a CAKE_HOME of its own."""
        folder = tempfile.mkdtemp(prefix="cake-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        with mock.patch.dict(os.environ, {"CAKE_HOME": folder}):
            con = store.db()
            try:
                return read(con)
            finally:
                con.close()


if __name__ == "__main__":
    unittest.main()

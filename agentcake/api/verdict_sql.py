"""A session's verdict as SQL that SQLite works out itself: the rule of api/visits.py's verdict_of, from the same
mapping (data/api.json's verdicts), for a class and a cake 0.3.4 verdict in two columns. The pages' queries use it, not
a function of Python's that SQLite calls on each row: each such call takes Python's lock (the GIL) and gives it back,
and two answers asked at once, as the dashboard asks two, then hand it to each other thousands of times (30 days of
1,113 sessions: 58,000 calls), much of a small server's CPU spent on that alone.

    verdict_sql(class, old)            SQL: the verdict verdict_of gives for the values of those two columns
    tab_verdict_sql(alias)             SQL: the tab session `alias`'s own, of its class and its cake 0.3.4 verdict
"""
from agentcake.api.answers import numbers


def verdict_sql(verdict_class, old_verdict):
    """SQL: the verdict verdict_of gives for the values of the columns verdict_class and old_verdict: the class's when
    there is a class by Python's truth (not NULL, no empty text or bytes, not 0; a text measured in bytes, as SQLite's
    length() stops at a NUL), NULL for a class the mapping lacks (a prefetch); else the cake 0.3.4 verdict's, unsure's
    for one the mapping lacks."""
    verdicts = numbers()["verdicts"]

    def text(value):
        return "'" + value.replace("'", "''") + "'"

    def mapped(column, otherwise):
        whens = " ".join(f"WHEN {text(key)} THEN {text(value)}" for key, value in verdicts.items())
        return f"CASE {column} {whens} ELSE {otherwise} END"
    no_class = (f"{verdict_class} IS NULL OR length(CAST({verdict_class} AS BLOB)) = 0 OR "
                f"(typeof({verdict_class}) IN ('integer', 'real') AND {verdict_class} = 0)")
    return (f"(CASE WHEN {no_class} THEN {mapped(old_verdict, text(verdicts['unsure']))} "
            f"ELSE {mapped(verdict_class, 'NULL')} END)")


def tab_verdict_sql(alias):
    """SQL: the tab session `alias`'s own verdict, of its class and its cake 0.3.4 verdict."""
    return verdict_sql(f"{alias}.verdict_class", f"{alias}.verdict")

"""What the judge reads of a session: every record, each once (agentcake/evidence.py and visit_batches.py).

    python3 -I -m unittest discover -s tests -p test_evidence_reading.py -v      (from the AgentCake folder)

Of each stream of a session (raw input, rrweb replay, signals) the judge reads every record: a person who takes over
from an agent late in a long visit is seen, however many records came before. Each raw record is decoded once: the
environment and the behaviour layer read the one record, with the page view it was stored under, and the field names
and texts its records repeat are one string each. Of the replay, the environment reads only the viewport's sizes, and
the judge keeps only those of it; of a replay recorded without raw input (cake 0.3.x), the behaviour layer and the
active time read only the meta events and the visitor's input, and the judge keeps only what they read of those (a
typed text as its length). What they make of it is equal, record for record and in the same order, to what they made
of the whole: a long visit takes less memory, with the same verdict.
"""
import http.client
import json
import os
import sys
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS))
sys.path.insert(0, TESTS)
import cake_home  # noqa: E402
from test_judging import SID as JUDGED, T0 as JUDGED_T0, JudgingCase, visit_batch  # noqa: E402
from test_model import hand_clicks, jump_clicks  # noqa: E402
from agentcake import (activity, collect, config, evidence, judging, session_replay, store, streams,  # noqa: E402
                       visit_batches)
from agentcake.detect import behavior, env_signals, rrweb_events, verdict  # noqa: E402
from agentcake.evaluation import evidence as evaluation_evidence  # noqa: E402
from agentcake.responses import Request  # noqa: E402

KEY = "ck_evidence_reading"
SID = "b" * 32
T0 = 1794518371300
PAGES = ("p" * 32, "q" * 32)  # two tabs of one visit, their records at the same moments
UPLOADS, PER_UPLOAD = 15, 10  # of each page view, 150 records of each stream
META = {"type": 4, "data": {"href": "https://shop.example/", "width": 1280, "height": 800}}
CUT_AT = 100  # 0.6.7's first try read only a stream's first records (verdict.json's stream_records, 50,000)
HOUR_MS = 3_600_000


def setUpModule():
    cake_home.scratch(unittest.addModuleCleanup)  # the lists in use are read from the data folder


def resize(width):
    return {"type": 3, "data": {"source": 4, "width": width, "height": 800}}


def upload(pv, seq):
    """One upload of PER_UPLOAD records of each stream: mouse moves, as rrweb and raw input, and probes records; the
    first opens the page (its meta event and page record), the 3rd resizes the window of the first page view and
    the 10th that of the second. One raw record names a page of its own (pg), one has a position cake.js never sends."""
    t = T0 + seq * 1000
    events = [{"type": 3, "data": {"source": 1, "positions": [{"x": i, "y": i, "id": 5, "timeOffset": 0}]},
               "timestamp": t + i * 10} for i in range(PER_UPLOAD)]
    raw = [{"t": t + i * 10 + 0.5, "ty": "pointermove", "cx": i, "cy": i, "tr": 1, "hf": 1, "vs": 1}
           for i in range(PER_UPLOAD)]
    signals = [{"t": t + i * 10 + 0.2, "ty": "probes", "n": i} for i in range(PER_UPLOAD)]
    if seq == 0:
        events[0] = dict(META, timestamp=t)
        signals[0] = {"t": t + 0.2, "ty": "page", "n": 1, "u": "https://shop.example/"}
    if (pv, seq) in ((PAGES[0], 3), (PAGES[1], 10)):
        events[5] = dict(resize(1000 + seq), timestamp=t + 50)
    if seq == 7:
        raw[2]["pg"], raw[4]["cx"] = "a page of its own", "12"
    return {"v": 1, "k": KEY, "s": SID, "pv": pv, "seq": seq, "t": t, "u": "https://shop.example/",
            "ua": "Mozilla/5.0", "wd": False, "e": events, "r": raw, "x": signals}


class EveryRecordOnce(unittest.TestCase):
    def setUp(self):
        cake_home.scratch(self.addCleanup)
        os.environ.pop("CAKE_PORT", None)
        config.save_user(site_key=KEY, disk_min_free_mb=0)
        self.con = store.db()
        self.addCleanup(self.con.close)
        for seq in range(UPLOADS):
            for pv in PAGES:
                body = json.dumps(upload(pv, seq)).encode()
                answer = collect.from_local(Request("/collect", {}, http.client.HTTPMessage(), body))
                self.assertEqual(answer.status, 204)

    def judged(self):
        """(the batches the environment reads, the raw input the behaviour layer reads) of the session."""
        with mock.patch.object(env_signals, "from_cake", wraps=env_signals.from_cake) as read:
            _, raw, rrweb = evidence.session_evidence(self.con, SID)
        self.assertIsNone(rrweb, "a session with raw input has its behaviour read from it")
        (batches, *_), _ = read.call_args
        return batches, raw

    def test_the_behaviour_layer_reads_every_raw_record_as_one_read_of_its_stream_gives_them(self):
        """In time order (the two tabs' records at the same moment in the order they came), each with its page view
        (pg, whatever a record named), a field of another type than cake.js sends left out."""
        _, raw = self.judged()
        one_read = [visit_batches.raw_record(dict(json.loads(text), pg=page))
                    for _, _, text, page in streams.read_events(self.con, SID, ["raw"], with_page=True)]
        self.assertEqual(len(raw), len(PAGES) * UPLOADS * PER_UPLOAD)
        self.assertEqual(raw, one_read)
        self.assertEqual([list(record) for record in raw], [list(record) for record in one_read])
        self.assertEqual({record["pg"] for record in raw}, set(PAGES))
        self.assertEqual(sum("cx" not in record for record in raw), len(PAGES))

    def test_the_environment_reads_what_it_reads_of_all_the_records(self):
        batches, _ = self.judged()
        whole = visit_batches.batches(self.con, SID)
        self.assertEqual([len(batch["e"]) for batch in whole], [UPLOADS * PER_UPLOAD] * len(PAGES))
        self.assertEqual([[event["data"].get("width") for event in batch["e"]] for batch in batches],
                         [[1280, 1003], [1280, 1010]], "of the replay, its viewport sizes")
        self.assertEqual([(batch["x"], len(batch["r"])) for batch in batches],
                         [(batch["x"], len(batch["r"])) for batch in whole])
        self.assertEqual(env_signals.from_cake(batches), env_signals.from_cake(whole))
        self.assertEqual({change["page"] for change in env_signals.from_cake(whole)["viewport_changes"]}, {0, 1})

    def test_the_environment_and_the_behaviour_layer_read_one_record_its_texts_shared(self):
        batches, raw = self.judged()
        self.assertEqual(sorted(map(id, raw)), sorted(id(record) for batch in batches for record in batch["r"]))
        first, last = raw[0], raw[-1]
        self.assertEqual([id(name) for name in first][:3], [id(name) for name in last][:3])
        self.assertIs(first["ty"], last["ty"])
        self.assertIs(batches[0]["x"][0]["ty"], batches[1]["x"][0]["ty"])


REPLAY_SID = "c" * 32


def incremental(source, **data):
    """A made-up rrweb incremental event of this source (rrweb's IncrementalSource), with this data."""
    return {"type": 3, "data": {"source": source, **data}}


PAGE_CONTENT = (  # what a page's replay holds besides input: none of it is read for the verdict or the active time
    {"type": 2, "data": {"node": {"type": 0, "childNodes": [{"type": 2, "tagName": "html", "attributes": {},
                                                             "childNodes": [], "id": 2}], "id": 1},
                         "initialOffset": {"left": 0, "top": 0}}},  # a full snapshot
    incremental(0, texts=[{"id": 5, "value": "price 12.30"}], attributes=[], removes=[],
                adds=[{"parentId": 2, "nextId": None, "node": {"type": 2, "tagName": "div",
                       "attributes": {"class": "ticker"}, "childNodes": [], "id": 100}}]),  # a mutation
    incremental(7, type=0, id=8),  # a media interaction
    incremental(True, positions=[{"x": 1, "y": 1, "id": 5, "timeOffset": 0}]),  # no source
    {"type": 5, "data": {"tag": "cart", "payload": {"n": 1}}},  # a custom event
)
INPUT = (  # the visitor's input as rrweb records it: a move (its source 1 also as 1.0), a touch move, a drag, a click,
    incremental(1, positions=[{"x": 40, "y": 30, "id": 5, "timeOffset": -20}]),  # a scroll, a typed text
    incremental(1.0, positions=[{"x": 44, "y": 31, "id": 5, "timeOffset": 0}]),
    incremental(6, positions=[{"x": 45, "y": 33, "id": 5, "timeOffset": -5}]),
    incremental(12, positions=[{"x": 46, "y": 34, "id": 5, "timeOffset": -2}]),
    incremental(2, type=2, id=7, x=44, y=31),
    incremental(3, id=1, x=0, y=120),
    incremental(5, text="abc", isChecked=False, id=9, userTriggered=True),
)


def replay_upload(seq):
    """One upload of a cake 0.3.x recording: rrweb events alone, page content between the visitor's input; the
    first opens the page (its meta event and full snapshot), the 3rd resizes the window."""
    t = T0 + seq * 1000
    events = [dict(event, timestamp=t + i * 10) for i, event in enumerate(PAGE_CONTENT[1:] + INPUT + PAGE_CONTENT[1:2])]
    if seq == 0:
        events[:0] = [dict(META, timestamp=t - 2), dict(PAGE_CONTENT[0], timestamp=t - 1)]
    if seq == 2:
        events.append(dict(resize(1003), timestamp=t + 500))
    return {"v": 1, "k": KEY, "s": REPLAY_SID, "pv": PAGES[0], "seq": seq, "t": t, "u": "https://shop.example/",
            "ua": "Mozilla/5.0", "wd": False, "e": events}


class AReplayWithoutRawInput(unittest.TestCase):
    """A session recorded without raw input (cake 0.3.x): the behaviour layer and the active time read its replay, and
    of it only the meta events and the visitor's input (rrweb_events.interaction_rows): the judge keeps only what they
    read of those (rrweb_events.input_or_meta), so a long replay takes memory as its input does, not as its page
    content or the texts typed into it do, and what they make of it is what they made of the whole replay."""

    def setUp(self):
        cake_home.scratch(self.addCleanup)
        os.environ.pop("CAKE_PORT", None)
        config.save_user(site_key=KEY, disk_min_free_mb=0)
        self.con = store.db()
        self.addCleanup(self.con.close)
        for seq in range(UPLOADS):
            body = json.dumps(replay_upload(seq)).encode()
            answer = collect.from_local(Request("/collect", {}, http.client.HTTPMessage(), body))
            self.assertEqual(answer.status, 204)
        self.case, self.raw, self.rrweb = evidence.session_evidence(self.con, REPLAY_SID)
        self.whole = [json.loads(text) for text in session_replay.rrweb_texts(self.con, REPLAY_SID)]

    def test_of_the_replay_the_judge_keeps_what_is_read_of_its_meta_events_and_the_visitors_input(self):
        self.assertEqual(self.raw, [])
        self.assertEqual(len(self.whole), UPLOADS * (len(PAGE_CONTENT) + len(INPUT)) + 3)
        self.assertEqual(len(self.rrweb), 1 + UPLOADS * len(INPUT) + 1, "each meta event, input and resize")
        self.assertEqual(self.rrweb, [rrweb_events.input_or_meta(event) for event in self.whole
                                      if rrweb_events.input_or_meta(event) is not None])
        self.assertEqual({event["type"] for event in self.rrweb}, {3, 4}, "no page content")
        typed = [event["data"]["text"] for event in self.rrweb if "text" in event["data"]]
        self.assertTrue(typed and all(isinstance(text, rrweb_events.TextLength) for text in typed), "its length")

    def test_what_the_behaviour_layer_and_the_active_time_read_of_it_is_the_whole_replays(self):
        starts = activity.page_starts(self.con, REPLAY_SID)
        self.assertEqual(rrweb_events.events_from_rrweb(self.rrweb), rrweb_events.events_from_rrweb(self.whole))
        self.assertEqual(activity.times(self.raw, self.rrweb, starts), activity.times(self.raw, self.whole, starts))
        self.assertEqual(verdict.judge(self.case, raw=self.raw, rrweb=self.rrweb),
                         verdict.judge(self.case, raw=self.raw, rrweb=self.whole))
        self.assertEqual(len(rrweb_events.events_from_rrweb(self.whole)), UPLOADS * len(INPUT))
        self.assertTrue(verdict.needs_behavior(self.case)[0])
        self.assertNotEqual(behavior.run(rrweb=self.rrweb)["verdict"], "too_little_data", "the model judged it")

    def test_a_replay_that_opens_on_page_content_is_read_as_its_whole(self):
        """Its first event with a time is a full snapshot, the visitor's input after it: of the snapshot its time
        alone is kept, and what the readers make of it all is what they made of the whole replay."""
        whole = [dict(event, timestamp=T0 + i * 10) for i, event in enumerate(PAGE_CONTENT[:1] + INPUT * 3)]
        with mock.patch.object(session_replay, "rrweb_texts", side_effect=lambda *_: iter(map(json.dumps, whole))):
            case, raw, rrweb = evidence.session_evidence(self.con, REPLAY_SID)
        self.assertEqual(rrweb[0], {"timestamp": T0})
        self.assertEqual(len(rrweb), 1 + 3 * len(INPUT))
        self.assertEqual(rrweb_events.events_from_rrweb(rrweb), rrweb_events.events_from_rrweb(whole))
        self.assertEqual(activity.times(raw, rrweb, [T0]), activity.times(raw, whole, [T0]))
        self.assertEqual(verdict.judge(case, raw=raw, rrweb=rrweb), verdict.judge(case, raw=raw, rrweb=whole))
        self.assertEqual(evaluation_evidence.with_behaviour(case, raw, rrweb),
                         evaluation_evidence.with_behaviour(case, raw, whole))

    def test_a_replay_of_page_content_alone_is_still_one_that_has_events(self):
        """Of its first event with a time (a 0.3.4 row can have none) its time is kept: the evaluation runs the
        behaviour layer on a recording that has events (evaluation/evidence.py's with_behaviour), as on the whole."""
        whole = [dict(event, timestamp=T0 + i) for i, event in enumerate(PAGE_CONTENT)]
        texts = [json.dumps(PAGE_CONTENT[1])] + [json.dumps(event) for event in whole]
        with mock.patch.object(session_replay, "rrweb_texts", side_effect=lambda *_: iter(texts)):
            case, raw, rrweb = evidence.session_evidence(self.con, REPLAY_SID)
        self.assertEqual((raw, rrweb), ([], [{"timestamp": T0}]))
        self.assertEqual(evaluation_evidence.with_behaviour(case, raw, rrweb),
                         evaluation_evidence.with_behaviour(case, raw, whole))
        self.assertIsNotNone(evaluation_evidence.with_behaviour(case, raw, rrweb)["behavior"])


class AHumanWhoTakesOverLate(JudgingCase):
    def test_after_any_number_of_an_agents_records_a_person_who_takes_over_is_seen(self):
        """An agent's 50 jump clicks (100 raw records), then a person's 8 clicks by hand: Human + agent. Read only up
        to CUT_AT records (stream_records, as 0.6.7's first try did), the person was never seen and it was an Agent.
        The judge is given every record stored, however a bound might be set (a setting, a constant, a LIMIT)."""
        raw = jump_clicks(50, t0=JUDGED_T0 + 1000) + hand_clicks(8, t0=JUDGED_T0 + 256_000)
        self.post(visit_batch(0, JUDGED_T0, raw), JUDGED_T0)
        self.assertGreater(len(raw) - CUT_AT, 8 * 21 - 1, "every click by hand comes after the cut")
        settings = dict(verdict.load_settings(), stream_records=CUT_AT)
        with mock.patch.object(verdict, "load_settings", return_value=settings), \
                mock.patch.object(verdict, "judge", wraps=verdict.judge) as judged:
            result = judging.rejudge(self.con, JUDGED, JUDGED_T0 + HOUR_MS)
        stored = streams.event_count(self.con, JUDGED, "raw")
        self.assertEqual((stored, len(judged.call_args.kwargs["raw"])), (len(raw), len(raw)))
        self.assertEqual((result["class"], result["row"]), ("mixed", "ai"))
        self.assertIn("behavior.handoff", {reason["id"] for reason in result["reasons"]})
        self.assertEqual(self.row("verdict_class"), ("mixed",))


if __name__ == "__main__":
    unittest.main()

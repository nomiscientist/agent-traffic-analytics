"""docs/agents.md, the page of every agent and bot AgentCake can name, against the lists it is written from.

    python3 -I -m unittest discover -s tests -v      (from the AgentCake folder)

The page is exactly what tools/build_agents_doc.py writes from the lists in this checkout, so it can't drift from
them: a change to the lists, the rules that name agents or the page's words fails here until the page is written
again. The page is also read back on its own: every entry has its one row in its kind's table, and the shopping and
planned tables hold every agent the page must cover. The hand-picked parts name only what the lists hold: each shopping
agent is an agent on the lists, and no agent the page says AgentCake can't name yet is a name on them. Every name has
a company, unless sources.json says with a reason that no page names one, and never a sentence in its place; the
companies sources.json gives are the ones the lists ship, from the companies' own pages and never from the
directories whose terms forbid reuse. Every name comes from a source whose licence ships beside the lists, and the
page's facts about AgentCake itself (the monthly update, where signers come from, the marker it watches) are the
code's. A name from another repository reads as written, never as a link, and a page that would name what the lists
no longer hold isn't written.
"""
import collections
import contextlib
import copy
import io
import json
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from agentcake.detect import lists, lists_tokens  # noqa: E402
from tools import build_agents_doc  # noqa: E402
from test_agents_doc_sources import cites_forbidden  # noqa: E402  (the forbidden directory's check)

PAGE = os.path.join(ROOT, "docs", "agents.md")
MARKERS_FILE = os.path.join(ROOT, "agentcake", "data", "agent_markers.json")
DEFAULTS_FILE = os.path.join(ROOT, "agentcake", "defaults.json")
SOURCES = {"cake", "botscent", "posthog", "ai-robots-txt"}
# The agents the page must cover (the 0.6.5 upgrade list): the shopping agents, by list id, and the planned recordings.
SHOPPING = {"chatgpt", "chatgpt-chrome", "muse", "grok-bot", "claude-chrome", "claude-agent", "manus", "google-agent",
            "googleagent-mariner", "amazonbuyforme", "agent-novaact", "instinct", "cartai-agentic-commerce"}
PLANNED = ["Comet", "Copilot in Edge", "Gemini in Chrome", "The browser in the ChatGPT desktop app", "ChatGPT dots"]
# The forms an agent that browses for a person takes: a shopping agent is one of them, never a tool anyone runs (curl's
# kind, http-client, is an agent kind too).
BROWSING = {"ai-desktop-app", "ai-browser-extension", "cloud-agent"}
# Words a company's name holds after its first word in lower case ('University of the Arts London', 'curl project').
PARTICLES = {"of", "and", "the", "de", "for", "at", "du", "la", "von", "project"}


def key(name):
    """A name as a list id would write it: 'OpenAI Dot' and 'openai-dot' are the same agent."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def reads_as_a_sentence(company):
    """ai.robots.txt once gave "Cohere to download training data ...", "Payhawk that retrieves invoices ..." and
    "the Chinese company Huawei" as companies: after the first word, a lower-case word a name doesn't hold."""
    return any(word[:1].islower() and word not in PARTICLES for word in company.split()[1:])


def shown(text):
    """A cell's text as GitHub shows it: a backslash before ASCII punctuation, which keeps a name from becoming
    Markdown, isn't shown; one before anything else is."""
    return re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def tables(text):
    """{heading: [[cell, ...], ...]}: the rows of the table under each '## ' or '### ' heading, as written."""
    found, heading = {}, None
    for line in text.splitlines():
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
        elif heading and line.startswith("| ") and not line.startswith("|---"):
            found.setdefault(heading, []).append(re.split(r"(?<!\\) \| ", line[2:-2]))
    return {heading: rows[1:] for heading, rows in found.items()}  # without the header row


class PageMatchesTheLists(unittest.TestCase):
    def setUp(self):
        self.files = build_agents_doc.load()
        self.names = self.files["names"]["names"]

    def test_the_page_is_what_the_lists_give(self):
        self.assertEqual(read(PAGE), build_agents_doc.render(self.files),
                         "docs/agents.md differs from the lists: run python3 -I tools/build_agents_doc.py")

    def test_a_change_to_the_lists_or_the_rules_changes_the_page(self):
        def changed(edit):
            files = copy.deepcopy(self.files)
            edit(files)
            return build_agents_doc.render(files)

        page = build_agents_doc.render(self.files)
        edits = {
            "a company": lambda f: next(e for e in f["names"]["names"] if e["id"] == "muse").update(operator="X"),
            "a platform": lambda f: f["names"]["platforms"].clear(),
            "a rule's reason": lambda f: next(r for r in f["rules"] if r.get("names") == "chatgpt-chrome").update(
                title="Another sign."),
            "a match": lambda f: next(e for e in f["names"]["names"] if e["id"] == "grok-bot")["patterns"][0].update(
                match="token"),
            "a name the judge leaves out": lambda f: f["not_tools"].clear(),
            "a rule a setting turns on": lambda f: f["setting_rules"].clear(),
            "a product whose form the pages show": lambda f: f["labels"]["forms"]["products"].remove("ChatGPT"),
        }
        for what, edit in edits.items():
            self.assertNotEqual(changed(edit), page, what)

    def test_the_counts_on_the_page_are_the_lists_counts(self):
        kinds = self.files["kinds"]["kinds"]
        agents = sum(kinds[e["kind"]]["category"] == "agent" for e in self.names)
        self.assertIn(f"They hold {agents} entries for agents and {len(self.names) - agents} for bots, "
                      f"{len(self.files['signers']['signers'])} request signers and "
                      f"{len(self.files['ip_ranges']['ranges'])} lists of IP address ranges", read(PAGE))

    def test_every_entry_has_its_one_row_in_its_kinds_table(self):
        found, headings = tables(read(PAGE)), self.files["words"]["kind_headings"]
        for kind in self.files["kinds"]["kinds"]:
            expected = collections.Counter(e["name"] for e in self.names if e["kind"] == kind)
            heading = f"{headings[kind]} ({sum(expected.values()):,})"
            self.assertIn(heading, found, kind)
            rows = [shown(row[0]) for row in found[heading]]
            self.assertEqual(len(set(rows)), len(rows), kind)  # a name more entries share tells each apart
            self.assertEqual(collections.Counter(re.sub(r" \(`[^`]*`\)$", "", row) for row in rows), expected, kind)

    def test_the_shopping_and_planned_tables_hold_every_agent_the_page_must_cover(self):
        words, found = self.files["words"], tables(read(PAGE))
        ids = words["shopping"]["ids"]
        self.assertLessEqual(SHOPPING, set(ids))
        by_id = {e["id"]: e for e in self.names}
        self.assertEqual(sorted(shown(row[0]) for row in found[words["shopping"]["heading"]]),
                         sorted(by_id[i]["name"] for i in ids))  # in their order: test_agents_doc_sections.py
        self.assertEqual([agent["name"] for agent in words["planned"]["agents"]], PLANNED)
        self.assertEqual([shown(row[0]) for row in found[words["planned"]["heading"]]], PLANNED)


class HandPickedParts(unittest.TestCase):
    def setUp(self):
        self.files = build_agents_doc.load()
        self.words = self.files["words"]
        self.names = {e["id"]: e for e in self.files["names"]["names"]}
        self.kinds = self.files["kinds"]["kinds"]

    def test_every_shopping_agent_is_an_agent_on_the_lists(self):
        ids = self.words["shopping"]["ids"]
        self.assertEqual(len(ids), len(set(ids)))
        page = build_agents_doc.Page(self.files)
        for list_id in ids:
            self.assertIn(list_id, self.names)
            self.assertIn(self.names[list_id]["kind"], BROWSING, list_id)
            self.assertFalse(self.kinds[self.names[list_id]["kind"]].get("browser"), list_id)  # alone, no Agent session
            self.assertTrue(page.how(self.names[list_id]), list_id)
        agent_kinds = {kind for kind, about in self.kinds.items() if about["category"] == "agent"}
        self.assertLessEqual(agent_kinds, set(self.words["kind_forms"]))

    def test_no_agent_the_page_cant_name_yet_is_a_name_on_the_lists(self):
        # Not by a name or a list id, and no pattern finds it in a User-Agent: a token 'OpenAI Dot' added to any entry
        # would name ChatGPT dots while the page says AgentCake can't yet.
        listed = {key(e["name"]) for e in self.names.values()} | {key(list_id) for list_id in self.names}
        matching = self.files["names"]["matching"]
        patterns = [(e["id"], lists_tokens.Pattern(p, matching)) for e in self.names.values() for p in e["patterns"]]
        for agent in self.words["planned"]["agents"]:
            for name in [agent["name"]] + agent["other_names"]:
                self.assertNotIn(key(name), listed, f"{agent['name']}: the lists name it {name!r}")
                for ua in (name, f"{name}/1.0", f"Mozilla/5.0 {name}/1.0"):
                    found = [list_id for list_id, pattern in patterns if pattern.find(ua)]
                    self.assertEqual(found, [], f"{agent['name']}: the lists find {ua!r}")

    def test_no_agent_the_page_cant_name_yet_goes_without_its_companys_page(self):
        for agent in self.words["planned"]["agents"]:
            source = agent["source"]
            self.assertTrue(agent["about"] and source["title"], agent["name"])
            self.assertRegex(source["url"], r"^https://\S+$", agent["name"])
            self.assertFalse(cites_forbidden(source["url"]), agent["name"])
            self.assertRegex(source["read"], r"^\d{4}-\d{2}-\d{2}$", agent["name"])
            if "{" in agent.get("note", ""):
                self.assertIn(agent["list_id"], self.names, agent["name"])

    def test_a_marker_a_planned_agent_speaks_of_is_watched_and_names_no_product_on_the_lists(self):
        markers = json.loads(read(MARKERS_FILE))
        watched = {marker["id"] for marker in markers["page"]["markers"]}  # what cake.js looks for
        markers = markers["markers"]
        for agent in self.words["planned"]["agents"]:
            if "marker" in agent:
                self.assertIn(agent["marker"], markers, agent["name"])
                self.assertIn(agent["marker"], watched, agent["name"])
                self.assertNotIn(markers[agent["marker"]]["product"], self.names, agent["name"])

    def test_every_kind_every_way_and_every_match_has_its_words(self):
        self.assertEqual(set(self.words["kind_headings"]), set(self.kinds))
        for method, about in self.words["methods"].items():
            self.assertTrue(about["levels"], method)
            self.assertLessEqual(set(about["levels"]), set(self.files["certainty"]), method)
        matches = {p["match"] for e in self.names.values() for p in e["patterns"]}
        self.assertLessEqual(matches, set(self.words["pattern_forms"]))
        self.assertEqual(set(self.words["not_named"]), set(self.files["not_tools"]))
        self.assertLessEqual(set(self.words["signer_notes"]), set(self.files["signers"]["signers"]))
        added = {host for host, signer in self.files["signers"]["signers"].items() if signer["source"] == "cake"}
        self.assertLessEqual(added, set(self.words["signer_notes"]), "a signer AgentCake adds says where it comes from")

    def test_a_pattern_reads_as_the_matcher_matches_it(self):
        # Shown as `GrokAgent/<version>`: the matcher finds GrokAgent/1.0 and not GrokAgent alone.
        forms, matching = self.words["pattern_forms"], self.files["names"]["matching"]
        for entry in self.names.values():
            for spec in entry["patterns"]:
                text, (inside, after) = spec["text"], forms[spec["match"]]
                found = lists_tokens.Pattern(spec, matching).find
                if spec["match"] == "versioned":
                    self.assertEqual((inside.format(text=text), after), (f"{text}/<version>", ""))
                    self.assertTrue(found(f"{text}/1.0") and not found(text), text)
                elif spec["match"] == "exact":
                    self.assertTrue(found(text) and not found(f"{text} 1.0") and after, text)
                elif spec["match"] == "prefix":
                    self.assertTrue(found(f"{text}1.0") and not found(f"x {text}") and after, text)

    def test_how_sure_a_way_is_comes_from_the_judge(self):
        page = build_agents_doc.Page(self.files)
        self.assertEqual(page.level_label("signature"), self.files["labels"]["verified"]["label"])
        self.assertEqual(page.level_label("user_agent"), self.files["labels"]["likely"]["label"])
        changed = copy.deepcopy(self.files)
        changed["certainty"]["verified"] = "likely"
        self.assertEqual(build_agents_doc.Page(changed).level_label("signature"),
                         self.files["labels"]["likely"]["label"])
        self.assertNotEqual(build_agents_doc.render(changed), build_agents_doc.render(self.files))
        changed = copy.deepcopy(self.files)
        changed["certainty"]["declared"] = "certain"
        with self.assertRaises(ValueError):  # User-Agent: a declared name certain, an automation tool's token likely
            build_agents_doc.Page(changed)

    def test_the_page_says_how_each_shopping_agent_is_recognized(self):
        page = build_agents_doc.Page(self.files)
        self.assertEqual(page.how(self.names["chatgpt"]),
                         "Signature from `chatgpt.com` (Verified)<br>Signature-Agent `chatgpt.com` (Likely)<br>"
                         "User-Agent `ChatGPT Agent` (Likely)")
        grok = page.how(self.names["grok-bot"])
        self.assertIn("(Verified). In October 2026, [botscent](https://github.com/nalinbhardwaj/botscent/commit/", grok)
        self.assertIn("User-Agent `GrokAgent/<version>`", grok)
        self.assertIn("Traces: ChatGPT for Chrome was active on this page (Likely)",
                      page.how(self.names["chatgpt-chrome"]))
        self.assertEqual(page.forms(self.names["muse"]), "Cloud browser, Browser extension")  # its rules' forms
        self.assertEqual(page.forms(self.names["instinct"]), "Cloud browser")
        self.assertEqual(page.forms(self.names["agent-novaact"]), "Cloud agent")  # a name alone: only its kind
        self.assertEqual(page.forms(self.names["chatgpt"]), "Cloud browser")  # as the pages write it after the name
        self.assertEqual(page.recognized_by(self.names["claude-chrome"]), "Traces; Traces (name only)")
        self.assertIn("Platform `Cloudflare Workers`", page.recognized_by(self.names["cloudflare-browser-run"]))
        self.assertIn(self.words["not_named"]["headlesschrome"], page.recognized_by(self.names["headlesschrome"]))
        self.assertIn("Traces when a setting is on (`hook_dom`)", page.recognized_by(self.names["playwright"]))


class CleanNames(unittest.TestCase):
    def setUp(self):
        self.files = build_agents_doc.load()
        self.names = {e["id"]: e for e in self.files["names"]["names"]}
        recipe = self.files["sources"]["names"]
        self.overrides = {k: v for k, v in recipe["overrides"].items() if not k.startswith("$")}
        self.placeholders = set(recipe["ai-robots-txt"]["unknown_operators"] + recipe["posthog"]["unknown_operators"])

    def test_every_name_has_a_company_or_a_reason_why_none_is_known(self):
        for entry in self.names.values():
            fix = self.overrides.get(entry["id"], {})
            if entry["operator"] is None:
                self.assertIn("operator", fix, f"{entry['id']}: no company and no override saying why")
                self.assertRegex(fix.get("reason", ""), r"\d{4}-\d{2}-\d{2}", f"{entry['id']}: when was it checked?")
            else:
                self.assertFalse(reads_as_a_sentence(entry["operator"]), f"{entry['id']}: {entry['operator']!r}")
                self.assertNotIn(entry["operator"], self.placeholders, f"{entry['id']}: a source's 'unknown'")

    def test_the_company_test_tells_names_from_sentences(self):
        for sentence in ("Cohere to download training data", "the Chinese company Huawei", "Example crawls websites"):
            self.assertTrue(reads_as_a_sentence(sentence), sentence)
        for name in ("University of the Arts London", "OpenJS Foundation", "curl project", "Spear Street Technology"):
            self.assertFalse(reads_as_a_sentence(name), name)

    def test_a_product_given_as_its_company_gives_the_companys_own_name(self):
        # PostHog gives ShapBot's and Shap-User's company as Shap, their product's name: Parallel's page names both
        # (parallel.ai/parallel-web-systems-bots, read 2026-12-05)
        self.assertEqual({self.names[i]["operator"] for i in ("shapbot", "shap-user")}, {"Parallel"})

    def test_every_company_override_is_on_the_lists_with_its_source(self):
        for list_id, fix in self.overrides.items():
            self.assertIn(list_id, self.names, f"{list_id}: an override for a name the lists don't have")
            self.assertFalse(cites_forbidden(fix.get("reason", "")), list_id)
            for field in ("operator", "kind", "name"):  # the lists ship what the override decides
                if field in fix:
                    self.assertEqual(self.names[list_id][field], fix[field], f"{list_id}: {field}")
            if fix.get("operator"):
                self.assertRegex(fix["reason"], r"https://\S+, read \d{4}-\d{2}-\d{2}\)", list_id)

    def test_every_name_comes_from_a_source_whose_licence_ships_with_the_lists(self):
        lists_dir = os.path.join(ROOT, "agentcake", "data", "lists")
        for entry in self.names.values():
            self.assertTrue(entry["sources"] and set(entry["sources"]) <= SOURCES, entry["id"])
        for source, about in self.files["names"]["sources"].items():
            if "repo" in about:
                self.assertIn(about["license"], read(os.path.join(lists_dir, f"{source}.LICENSE.txt")), source)


class FactsAboutAgentCake(unittest.TestCase):
    def setUp(self):
        self.files, self.page = build_agents_doc.load(), read(PAGE)

    def test_the_update_the_page_speaks_of_is_the_one_agentcake_runs(self):
        # "Unless you turn off `lists_auto_update` (...), AgentCake also downloads newer ones once a month."
        self.assertIn("lists_auto_update", json.loads(read(DEFAULTS_FILE)))
        self.assertIn("Unless you turn off `lists_auto_update`", self.page)
        self.assertEqual(self.files["sources"]["update"]["auto"]["every_days"], 30)
        self.assertIn("downloads newer ones once a month", self.page)

    def test_the_signers_come_from_where_the_page_says(self):
        sources = {signer["source"] for signer in self.files["signers"]["signers"].values()}
        self.assertEqual(sources, {"botscent", "cake"})
        self.assertIn("come from botscent's list and AgentCake's own", self.page)


class WhatTheListsHold(unittest.TestCase):
    def setUp(self):
        self.files = build_agents_doc.load()

    def test_a_name_from_another_repository_reads_as_written(self):
        files = copy.deepcopy(self.files)
        muse = next(e for e in files["names"]["names"] if e["id"] == "muse")
        muse.update(name="[Update](https://example.org) <img src=x>", operator="*Meta*")
        page = build_agents_doc.render(files)
        self.assertIn("| \\[Update\\](https://example.org) \\<img src=x\\> | \\*Meta\\* |", page)
        self.assertNotIn("[Update](", page)
        self.assertIsNone(re.search(r"(?<!\\)<img", page))

    def test_a_page_that_names_what_the_lists_dropped_is_not_written(self):
        files, list_id = copy.deepcopy(self.files), self.files["words"]["shopping"]["ids"][-1]
        files["names"]["names"] = [e for e in files["names"]["names"] if e["id"] != list_id]
        with self.assertRaisesRegex(ValueError, f"tools/agents_doc.json shopping.ids: {list_id} isn't an agent"):
            build_agents_doc.render(files)
        files = copy.deepcopy(self.files)
        files["words"]["signing_sources"].clear()  # a signer that stopped signing, and nobody said who reported it
        with self.assertRaisesRegex(ValueError, "signing_sources: cursorusercontent.com"):
            build_agents_doc.render(files)
        with mock.patch.object(build_agents_doc, "render", side_effect=ValueError("the lists dropped x")), \
                contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(build_agents_doc.main([]), 1)
        self.assertIn("the lists dropped x", said.getvalue())

    def test_the_links_into_the_lists_read_the_same_on_every_system(self):
        with mock.patch.object(build_agents_doc.os.path, "relpath", return_value="..\\agentcake\\data\\lists"), \
                mock.patch.object(build_agents_doc.os, "sep", "\\"):
            page = build_agents_doc.render(self.files)
        self.assertIn("](../agentcake/data/lists/sources.json)", page)


class CommandLine(unittest.TestCase):
    def test_a_mistyped_option_or_help_writes_nothing(self):
        for argv, code in ((["--chek"], 2), (["--help"], 0)):
            with mock.patch.object(build_agents_doc, "render") as render, self.assertRaises(SystemExit) as ended, \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                build_agents_doc.main(argv)
            self.assertEqual(ended.exception.code, code, argv)
            render.assert_not_called()


if __name__ == "__main__":
    unittest.main()

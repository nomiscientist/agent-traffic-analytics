#!/usr/bin/env python3
"""Write docs/agents.md, the page that lists every agent and bot AgentCake can name and how it recognizes each one,
from the lists that ship with AgentCake.

    python3 -I tools/build_agents_doc.py           (from the repository's folder: writes docs/agents.md)
    python3 -I tools/build_agents_doc.py --check   (writes nothing; exit 1 when docs/agents.md isn't what lists give)

Reads the lists (agentcake/data/lists/: names.json, kinds.json, signers.json, ip_ranges.json, and sources.json for the
files each list comes from), the environment rules that name an agent (agentcake/data/env_rules.json: a rule's 'names',
or 'suggests' for a trace that only names, each shown by its title, the reason the local pages give; a rule that runs
only with a setting of the page script on, such as hook_dom, by that setting), how sure each way of naming is and which
names the judge never shows (agentcake/data/verdict.json 'attribution', in the local pages' words by
agentcake/data/api.json 'certainty'), the labels the local pages show (agentcake/data/judging.en.json 'names') and the
page's own words and hand-picked parts (tools/agents_doc.json). Every name, company, count and date on the page comes
from these files: `release.py refresh` runs this script after tools/build_lists.py, and tests/test_agents_doc.py fails
while the committed page differs from what the files give.
"""
import argparse
import collections
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORDS_FILE = os.path.join(ROOT, "tools", "agents_doc.json")
DATA_DIR = os.path.join(ROOT, "agentcake", "data")
LISTS_DIR = os.path.join(DATA_DIR, "lists")
LIST_FILES = ("names.json", "kinds.json", "signers.json", "ip_ranges.json", "sources.json")
NAMING_RANGES = ("agent", "bot")  # ip_ranges.json kinds whose ranges confirm names; the others say where an address is
# The ways whose texts the long tables give (the others only by their label).
SHOWN_WITH_TEXTS = ("signature", "ip_range", "signer", "user_agent", "platform", "setting_traces")
# The ways a rule names an agent (a rule that names one says its form, or the kind's is shown).
RULE_WAYS = ("traces", "name_only", "setting_traces")
sys.path.insert(0, ROOT)
from tools.agents_doc_text import cell, code, day, destination, distinct, link, month, plain, table  # noqa: E402


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load(root=ROOT):
    """Everything the page is written from, by short name."""
    lists_dir, data_dir = os.path.join(root, "agentcake", "data", "lists"), os.path.join(root, "agentcake", "data")
    files = {name.split(".")[0]: read_json(os.path.join(lists_dir, name)) for name in LIST_FILES}
    rules = read_json(os.path.join(data_dir, "env_rules.json"))["rules"]
    files["rules"] = [rule for rule in rules if rule.get("enabled")]
    files["setting_rules"] = [rule for rule in rules if not rule.get("enabled") and rule.get("setting")]  # hook_dom's
    files["labels"] = read_json(os.path.join(data_dir, "judging.en.json"))["names"]
    attribution = read_json(os.path.join(data_dir, "verdict.json"))["attribution"]
    files["certainty"], files["not_tools"] = attribution["certainty"], attribution["not_tools"]
    files["shown"] = read_json(os.path.join(data_dir, "api.json"))["certainty"]
    files["words"] = read_json(os.path.join(root, "tools", "agents_doc.json"))
    return files


def ua_texts(entry, guard, forms):
    """How each User-Agent pattern of a name reads on the page: its text as the lists write it (a regex without the
    guard AgentCake adds) in the form its match needs (forms, by match: Antigravity needs /<version> after it, an
    exact match the whole User-Agent, and so on; agentcake/detect/lists_tokens.py)."""
    texts = []
    for pattern in entry["patterns"]:
        text = pattern["text"]
        if pattern["match"] == "regex" and text.startswith(guard + "(?:") and text.endswith(")"):
            text = text[len(guard + "(?:"):-1]
        inside, after = forms[pattern["match"]]
        texts.append(code(inside.format(text=text)) + after)
    return distinct(texts)


class Page:
    """The facts the page states, read once from the files load() returns."""

    def __init__(self, files):
        self.files, self.words = files, files["words"]
        self.guard = files["sources"]["matching"]["regex_guard"]
        self.names = {entry["id"]: entry for entry in files["names"]["names"]}
        self.shared = collections.Counter(entry["name"] for entry in self.names.values())  # PostHog's product names
        self.kinds = files["kinds"]["kinds"]
        self.signers = files["signers"]["signers"]
        self.ranges = files["ip_ranges"]["ranges"]
        self.certainty = {method: self.shown_certainty(method, about["levels"])
                          for method, about in self.words["methods"].items()}
        missing = self.missing()
        if missing:
            raise ValueError("The page names what the lists no longer hold:\n" + "\n".join(missing))

    def missing(self):
        """What the hand-picked parts and the lists name that the lists don't hold, each with the file to change: a
        refresh of the lists can drop a name the page still shows."""
        words, out = self.words, []
        for list_id in words["shopping"]["ids"]:
            if list_id not in self.names or self.category(self.names[list_id]) != "agent":
                out.append(f"tools/agents_doc.json shopping.ids: {list_id} isn't an agent on the lists; remove it, "
                           "or move the agent to planned")
        for agent in words["planned"]["agents"]:
            if agent.get("list_id") and agent["list_id"] not in self.names:
                out.append(f"tools/agents_doc.json planned: {agent['name']}'s list_id {agent['list_id']} isn't on "
                           "the lists; remove the list_id and the note that speaks of it")
        for host, signer in sorted(self.signers.items()):
            if signer["name"] not in self.names:
                out.append(f"agentcake/data/lists/signers.json: {host} names {signer['name']}, not on the lists")
            if signer.get("signing") and host not in words["signing_sources"]:
                out.append(f"tools/agents_doc.json signing_sources: {host} has stopped signing; give who reported it")
        out += [f"tools/agents_doc.json signer_notes: {host} isn't a signer on the lists; remove its note"
                for host in sorted(set(words["signer_notes"]) - set(self.signers))]
        for spec in self.ranges:
            out += [f"agentcake/data/lists/ip_ranges.json: {spec['label']} confirms {list_id}, which isn't on the lists"
                    for list_id in spec.get("verifies", ()) if list_id not in self.names]
        return out

    def shown_certainty(self, method, levels):
        """How sure a name found this way is, in the local pages' words (api.json: verified or likely): from the
        naming levels the way comes from (verdict.json "attribution"). They must agree: the page gives one label."""
        shown = {self.files["shown"][self.files["certainty"][level]] for level in levels}
        if len(shown) != 1:
            raise ValueError(f"{method}: its levels {levels} give {sorted(shown)}, and the page can show one")
        return shown.pop()

    def category(self, entry):
        return self.kinds[entry["kind"]]["category"]

    def name(self, entry):
        """An entry's name as every table shows it; a name more entries have is followed by the User-Agent text that
        tells this one apart (its first pattern, a plain text before a regular expression), or its list id."""
        if self.shared[entry["name"]] < 2:
            return plain(entry["name"])
        first = sorted(entry["patterns"], key=lambda pattern: pattern["match"] == "regex")[:1]
        text = ua_texts(dict(entry, patterns=first), self.guard, self.words["pattern_forms"]) or [code(entry["id"])]
        return f"{plain(entry['name'])} ({text[0]})"

    def company(self, entry):
        return plain(entry["operator"]) if entry.get("operator") else self.words["unknown_company"]

    def listed_by(self, entry):
        return ", ".join(self.words["source_names"][source] for source in entry["sources"])

    def signing_note(self, host):
        """What signers.json records about a signer that no longer signs (Grok Bot's), and who reported it; else ''."""
        signing = self.signers[host].get("signing")
        return self.words["signing"].format(source=self.words["signing_sources"][host],
                                            since=month(signing["since"])) if signing else ""

    def recognitions(self, entry):
        """[(method, texts)] for a name, in the order the page lists the ways: the signer hosts, range labels,
        User-Agent and platform texts it matches, and the titles of the rules that name or suggest it."""
        list_id, found = entry["id"], {}
        hosts = [code(host) for host, signer in sorted(self.signers.items()) if signer["name"] == list_id]
        found["signature"] = found["signer"] = hosts
        found["ip_range"] = [plain(r["label"]) for r in self.ranges
                             if r["kind"] in NAMING_RANGES and list_id in r["verifies"]]
        found["user_agent"] = ua_texts(entry, self.guard, self.words["pattern_forms"])
        found["platform"] = [code(text) for text, name in sorted(self.files["names"]["platforms"].items())
                             if name == list_id]
        found["traces"] = distinct(rule["title"] for rule in self.files["rules"] if rule.get("names") == list_id)
        found["name_only"] = distinct(rule["title"] for rule in self.files["rules"] if rule.get("suggests") == list_id)
        found["setting_traces"] = distinct(f"({code(rule['setting'])})" for rule in self.files["setting_rules"]
                                           if rule.get("names") == list_id)
        return [(method, found[method]) for method in self.words["methods"] if found[method]]

    def level_label(self, method):
        return self.files["labels"][self.certainty[method]]["label"]

    def how(self, entry):
        """The shopping table's cell: a line for each way, with what it matches and the certainty it gives (a line
        for each rule's title), and a signer's note after its signature."""
        parts = []
        notes = [self.signing_note(host) for host, signer in sorted(self.signers.items())
                 if signer["name"] == entry["id"]]
        for method, texts in self.recognitions(entry):
            said = self.words["methods"][method]["with"]
            lines = [said.format(texts=t.rstrip(".")) for t in texts] if method in ("traces", "name_only") \
                else [said.format(texts=", ".join(texts))]
            noted = "".join(f". {note}" for note in notes if note) if method == "signature" else ""
            parts += [f"{line} ({self.level_label(method)}){noted}" for line in lines]
        return "<br>".join(parts)

    def recognized_by(self, entry):
        """A long table's cell: each way's label, with what it matches where that is text, and why the local pages
        never show a name the judge leaves out (verdict.json attribution.not_tools)."""
        ways = [self.words["methods"][method]["label"] + (" " + ", ".join(texts) if method in SHOWN_WITH_TEXTS else "")
                for method, texts in self.recognitions(entry)]
        not_named = self.words["not_named"].get(entry["id"]) if entry["id"] in self.files["not_tools"] else None
        return "; ".join(ways) + (f"<br>{not_named}" if not_named else "")

    def form(self, entry):
        """The form the local pages write after this name when no rule gives one (judging.en.json names.forms: a
        product that comes in more than one form, by its kind), else None."""
        shown = self.files["labels"]["forms"]
        return shown["kinds"].get(entry["kind"]) if entry["name"] in shown["products"] else None

    def label(self, entry):
        """The agent label the local pages give a visit this name is given without a rule's form: 'ChatGPT · Cloud
        browser', or the name alone (verdict_text.agent_label)."""
        form = self.form(entry)
        return self.files["labels"]["separator"].join(
            [self.name(entry)] + ([self.files["labels"]["kinds"][form]["label"]] if form else []))

    def forms(self, entry):
        """What the agent acts in, as the local pages name it: the forms of the rules that recognize it (Muse's), and
        the form the pages write after the name (form()) when a rule without a form or another way can name it
        (ChatGPT's signature); else its kind's (tools/agents_doc.json kind_forms): a name on the lists says no more."""
        labels = self.files["labels"]["kinds"]
        rules = [rule for rule in self.files["rules"] + self.files["setting_rules"]  # hook_dom's rules name forms too
                 if entry["id"] in (rule.get("names"), rule.get("suggests"))]
        found = [labels[rule["form"]]["label"] for rule in rules if rule.get("form")]
        formless = any(not rule.get("form") for rule in rules) or any(
            method not in RULE_WAYS for method, _ in self.recognitions(entry))
        if self.form(entry) and formless:
            found.append(labels[self.form(entry)]["label"])
        return ", ".join(distinct(found)) or self.words["kind_forms"][entry["kind"]]

    def by_name(self, entries):
        return sorted(entries, key=lambda entry: (entry["name"].lower(), entry["id"]))

    def counts(self):
        categories = [self.category(entry) for entry in self.names.values()]
        return {"agents": categories.count("agent"), "bots": categories.count("bot"), "signers": len(self.signers),
                "ranges": len(self.ranges), "built": day(self.files["names"]["built"]),
                "naming_ranges": sum(spec["kind"] in NAMING_RANGES and bool(spec.get("verifies"))
                                     for spec in self.ranges)}

    def browser_kinds(self):
        """The headings of the agent kinds that alone don't make an Agent session (kinds.json 'browser')."""
        headings = [self.words["kind_headings"][kind] for kind, about in self.kinds.items()
                    if about["category"] == "agent" and about.get("browser")]
        if not headings:
            raise ValueError("kinds.json has no browser kind: tools/agents_doc.json agents_intro speaks of one")
        return " and ".join(headings)


def paragraphs(texts, **values):
    out = []
    for text in texts:
        out += [text.format(**values), ""]
    return out


def folded(lines, count, words):
    """A long table inside <details>, so the page stays short to scroll; the text stays in the page for search."""
    if count <= words["show_tables_over"]:
        return lines + [""]
    summary = words["show_rows"].format(count=f"{count:,}")
    return ["<details>", f"<summary>{summary}</summary>", ""] + lines + ["", "</details>", ""]


def methods_section(page):
    words, labels = page.words, page.files["labels"]
    out = [f"## {words['methods_heading']}", "", words["methods_intro"], ""]
    for method, about in words["methods"].items():
        out.append(f"- **{about['label']}:** {about['about']} The name is labeled **{page.level_label(method)}**.")
    return out + [""] + paragraphs(words["methods_after"], unnamed=labels["unnamed"]["label"],
                                   likely=labels["likely"]["label"])


def shopping_section(page):
    words, columns = page.words, page.words["columns"]
    shop, planned, shown = words["shopping"], words["planned"], page.files["labels"]["forms"]["products"]
    rows = [(page.name(e), page.company(e), page.forms(e), page.how(e)) for e in sorted(  # by company, then by name
        (page.names[i] for i in shop["ids"]), key=lambda e: (page.company(e).lower(), e["name"].lower(), e["id"]))]
    out = [f"## {shop['heading']}", ""] + paragraphs(shop["intro"])
    if shown:  # "For Muse, Instinct and ChatGPT, …": no sentence when no product shows its form
        products = " and ".join(filter(None, (", ".join(shown[:-1]), shown[-1])))
        out += paragraphs([shop["forms_shown"]], products=products)
    out += table((columns["agent"], columns["company"], columns["form"], columns["how"]), rows) + [""]
    out += [f"## {planned['heading']}", ""]
    out += paragraphs(planned["intro"], unnamed=page.files["labels"]["unnamed"]["label"])
    rows = [(agent["name"], agent["company"], planned_about(page, agent)) for agent in planned["agents"]]
    return out + table((columns["agent"], columns["company"], columns["about"]), rows) + [""]


def planned_about(page, agent):
    """A planned agent's cell: what its company's page says it is, with that page, then what AgentCake does with it
    today, whose list name, heading and source come from the entry its list_id names."""
    source = agent["source"]
    text = f"{agent['about']} ([{source['title']}]({destination(source['url'])}), read {day(source['read'])})."
    if not agent.get("note"):
        return text
    entry, signer = page.names[agent["list_id"]] if agent.get("list_id") else None, agent.get("signer")
    if signer and (signer not in page.signers or page.signers[signer]["name"] != agent.get("list_id")):  # as noted
        raise ValueError(f"{agent['name']}: {signer} no longer signs as {agent.get('list_id')} on the lists; change "
                         "its note in tools/agents_doc.json")
    values = {"name": page.name(entry), "kind": page.words["kind_headings"][entry["kind"]],
              "listed_by": page.listed_by(entry), "label": page.label(entry)} if entry else {}
    try:  # a field the agent doesn't have (a signer, or no list_id at all) never prints as "None"
        return f"{text} {agent['note'].format(**values, **({'signer': signer} if signer else {}))}"
    except KeyError as error:
        raise ValueError(f"{agent['name']}: its note speaks of its {error.args[0]} and names none; add it in "
                         "tools/agents_doc.json") from None


def kind_sections(page, category):
    words, columns = page.words, page.words["columns"]
    out = []
    for kind, about in [(kind, about) for kind, about in page.kinds.items() if about["category"] == category]:
        entries = page.by_name(entry for entry in page.names.values() if entry["kind"] == kind)
        out += [f"### {words['kind_headings'][kind]} ({len(entries):,})", ""]
        if about.get("browser"):
            out += [words["browser_kind_note"], ""]
        rows = [(page.name(entry), page.company(entry), page.recognized_by(entry), page.listed_by(entry))
                for entry in entries]
        lines = table((columns["name"], columns["company"], columns["recognized_by"], columns["listed_by"]), rows)
        out += folded(lines, len(rows), words)
    return out


def signer_section(page):
    words, columns = page.words, page.words["columns"]
    rows = []
    for host, signer in sorted(page.signers.items()):
        notes = [words["signer_notes"].get(host, ""), page.signing_note(host)]
        rows.append((f"[{code(host)}]({destination(signer['directory'])})", page.name(page.names[signer["name"]]),
                     words["source_names"][signer["source"]], " ".join(note for note in notes if note)))
    out = [f"## {words['signers_heading']}", ""]
    out += paragraphs(words["signers_intro"], verified=page.level_label("signature"))
    return out + table((columns["signer"], columns["agent"], columns["listed_by"], columns["note"]), rows) + [""]


def range_section(page):
    words, columns = page.words, page.words["columns"]
    kinds = words["range_kinds"]
    naming = [r for r in page.ranges if r["kind"] in NAMING_RANGES]
    rows = [(plain(r["label"]), plain(r["operator"]), kinds[r["kind"]],
             ", ".join(page.name(page.names[i]) for i in r["verifies"]), ", ".join(link(url) for url in r["urls"]))
            for r in naming]
    out = [f"## {words['ranges_heading']}", ""]
    out += paragraphs(words["ranges_intro"], verified=page.level_label("ip_range"))
    out += table((columns["range"], columns["company"], columns["kind"], columns["confirms"], columns["published"]),
                 rows) + [""]
    other = [(plain(r["label"]), plain(r["operator"]), kinds[r["kind"]], ", ".join(link(url) for url in r["urls"]))
             for r in page.ranges if r["kind"] not in NAMING_RANGES]
    out += paragraphs(words["other_ranges_intro"])
    return out + table((columns["range"], columns["company"], columns["kind"], columns["published"]), other) + [""]


def sources_section(page):
    words, names, repos = page.words, page.files["names"], page.files["sources"]["repos"]
    out = [f"## {words['sources_heading']}", ""] + paragraphs(words["sources_intro"])
    lists_link = os.path.relpath(LISTS_DIR, os.path.dirname(os.path.join(ROOT, words["output"]))).replace(os.sep, "/")
    for source, about in names["sources"].items():
        count = sum(source in entry["sources"] for entry in page.names.values())
        values = {"source": words["source_names"][source], "count": f"{count:,}"}
        if "repo" not in about:
            out.append("- " + words["cake_line"].format(recipe=f"{lists_link}/sources.json", **values))
            continue
        out.append("- " + words["source_line"].format(
            repo=about["repo"], url=destination(about["url"]), commit=about["commit"][:len("66d1d2e2")],
            committed=day(about["committed"]), license=about["license"],
            files=", ".join(code(path) for path in repos[source]["files"].values()),
            license_file=f"{lists_link}/{source}.LICENSE.txt", **values))
    out.append("- " + words["companies_line"].format(recipe=f"{lists_link}/sources.json",
                                                     unknown=words["unknown_company"]))
    return out + ["- " + words["ranges_line"], "- " + words["signers_line"], ""]


def render(files=None):
    """The whole page as text."""
    page = Page(files or load())
    words = page.words
    out = [words["generated"], "", f"# {words['title']}", ""] + paragraphs(words["intro"], **page.counts())
    out += methods_section(page)
    out += [f"## {words['agents_heading']}", ""] + paragraphs(words["agents_intro"], browser_kinds=page.browser_kinds())
    out += kind_sections(page, "agent") + shopping_section(page)  # the agents that act in a browser, after all agents
    out += [f"## {words['bots_heading']}", ""] + paragraphs(words["bots_intro"]) + kind_sections(page, "bot")
    out += signer_section(page) + range_section(page) + sources_section(page)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true",
                        help="write nothing; exit 1 when the page isn't what the lists give")
    check = parser.parse_args(argv).check  # an unknown option, or --help, ends here: nothing is rendered or written
    output = os.path.join(ROOT, read_json(WORDS_FILE)["output"])
    try:
        text = render()
    except ValueError as problem:  # the lists no longer hold what the page names: say which file to change
        print(problem, file=sys.stderr)
        return 1
    if check:
        try:
            with open(output, encoding="utf-8") as f:
                same = f.read() == text
        except OSError:
            same = False
        if not same:
            print(f"{os.path.relpath(output, ROOT)} differs from the lists: run python3 -I tools/build_agents_doc.py",
                  file=sys.stderr)
        return 0 if same else 1
    with open(output, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"wrote {os.path.relpath(output, ROOT)} ({len(text.splitlines()):,} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

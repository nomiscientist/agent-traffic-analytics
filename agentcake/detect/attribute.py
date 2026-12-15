"""Which agent or bot a session is: its name and how sure, or its category when no product can be named.

Name priority, highest first:
  1 verified: a Web Bot Auth signature checked with the signer's key, the operator's published range, reverse DNS;
  2 a page product rule (env_rules.json, kind product: Muse, Grok Bot, Codex, Cursor, Cloudflare Browser Run, ...);
  3 a self-reported name: the User-Agent, navigator.platform or Signature-Agent, when they agree; when that name is a
    browser people also use by hand, a declared tool whose browser a person can act in too (Cloudflare Browser Run)
    comes first, at level 5's certainty and with its reasons, as its product rule (level 2) would;
  4 an extension's own trace that points to its product, once the trace counts (a soft one: agent behaviour or
    another trace must back it; env_rules.json has none since Claude in Chrome's became name-only, level 6);
  5 an automation tool's own trace (Playwright, Puppeteer or Selenium globals, the frames the DOM-lookup watch sees),
    the tool's User-Agent token, or, in a browser other traces show is automated (the row automated), a weak
    trace of the tool's defaults (Playwright's default page and screen, Puppeteer's default page), when a hard
    automation trace shows it and nothing else points to a name, not even an agent product's indicator, a trace of an
    agent product or extension, or one that can't name its tool (verdict.json tool_traces_without_a_name; weak
    traces change no class); once the tools' own traces disagree, no later tool evidence names one;
  6 a name-only trace (name_only(): a weak rule that suggests a product, such as the overlay Muse's extension adds,
    the element Claude in Chrome adds or Instinct's cloud computer), which names an agent the other layers found when
    no level above finds any name and the name layer points to none (no claim, no names that conflict, no unknown
    signer); two that suggest different products name none; it never counts toward a
    class, and never replaces, clears or disputes a name another level gives. An extension's trace names with the
    extension-trace method, a product's machine with the product-rule method. Its naming reason is in no side's tone: the environment layer
    finds no agent, and the page still says why the agent has the name. Being an extension's trace, it keeps a
    tool's defaults from naming (level 5); with those present it names nothing either, as both are weak and point
    different ways;
  7 no product, a category: infrastructure (an operator's published agent range), automated (Automated browser),
    extension (an extension drove the page), cloud_browser (a cloud computer that does not say who runs it) or
    local_agent (behaviour alone: possibly an agent on the visitor's own computer). A category says where the agent
    runs, which its reason tells; it never names it: the pages call the agent Unnamed, followed by what its evidence
    shows ("Unnamed · Automated browser"), or by the operator whose agent range it came from ("OpenAI"), followed by
    what else its evidence shows (form: the category it would have without the range). When an agent product's
    indicator said its agent was working (marked), local_agent's reason, that only behaviour points to an agent and
    the page shows no agent trace, is not given: the behaviour reasons tell the indicator's span instead.
The highest level that names a product wins, with the certainty verdict.json "attribution" gives that level (a verified
name is certain; a rule or a trace goes stale when its product changes, so it is likely; a name-only trace is as sure
as an extension's trace). A lower level pointing to
another product is listed as outranked; a level whose evidence names several products names none. A Bot keeps
the list entry that made it one. Products without a trace of their own (browser-use, Playwright MCP and Stagehand
drive Playwright or the DevTools protocol) stay unnamed: a name is never guessed. A tool's name (level 5) comes with
its own reason, which says that an AI tool working for a human or a script may run it, in place of the automated
browser's sentence, which says that no tool shows.

A browser people also use by hand (a kind marked "browser" in kinds.json, such as an AI desktop app's own browser, named
by its User-Agent or by a product rule) says where the page is open, not who acts in it. Its name never counts toward
the class (strong_name, class_evidence; the name layer finds no agent in it) and its product rule is a fact for neither
side (env_reasons): automation traces and behaviour decide, as in any other browser, and when they find an agent, the
browser's name is the agent's (levels 2 and 3) unless another product's rule names it, or a declared tool a person can
act in too, which the class then rests on (strong_name). A rule its list entry says that browser matches by design
(names.json "by_design", measured) is left out (unexplained): it says nothing about automation in that browser.

A tool anyone runs (a kind marked "generic", such as Headless Chrome) that the session declares names the agent only at
level 5, and when nothing else names the session, for the class it only says that the browser is automated
(verdict.py rule 4). One whose browser a person can act in too (verdict.json "mixed" "person_can_act": Cloudflare
Browser Run, through its Live View) is the exception: when nothing else names the session, its declaration names the
agent for the class (strong_name), as its rule or its signature would, and behaviour decides who acted.

    strong_name(identity, hits, lists_, rule=None) -> entry or None   levels 1 to 3, which the class depends on
                       (verdict.py), or the tool a person can act in that the session declares (level 5 for the
                       name); rule: verdict.json "mixed"
    attribute(identity, cls, row, traces, automation, lists_, settings=None, marked=False, hits=(), indicated=False)
                       -> Attribution
    env_candidates(hits, settings, naming=None) -> rows for the labels table: the names environment hits point to
    browser_rules(hits, lists_) -> the hard product rules among hits that name a browser people also use by hand
    unexplained(hits, identity) -> the hits without the rules the declared browser matches by design
    class_evidence(identity) -> the kinds of evidence the name and verification layers give the class
    row_of(named, identity, browsers, lists_) -> the Agent row of the name the class rests on, else the browser's
    env_reasons(hits, neutral, naming=None) -> the environment layer's reasons, those of neutral (a browser's own
                       product rule, a soft trace only seen) in no side's tone, a tool's defaults only when they gave
                       the name

identity: verdict_identity.Identity; traces: the environment hits the class rests on (hard product and extension hits,
soft hits that counted) and the name-only hits (level 6, which the class does not rest on); automation: the hard
automation and spoofing hits; marked: whether the behaviour timeline was given an indicator's turn span
(markers.turn_spans); indicated: whether the pages recorded one at all (evidence marks), also when the behaviour model
did not run, which keeps a tool's defaults from naming as marked does; hits: all the environment hits, of which the
weak ones that name a tool (its defaults) name it only in an automated browser.
"""
from collections import namedtuple
from dataclasses import dataclass

from agentcake import datafiles
from agentcake.detect import env_rules
from agentcake.detect.verdict_identity import IMPERSONATION, VERIFIED
from agentcake.detect.verdict_text import INFRASTRUCTURE, NO_TONE, env_reason, reason

SETTINGS_FILE = "data/verdict.json"
AGENT, MIXED, BOT = "agent", "mixed", "bot"
HARD, WEAK = "hard", "weak"  # env_rules.json strengths: a trace that counts alone; one only in the reasons or names
PRODUCT, EXTENSION, CLOUD_HOST = "product", "extension", "cloud_host"
AUTOMATED_ROW = "automated"
DECLARED = "declared"
TOOL_DEFAULT = "tool-default"  # the method of a name a weak trace of the tool's defaults gives
CLAIM_REASONS = ("name.ua-conflict", "name.unknown-signer", "name.signer-mismatch")  # claims with no list entry
LOCAL_AGENT = "local_agent"
CATEGORY_REASONS = {"automated": "env.automated", "extension": "env.extension-unnamed",
                    "cloud_browser": "env.cloud-browser", LOCAL_AGENT: "behavior.local-agent"}
_Level = namedtuple("_Level", "level method entry")  # the level a name comes from, how, and the list entry


@dataclass(frozen=True)
class Attribution:
    """entry: the lists entry named, or None; certainty: certain or likely; method: signature, ip, rdns,
    product-rule, declared, extension-trace or automation-trace; category: without a name, see the module docstring;
    reasons: why (outranked or disagreeing names, a name taken from a trace, the category); form: the form the agent
    acted in: for a name a rule gave, the rule's (env_rules.json "form": cloud_browser, extension); with category
    infrastructure, what else the evidence shows (automated, extension or cloud_browser); else None. row: the Agent
    row the verdict shows, the one the class gave unless a name-only trace (level 6) named the agent: then its
    product's row, since naming the product says which form it acts in."""

    entry: dict = None
    certainty: str = None
    method: str = None
    category: str = None
    reasons: tuple = ()
    form: str = None
    row: str = None


def _trace_method(hits):
    """How a trace that suggests a product found it: an extension's own trace, else a rule on the product's machine."""
    return "extension-trace" if all(hit.kind == EXTENSION for hit in hits) else "product-rule"


def name_only(hits):
    """The weak hits that suggest a product: they name an agent the other layers found (level 6) and back no class."""
    return [hit for hit in hits if hit.strength == WEAK and hit.suggests]


def strong_name(identity, hits, lists_, rule=None):
    """A verified name, else the product all product rules agree on, else a declared one, else a tool anyone runs whose
    browser a person can act in too (rule: verdict.json "mixed", its "person_can_act") that the session declares, which
    names the agent as its rule or its signature would: the first when it declares several, any of which gives the
    class the same way (None if impersonated); a browser people also use by hand is none of them (see the module
    docstring)."""
    if identity.status == VERIFIED:
        return identity.entry
    products = [entry for entry in _distinct(_entries(lists_, [hit.names for hit in hits
                                                                 if hit.kind == PRODUCT and hit.names]))
                if not entry.get("browser")]
    if len(products) == 1:
        return products[0]
    declared = None if _is_browser(identity.entry) else identity.entry
    acting = _acting(identity, rule)
    return declared or (acting[0] if acting else None)


def _acting(identity, rule):
    """The tools anyone runs whose browser a person can act in too (rule: verdict.json "mixed", its "person_can_act")
    that the session declares; none when a name is impersonated."""
    if identity.status == IMPERSONATION:
        return []
    return [entry for entry in identity.generic if entry["id"] in (rule or {}).get("person_can_act", {})]


def browser_rules(hits, lists_):
    """The hard product rules among the hits that name a browser people also use by hand."""
    return [hit for hit in hits if hit.strength == HARD and hit.kind == PRODUCT and hit.names
            and _is_browser(lists_.name(hit.names))]


def unexplained(hits, identity):
    """The hits, without those the browser the session declares matches by design (its list entry's by_design)."""
    explained = set((identity.declared or {}).get("by_design") or ())
    return [hit for hit in hits if hit.rule not in explained]


def class_evidence(identity):
    """The kinds of evidence the name and verification layers give the class: a browser's declared name gives none,
    the published agent range its address is in still counts; a tool anyone runs that the session declares gives a
    declared name's when they give nothing else, whatever names the class (beside a product rule, which is as sure,
    the confidence is the same)."""
    kinds = list(identity.evidence)
    if _is_browser(identity.entry) and identity.status != VERIFIED:
        kinds = [kind for kind in kinds if kind != DECLARED]
    return kinds or [DECLARED] * bool(identity.generic)


def row_of(named, identity, browsers, lists_):
    """The Agent row of the name the class rests on, else of the browser the page is open in, else None."""
    declared = [identity.declared] if _is_browser(identity.declared) else []
    found = _distinct(declared + _entries(lists_, [hit.names for hit in browsers]))
    shown = named or (found[0] if len(found) == 1 else None)
    return (shown or {}).get("row")


def env_reasons(hits, neutral, naming=None):
    """The environment layer's reasons. A hit in neutral says something for neither side: a browser's own product rule
    says where the page is open, and a soft trace that does not count beside evidence that does was only seen
    (verdict.py). A tool's defaults (a weak hit that names a tool) say something only when they gave the verdict its
    name (naming)."""
    named_by_default = naming is not None and naming.method == TOOL_DEFAULT
    return [dict(env_reason(hit), tone=NO_TONE) if hit in neutral else env_reason(hit) for hit in hits
            if not (hit.strength == WEAK and hit.names) or (named_by_default and hit.names == naming.entry["id"])]


def attribute(identity, cls, row, traces, automation, lists_, settings=None, marked=False, hits=(), indicated=False):
    """The Attribution of a session whose class is already decided (see the module docstring)."""
    settings = settings or datafiles.load(SETTINGS_FILE)
    rule = settings["attribution"]
    if cls == BOT:
        level, method = ("verified", identity.via) if identity.status == VERIFIED else (DECLARED, DECLARED)
        return Attribution(identity.entry, rule["certainty"][level], method)
    if cls not in (AGENT, MIXED):
        return Attribution(row=row)
    namers = name_only(traces)  # level 6: only when no level above finds a name
    traces = [hit for hit in traces if hit not in namers]
    # a tool a person can act in names the class (strong_name) before a browser's own name, as its product rule would
    acting = _acting(identity, settings.get("mixed")) if _is_browser(identity.declared) else []
    levels = (("verified", identity.via, [identity.entry] if identity.status == VERIFIED else []),
              ("product_rule", "product-rule",
               _agents_first(_entries(lists_, [h.names for h in traces if h.kind == PRODUCT]))),
              ("automation_trace", DECLARED, acting),
              (DECLARED, DECLARED, [identity.declared] if identity.declared and identity.status != IMPERSONATION
               else []),
              ("extension_trace", "extension-trace", _entries(lists_, [h.suggests for h in traces])),
              ("automation_trace", "automation-trace", _entries(lists_, [h.names for h in automation])),
              ("automation_trace", DECLARED, [e for e in identity.generic if e["id"] not in rule["not_tools"]]),
              ("automation_trace", TOOL_DEFAULT, _entries(lists_, [h.names for h in hits if h.strength == WEAK])
               if row == AUTOMATED_ROW else []))
    name_only_level = len(levels)  # the level the name-only traces give, when they give one
    if not any(_distinct(entries) for _, _, entries in levels) and not _claims_a_name(identity, rule):
        levels += (("extension_trace", _trace_method(namers), _entries(lists_, [hit.suggests for hit in namers])),)
    pointed = marked or indicated or _claims_a_name(identity, rule) or any(h.rule in rule["tool_traces_without_a_name"]
                                                              or h.kind in (PRODUCT, EXTENSION) or h.suggests
                                                              for h in hits)  # a product's machine points too
    chosen, chosen_at, reasons, tool_traces, disputed = None, None, [], False, False
    for at, (level, method, entries) in enumerate(levels):
        # once the tools' own traces disagree, no later tool evidence names one; a tool's defaults (a weak trace) name
        # it only when no other evidence points to any name and a hard trace shows the browser is automated
        skip = (level == "automation_trace" and disputed) or (method == TOOL_DEFAULT and (pointed or not automation))
        named = [] if skip else _distinct(entries)
        if method == TOOL_DEFAULT and len(named) > 1:
            named = []  # several tools' defaults name none, and no reason says the visitor reported a name
        pointed = pointed or bool(named)
        tool_traces = tool_traces or (level == "automation_trace" and bool(named))
        disputed = disputed or (level == "automation_trace" and len(named) > 1)
        if len(named) > 1:
            reasons.append(reason("name.disagree", None, [e["id"] for e in named],
                                  names=", ".join(sorted(e["id"] for e in named))))
        elif named and chosen is None:
            chosen, chosen_at = _Level(level, method, named[0]), at
            # a name-only trace backs no class, so its environment layer finds no agent: the reason why the agent has
            # this name is said in no side's tone, which the page shows whatever the layer concluded
            neutral = {"tone": NO_TONE} if at == name_only_level else {}
            reasons += [dict(said, **neutral) for said in _naming_reasons(level, method, named[0])]
        elif named and named[0]["id"] != chosen.entry["id"]:
            reasons.append(reason("name.outranked", None, named[0]["id"], other=named[0]["name"],
                                  name=chosen.entry["name"], other_method=method,
                                  method=chosen.method))
    category = None if chosen else _category(identity, row, traces)
    form = _seen(row, traces) if category == INFRASTRUCTURE else None
    category_reason = CATEGORY_REASONS.get(AUTOMATED_ROW if row == AUTOMATED_ROW else category)
    if marked and category_reason == CATEGORY_REASONS[LOCAL_AGENT]:
        category_reason = None  # an indicator in the page said an agent worked: behaviour is not alone
    if chosen and (tool_traces or chosen_at == name_only_level):
        category_reason = None  # a tool's or a product's own trace chose the name: no sentence may say no tool shows
    if category_reason:  # an agent range already has its reason from the verification layer
        reasons.append(reason(category_reason))
    if chosen:
        named_row = chosen.entry.get("row") if chosen_at == name_only_level else None
        return Attribution(chosen.entry, rule["certainty"][chosen.level], chosen.method, None, tuple(reasons),
                           form=_rule_form(chosen, traces + namers), row=named_row or row)
    return Attribution(category=category, reasons=tuple(reasons), form=form, row=row)


def env_candidates(hits, settings, naming=None):
    """Names the environment layer points to: product rules, automation tools, extensions' own traces, and a tool's
    defaults (a weak hit) when they gave the verdict its name (naming: attribute()'s Attribution)."""
    levels, out, defaults = settings["confidence"]["evidence"], [], []
    named_by_default = naming is not None and naming.method == TOOL_DEFAULT
    for hit in hits:
        if hit.strength == WEAK and hit.names:
            if named_by_default and hit.names == naming.entry["id"]:
                defaults.append({"name": hit.names, "layer": "environment", "method": TOOL_DEFAULT,
                                 "certainty": settings["attribution"]["certainty"]["automation_trace"],
                                 "evidence": {"rule": hit.rule}})
            continue
        if hit.names:
            method, kind = ("product-rule", "product_rule") if hit.kind == PRODUCT else ("automation-trace", "hard_env")
        elif hit.suggests:
            method, kind = _trace_method([hit]), "extension_trace"
        else:
            continue
        out.append({"name": hit.names or hit.suggests, "layer": "environment", "method": method,
                    "certainty": levels[kind], "evidence": {"rule": hit.rule}})
    listed = {candidate["name"] for candidate in out}  # the labels table keeps one row per name: a trace's comes first
    return out + [candidate for candidate in defaults if candidate["name"] not in listed]


def _claims_a_name(identity, rule):
    """Whether the name layer points to a name: a claim other than a browser's own mode (not_tools), names that
    conflict, a signer the lists don't know or that doesn't match, or a name a failed check unmasked."""
    return (bool(identity.impersonating) or any(r.get("id") in CLAIM_REASONS for r in identity.reasons)
            or any(candidate["name"] not in rule["not_tools"] for candidate in identity.candidates))


def _entries(lists_, ids):
    return [entry for entry in (lists_.name(list_id) for list_id in ids if list_id) if entry]


def _distinct(entries):
    seen, out = set(), []
    for entry in entries:
        if entry and entry["id"] not in seen:
            seen.add(entry["id"])
            out.append(entry)
    return out


def _is_browser(entry):
    return bool(entry and entry.get("browser"))


def _agents_first(entries):
    """The entries that are no browser people also use by hand, else all of them: a browser's own product rule names
    the agent only when no other product rule does (strong_name leaves it out the same way)."""
    return [entry for entry in entries if not _is_browser(entry)] or entries


def _naming_reasons(level, method, entry):
    if level == "extension_trace":
        return [reason("name.from-trace", "page", entry["id"], name=entry["name"])]
    if level == "automation_trace":
        return [reason("name.tool", None, entry["id"], name=entry["name"], method=method)]
    return []


def _rule_form(chosen, traces):
    """The form the rules that gave the name say the product acted in (env_rules.json "form"), when they agree; None
    for a name no rule gave, or rules that say none or differ."""
    if chosen.level == "product_rule":
        named = [hit for hit in traces if hit.kind == PRODUCT and hit.names == chosen.entry["id"]]
    elif chosen.level == "extension_trace":
        named = [hit for hit in traces if hit.suggests == chosen.entry["id"]]
    else:
        return None
    forms = {env_rules.load_rules().rule(hit.rule).form for hit in named}
    return forms.pop() if len(forms) == 1 else None


def _seen(row, traces):
    """What the evidence shows of an agent no name fits: automated, extension or cloud_browser; None when none."""
    kinds = {hit.kind for hit in traces}
    if row == AUTOMATED_ROW:
        return "automated"
    if EXTENSION in kinds:
        return "extension"
    return "cloud_browser" if CLOUD_HOST in kinds else None


def _category(identity, row, traces):
    if identity.infrastructure:
        return INFRASTRUCTURE
    return _seen(row, traces) or LOCAL_AGENT

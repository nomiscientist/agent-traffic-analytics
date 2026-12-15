"""One conclusion per session from the four layers: class, Agent row, name, confidence, segments and reasons.

The synthesis of our research on agent signals: four layers (name, verification, environment, behaviour), signatures
name the infrastructure but never who acts at a moment, and only a certain name makes a Bot. Its conflict table is
the specification and tests/test_verdict.py pins it rule by rule (the browser names: test_verdict_browsers.py).

 0  Exclusion (verdict_exclusion.py). A page requested as a prefetch or prerender (Sec-Purpose) keeps its page half,
    but its server half is not used, and so it is when the page itself says so (prerendered, or delivered from a
    prefetch) and its request does not; a page prerendered and never shown is left out; a session with no page left is
    no visit ("excluded").
 1, 2  Name and verification: verdict_identity.py. A verified signature or published range names the infrastructure
    (certain), never who acts at a given moment; a failed check is impersonation: no name, Automated browser. A log
    line's signature kept apart is read both kept apart and counted, and the tab keeps the reading kept apart only
    where it is no more of an Agent's, in the tab and in its visit (verdict_readings.py).
 3  Bot: a listed program that is not an agent, its name not impersonated, is a Bot (verified or self-reported
    only) and the behaviour model is not run. Guessed patterns never make a Bot.
 4  Environment: hard automation and spoofing traces are not overturned by behaviour: an Agent, never Mixed, in its
    name's row (attribute.py), else the Automated browser row; so is a tool anyone runs that the session declares when
    nothing else names it, unless a person can act in its browser too (verdict.json "mixed" "person_can_act": Cloudflare
    Browser Run's Live View): then it names the agent, as its rule or its signature would (attribute.strong_name). Any
    other hard trace (a product rule, an extension acting on the page) says an agent is here, like a signature: a human
    may take over; a rule naming a browser people also use by hand only names it. Soft traces count only with company:
    another trace that is not weak (a family of rules is one kind and needs a trace of another: verdict_soft.py), or the
    behaviour model judging an agent; alone, human behaviour gives Human and anything else Not sure. Weak traces only go
    in reasons, or name an agent found otherwise. Rule 9 still shows such an Agent as a Human when its chances, the
    behaviour layer's included, lean to a person.
 5  Behaviour (the behaviour model through behavior.py): with agent evidence (a name, a signature, a trace), a long
    enough human run (verdict.json "mixed") makes the session Mixed, whatever the agent did there (a page whose agent
    took no action of its own says the agent was in the browser: api/session.py); a name in "mixed" "handoff_only" (its
    own cloud browser) also needs an agent's part and a hand-off, else Agent; without agent evidence, Mixed needs both a
    long enough human run and an agent's part with enough clicks or inputs of its own, and the session is a Human when
    the agent's part has not (its scrolling and pointer movement alone never make one); a hand-off lies between them,
    and the timeline marks it. Behaviour alone judging an agent is "possibly an agent on the visitor's own computer": AI
    in a real browser, no name. Assistive-tool signs keep the behaviour's agent judgement from counting (Not sure). Only
    weak signals: Human. A phone or tablet, which the model does not run on: verdict_touch.py.
 6  Confidence (verdict.json "confidence"): certain, likely, possible or unsure.
 7  Crawler-like patterns (crawler.py) and the other weak signals (weak.py) only add reasons.
 8  Each of the interface's four layers gets a state; a layer that did not run says why. The name layer's is the
    list category of the name the session goes by; an impersonated name is an agent's, whatever its list says.
 9  Sides (verdict_sides.py): the class and its percent never say opposite things. An Agent or a Human + agent whose
    agent's chance is under 50% is a Human, at 100 less that percent; a Human whose own chance is under 50% is a Human
    on limited evidence (no percent): never towards an agent.
The name, or the category when no product can be named, comes from attribute.py (its name priority).

    decide(evidence, settings=None, lists_=None) -> verdict (a dict, below)
    needs_behavior(evidence, settings=None, lists_=None) -> (False, "bot" | "excluded") or (True, None)
    exclusion(pages, settings) -> (pages left out, pages whose server half is not used, reasons), rule 0's indexes
                 (verdict_exclusion.py)
    judge(evidence, raw=None, rrweb=None, model=None, settings=None, lists_=None) -> decide() after behavior.run()

Evidence, one session, every layer's result already computed (nothing here reads the database or the network):
    mode         "local" (every visit is 127.0.0.1: no verification layer) or "server"
    pages        [{"t": start ms, "sp": the server half's Sec-Purpose, "prerendered": bool, "shown": bool,
                 "in_advance": "prerender" | "prefetch" when the page itself says the browser requested it in advance
                 and it has server data}], in the order of env_signals' pages (the page indexes of the environment
                 hits)
    user_agents  {"page" | "collector" | "server": [User-Agent]}; platform: navigator.platform
                 (verdict_identity.claims_from_signals() reads both from env_signals' dict)
    signatures   {"collector" | "server" | "elsewhere": webbotauth.Verification}: the server half carries
                 Signature-Agent only; elsewhere is a log line's kept apart (evidence.py, verdict_readings.py)
    network      lists.match_ip() of the address, None if none or a CDN's (address_check); rdns: {"name", "verified"}
    env          env_rules.evaluate() of the session's signals; None when it recorded none (cake 0.3.x)
    behavior     behavior.run()'s result, None when it did not run; touch, touch_fits, touch_failed: verdict_touch.py
    marks        markers.turn_spans() of the session's signals: when an agent product's indicator said its agent was
                 working, which judge() hands to the behaviour timeline (it gives those actions to the agent)
    assistive    behavior.assistive_signs(); visits: start ms of the same network's earlier sessions
    weak         weak.facts() of the session (evidence.py adds address_sessions), None when not read

Verdict:
    class        human | agent | mixed | not_sure | too_little_data | bot | excluded
    row          "ai" (AI in a real browser) or "automated" (Automated browser) for agent and mixed, else None
    judging      the judging.en.json class whose sentence explains it (JUDGING_KEYS): an agent's by its Agent row, named
                 or not (a name is the third level, never a class of its own)
    name, display_name, operator, kind       the list entry of a named agent or bot, else None (operator also for
                 an operator's agent range); name_certainty: certain | likely; name_method: how it was named
    category     without a name: infrastructure | automated | extension | cloud_browser | local_agent (attribute.py):
                 where it runs, which its reasons say; form: the form it acted in (attribute.Attribution), or None
    verification verified | self_reported | unverifiable | impersonation for a declared name, else None
    impersonating the list id a failed check unmasked; confidence: certain | likely | possible | unsure (or None)
    segments     [{"who", "model_who", "start", "end", "n", "p"}]: behaviour runs, "who" as the class decides it
    human_run    whether one of them is a human's run long enough to count for Human + agent (verdict_runs.long_runs)
    shares       {"human", "agent", "unsure"}: shares of the actions by "who"; handoffs: Mixed only
    layers       {"name" | "verify" | "environment" | "behavior": {"state", "why"?, "leans", "percent"}}, as the
                 interface reads them; percent: the chance of the side it leans to (1 to 99; None: it leans nowhere)
    percent      the chance the class is right (confidence.py, 1 to 99); None: not_sure, too_little_data, excluded
    reasons      [{"id", "layer", "source", "value", "grade", "tone", "text", ...}], layer by layer
    candidates   [{"name", "layer", "method", "certainty", "evidence"}]: every name a layer found (labels table)
"""
from agentcake import datafiles
from agentcake.detect import (attribute, behavior, confidence, crawler, lists, model as behavior_model,
                              verdict_identity, verdict_marks, verdict_readings, verdict_runs, verdict_sides,
                              verdict_soft, verdict_touch, weak)
from agentcake.detect.verdict_exclusion import exclusion, usable_hits
from agentcake.detect.verdict_identity import IMPERSONATION, SELF_REPORTED, VERIFIED
from agentcake.detect.verdict_text import reason
from agentcake.units import MS_PER_S, PERCENT

SETTINGS_FILE = "data/verdict.json"
HUMAN, AGENT, MIXED, NOT_SURE, TOO_LITTLE, BOT, EXCLUDED = (
    "human", "agent", "mixed", "not_sure", "too_little_data", "bot", "excluded")
UNSURE, NO_HIT, OFF = "unsure", "no_hit", "off"
AI_ROW, AUTOMATED_ROW = "ai", "automated"
JUDGING_KEYS = ("human", "agent_ai", "agent_automated", "bot", "mixed", "too_little_data", "not_sure", "excluded")
HARD, SOFT, WEAK = "hard", "soft", "weak"
PRODUCT, EXTENSION, CLOUD_HOST = "product", "extension", "cloud_host"
PAGE = "page"
LAYER_ORDER = ("exclusion", "name", "verify", "environment", "behavior", "weak")
INTERFACE_LAYERS = ("name", "verify", "environment", "behavior")  # web/src/data/schema/session.schema.json
STRENGTH_ORDER = (HARD, SOFT, WEAK)
WHO = (HUMAN, AGENT, UNSURE)
SOFT_KIND_EVIDENCE = {CLOUD_HOST: "cloud_host", EXTENSION: "extension_trace"}


def load_settings():
    return datafiles.load(SETTINGS_FILE)


def needs_behavior(evidence, settings=None, lists_=None):
    """Whether the behaviour model should run: not for a session with no page left, nor for a Bot known by name."""
    settings = settings or load_settings()
    if _left_out(evidence, settings) is not None:
        return False, EXCLUDED
    if _is_bot(verdict_identity.identify(verdict_readings.counted_reading(evidence), lists_, settings)):
        return False, BOT  # a Bot either way: a Script bot stays one (verdict_readings.chosen)
    return True, None


def judge(evidence, raw=None, rrweb=None, model=None, settings=None, lists_=None):
    """decide() after running the behaviour layer on the session's events when it needs it (needs_behavior)."""
    needed, _ = needs_behavior(evidence, settings, lists_)
    result = behavior.run(raw=raw, rrweb=rrweb, touch=bool(evidence.get("touch")), model=model,
                          turns=evidence.get("marks") or ()) if needed else None
    assistive = behavior.assistive_signs(raw, settings) if raw else None
    return decide(dict(evidence, behavior=result, assistive=assistive), settings, lists_)


def decide(evidence, settings=None, lists_=None):
    """The verdict of one session's evidence (see the module docstring); with a log line's signature kept apart, of
    the line kept apart and counted, the one verdict_readings.chosen() keeps (or the line kept apart read again
    without the cloud browser's rule, verdict_readings.without_cloud_rule). Rule 0 comes first: a session with no page
    left reads no signature."""
    settings = settings or load_settings()
    lists_ = lists_ or lists.current()
    left_out = _left_out(evidence, settings)
    if left_out is not None:
        return confidence.annotate(_excluded(left_out), evidence)
    found = [_decided(each, settings, lists_) for each in verdict_readings.of(evidence)]
    if len(found) == 1:
        return found[0]
    return verdict_readings.chosen(*found, again=lambda: _decided(  # the line kept apart: the evidence itself
        evidence, verdict_readings.without_cloud_rule(settings), lists_))


def _left_out(evidence, settings):
    """Rule 0's reasons when no page of the session is left (it is no visit), else None."""
    pages = evidence.get("pages") or []
    dropped, _, reasons = exclusion(pages, settings)
    return reasons + [reason("exclude.all")] if pages and len(dropped) == len(pages) else None


def _decided(evidence, settings, lists_):
    pages = evidence.get("pages") or []
    dropped, no_server, reasons = exclusion(pages, settings)
    env = evidence.get("env")  # None: the session recorded no environment signals (cake 0.3.x)
    identity = verdict_identity.identify(evidence, lists_, settings)
    if _is_bot(identity):  # a Bot known by name is judged without the behaviour model, whatever ran (needs_behavior)
        evidence = dict(evidence, behavior=None)
    hits = attribute.unexplained(usable_hits(env.hits if env else (), dropped, no_server), identity)
    kept = [page.get("t") for index, page in enumerate(pages) if index not in dropped]
    crawler_like = crawler.reason(crawler.patterns(kept, evidence.get("network"), evidence.get("visits") or (),
                                                   settings), settings)
    after = ([crawler_like] if crawler_like else []) + weak.reasons(evidence.get("weak"), settings)

    def decided(side):  # with its percents; its class the rules' (None) or the side the chances give (rule 9)
        case = _Case(identity, hits, evidence, settings, lists_, side)
        said = reasons + list(identity.reasons) + attribute.env_reasons(hits, case.neutral, case.naming) + case.reasons
        candidates = list(identity.candidates) + attribute.env_candidates(hits, settings, case.naming)
        return confidence.annotate(_verdict(case, said + after, candidates, settings), evidence, read_as=case.ruled)
    return verdict_sides.shown(decided)


def _excluded(reasons):
    return {"class": EXCLUDED, "row": None, "judging": EXCLUDED, "name": None, "display_name": None,
            "operator": None, "kind": None, "name_certainty": None, "name_method": None, "category": None, "form": None,
            "verification": None, "impersonating": None, "confidence": None,
            "segments": [], "human_run": False, "shares": verdict_runs.shares([]), "handoffs": [],
            "layers": {layer: {"state": OFF, "why": EXCLUDED} for layer in INTERFACE_LAYERS},
            "reasons": reasons, "candidates": []}


def _is_bot(identity):
    """A listed program that is not an agent; an impersonated name never reaches here (identify() drops it)."""
    return bool(identity.entry) and identity.entry["category"] == BOT


# ---------------------------------------------------------------- rules 3 to 5: the class
class _Case:
    """The class of one session and what it rests on: cls, row, the kinds of evidence (kinds), reasons; naming is
    attribute.py's name for it; reading: the behaviour reading whose runs it reads (verdict_runs.takeover_reading).
    side: the class the chances give instead of the rules' (rule 9), or None."""

    def __init__(self, identity, hits, evidence, settings, lists_, side=None):
        self.identity, self.settings, self.lists = identity, settings, lists_
        self.result, self.assistive = evidence.get("behavior"), evidence.get("assistive")
        self.env_recorded = evidence.get("env") is not None
        # when the session began: its earliest page (the page order follows page numbers, which a session begun on an
        # open page starts again from 1 after it)
        self.session_start = min((page["t"] for page in evidence.get("pages") or [] if page.get("t")), default=None)
        overruling = settings["overruling_kinds"]
        self.overruling = [h for h in hits if h.strength == HARD and h.kind in overruling]
        self.browsers = attribute.browser_rules(hits, lists_)  # they name where the page is open, never who acts
        self.present = [h for h in hits if h.strength == HARD and h.kind not in overruling and h not in self.browsers]
        self.soft = [h for h in hits if h.strength == SOFT]
        self.real_touch = verdict_touch.human(evidence, identity, self.browsers)  # a real phone or tablet, no finding
        self.reasons, self.traces, self.namers, self.reading = [], [], attribute.name_only(hits), self.result
        self.cls, self.row, self.kinds = self._classify()
        self.ruled, self.side = self.cls, side  # the class the rules found; the side the chances give instead (rule 9)
        if side:
            self.cls, self.row, self.kinds = side, None, ["behavior"] * (side == HUMAN)
            self.reasons = verdict_sides.recast(side, self.reasons)
        self.naming = attribute.attribute(identity, self.cls, self.row, self.traces, self.overruling, lists_, settings,
                                          marked=bool(((self.result or {}).get("timeline") or {}).get("marks")), hits=hits,
                                          indicated=bool(evidence.get("marks")))
        self.reasons = self._behavior_reasons(evidence) + self.reasons + list(self.naming.reasons)

    @property
    def verdict(self):
        return (self.result or {}).get("verdict")

    @property
    def runs(self):
        return ((self.reading or {}).get("timeline") or {}).get("runs") or []

    @property
    def handoffs(self):
        return ((self.reading or {}).get("timeline") or {}).get("handoffs") or []

    def long_runs(self, who):
        """The runs of `who` that count as one side of a Mixed session (verdict_runs.py, verdict.json "mixed")."""
        return verdict_runs.long_runs(self.runs, who, self.settings["mixed"])

    def _classify(self):
        identity, says_agent, self.counted = self.identity, self.verdict == AGENT and not self.assistive, []
        self.neutral = self.browsers  # the hits said in no side's tone: a browser's own rule, a soft trace only seen
        if self.assistive and self.verdict == AGENT:
            self.reasons.append(reason("behavior.assistive", PAGE, self.assistive))
        if _is_bot(identity):
            self.reasons.append(reason("behavior.not-run-bot"))
            return BOT, None, list(identity.evidence)
        self.counted, seen = verdict_soft.weighed(self.soft, self.overruling + self.present, says_agent, self.settings)
        traces, self.neutral = self.present + self.counted, self.browsers + seen  # a soft trace needs company
        self.traces = traces + self.browsers + self.namers  # what names the agent: a browser's rule, a name-only trace
        named = attribute.strong_name(identity, self.present, self.lists, self.settings["mixed"])
        if self.overruling or identity.status == IMPERSONATION or (identity.generic and not named):
            return self._automated(named)
        if named or identity.infrastructure or traces:
            kinds = attribute.class_evidence(identity) + [self._trace_kind(h) for h in traces] + ["behavior"] * says_agent
            row = attribute.row_of(named, identity, self.browsers, self.lists) or _env_row(traces, self.settings) or AI_ROW
            self.reading, said = verdict_runs.takeover_reading(self.result, says_agent, named, self.assistive,
                                                               self.settings["mixed"])
            return verdict_runs.with_agent(self.runs, self.handoffs, said, named, self.settings["mixed"],
                                           self.reasons), row, kinds
        if self.soft:
            self.reasons.append(reason("env.soft-alone"))
            return (HUMAN, None, ["behavior"]) if self.verdict == HUMAN else (NOT_SURE, None, [])
        return self._behavior_alone()

    def _trace_kind(self, hit):
        if hit.strength == HARD:
            return "product_rule" if hit.kind == PRODUCT else "hard_env"
        return SOFT_KIND_EVIDENCE.get(hit.kind, "soft_env")

    def _automated(self, named):
        """Rule 4's hard automation, an impersonated name or a tool anyone runs: no behaviour rule overturns it."""
        kinds = attribute.class_evidence(self.identity) + ["hard_env"] * bool(self.overruling)  # a browser's name: none
        row = attribute.row_of(named, self.identity, self.browsers, self.lists) or AUTOMATED_ROW
        if self.verdict == HUMAN:  # only the model's own conclusion is "judged the session human"
            self.reasons.append(reason("behavior.overruled"))
        return AGENT, row, kinds

    def _behavior_alone(self):
        verdict = self.verdict
        if self.assistive and verdict == AGENT:
            return NOT_SURE, None, []
        if self.long_runs(HUMAN) and verdict == AGENT:  # beside a human's, a confirmed agent part that acted
            return (MIXED, AI_ROW, ["behavior"]) if self.long_runs(AGENT) else (HUMAN, None, ["behavior"])
        if verdict == AGENT:  # an agent run that clicked or typed: scrolls and moves alone make none (O16 (b))
            return (AGENT, AI_ROW, ["behavior"]) if verdict_runs.agent_acted(self.runs) else (NOT_SURE, None, [])
        if verdict == HUMAN or self.real_touch:  # the model judged nothing on a phone or tablet: no behaviour kind
            return HUMAN, None, ["behavior"] * (verdict == HUMAN)
        return (NOT_SURE if verdict == UNSURE else TOO_LITTLE), None, []

    def _model_said(self, result):
        """The behaviour model's verdict in words: its share of segments, and for an agent what decided it (with the
        kinds of agent evidence it saw, which its words name)."""
        pct = {f"{who}_pct": round(share * PERCENT) for who, share in _segment_shares(result).items()}
        if result["verdict"] == AGENT:
            return reason("behavior.agent", PAGE, result["basis"], basis=list(result.get("basis") or ["rules"]),
                          kinds=list(result["evidence"].get("agent_kinds") or []), **pct)
        one_kind = result["evidence"].get("one_kind")
        if result["verdict"] == UNSURE and one_kind:  # agent evidence of one kind only (model.py corroboration)
            return reason("behavior.one-kind", PAGE, one_kind, kind=one_kind)
        said = {HUMAN: "behavior.human", UNSURE: "behavior.unsure"}[result["verdict"]]
        return reason(said, PAGE, result["verdict"], **pct)

    def _behavior_reasons(self, evidence):
        result = self.result
        if result is None or self.cls == BOT:
            return []
        if result["verdict"] == TOO_LITTLE:
            if result["evidence"].get("reason") == "touch":
                return verdict_touch.reasons(evidence, self.cls)
            minimum = behavior_model.load_params()["min_actions"]
            return [reason("behavior.too-little-data", PAGE, result["n_actions"], n=result["n_actions"], min=minimum)]
        out = [self._model_said(result)] + self._indicator_reasons(result)
        if self.cls == MIXED:
            start = self.session_start or min(r["start"] for r in self.runs)
            out += [reason("behavior.handoff", PAGE, h["t"], to=h["to"], at=max(0, int((h["t"] - start) // MS_PER_S)),
                           **{"from": h["from"]}) for h in self.handoffs]  # whole seconds down, as markers.clock
        elif self.cls in (AGENT, HUMAN):
            out += verdict_runs.short_reasons(self.runs, self.cls, self.settings["mixed"])
        elif self.cls == NOT_SURE and result["verdict"] == AGENT:
            out += verdict_runs.unacted_reasons(self.runs, self.settings["mixed"])
        return out

    def _indicator_reasons(self, result):
        """One reason per turn span the timeline was given (an indicator said its agent was working), with its times
        from the session's start (verdict_marks.py)."""
        spans = (result.get("timeline") or {}).get("marks") or []
        if not spans:
            return []
        start = self.session_start or min([r["start"] for r in self.runs] + [s["from"] for s in spans])
        return verdict_marks.reasons(result["timeline"], start)


def _segment_shares(result):
    """The model's own shares of its action segments (judge_session's evidence), else the timeline's."""
    found = {who: result["evidence"].get(f"{who}_share") for who in WHO}
    return found if None not in found.values() else result["timeline"]["shares"]


def _env_row(hits, settings):
    rows = {settings["env_rows"][hit.kind] for hit in hits}
    return AI_ROW if AI_ROW in rows else (AUTOMATED_ROW if rows else None)


# ---------------------------------------------------------------- rules 6 and 8: the result
def _confidence(case, settings):
    levels, table = settings["confidence"]["levels"], settings["confidence"]["evidence"]
    if case.cls in (NOT_SURE, TOO_LITTLE) or not case.kinds:
        return levels[-1]
    best = min(levels.index(table[kind]) for kind in case.kinds)
    if case.cls == MIXED:
        best = max(best, levels.index(table["behavior"]))
    return levels[best]


def _layers(case):
    identity, result = case.identity, case.result
    # an impersonated name (never an entry too) is an automation lying about what it is (rules 1 to 3): not a Bot
    name_state = (identity.entry["category"] if identity.entry and not identity.entry.get("browser")
                  else AGENT if identity.impersonating or identity.generic else NO_HIT)
    counted = case.overruling or case.present or case.counted  # a name backs no soft trace
    environment = {"state": AGENT if counted else (UNSURE if case.soft else NO_HIT)}
    if not case.env_recorded:
        environment = {"state": OFF, "why": "not_recorded"}
    if result is None or case.cls == BOT:
        behavior_layer = {"state": OFF, "why": BOT if case.cls == BOT else "no_events"}
    elif result["verdict"] == TOO_LITTLE:
        behavior_layer = {"state": UNSURE, "why": result["evidence"].get("reason")}
    else:
        # Human + agent only in a session that is one (hand-offs) where behaviour saw both sides; rule 9's Human, human
        said = result["verdict"]
        both = verdict_runs.both_sides(case.runs, said == AGENT, case.settings["mixed"])
        behavior_layer = {"state": HUMAN if case.side == HUMAN else MIXED if case.cls == MIXED and both else said}
    return {"name": {"state": name_state}, "verify": identity.verify_layer, "environment": environment,
            "behavior": behavior_layer}


def _verdict(case, reasons, candidates, settings):
    naming, identity = case.naming, case.identity
    entry = naming.entry
    segments = verdict_runs.segments(case.runs, case.cls) if case.cls != BOT else []
    verification = None
    if identity.status == IMPERSONATION:
        verification = IMPERSONATION
    elif entry and identity.entry and entry["id"] == identity.entry["id"]:
        verification = SELF_REPORTED if (case.cls == BOT and identity.status != VERIFIED) else identity.status
    judging = case.cls if case.cls != AGENT else ("agent_automated" if case.naming.row == AUTOMATED_ROW else "agent_ai")
    operator = entry.get("operator") if entry else (identity.infrastructure or {}).get("operator")
    rank = {layer: i for i, layer in enumerate(LAYER_ORDER)}
    ordered = sorted(reasons, key=lambda r: (rank[r["layer"]], STRENGTH_ORDER.index(r.get("strength", HARD))))
    return {"class": case.cls, "row": case.naming.row if case.cls in (AGENT, MIXED) else None, "judging": judging,
            "name": entry["id"] if entry else None, "display_name": entry["name"] if entry else None,
            "operator": operator, "kind": entry["kind"] if entry else None, "name_certainty": naming.certainty,
            "name_method": naming.method, "category": naming.category, "form": naming.form, "verification": verification,
            "impersonating": identity.impersonating["id"] if identity.impersonating else None,
            "confidence": _confidence(case, settings), "segments": segments, "shares": verdict_runs.shares(segments),
            "handoffs": list(case.handoffs) if case.cls == MIXED else [], "layers": _layers(case),
            "reasons": ordered, "candidates": candidates, "human_run": bool(segments and case.long_runs(HUMAN))}

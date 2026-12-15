"""What the lists say of an entry of names.json, as lists.py's lookups (match_ua, name, signer and the others) give it:

    describe(kinds, entry, matched=None) -> {id, name, operator, category: agent | bot, kind, kind_label, row, evidence,
                                            sources, browser, by_design, matched}, as lists.py's docstring says
    conflict(kinds, entries)             -> the same for several names declared at once, which name none: id None, and
                                            `conflict` with their ids; category and kind stay when they all agree

`kinds` is kinds.json "kinds", by kind.
"""


def describe(kinds, entry, matched=None):
    kind = kinds[entry["kind"]]
    return {"id": entry["id"], "name": entry["name"], "operator": entry.get("operator"),
            "category": kind["category"], "kind": entry["kind"], "kind_label": kind["label"],
            "row": kind.get("row"), "evidence": entry.get("evidence", "listed"), "sources": list(entry["sources"]),
            "browser": bool(kind.get("browser")), "by_design": list(entry.get("by_design", ())), "matched": matched}


def conflict(kinds, entries):
    declared = {entry["kind"] for entry in entries}
    categories = {kinds[kind]["category"] for kind in declared}
    kind = declared.pop() if len(declared) == 1 else None
    return {"id": None, "name": None, "operator": None,
            "category": categories.pop() if len(categories) == 1 else None, "kind": kind,
            "kind_label": kinds[kind]["label"] if kind else None,
            "row": kinds[kind].get("row") if kind else None, "evidence": "conflict",
            "sources": sorted({s for entry in entries for s in entry["sources"]}), "browser": False,
            "by_design": [], "matched": None, "conflict": sorted(entry["id"] for entry in entries)}

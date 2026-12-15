"""How a name of the lists shows in a User-Agent: names.json's "patterns", with its "matching" boundary characters.

    Pattern(spec, matching) -> one way a name shows; .find(ua) gives the (start, end) of the match or None
    inside(span, other)     -> whether a match lies inside a longer one, which it gives way to (lists.Lists.match_ua)

The token, versioned and exact matches follow botscent's contract section 6 and src/server/tokens.ts
(github.com/nalinbhardwaj/botscent, 7f948003, MIT), rewritten here; the boundary characters come from names.json.
"""
import re


class Pattern:
    """One way a name shows in a User-Agent; find() gives the (start, end) of the match or None."""

    def __init__(self, spec, matching):
        self.mode, self.text = spec["match"], spec["text"]
        self.before, self.after = matching["token_before"], matching["token_after"]
        self.regex = re.compile(self.text) if self.mode == "regex" else None

    def find(self, ua):
        if self.mode == "exact":
            return (0, len(ua)) if ua == self.text else None
        if self.mode == "prefix":
            return (0, len(self.text)) if ua.startswith(self.text) else None
        if self.mode == "regex":
            found = self.regex.search(ua)
            return found.span() if found else None
        at = ua.find(self.text)
        while at != -1:
            end = at + len(self.text)
            if self._bounded(ua[at - 1] if at else "", ua[end] if end < len(ua) else ""):
                return at, end
            at = ua.find(self.text, at + 1)
        return None

    def _bounded(self, previous, following):
        if self.mode == "word":
            return not previous.isalnum()
        if previous and previous not in self.before:
            return False
        if self.mode == "versioned":
            return following == "/"
        return not following or following in self.after


def inside(span, other):
    return span != other and other[0] <= span[0] and span[1] <= other[1]

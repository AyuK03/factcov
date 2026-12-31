"""Read a sentence about one incident word by word, whatever its grammar.

The checks of verifier.py understand few sentence forms. This one needs no form: it takes out every
fact that the record of the incident holds, and then nothing may be left but the words in _HARMLESS
and _NEUTRAL. One unknown word is enough to leave a sentence unproved, since "a security breach" is as
short as "a minor issue". No language model is asked.
"""

import re
from collections.abc import Iterator
from datetime import UTC
from itertools import pairwise

from factcov.graph import Node, Subgraph
from factcov.quantities import blank, find_days
from factcov.time_order import parse_time

# None of these claims anything about an incident by itself. "Outage", "customers", "first", "caused",
# "fixed" and "detected" do, so they must not be added.
_HARMLESS = frozenset(
    [
        *["incident", "issue", "problem", "event", "component", "components", "service"],
        *["services", "impact", "status", "where", "when", "involved", "involving"],
        *["named", "known", "called", "titled", "considered", "classified", "rated"],
        *["affect", "affected", "affecting", "impacted", "impacting", "included", "including"],
        "utc",
    ]
)
_LEVELS = {"none", "minor", "major", "critical"}
_STATES = {"resolved", "monitoring", "investigating", "identified", "open", "closed"}
_OVER = {"resolved", "closed", "postmortem", "completed"}
_NOT = {"no", "not", "never", "without", "only", "all", "none", "before", "after", "until"}
_BEGAN = r"occurred|happened|took place|taking place|began|started|starting|reported|recorded"
# Which time of the record a day or a time of day has to be. "Identified on" fits neither.
_ROLE = re.compile(
    rf"\b(?:(?P<occurred_at>{_BEGAN})|(?P<resolved_at>resolved|ended)|"
    r"(?P<other>monitoring|investigating|identified|open|closed|affect\w*|impact\w*))\b",
    re.IGNORECASE,
)
_CLOCK = re.compile(
    r"(?<![\w:])(\d{1,2}):(\d{2})(?::\d{2})?(?:\s*([ap])\.?m\b\.?)?(?![\w:])", re.IGNORECASE
)
_SAID_OF = {
    "monitoring": r"(?:being monitored|under monitoring)",
    "investigating": r"(?:being investigated|under investigation)",
}
_STRANGE = re.compile(r"[^\w\s.,;:'\"()\-–—“”‘’/#]")  # "~", "≠", "%": they can change a value
_OPENS = re.compile(
    r"\s*(?:it|this|the (?:affected (?:components|services)|issue|problem|incident|impact))\b",
    re.IGNORECASE,
)


def opening(sentence: str) -> str | None:
    """The words of a sentence without a name that mean the incident of the sentence before."""
    found = _OPENS.match(sentence)
    return found[0].strip() if found else None


def _stem(word: str) -> str:
    short = re.sub(r"(?:ings?|ures?|ed|es|s|e)$", "", word.lower())
    return short if len(short) > 2 else word.lower()


def _times(node: Node) -> dict[str, tuple]:
    found = {}
    for prop in ("occurred_at", "resolved_at"):
        if value := node.props.get(prop):
            when = parse_time(value, node.id, prop)
            clock = f"{when[0].astimezone(UTC):%H:%M}" if when[0] == when[1] else None
            found[prop] = (when, clock)
    return found


def _wrong_time(sentence: str, node: Node) -> tuple[str | None, list[tuple[int, int]]]:
    """The first day or time of day that is not the recorded one, and where all of them are."""
    times, roles = _times(node), list(_ROLE.finditer(sentence))
    said = [(d.start, d.end, d, None) for d in find_days(sentence)]
    for m in _CLOCK.finditer(sentence):
        if any(a <= m.start() < b for a, b, _, _ in said):
            continue  # "2026-05-01T10:15Z" is one value
        hour = int(m[1]) % 12 + 12 * (m[3].lower() == "p") if m[3] else int(m[1])
        said.append((*m.span(), None, f"{hour:02}:{m[2]}"))
    said.sort(key=lambda s: s[:2])
    prop, end, last = None, None, None
    for a, b, day, clock in said:
        between = sentence[end:a] if end is not None else ""
        before = [r for r in roles if r.end() <= a]
        if re.search(r"\b(?:to|until|till)\s+(?:the\s+)?$", sentence[:a], re.IGNORECASE):
            prop = "resolved_at"
        elif end is None or not re.fullmatch(r"[\s,]*(?:UTC)?[\s,(]*(?:(?:at|on|by)\s+)?", between):
            role = before[-1] if before else next((r for r in roles if r.start() >= b), None)
            prop = role.lastgroup if role else None
        end = b
        if prop not in times:
            return sentence[a:b], []
        when, recorded = times[prop]
        last = day or last
        if clock and last and not last.moment and not last.same(when):
            return sentence[a:b], []  # "on May 1 from 13:49 to 02:58" hides that it was May 2
        if (day and not day.same(when)) or (clock and clock != recorded):
            return sentence[a:b], []
    return None, [(a, b) for a, b, _, _ in said]


def _cut(text: str, pattern: str, mark: str = " ") -> str:
    return re.sub(rf"(?<!\w){pattern}(?!\w)", f" {mark} ", text, flags=re.IGNORECASE)


def _names(node: Node) -> Iterator[str]:
    yield from (str(node.props[k]) for k in ("name", "title") if node.props.get(k))
    yield node.id


def unproved(graph: Subgraph, sentence: str, node: Node, neutral: frozenset[str]) -> str | None:
    """Return the first part that the record of this incident does not hold, or None if there is
    none."""
    if strange := _STRANGE.search(sentence):
        return strange[0]
    wrong, spans = _wrong_time(sentence, node)
    if wrong:
        return wrong
    props = {k: str(v).lower() for k, v in node.props.items() if v is not None}
    title = str(node.props.get("title") or "")
    over = props.get("status") in _OVER or "resolved_at" in props
    impact = props.get("impact")

    rest = re.sub(r"[“”‘’\"]", " ", blank(sentence, spans))
    kind, _, number = node.id.rpartition("-")
    rest = _cut(rest, rf"{re.escape(kind)}[\s#-]*{re.escape(number)}")
    if title:
        rest = _cut(rest, re.escape(title), "\x02")
    # Services: \x01 stands for one of this incident that its title does not name, \x03 for one that
    # the title names.
    linked = {e.other(node.id) for e in graph.edges_at(node.id)}
    ends = [(name, n.id) for n in graph.nodes if n.id != node.id for name in _names(n)]
    named = set()
    for name, end in sorted(ends, key=lambda e: -len(e[0])):
        if not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", rest, re.IGNORECASE):
            continue
        in_title = name.lower() in title.lower()
        if end not in linked and not in_title:
            return name
        named.add(end)
        rest = _cut(rest, re.escape(name), "\x03" if in_title else "\x01")
    if re.search(r"\baffected (?:components|services)\b", rest, re.IGNORECASE) and linked - named:
        return "a list that leaves out " + min(linked - named)
    if m := re.search(r"\b(?:by|to|from|for|without)\s+(?:the\s+)?[\x01\x03]", rest, re.IGNORECASE):
        return m[0].split()[0]
    if m := re.search(
        r"\b(?:named|called|titled|known as)\b(?!\s+(?:the\s+)?\x02)", rest, re.IGNORECASE
    ):
        return m[0]

    # Facts that take more than one word.
    if re.search(
        r"\bno impact\b(?!\s+(?:on|to|for)\s+(?!(?:the\s+)?(?:users|customers)\b))",
        rest,
        re.IGNORECASE,
    ):
        if impact != "none":
            return "no impact"
        rest = _cut(rest, r"no impact(?:\s+(?:on|to|for)\s+(?:the\s+)?(?:users|customers))?")
    if re.search(r"\bimpact on (?:the )?(?:users|customers)\b", rest, re.IGNORECASE):
        if impact in (None, "none"):
            return "impact on users"
        rest = _cut(rest, r"impact on (?:the )?(?:users|customers)")
    unfinished = r"(?:not(?: yet)?(?: been)? resolved(?: yet)?|unresolved)"
    if re.search(rf"\b{unfinished}\b", rest, re.IGNORECASE):
        if over:
            return "not resolved"
        rest = _cut(rest, unfinished)
    if m := re.search(
        r"\b(?:currently|as of now|now|still|ongoing|(?:is|are)\s+(?:also\s+)?(?:affecting|impacting))\b",
        rest,
        re.IGNORECASE,
    ):
        if over:
            return m[0]
        rest = _cut(rest, r"(?:currently|as of now|now|still|ongoing)")
    if m := re.search(r"\bsev(?:erity)?[\s-]*(\d)\b", rest, re.IGNORECASE):
        if props.get("sev", "")[-1:] != m[1]:
            return m[0]
        rest = rest.replace(m[0], " ")
    for state, said in _SAID_OF.items():
        if re.search(rf"\b{said}\b", rest, re.IGNORECASE):
            if props.get("status") != state:
                return state
            rest = _cut(rest, said)
    rest = _cut(rest, r"(?:considered|classified|rated)\s+as")
    rest = _cut(rest, r"(?:causing|leading to)\s+an?\s+(?=(?:minor|major|critical)\s+impact\b)")
    rest = re.sub(r"([\x01\x03])\s+(?:systems?|features?)\b", r"\1", rest, flags=re.IGNORECASE)
    rest = _cut(rest, rf"(?:{_BEGAN}|ended)")

    # What is left has to be a value of the record, a word of its title, or harmless.
    words_of_title = [_stem(w) for w in re.findall(r"\w+", title)]
    pairs = set(pairwise(words_of_title))
    # A part of a title can mean something else: "loading" of "not loading".
    in_full = [_stem(w) for w in re.findall(r"\w+", title) if w.lower() not in _HARMLESS | neutral]
    said = {_stem(w) for w in re.findall(r"\w+", sentence)}
    for part in re.split(r"[,;:()]|\b(?:affect|impact)\w*\b", rest):
        tokens = re.findall(r"[^\W_]+|[\x01-\x03]", part)
        from_title = False
        for n, word in enumerate(tokens):
            low, stem = word.lower(), _stem(word)
            if low in _LEVELS | _STATES and low not in words_of_title:
                if low not in (impact, props.get("status")):
                    return word
            elif low in _NOT:
                after = _stem(tokens[n + 1]) if n + 1 < len(tokens) else ""
                if (stem, after) not in pairs:
                    return word
            elif word in "\x01\x02\x03" or low in _HARMLESS | neutral:
                continue
            elif stem in words_of_title:
                from_title = True
            else:
                return word
        if from_title:
            if "\x01" in tokens:  # what the title says is not said of this service
                return "another service than in the title"
            if lost := [w for w in in_full if w not in said]:
                return f"part of the title: {lost[0]} is missing"
    return None

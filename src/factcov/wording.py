"""Read a sentence about one incident word by word, whatever its grammar.

The checks of verifier.py understand few sentence forms. This one needs no form: it takes out every
fact that the record of the incident holds, and then nothing may be left but the words in _HARMLESS
and _NEUTRAL. One unknown word is enough to leave a sentence unproved, since "a security breach" is as
short as "a minor issue". No language model is asked.
"""

import re
from collections.abc import Callable
from datetime import UTC

from factcov.graph import Node, Subgraph
from factcov.quantities import BLANK, blank, find_days
from factcov.time_order import parse_time

# None of these claims anything about an incident by itself. "Outage", "customers", "first", "caused",
# "fixed", "known" and "when" do, so they must not be added.
_HARMLESS = frozenset(
    [
        *("incident", "issue", "problem", "event", "component", "components", "service"),
        *("services", "impact", "status", "where", "involved", "involving", "named", "called"),
        *("titled", "considered", "classified", "rated", "affect", "affected", "affecting"),
        *("impacted", "impacting", "included", "including", "utc"),
    ]
)
_LEVELS = {"none", "minor", "major", "critical"}
_STATES = {"resolved", "monitoring", "investigating", "identified", "open", "closed"}
_OPEN = {"monitoring", "investigating", "identified", "open"}
_BEGAN = (
    r"occurred|happened|took place|taking place|began|started|starting|reported|recorded"
    r"|(?:first\s+)?(?:noticed|detected|observed)"
)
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
_TITLE, _FIRST = "\ue000", 0xE001  # stand for the whole title, and for the names of services
_ANY = "[\ue001-\uf8ff]"  # a service of this incident
_USERS = r"(?:the\s+)?(?:users|customers)"
_PARTS = r"(?:\s+(?:components?|services?|systems?|features?))?"
_LIST = (
    rf"(?:the\s+)?{_ANY}(?:(?:\s|,|\band\b|\bthe\b)*{_ANY})*{_PARTS}"  # "Search, Map and Basket"
)


def opening(sentence: str) -> str | None:
    """The words of a sentence without a name that mean the incident of the sentence before."""
    found = _OPENS.match(sentence)
    return found[0].strip() if found else None


def names_it(sentence: str) -> bool:
    """Does it open with "this issue" or "the incident", and not just "it", which can be anything?"""
    return bool(re.match(r"\s*(?:this|the) (?:incident|issue)\b", sentence, re.IGNORECASE))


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
    overnight = len({when[0].astimezone(UTC).date() for when, _ in times.values()}) > 1
    prop, end, last = None, None, None
    for n, (a, b, day, clock) in enumerate(said):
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
        if (day and not day.same(when)) or (clock and clock != recorded):
            return sentence[a:b], []
        last = day or last
        if clock and not (last and last.moment):
            # "On May 1 from 13:49 to 02:58" hides that it was May 2 by then.
            follows = said[n + 1][2] if n + 1 < len(said) else None
            if last and not last.same(when) and not (follows and follows.same(when)):
                return sentence[a:b], []
            if not last and not follows and overnight and prop == "resolved_at":
                return sentence[a:b], []
    return None, [(a, b) for a, b, _, _ in said]


def _cut(text: str, pattern: str, mark: str = " ") -> str:
    return re.sub(rf"(?<!\w)(?:{pattern})(?!\w)", f" {mark} ", text, flags=re.IGNORECASE)


def _find(pattern: str, text: str) -> str | None:
    found = re.search(pattern, text, re.IGNORECASE)
    return found[0] if found else None


def unproved(graph: Subgraph, sentence: str, node: Node, neutral: frozenset[str]) -> str | None:
    """Return the first part that the record of this incident does not hold, or None if there is
    none."""
    if strange := _STRANGE.search(sentence):
        return strange[0]
    try:
        wrong, spans = _wrong_time(sentence, node)
    except (ValueError, OverflowError):
        return "a time that cannot be read"
    if wrong:
        return wrong
    title = str(node.props.get("title") or "")
    status = str(node.props.get("status") or "").lower()
    impact = str(node.props.get("impact") or "").lower()
    ended = bool(node.props.get("resolved_at")) or status in ("resolved", "closed")
    is_open = status in _OPEN and not node.props.get("resolved_at")

    rest = re.sub(r"[“”‘’\"]", " ", blank(sentence, spans))
    kind, _, number = node.id.rpartition("-")
    rest = _cut(rest, rf"{re.escape(kind)}[\s#-]*{re.escape(number)}", "incident")
    if title:
        rest = _cut(rest, re.escape(title), _TITLE)

    # The services that it affected. Any other name in the sentence stays, and so is unknown.
    linked = {
        e.dst_id
        for e in graph.edges_at(node.id)
        if e.src_id == node.id and e.rel_type == "AFFECTED"
    }
    services = {str(n.props.get("name") or n.id): n.id for n in graph.nodes if n.id in linked}
    marks = {}
    for name in sorted(services, key=len, reverse=True):
        mark = chr(_FIRST + len(marks))
        if (cut := _cut(rest, re.escape(name), mark)) != rest:
            rest, marks[mark] = cut, name

    def all_in(text: str) -> bool:
        return {services[marks[c]] for c in text if c in marks} == linked

    if refused := _misplaced(rest, len(marks), all_in):
        return refused

    # Small words that are true only if the records say so.
    if said := _find(r"\banother\b", rest):
        # "Incident 5, another minor issue", not "but another issue occurred".
        first = rf"(\bincident\s*,|\b(?:was|is))\s*{said}\b(?!\s+(?:component|service))"
        if not re.search(first, rest, re.IGNORECASE) or not _another(graph, node, rest):
            return said
        rest = re.sub(first, r"\1 a", rest, flags=re.IGNORECASE)
    for only in (rf"({_LIST})\s+only\b", rf"\b(?:only|specifically)\s+((?:(?:on|in)\s+)?{_LIST})"):
        for m in re.finditer(only, rest, re.IGNORECASE):
            if not all_in(m[1]):
                return m[0]
        rest = re.sub(only, r"\1", rest, flags=re.IGNORECASE)
    full = [_stem(w) for w in re.findall(r"\w+", title) if w.lower() not in _HARMLESS | neutral]
    said = re.search(r"\btemporarily\s+(\w+)", rest, re.IGNORECASE)
    if said and ended and _stem(said[1]) in full:  # "temporarily closed" of "closed to new users"
        rest = rest.replace(said[0], said[1])

    # Facts that take more than one word.
    if _find(rf"\bno impact\b(?!\s+(?:on|to|for)\s+(?!{_USERS}\b))", rest):
        if impact != "none":
            return "no impact"
        rest = _cut(rest, rf"no impact(?:\s+(?:on|to|for)\s+{_USERS})?")
    if said := _find(rf"\bimpact (?:on|to|for) {_USERS}\b", rest):
        if impact in ("", "none"):
            return said
        rest = _cut(rest, rf"impact (?:on|to|for) {_USERS}", "impact")
    unfinished = r"not(?: yet)?(?: been)? resolved(?: yet)?|unresolved"
    now = r"currently|as of now|now|still|ongoing"
    said = _find(
        rf"\b(?:{unfinished}|{now}|(?:is|are)\s+(?:also\s+)?(?:affecting|impacting))\b", rest
    )
    if said and not is_open:
        return said
    rest = _cut(_cut(rest, unfinished), now)
    if (said := _find(r"\bended\b", rest)) and not ended:
        return said
    if said := re.search(r"\bsev(?:erity)?[\s-]*(\d)\b", rest, re.IGNORECASE):
        if str(node.props.get("sev") or "")[-1:] != said[1]:
            return said[0]
        rest = rest.replace(said[0], " ")
    for state, words in _SAID_OF.items():
        if said := _find(rf"\b{words}\b", rest):
            if status != state:
                return said
            rest = _cut(rest, words)
    rest = _cut(
        rest, r"(?:causing|leading to)(?=\s+(?:an?\s+)?(?:minor|major|critical)\s+impact\b)"
    )
    rest = re.sub(rf"({_ANY})\s+(?:systems?|features?)\b", r"\1", rest, flags=re.IGNORECASE)

    values = {impact, status} | ({"resolved"} if ended and not status else set())
    for part in re.split(r"[,;:()]|(?=\b(?:affect|affects|(?:affect|impact)(?:ed|ing))\b)", rest):
        if refused := _unknown(part, values, full, marks, neutral, is_open):
            return refused
    return None


def _another(graph: Subgraph, node: Node, rest: str) -> bool:
    """Is there a second incident with the impact that follows "another", or with this title?"""
    said = re.search(r"\banother\s+(\w+)", rest, re.IGNORECASE)
    word = said[1].lower() if said else ""
    prop = "impact" if word in _LEVELS else "title"
    kind, value = node.id.rpartition("-")[0], node.props.get(prop)
    return bool(value) and any(
        n.id != node.id and n.id.rpartition("-")[0] == kind and n.props.get(prop) == value
        for n in graph.nodes
    )


def _misplaced(rest: str, named: int, all_in: Callable[[str], bool]) -> str | None:
    """Known words that say something else where they stand."""
    hit, part = r"(?:affected|impacted|involved)", r"(?:components?|services?)"
    lists = rf"\b{hit} {part}\b(?!\s+includ)|\b{part} (?:that (?:was|were) |which (?:was|were) )?{hit}\b"
    if not all_in(rest) and (said := _find(lists, rest)):
        return said  # a list that leaves some out
    when = rf"(?:\s+(?:on|at)\b|[\s,{BLANK}])*"  # "began on May 1 in Search"
    for m in re.finditer(
        rf"\b(?:(?:{_BEGAN}){when}\s+in|impact\s+(?:on|to|for|in))\s+({_LIST})", rest, re.IGNORECASE
    ):
        if not all_in(m[1]):
            return m[0]
    if named < 2 and (said := _find(r"\bboth\b", rest)):
        return said
    if not named and (said := _find(r"\b(?:components?|services?)\b", rest)):
        return said
    begun = rf"(?:{_BEGAN}|resolved|ended|closed)"
    return (
        _find(rf"\b(?:by|to|from|for|without)\s+(?:the\s+)?{_ANY}", rest)
        or _find(
            rf"\b(?:began|started|starting){when}\s+(?:in|on|at|with)\s+(?:the\s+)?{_ANY}", rest
        )
        or _find(
            rf"(?:^|[,;:()]|\b(?:and|but)\b)\s*(?:the\s+)?{_ANY}(?:\s+(?:and\s+)?{_ANY})*{_PARTS}"
            rf"(?:\s+(?:was|were|is|are|has|had|have|been))*\s+{begun}\b",
            rest,
        )
        or _find(rf"{_ANY}{_PARTS}\s+(?:affect|impact)(?:s|ed)?\b", rest)
        or _find(r"\b(?:reported|recorded|resolved|ended)\s+with\b", rest)
        or _find(rf"{_ANY}\s+(?:has|had)\s+no impact\b|\bno impact\s+(?:in|at|with|of)\b", rest)
        or _find(r"\b(?:users|customers)\s+of\b", rest)
        or _find(r"(?<!components )(?<!services )\binclud(?:ed|ing)\b", rest)
        or _find(r"\b(?:has|had|have|reported|recorded)\s+to\b", rest)
        or _find(rf"\b(?:named|called|titled)\b(?!\s+(?:the\s+)?{_TITLE})", rest)
    )


def _unknown(
    part: str,
    values: set[str],
    full: list[str],
    marks: dict[str, str],
    neutral: frozenset[str],
    is_open: bool,
) -> str | None:
    """The first word between two commas that is no value, no harmless word and no reworded title."""
    part = _cut(part, rf"(?:also\s+)?known as(?=\s+(?:the\s+)?{_TITLE})")
    part = _cut(part, r"(?:considered|classified|rated)\s+as", "considered")
    over = re.findall(r"\b(?:resolved|ended|closed)\b", part, re.IGNORECASE)
    over = [w for w in over if _stem(w) not in full]
    tokens = re.findall(r"[\ue000-\uf8ff]|[^\W_]+", _cut(part, rf"{_BEGAN}|ended"))
    known = _LEVELS | _STATES | _HARMLESS | neutral
    first = next((i for i, t in enumerate(tokens) if t.lower() not in known and t < _TITLE), None)
    if first is not None:
        # Only the whole title, in its order, may be said in other forms: "loading" is a part of
        # "not loading", and "resolved with a slow response" is not "slow responses".
        words = [w for t in tokens for w in (marks[t].split() if t in marks else [t])]
        # "Occurred when the lift was stuck": "when" is fine before the whole title.
        words = [w for w in words if w.lower() != "when"]
        words = [_stem(w) for w in words if w.lower() not in known or _stem(w) in full]
        still = not is_open and _find(r"\b(?:is|are)\b", part)  # "Search is failing"
        if not full or words != full or over or still:
            return tokens[first]
        if any(t in marks and _stem(marks[t].split()[0]) not in full for t in tokens):
            return tokens[first]
    for i, token in enumerate(tokens):
        word = token.lower()
        before = tokens[i - 1].lower() if i else ""
        after = [t.lower() for t in tokens[i + 1 :]]
        if _stem(word) in full and first is not None:
            if word in _LEVELS - values and (not after or _stem(after[0]) not in full):
                return token  # "critical with errors" of "critical errors"
            continue
        if word == "being":
            return token
        if word in _LEVELS | _STATES and word not in values:
            return token
        if word in _LEVELS:
            # "A critical issue" and "was critical", but not "critical services".
            noun = next((t for t in after if t < _TITLE and _stem(t) not in full), "")
            ends = not after or after[0] in ("and", "but") or after[:2] == ["in", "impact"]
            if noun not in ("incident", "issue", "problem", "event", "impact") and not (
                ends
                and before in ("was", "is", "considered", "classified", "rated", "impact", "of")
            ):
                return token
        if word in _STATES and (
            before not in ("was", "is", "been", "be", "status", "and", "but", "yet", "a", "")
            or (not before and i + 1 < len(tokens) and token[0].isupper())  # "Monitoring reported"
            or (after and after[0] in ("in", "at", "with"))
            or (
                word in _OPEN - {"open"} and after and after[0] in _HARMLESS
            )  # "a monitoring issue"
        ):
            return token
    return None

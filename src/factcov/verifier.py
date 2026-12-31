"""Check each sentence of a text against records, with no model.

The records are a whole store (Verifier.of_records), or the facts packed into one prompt
(Verifier). They are loaded into their own in-memory Relate store. Seven checks apply where they fit
the sentence (see Check); the first that fails decides the verdict.

Every check notes which words it settled. A sentence is SUPPORTED only if no word that carries
meaning is left over; otherwise it is PARTIAL, and Finding.unchecked holds the words that no record
speaks to. A word is never skipped because it is unknown: only the short list in _NEUTRAL is.

A chain of links with the right dates shows a possible cause, not a recorded one, so "caused" is
only settled by a CAUSED_BY record.

The time check uses the same times and the same rule as the packer. What the packer proves, a
correctly worded claim can therefore state (tests/test_verifier_invariant.py).
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import timedelta
from enum import StrEnum
from functools import cache
from importlib.resources import files
from itertools import pairwise
from typing import Any, Literal, Self

import relate
import yaml

from factcov import wording
from factcov.cypher import ALIAS, write_graph
from factcov.graph import Edge, Node, Subgraph
from factcov.intent import Intent, Query, TimeRule, default_profile
from factcov.packer import MAX_HOPS, Status
from factcov.quantities import Day, Quantity, blank, find_days, find_quantities, property_quantities
from factcov.render import DEFAULT_DISPLAY, Renderer, make_aliases
from factcov.time_order import (
    CHANGED_BY,
    CLAIM,
    CONFIGS,
    INCIDENTS,
    OPPOSITE,
    PRS,
    node_time,
    parse_time,
    reference_time,
)

ABSTENTION = "Not enough information"
_CITATION = re.compile(r"\[(N\d+(?:\s*[,;]\s*N\d+)*)\]")
_SENTENCE_END = re.compile(
    r"(?<=[.!?])(?<!\bi\.e\.)(?<!\be\.g\.)\s+(?!\[N\d)|\n+"
)  # "... INC-88. [N695]" is one sentence
_NEGATION = re.compile(
    r"\b(?:not|never|no|neither|nor|without|cannot|rather than|instead of|unlike|except|false|"
    r"falsely|untrue|incorrect(?:ly)?|wrong(?:ly)?|failed to|non(?=-))\b|n['’]t\b",
    re.IGNORECASE,
)
_ABSTAINS = re.compile(
    r"not enough information|insufficient information|cannot be determined|no grounded path",
    re.IGNORECASE,
)
_OPEN_QUESTION = re.compile(r"\b(?:whether|if|what|which|who|why|how)\b", re.IGNORECASE)
_PASSIVE = re.compile(r"\b(?:was|were|is|are|been|being|got)\s+(?:\w+ly\s+)?$", re.IGNORECASE)
_TENTATIVE = re.compile(
    r"\?[\s\0]*$|\b(?:may|might|could|would|if|unless|whether|possibly|perhaps|maybe|"
    r"likely|unlikely|probably|presumably|seems?|appears?|suspected)\b",
    re.IGNORECASE,
)
_NEW_CLAUSE = re.compile(r"\b(?:and|but|while|whereas|so|then)\b|;", re.IGNORECASE)
_RELATIVE_CLAUSE = re.compile(r"\b(?:which|that|who)\b", re.IGNORECASE)
_COPULA = re.compile(r"\b(?:is|was|are|were)\b", re.IGNORECASE)

# How a superseded node is described
_HISTORY = re.compile(
    r"\b(?:supersed\w+|previous(?:ly)?|former(?:ly)?|old|older|earlier|used to|outdated|replaced?s?|"
    r"historical(?:ly)?|once|until|retired|deprecated|governed(?!\s+by))\b",
    re.IGNORECASE,
)
_CURRENT = re.compile(r"\b(?:current(?:ly)?|still|in force|latest|active|today)\b", re.IGNORECASE)
_OBLIGES = re.compile(r"\b(?:must|shall|requires?|ha(?:s|ve) to)\b", re.IGNORECASE)

# What stands right before or after a number
_NEW = re.compile(r"\bto\s+(?:just\s+|only\s+)?$", re.IGNORECASE)
_OLD = re.compile(r"\bfrom\s+$", re.IGNORECASE)
_NOW = re.compile(r"(?:\b(?:is|equals)(?:\s+(?:now|currently|set\s+to))*\s|=)\s*$", re.IGNORECASE)
# The two ways a rule limits a number, right before it. "strict" leaves out the number itself.
_LIMITS = tuple(
    (up, strict, re.compile(rf"(?:{words})\s*$", re.IGNORECASE))
    for up, strict, words in (
        (True, False, r">=|≥|\bat least|\bat or above|\bno (?:less|lower|fewer) than"),
        (True, False, r"\bminimum(?: of)?|\bfloor of|\bnot (?:fall|drop|go) below"),
        (False, False, r"<=|≤|\bat most|\bat or below|\bno (?:more|higher|greater|longer) than"),
        (False, False, r"\bmaximum(?: of)?|\bcap(?:s|ped)?\s+(?:\w+|\0+)\s+at|\bcap of|\bup to"),
        (False, False, r"\b(?:not|never) (?:exceed|go above)|\bcapped at|\bceiling of"),
        (True, True, r"(?<!or )\babove|\bover|\b(?:more|greater|higher|longer) than|>"),
        (False, True, r"(?<!or )\bbelow|\bunder|\b(?:less|lower|fewer|shorter) than|<"),
    )
)
_CLOCK = re.compile(
    r"(?<![\w:])(\d{1,2}:\d{2})(?::\d{2})?(?:\s*([ap])\.?m\b\.?)?(?![\w:])", re.IGNORECASE
)
_STATUS_CODE = re.compile(r"(?<![\w.])[45]\d\ds(?!\w)")  # "504s" are errors, not seconds
_DIFF = re.compile(r"\s*(?:->|→|=>)\s*")
# The only words that are never reported as unchecked. Each says nothing by itself; a word that could
# change the meaning ("only", "all", "after", "or", "will") must not be added.
_NEUTRAL = frozenset(
    [
        "a",
        "an",
        "the",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "they",
        "their",
        "our",
        "we",
        "which",
        "who",
        "whose",
        "and",
        "but",
        "also",
        "both",
        "of",
        "in",
        "on",
        "at",
        "by",
        "to",
        "from",
        "for",
        "with",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "did",
        "does",
        "do",
        "there",
        "however",
        "s",
    ]
)
# Between two names: "A and B", "A, the B service". Such names share what is said of one of them.
_LIST = re.compile(
    r"[\s\0,&/():]*(?:(?:and|the|both|as well as|service|config|incident|pr|team|adr|issue|person|"
    r"file)\b[\s\0,&/():]*)*",
    re.IGNORECASE,
)
_PREPOSITION = re.compile(
    r"\b(?:in|on|for|of|to|at|from|with|via|through|during|after|before|under)\s+(?:the\s+)?"
    r"(?:(?:service|config|incident|pr|team|adr|issue|person|file)[\s:]+)?$",
    re.IGNORECASE,
)
# Right before the name that a verb points at. In the passive, "by", "in" and "with" introduce the
# one that acted: "INC-88 was fixed in PR 415". Any other preposition is not understood.
_LINKING = re.compile(
    r"\b(in|on|for|to|at|from|with|by|via|through|during|after|before|under|into|against|as)\s+"
    r"(?:the\s+)?(?:(?:service|config|incident|pr|team|adr|issue|person|file)[\s:]+)?$",
    re.IGNORECASE,
)
_PREDICATE = re.compile(
    r"\s*(?:is|was|are|were|has|had|occurred|happened|started|began|=|must|shall|requires?|required|"
    r"says|states|sets|caps?|capped|limits?)(?!\w)",
    re.IGNORECASE,
)
# Before a verb: "frontend, which depends on ..., was affected" is about frontend.
_ASIDE = re.compile(r",\s*(?:(?:which|who|that)\s+)?(?:(?:is|was|are|were)\s+)?$", re.IGNORECASE)
_SAME_SUBJECT = {"and", "but", "which", "that", "now", "currently", "value", "config", "setting"}
_ACTORS = {"by", "in", "with", "during"}
_SUBORDINATE = re.compile(
    r"\b(?:when|while|after|before|until|because|since|once|if|as|where|so)\b", re.IGNORECASE
)
_LIMIT_NOUN = re.compile(
    r"\b(?:minimum|maximum|floor|ceiling|limit|cap|threshold|rule|policy)\s*$", re.IGNORECASE
)
_RULES = re.compile(
    r"\b(?:must|shall|should|stay|stays|remain|remains|require[sd]?|says|states|caps?|limits?|"
    r"minimum|maximum|floor|ceiling|keep|keeps)\b",
    re.IGNORECASE,
)
_RULE_WORDS = {"must", "shall", "stay", "remain", "be", "keep", "requires", "required", "says"}
_RULE_WORDS |= {"states", "sets", "require"}
# Punctuation and Markdown that say nothing. Any other symbol is reported: "4+", "->", "~~", "!=".
_SILENT = re.compile(r"""[\s\0.,;:()\[\]{}'"“”‘’«»*_`#|/&\\–—-]|[!?](?=[\s"'”’)*_]*$)|^\s*>""")
_JOINS = re.compile(r"\b(?:and|but)\b", re.IGNORECASE)
_PLURAL = re.compile(r"\b(?:are|were|both)\b", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]\w*(?:(?:['’./-]|(?<=\d):(?=\d))\w+)*")
# How a sentence may refer to a record of each kind, next to its name.
_KIND_WORDS = {
    "PR": {"pr", "pull", "request", "change"},
    "Config": {"config", "configuration", "setting", "value"},
    "ADR": {"adr", "rule", "policy", "decision"},
    "Service": {"component", "feature", "system"},
}
_STATUS_WORDS = {
    "open": {"open", "ongoing", "unresolved"},
    "resolved": {"resolved", "closed"},
    "closed": {"closed", "resolved"},
    # The other states of a public status page
    "investigating": {
        "open",
        "ongoing",
        "unresolved",
        "under investigation",
        "being investigated",
    },
    "identified": {"open", "ongoing", "unresolved"},
    "monitoring": {"open", "ongoing", "unresolved"},
}
# Between a record and its title
_TITLED = re.compile(
    r"[\s,(\"“]*(?:which\s+)?(?:(?:is|was|has|with)\s+)?(?:the\s+)?(?:titled?|called|named|known as|"
    r"summary|involved|involving|about|related to|characterized by)?[\s:,(\"“]*",
    re.IGNORECASE,
)
_INVOLVED = re.compile(
    r"\b(?:involved|involving|(?:was\s+)?(?:titled|named|known as|characterized by))[\s:,(\"“]*$",
    re.IGNORECASE,
)
_EVENT_WORD = re.compile(r"took place|\w+", re.IGNORECASE)
_FIXED = r"(?:resolved|fixed|mitigated|closed|addressed)"
_IMPACTS = {"none", "minor", "major", "critical"}
# How a report moves through a list. It says nothing about the records: "Lastly, INC-88 ...".
_OPENER = re.compile(
    r"^\s*(?:(?:first|firstly|second|secondly|third|thirdly|next|finally|last|lastly|additionally|"
    r"furthermore|moreover|in addition|moving on|following this),\s*|moving on to\s+)?"
    r"(?:the\s+(?:first|second|third|fourth|fifth|next|last|final)\s+"
    r"(?:incident|issue|pr|pull request|change|one),\s*(?=\0))?",
    re.IGNORECASE,
)
_SAID_AS = {
    "incident": {"Incident"},
    "outage": {"Incident"},
    "issue": {"Incident", "Issue"},
    "pr": {"PR"},
    "pull request": {"PR"},
}
_FULL_STOP = re.compile(r"[.!?][\s\"'”’)*_]*$")
# "This incident" is the one named last. "The incident report" and "the issue with Search" are not.
_BACK = re.compile(
    r"\b(?:this|the)\s+(incident|outage|issue|pr|pull request)\b(?![-\w]|[\s#]*\d|\s+(?:reports?|response|"
    r"reviews?|teams?|trackers?|numbers?|with|of|in|that|where|between|to)\b)",
    re.IGNORECASE,
)
_ANOTHER = re.compile(
    r"\b(?:another|other|different|separate|similar|earlier|previous|next|last|first|second|third|"
    r"fourth|fifth|new)\s+(?:\w+\s+)?(?:incident|issue|pr|pull request|outage|one)\b|"
    r"\b(?:incidents|issues|prs|pull requests|outages)\b",
    re.IGNORECASE,
)
# Properties whose words are not quoted back by a sentence: they are names, or have a check above.
_NOT_QUOTED = {
    "id",
    "impact",
    "name",
    "key",
    "value",
    "prev_value",
    "status",
    "state",
    "sev",
    "tier",
    "author",
}
# Links that hold for a time. The others record something that happened.
_LASTING = {"DEPENDS_ON", "READS", "GOVERNS", "OWNS"}
_PATH = """
MATCH p = (a:Entity {id: $start})((x)-[r]-(y)
  WHERE (type(r) IN $follow AND startNode(r).id = x.id)
     OR (type(r) IN $against AND endNode(r).id = x.id)){1,%d}(b:Entity {id: $end})
WHERE type(last(relationships(p))) IN $last
RETURN [n IN nodes(p) | n.id] AS ids, length(p) AS hops ORDER BY hops, ids LIMIT 1
"""


class Verdict(StrEnum):
    SUPPORTED = "SUPPORTED"  # every word that carries meaning is settled by a record
    PARTIAL = "PARTIAL"  # a record settles part of it, and nothing contradicts the rest
    UNSUPPORTED = "UNSUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    UNDETERMINED = "UNDETERMINED"


FAILING = frozenset({Verdict.UNSUPPORTED, Verdict.CONTRADICTED})


class Check(StrEnum):
    ID_EXISTS = "id_exists"  # every citation is in the prompt, and belongs to the entity named
    RELATION = "relation"  # a path with the stated types and direction joins the cited nodes
    TIME_ORDER = "time_order"  # the cited change is not after its effect, or before what it fixed
    VALUES = "values"  # numbers, units and dates match the cited facts
    SUPERSESSION = "supersession"  # a superseded node is not described as current
    COVERAGE = "coverage"  # every word that carries meaning was compared with a record
    ABSTENTION = "abstention"  # nothing is asserted from a NO_GROUNDED_PATH prompt


@dataclass(frozen=True)
class Relation:
    """One way to state a relationship, and the walk that proves it."""

    name: str
    follow: tuple[str, ...]
    against: tuple[str, ...] = ()
    last: tuple[str, ...] = ()
    max_hops: int = 1
    time: TimeRule = TimeRule.NONE


@dataclass(frozen=True)
class Claim:
    """A verb in a sentence, with the cited nodes on either side of it."""

    verb: str
    at: int
    end: int
    relation: Relation
    reverse: bool  # the subject is the end of the walk
    subjects: tuple[str, ...]
    objects: tuple[str, ...]
    other_subjects: tuple[str, ...] = ()  # what "which" may refer to instead
    named: tuple[tuple[int, int], ...] = ()  # where the sentence names its two sides
    object_at: tuple[int, ...] = ()  # where the names after the verb start

    @property
    def pairs(self) -> list[tuple[str, str]]:
        """Return (start, end) of every walk the claim needs."""
        pairs = [(s, o) for s in self.subjects for o in self.objects]
        return [(o, s) for s, o in pairs] if self.reverse else pairs


@dataclass(frozen=True)
class Finding:
    sentence: str
    verdict: Verdict
    reason: str
    check: Check | None = None  # the check that decided a verdict other than SUPPORTED
    passed: tuple[Check, ...] = ()
    cited: tuple[str, ...] = ()  # aliases, in the order written
    paths: tuple[tuple[str, ...], ...] = ()  # node ids of the paths found
    unchecked: tuple[str, ...] = ()  # the words no record speaks to, when others were settled
    unchecked_at: tuple[tuple[int, int], ...] = ()  # where they are in the sentence
    wrong_at: tuple[int, int] | None = None  # the words a record contradicts, if they are known
    named: tuple[str, ...] = ()  # ids of the records the sentence names, in order
    words: int = 0  # words that carry meaning
    proved: int = 0  # how many of them a record settles
    meant: tuple[tuple[str, str], ...] = ()  # "This incident", and the record it was taken to mean


@dataclass(frozen=True)
class Report:
    sha256: str
    findings: tuple[Finding, ...]

    @property
    def counts(self) -> dict[str, int]:
        found = Counter(f.verdict for f in self.findings)
        return {str(v): found[v] for v in Verdict}

    @property
    def checks(self) -> dict[str, dict[str, int]]:
        """Return how many sentences passed each check, and how many it stopped."""
        passed = Counter(c for f in self.findings for c in f.passed)
        stopped = Counter(f.check for f in self.findings if f.check)
        return {str(c): {"passed": passed[c], "stopped": stopped[c]} for c in Check}

    @property
    def grounding_score(self) -> float:
        """Return the share of sentences that are SUPPORTED; 0 for an empty answer."""
        good = sum(f.verdict is Verdict.SUPPORTED for f in self.findings)
        return good / len(self.findings) if self.findings else 0.0

    @property
    def coverage(self) -> float:
        """Return the share of words that a record settles, of those that carry meaning."""
        words = sum(f.words for f in self.findings)
        return sum(f.proved for f in self.findings) / words if words else 0.0

    @property
    def ok(self) -> bool:
        """False if a sentence is unsupported or contradicted."""
        return not any(f.verdict in FAILING for f in self.findings)

    def to_json(self) -> dict[str, Any]:
        """Return what the command, the MCP tool and the page show."""
        return {
            "ok": self.ok,
            "coverage": round(self.coverage, 4),
            "counts": self.counts,
            "sentences": [
                {
                    "sentence": f.sentence,
                    "verdict": str(f.verdict),
                    "check": str(f.check) if f.check else None,
                    "reason": f.reason,
                    "not_checked": list(f.unchecked),
                    "meant": dict(f.meant),
                }
                for f in self.findings
            ],
        }

    def gate(self, mode: Literal["drop", "flag"]) -> str:
        """Return the answer as the user should see it, one sentence per line.

        "drop" removes unsupported and contradicted sentences, and abstains if nothing is left.
        "flag" keeps every sentence and marks those that are not SUPPORTED.
        """
        if mode == "flag":
            lines = [
                f.sentence
                + ("" if f.verdict is Verdict.SUPPORTED else f" ({f.verdict}: {f.reason})")
                for f in self.findings
            ]
        elif mode == "drop":
            lines = [f.sentence for f in self.findings if f.verdict not in FAILING]
        else:
            raise ValueError(f"unknown gate mode: {mode!r}")
        return "\n".join(lines or [f"{ABSTENTION}."]) + "\n"


@dataclass(frozen=True)
class Verbs:
    """The contents of profiles/verbs.yaml."""

    phrases: Mapping[str, tuple[Relation, bool]]  # phrase -> relation, and whether it is reversed
    up: frozenset[str]
    down: frozenset[str]
    events: Mapping[str, tuple[str, ...]]


def relations_asked(question: str) -> frozenset[str]:
    """The relationship types a question names, such as DEPENDS_ON for "depend on" (D-069)."""
    text = " ".join(question.lower().split())
    return frozenset(
        rel
        for phrase, (relation, _) in load_verbs().phrases.items()
        if relation.last == relation.follow and re.search(rf"\b{re.escape(phrase)}\b", text)
        for rel in relation.follow
    )


# The prompt's own way to write a link, "--DEPENDS_ON (protocol=http)-->", which small models copy.
# A backward arrow is not read, because its words would run the wrong way (D-070).
_ARROW = re.compile(r"(?<![<-])--([A-Z][A-Z_]*)(\s*\([^()]*\))?-->")

_DETAIL = re.compile(r"\b([a-z][a-z_]*)=([^,()]+)")


@cache
def load_verbs() -> Verbs:
    """Read the bundled phrases. Raises ValueError for an unknown key or a repeated phrase."""
    text = files("factcov").joinpath("profiles", "verbs.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    phrases: dict[str, tuple[Relation, bool]] = {}
    known = {"forward", "reverse", "follow", "against", "direction", "last", "max_hops", "time"}
    intents = default_profile().intents
    for name, rules in data["relations"].items():
        if set(rules) - known:
            raise ValueError(f"{name}: unknown keys {sorted(set(rules) - known)}")
        follow, against = tuple(rules.get("follow", ())), tuple(rules.get("against", ()))
        if "direction" in rules:  # the packer's own lists, from intent.yaml
            source = intents[Intent(rules["direction"])]
            follow, against = tuple(sorted(source.follow)), tuple(sorted(source.against))
        hops = rules.get("max_hops", 1)
        relation = Relation(
            name,
            follow,
            against,
            tuple(rules.get("last", (*follow, *against))),
            MAX_HOPS if hops == "proof" else int(hops),
            TimeRule(rules.get("time", "none")),
        )
        for key, reverse in (("forward", False), ("reverse", True)):
            for phrase in rules.get(key, ()):
                if phrase in phrases:
                    raise ValueError(f"{name}: {phrase!r} is already used")
                phrases[phrase] = (relation, reverse)
    events = {w: (p,) if isinstance(p, str) else tuple(p) for w, p in data["events"].items()}
    return Verbs(phrases, frozenset(data["up"]), frozenset(data["down"]), events)


def packed_graph(compilation: Mapping[str, Any]) -> Subgraph:
    """Rebuild the packed facts and check that they are the ones in the prompt.

    Rendering them again must give the same prompt and hash, otherwise ValueError is raised.
    """
    nodes = [Node(n["id"], tuple(n["labels"]), n["props"]) for n in compilation["nodes"]]
    parts: dict[str, list[Edge]] = {"proof": [], "fill": []}
    for e in compilation["edges"]:
        parts[e["part"]].append(Edge(e["src"], e["rel"], e["dst"], e["props"]))
    graph = Subgraph(nodes, (*parts["proof"], *parts["fill"]))
    if compilation["status"] in (Status.GROUNDED, Status.UNCONNECTED):
        aliases = {node_id: alias for alias, node_id in compilation["aliases"].items()}
        query = Query(Intent(compilation["intent"]), compilation["target"])
        missing = {n.id for n in graph.nodes} - aliases.keys()
        if missing:
            raise ValueError(f"the compilation has no alias for {', '.join(sorted(missing))}")
        as_of = compilation.get("as_of")
        rendered = Renderer(aliases, compilation["budget"], query=query, as_of=as_of).pack(
            graph, parts["proof"], parts["fill"], compilation["status"]
        )
        if (rendered.sha256, rendered.text) != (compilation["sha256"], compilation["ir"]):
            raise ValueError("the facts in the compilation do not match its prompt and hash")
    return graph


# A line that ends like this, or before a line in lower case, was only wrapped.
_WRAPPED = re.compile(
    r"(?:(?<=\bthat)|(?<=\bthe)|(?<=\bnot)|(?<=\bby)|(?<=\bof)|(?<=\band)|(?<=\bor)|(?<=\bto)|"
    r"(?<=\bif)|(?<=\bwhether)|(?<=\bclaim)|(?<=\bsay)|(?<=\bwas)|(?<=\bis)|(?<=\bin)|"
    r"(?<=,)|(?<=[^\s.!?:;|])(?=\n[ \t]*[a-z]))[ \t]*\n[ \t]*(?=[^\s\-*•#|>])"
)


def split_sentences(answer: str) -> list[str]:
    """Split on sentence ends and lines, without list markers."""
    answer = _WRAPPED.sub(" ", answer.replace("\u2011", "-").replace("\r\n", "\n"))
    text = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", answer, flags=re.MULTILINE)
    return [part.strip() for part in _SENTENCE_END.split(text) if re.search(r"\w", part)]


@dataclass(frozen=True)
class _Names:
    """Where a sentence names records."""

    places: tuple[tuple[int, int, str], ...]  # start, end and id of each record named or cited
    spans: tuple[tuple[int, int], ...]  # everything that is a name, and so not a value
    foreign: tuple[tuple[int, str, str | None], ...]  # position, text and label; not cited
    unnamed: frozenset[str] = field(default_factory=frozenset)  # cited, but never named


def _hours(clock: re.Match[str]) -> str:
    """A time as "15:05", also if it was written "3:05 PM"."""
    hour, minute = clock[1].split(":")
    if clock[2]:
        hour = int(hour) % 12 + (12 if clock[2].lower() == "p" else 0)
    return f"{int(hour):02}:{minute}"


@dataclass
class _Settled:
    """What the checks have found so far in one sentence."""

    spans: list[tuple[int, int]] = field(default_factory=list)  # words that a record settles
    records: set[str] = field(default_factory=set)  # records something was proved about
    described: list[tuple[int, int]] = field(default_factory=list)  # names with a true detail
    links: list[tuple[int, int]] = field(default_factory=list)  # prepositions nothing settles
    wrong: str | None = None
    wrong_at: tuple[int, int] | None = None
    values: int = 0  # how many values, dates and details matched

    def refute(self, reason: str, at: tuple[int, int]) -> None:
        """Note the first thing that a record contradicts, and where the sentence says it."""
        if not self.wrong:
            self.wrong, self.wrong_at = reason, at

    def add(self, owners: Iterable[tuple[int, int, str]], *spans: tuple[int, int]) -> None:
        """Settle words, and note the names (start, end, id) that they describe. The names
        themselves are only settled by _settle_described: "PR 415 resolved INC-88 and INC-91
        (SEV-3)" says more about INC-91 than its severity."""
        self.spans += spans
        for start, end, record in owners:
            self.described.append((start, end))
            self.records.add(record)
            self.values += 1


class Verifier:
    """Checks text against the facts of one compilation, or against a whole store (of_records).
    Use as a context manager, or call close()."""

    def __init__(self, compilation: Mapping[str, Any]) -> None:
        graph = packed_graph(compilation)
        self.sha256 = compilation["sha256"]
        self.whole = False
        self.grounded = compilation["status"] == Status.GROUNDED
        self.causal = compilation["intent"] == Intent.CAUSAL
        # The facts as the prompt writes them; a model may copy one word for word (D-070).
        self.lines = {x for x in compilation.get("ir", "").splitlines() if "-->" in x}
        aliases = {node_id: alias for alias, node_id in compilation["aliases"].items()}
        # A NO_GROUNDED_PATH prompt names nodes but states no facts about them.
        known = {n.id for n in graph.nodes}
        nodes = (*graph.nodes, *(Node(i) for i in aliases if i not in known))
        self._load(Subgraph(nodes, graph.edges), aliases)

    @classmethod
    def of_records(cls, graph: Subgraph) -> Self:
        """Check against every record of a store, not only those that fit in a prompt."""
        self = cls.__new__(cls)
        self.sha256, self.whole, self.grounded, self.causal, self.lines = (
            "",
            True,
            True,
            False,
            set(),
        )
        self._load(graph, make_aliases(n.id for n in graph.nodes))
        return self

    def _load(self, graph: Subgraph, aliases: Mapping[str, str]) -> None:
        self.graph, self.aliases = graph, aliases
        latest = reference_time(graph, ())
        self._ended = {
            e.key: str(e.props["valid_to"])[:10]
            for e in graph.edges
            if e.rel_type in _LASTING
            and e.props.get("valid_to")
            and latest
            and parse_time(e.props["valid_to"], e.src_id, "valid_to")[0] <= latest
        }
        self.verbs = load_verbs()
        self._types = {e.rel_type for e in graph.edges}
        self.phrases = dict(self.verbs.phrases)
        for rel_type in sorted(self._types):
            self.phrases[rel_type] = (Relation(rel_type, (rel_type,), last=(rel_type,)), False)
        # Longest first, so that "caused by" is not read as "caused". Types are matched as written,
        # ordinary phrases in any case.
        words = [
            re.escape(p)
            if p in self._types
            else "(?i:" + r"\s+".join(map(re.escape, p.split())) + ")"
            for p in sorted(self.phrases, key=lambda p: (-len(p), p))
        ]
        self._verb = re.compile(rf"(?<![\w-])(?:{'|'.join(words)})(?![\w-])")
        self._names = {n.id: self._name_pattern(n) for n in self.graph.nodes}
        # A pull request that a model made up is noticed even if the records hold none.
        self._id_labels = ({"pr": "PR"} if self.whole else {}) | {
            m[1].lower(): self._label(n)
            for n in self.graph.nodes
            if (m := re.fullmatch(r"([A-Za-z]+)-\d+", n.id))
        }
        self._details = self._detail_patterns()
        self.db = relate.connect(":memory:")
        write_graph(self.db, self.graph, aliases)
        rows = self.db.execute(
            "MATCH (n:Entity) WHERE toLower(n.status) = 'superseded' "
            "OR EXISTS { MATCH (:Entity)-[:SUPERSEDES]->(n) } RETURN n.id AS id ORDER BY id"
        ).fetchall()
        self.superseded = frozenset(row["id"] for row in rows)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.db.close()

    def verify(self, answer: str) -> Report:
        findings: list[Finding] = []
        last: dict[str, str] = {}
        for block in re.split(r"\n\s*\n", answer.replace("\r\n", "\n")):
            for sentence in split_sentences(block):
                before = findings[-1] if last else None
                findings.append(self._reworded(self.check(sentence, last), last, before))
                last = self._named_last(sentence, last) if self.whole else {}
            if _FULL_STOP.search(block):  # a heading speaks for the paragraph below it
                last = {}
        return Report(self.sha256, tuple(findings))

    def _reworded(
        self, finding: Finding, last: Mapping[str, str], before: Finding | None
    ) -> Finding:
        """Prove a sentence of an unknown form if each of its words is on the record of one incident
        (wording.py)."""
        if not self.whole or finding.verdict not in (Verdict.PARTIAL, Verdict.UNDETERMINED):
            return finding
        sentence, meant = finding.sentence, finding.meant
        nodes = {n.id: n for n in self.graph.nodes if n.props.get("occurred_at")}
        about = {i for i in (*finding.named, *(i for _, i in meant)) if i in nodes}
        record = last.get("Incident")
        # "It" can only be followed if the sentence before was about that incident too.
        spoken = (*before.named, *(i for _, i in before.meant)) if before else ()
        opening = wording.opening(sentence)
        # In "Incident 5 broke Payroll. It was fixed", "it" is Payroll.
        proved = before and before.verdict is Verdict.SUPPORTED
        clear = opening and (proved or wording.names_it(sentence))
        if not about and clear and record in nodes and record in spoken:
            about, meant = {record}, (*meant, (opening, record))
        if len(about) != 1:
            return finding
        [record] = about
        if wording.unproved(self.graph, sentence, nodes[record], _NEUTRAL):
            return finding
        return replace(
            finding,
            verdict=Verdict.SUPPORTED,
            reason=f"each word is on the record of {record}, or claims nothing",
            check=None,
            passed=(Check.VALUES, Check.COVERAGE),
            unchecked=(),
            unchecked_at=(),
            named=tuple(dict.fromkeys((*finding.named, record))),
            proved=finding.words,
            meant=meant,
        )

    def check(self, sentence: str, last: Mapping[str, str] | None = None) -> Finding:
        """Check one sentence. "This incident" in it means the record of that kind in `last`."""
        groups = [re.findall(r"N\d+", g[1]) for g in _CITATION.finditer(sentence)]
        cited = tuple(dict.fromkeys(alias for group in groups for alias in group))
        passed: list[Check] = []
        paths: list[tuple[str, ...]] = []
        settled = _Settled()

        def finding(verdict: Verdict, reason: str, check: Check | None = None) -> Finding:
            left, words = self._left_over(sentence, settled, names)
            if verdict not in (Verdict.SUPPORTED, Verdict.PARTIAL):
                left, proved = [], 0
            else:
                proved = words - len(left)
            named = tuple(dict.fromkeys(i for _, _, i in names.places))
            return Finding(
                sentence,
                verdict,
                reason,
                check,
                tuple(passed),
                cited,
                tuple(paths),
                self._phrases(sentence, left),
                self._runs(sentence, left),
                settled.wrong_at,
                named,
                words,
                proved,
                tuple(dict.fromkeys((sentence[a:b], i) for a, b, i in meant)),
            )

        nodes = self._cited_nodes(cited)
        names = self._read_names(sentence, nodes)
        meant = self._referred(sentence, names, last or {})
        names = replace(
            names,
            places=tuple(sorted((*names.places, *meant))),
            spans=(*names.spans, *((a, b) for a, b, _ in meant)),
        )
        if sentence.strip() in self.lines:
            settled.add((), (0, len(sentence)))
            return finding(Verdict.SUPPORTED, "copied word for word from the prompt")
        about = {i for _, _, i in names.places}
        quotes = self._quotes(sentence, names, about)
        inside = [span for span, owners in quotes if owners]  # a name in a title is not a claim
        starts = {a for a, _, _ in names.places}  # also of the names in a title: they are known
        places = tuple(
            p for p in names.places if not any(a <= p[0] and p[1] <= b for a, b in inside)
        )
        names = replace(names, places=places)
        # Words inside a name, a quoted title or a date are not verbs or negations: "no-cache", "May 5".
        days = [(day.start, day.end) for day in find_days(sentence)]
        quoted = blank(sentence, [*names.spans, *(span for span, _ in quotes)])
        text = _ARROW.sub(lambda m: f"  {m[1]}{m[2] or ''}   ", blank(quoted, days))
        settled.spans += [(m.end() - 3, m.end()) for m in _ARROW.finditer(quoted)]
        settled.spans.append(_OPENER.match(quoted).span())
        details = self._find_details(text)
        verbs = [
            v
            for v in self._verb.finditer(text)
            if not any(m.start() <= v.start() < m.end() for _, m in details)
            and (v[0] in self._types or " ".join(v[0].lower().split()) in self.phrases)
        ]
        limits = self._find_limits(text)
        negated = bool(_NEGATION.search(blank(text, [(a, b) for a, b, *_ in limits])))
        absent = [(a, x) for a, x, _ in names.foreign if self.whole and a not in starts]

        def no_such_record() -> Finding:
            settled.wrong_at = (absent[0][0], absent[0][0] + len(absent[0][1]))
            unknown = list(dict.fromkeys(x for _, x in absent))
            are = "is" if len(unknown) == 1 else "are"
            reason = f"{' and '.join(unknown)} {are} not in the records"
            return finding(Verdict.UNSUPPORTED, reason, Check.ID_EXISTS)

        if not cited:
            if self._abstains(text, verbs):
                if self.grounded:
                    where = "the records were not asked" if self.whole else "the prompt has a path"
                    return finding(Verdict.UNDETERMINED, f"abstains, but {where}", Check.ABSTENTION)
                passed.append(Check.ABSTENTION)
                settled.add((), (0, len(sentence)))
                return finding(Verdict.SUPPORTED, "abstains, and the prompt has no grounded path")
            if verbs and not negated and not self.grounded:
                reason = "the prompt has no grounded path"
                return finding(Verdict.UNSUPPORTED, reason, Check.ABSTENTION)
            if not about:
                if absent and not negated and not _TENTATIVE.search(text):
                    return no_such_record()
                return finding(Verdict.UNDETERMINED, "names no record", Check.COVERAGE)

        unknown = [alias for alias in cited if alias not in nodes]
        if unknown:
            where = "records" if self.whole else "prompt"
            reason = f"not in the {where}: {', '.join(unknown)}"
            return finding(Verdict.CONTRADICTED, reason, Check.ID_EXISTS)
        wrong = self._miscited(names)
        if wrong:
            return finding(Verdict.CONTRADICTED, wrong, Check.ID_EXISTS)
        passed.append(Check.ID_EXISTS)
        if negated:
            reason = "negated statements are not checked"
            return finding(Verdict.UNDETERMINED, reason, Check.RELATION)

        if re.search(r"\brespectively\b", text, re.IGNORECASE):
            reason = "it is not clear which goes with which"
            return finding(Verdict.UNDETERMINED, reason, Check.RELATION)

        claims, possible, guessed = [], [], []
        for claim in self._claims(text, verbs, self._acting(text, names.places, settled)):
            chosen, found = claim, self._prove(claim)
            if None in found.values() and claim.other_subjects:
                other = replace(claim, subjects=claim.other_subjects)
                if None not in (proved := self._prove(other)).values():
                    chosen, found = other, proved
            claims.append(chosen)
            said = f"{' and '.join(claim.subjects)} {claim.verb} {' and '.join(claim.objects)}"
            missing = [pair for pair, path in found.items() if path is None]
            if missing and not self.grounded:
                reason = f"{said}: the prompt has no grounded path"
                return finding(Verdict.UNSUPPORTED, reason, Check.ABSTENTION)
            if chosen.relation.name == "causal":
                for effect, cause in chosen.pairs:
                    known = self._recorded_causes(effect)
                    if known and cause not in known and not self._part_of(cause, known):
                        late = self._time_order(chosen.relation, effect, cause, about)
                        reason = (
                            late[1]
                            if late
                            else f"the recorded cause of {effect} is {' and '.join(known)}"
                        )
                        check = Check.TIME_ORDER if late else Check.RELATION
                        return finding(Verdict.CONTRADICTED, reason, check)
                    if cause not in known and found[effect, cause]:
                        possible.append((effect, cause, found[effect, cause]))
            paths += [path for path in found.values() if path]
            if not missing:
                if chosen.pairs:
                    settled.records.update(i for pair in chosen.pairs for i in pair)
                    settled.spans += chosen.named
                    if chosen.relation.name == "causal" and possible:
                        guessed += claim.verb.split()
                    elif self._says_no_more(chosen, text):
                        settled.spans.append((claim.at, claim.end))
                continue
            proven = {i for pair, path in found.items() if path for i in pair}
            several = len(claim.subjects) > 1 and len(claim.objects) > 1
            if several and proven == {*claim.subjects, *claim.objects}:
                reason = f"{said}: it is not clear which goes with which"
                return finding(Verdict.UNDETERMINED, reason, Check.RELATION)
            if _TENTATIVE.search(text) and not any(self._recorded_causes(e) for e, _ in missing):
                return finding(
                    Verdict.UNDETERMINED, "asked or supposed, not stated", Check.RELATION
                )
            start, end = missing[0]
            back = self._path(claim.relation, end, start)
            why = "the direction is wrong" if back else f"no such path, {start} to {end}"
            return finding(Verdict.UNSUPPORTED, f"{said}: {why}", Check.RELATION)
        if settled.records:
            passed.append(Check.RELATION)

        timed = [
            self._time_order(claim.relation, start, end, about)
            for claim in claims
            if claim.relation.time is not TimeRule.NONE
            for start, end in claim.pairs
        ]
        problems = [t for t in timed if t]
        for verdict, reason in sorted(problems, key=lambda p: p[0] is Verdict.UNDETERMINED):
            return finding(verdict, reason, Check.TIME_ORDER)
        if timed:
            passed.append(Check.TIME_ORDER)
        ended = self._has_ended(claims, text) if self.whole else None
        if ended:
            return finding(Verdict.CONTRADICTED, ended, Check.TIME_ORDER)

        for span, owners in quotes:
            if owners:
                between = text[owners[0][1] : span[0]]
                titled = _TITLED.fullmatch(between)
                said = None if titled else _INVOLVED.search(between)
                if said:  # "INC-88, which started on May 5, involved <its title>"
                    at = owners[0][1]
                    settled.spans += [owners[0][:2], (at + said.start(), at + said.end())]
                settled.add(owners, span)
                if titled:  # "INC-88 involved <its title>"
                    settled.spans += [owners[0][:2], (owners[0][1], span[0])]
                self._check_where(text, span[1], owners, names, settled)
        self._check_details(text, details, claims, names, settled)
        self._check_limits(text, limits, claims, names, settled)
        self._check_days(quoted, claims, names, settled)
        self._check_values(text, limits, claims, names, settled)
        settled.wrong = settled.wrong or self._wrong_detail(sentence, nodes, names, settled)
        if settled.wrong:
            return finding(Verdict.CONTRADICTED, settled.wrong, Check.VALUES)
        stale = self._stale(text, claims, about)
        if stale:
            return finding(Verdict.CONTRADICTED, stale, Check.SUPERSESSION)
        if self.superseded & about:
            passed.append(Check.SUPERSESSION)
        if settled.values:
            passed.append(Check.VALUES)
        if _TENTATIVE.search(text):
            return finding(Verdict.UNDETERMINED, "asked or supposed, not stated", Check.RELATION)
        if absent:
            return no_such_record()
        if not settled.records:
            reason = (
                "the verb does not clearly join two records"
                if claims
                else "no record settles any of it"
            )
            return finding(Verdict.UNDETERMINED, reason, Check.RELATION)
        self._settle_history(text, claims, names, settled)
        proof = "; ".join(dict.fromkeys(" - ".join(p) for p in paths)) or "the detail is on record"
        self._settle_described(text, names, settled)
        self._unsettled_links(text, claims, names, settled)
        left, _ = self._left_over(sentence, settled, names)
        if not left:
            passed.append(Check.COVERAGE)
            return finding(Verdict.SUPPORTED, proof)
        other = [x for x in self._phrases(sentence, left) if x.lower() not in guessed]
        reasons = [
            f"possible cause: {' - '.join(path)}; no record says that {cause} caused {effect}"
            for effect, cause, path in possible
        ]
        if other:
            reasons.append(f"not checked: {'; '.join(other)}")
        return finding(Verdict.PARTIAL, ". ".join(reasons), Check.COVERAGE)

    # Coverage

    def _left_over(
        self, sentence: str, settled: _Settled, names: _Names
    ) -> tuple[list[tuple[int, int]], int]:
        """Return the words that carry meaning and that no check settled, and how many carry any.

        A word counts as settled only if all of it is: in "PR 415/416" the "416" is left over."""
        kinds = {(a, b): self._kind_words(i) for a, b, i in names.places if (a, b) in settled.spans}
        citations = [m.span() for m in _CITATION.finditer(sentence)]
        full = blank(sentence, citations)
        text = blank(full, settled.spans)
        for a, b in settled.links:
            text = text[:a] + full[a:b] + text[b:]

        def says(m: re.Match[str]) -> bool:
            """False for a word that adds nothing, such as "service" in "the service checkout-api"."""
            word = m[0].lower()
            if m.span() in settled.links:
                return True
            if word in _NEUTRAL:
                return False
            return not any(
                word in words
                and (
                    re.fullmatch(r"[\s,:]*", full[m.end() : a])
                    if m.end() <= a
                    else re.fullmatch(r"[\s,:]*", full[b : m.start()])
                )
                for (a, b), words in kinds.items()
                if m.end() <= a or b <= m.start()
            )

        whole = [m for m in _WORD.finditer(full) if says(m)]
        rest = [m.span() for m in _WORD.finditer(text) if says(m)]
        rest += [(i, i + 1) for i in range(len(text)) if self._speaks(text, i)]
        # "It has to be above 900s, and is": the last word repeats the claim before it.
        rest += [m.span() for m in re.finditer(r"\b(?:is|are|was|were|has|does|did)(?=\W*$)", full)]
        around = {i: w.span() for w in whole for i in range(*w.span())}
        left = {around.get(a, (a, b)) for a, b in rest}
        return sorted(left), len({m.span() for m in whole} | left)

    @staticmethod
    def _speaks(text: str, at: int) -> bool:
        """True for a symbol that may change the meaning, such as "~", "+" or an empty tick box."""
        if text[at] == "[":
            return bool(re.match(r"\[ ?\]", text[at:]))
        return not (text[at].isalnum() or _SILENT.match(text, at))

    def _kind_words(self, node_id: str) -> set[str]:
        label = self._label(self.graph.node(node_id)) or ""
        words = {label.lower(), "entity", "node", *_KIND_WORDS.get(label, ())}
        return {*words, *(f"{w}s" for w in words)}

    def _settle_described(self, text: str, names: _Names, settled: _Settled) -> None:
        """Settle a name that only a detail speaks of, if that detail is the statement itself:
        "INC-88 is ...", "INC-88 and INC-91 were ...", or the only record in the sentence."""
        alone = len({i for _, _, i in names.places}) == 1
        for place in settled.described:
            after = text[place[1] :]
            listed = _LIST.match(after)
            if (
                alone
                or _PREDICATE.match(after)
                or (listed and _PREDICATE.match(after, listed.end()))
            ):
                settled.spans.append(place)

    def _unsettled_links(
        self, text: str, claims: Sequence[Claim], names: _Names, settled: _Settled
    ) -> None:
        """In "INC-88 affected checkout-api by PR 415, which ...", nothing settles "by"."""
        objects = {at for c in claims for at in c.object_at}
        for start, _, _ in names.places:
            m = _LINKING.search(text[:start])
            if (
                m
                and start not in objects
                and not any(a <= m.start(1) < b for a, b in settled.spans)
            ):
                settled.links.append(m.span(1))

    @classmethod
    def _phrases(cls, sentence: str, left: Sequence[tuple[int, int]]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(sentence[a:b] for a, b in cls._runs(sentence, left)))

    @staticmethod
    def _runs(sentence: str, left: Sequence[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
        """Join words that only neutral words separate: "deleting the production database"."""
        runs: list[list[int]] = []
        for start, end in left:
            between = sentence[runs[-1][1] : start] if runs else ""
            joined = not re.search(r"[^\w\s'’#-]", between) and all(
                w.lower() in _NEUTRAL for w in re.findall(r"\w+", between)
            )
            if runs and joined:
                runs[-1][1] = end
            else:
                runs.append([start, end])
        return tuple((a, b) for a, b in runs)

    @staticmethod
    def _abstains(sentence: str, verbs: Sequence[re.Match[str]]) -> bool:
        """Return True for "not enough information", also "... to say whether A caused B"."""
        found = _ABSTAINS.search(sentence)
        if not found:
            return False
        opened = _OPEN_QUESTION.search(sentence, found.end())
        return all(opened and opened.end() <= verb.start() for verb in verbs)

    def _cited_nodes(self, aliases: Iterable[str]) -> dict[str, str]:
        rows = self.db.execute(
            f"MATCH (n:Entity) WHERE n.{ALIAS} IN $aliases "
            f"RETURN n.{ALIAS} AS alias, n.id AS id ORDER BY alias",
            {"aliases": list(aliases)},
        ).fetchall()
        return {row["alias"]: row["id"] for row in rows}

    # Names

    @staticmethod
    def _label(node: Node) -> str | None:
        return next((x for x in node.labels if x != "Entity"), None)

    @staticmethod
    def _name_pattern(node: Node) -> re.Pattern[str]:
        """Match the node's id, name or key in any case; pr-412 is also "PR 412" or "PR #412"."""
        names = [str(node.props[k]) for k in ("name", "key") if node.props.get(k)]
        patterns = [re.escape(x).replace(r"\-", r"[\s-]") for x in (node.id, *names)]
        if m := re.fullmatch(r"([A-Za-z]+)-(\d+)", node.id):
            prefix = "(?:pr|pull request)" if m[1].lower() == "pr" else m[1]
            patterns.append(rf"{prefix}[\s-]*#?{m[2]}")
        return re.compile(rf"(?<![\w-])(?:{'|'.join(patterns)})(?![\w-])", re.IGNORECASE)

    def _read_names(self, sentence: str, nodes: Mapping[str, str]) -> _Names:
        """Find every record in the sentence.

        A cited node is where it is named, else at its citation: models often put every citation at
        the end, where it does not show who did what.
        """
        cited, places, foreign = set(nodes.values()), set(), []
        spans = [m.span() for m in _CITATION.finditer(sentence)]
        unnamed = set()
        for node in self.graph.nodes:
            found = [m.span() for m in self._names[node.id].finditer(sentence)]
            spans += found
            places.update((start, end, node.id) for start, end in found)
            if node.id not in cited:
                foreign += [(a, sentence[a:b], self._label(node)) for a, b in found]
            elif not found:
                unnamed.add(node.id)
            # "session-cache-v2" is another entity than session-cache.
            for name in (node.props.get("name"), node.props.get("key")):
                if name and str(name).lower() in sentence.lower():
                    longer = rf"(?<![\w-]){re.escape(str(name))}-v?\d+(?![\w-])"
                    for m in re.finditer(longer, sentence, re.IGNORECASE):
                        if not any(p.fullmatch(m[0]) for p in self._names.values()):
                            foreign.append((m.start(), m[0], self._label(node)))
                            spans.append(m.span())
        # "cartservice v2" is not cartservice.
        places = {
            p
            for p in places
            if not any(q[0] <= p[0] and p[1] <= q[1] and q[1] - q[0] > p[1] - p[0] for q in places)
        }
        for prefix, label in self._id_labels.items():
            words = "(?:pr|pull request)" if prefix == "pr" else prefix
            for m in re.finditer(
                rf"(?<![\w-]){words}[\s-]*#?\d+(?![\w-])", sentence, re.IGNORECASE
            ):
                if not any(a <= m.start() and m.end() <= b for a, b in spans):
                    foreign.append((m.start(), m[0], label))
                    spans.append(m.span())
        for alias, node_id in nodes.items():
            if node_id in unnamed:
                places.update((*m.span(), node_id) for m in re.finditer(rf"\b{alias}\b", sentence))
        return _Names(
            tuple(sorted(places)), tuple(spans), tuple(sorted(foreign)), frozenset(unnamed)
        )

    def _referred(
        self, sentence: str, names: _Names, last: Mapping[str, str]
    ) -> list[tuple[int, int, str]]:
        """Find "this incident": the one record of its kind that the sentence has named so far, or
        else the one named last before it."""
        found = []
        unknown = self._unknown(names)
        for m in _BACK.finditer(sentence) if self.whole else ():
            after = [a for a, _, _ in names.places if a >= m.end()]
            if after and re.fullmatch(r"[\s,:(\"“]*", sentence[m.end() : min(after)]):
                continue  # "the incident, INC-88, ..."
            said = _SAID_AS[" ".join(m[1].lower().split())]
            here = {i for a, _, i in names.places if a < m.start() and self._kind(i) in said}
            here |= {x for a, x, kind in unknown if a < m.start() and kind in said}
            here = here or {last[kind] for kind in said if kind in last}
            if len(here) == 1 and (one := here.pop()) in self._names:
                found.append((*m.span(), one))
        return found

    @staticmethod
    def _unknown(names: _Names) -> list[tuple[int, str, str | None]]:
        """The records that the sentence names and that the store does not hold."""
        known = {a for a, _, _ in names.places}
        return [x for x in names.foreign if x[0] not in known]

    def _kind(self, node_id: str) -> str | None:
        return self._label(self.graph.node(node_id))

    def _named_last(self, sentence: str, last: Mapping[str, str]) -> dict[str, str]:
        """Return the record of each kind that "this incident" means after this sentence. It is
        forgotten as soon as the sentence may speak of another one."""
        names = self._read_names(sentence, {})
        words = sentence.lower()
        title = {
            n.id
            for n in self.graph.nodes
            if n.props.get("title") and str(n.props["title"]).lower() in words
        }
        now = {}
        for kind in _SAID_AS["issue"] | {"PR"}:
            named = {i for _, _, i in names.places if self._kind(i) == kind}
            named |= {x for _, x, label in self._unknown(names) if label == kind}
            unclear = _ANOTHER.search(sentence) or not _FULL_STOP.search(sentence)
            unclear = unclear or title - {last.get(kind)}
            end = max((b for _, b, i in names.places if i in named), default=0)
            later = [
                m
                for m in _ANOTHER.finditer(sentence, end)
                if m[0][-1] not in "sS"
                and not re.search(
                    r"\b(?:was|is)\s+(?:the\s+|a\s+)?$", sentence[: m.start()], re.IGNORECASE
                )
            ]
            if len(named) == 1:
                if not later:  # "INC-88 was followed by another incident"
                    now[kind] = named.pop()
            elif not named and not unclear and kind in last:
                now[kind] = last[kind]
        return now

    def _miscited(self, names: _Names) -> str | None:
        """Report "PR 415 [N570]" when N570 is pr-412: one entity named, another of its kind cited."""
        for at, _, node_id in names.places:
            label = self._label(self.graph.node(node_id))
            if node_id not in names.unnamed or label is None:
                continue
            for where, text, other in names.foreign:
                if other == label and where < at:
                    return f"names {text}, but cites {node_id}"
        return None

    # Relationships

    def _claims(
        self,
        sentence: str,
        verbs: Sequence[re.Match[str]],
        named: Sequence[tuple[int, int, str]],
    ) -> list[Claim]:
        """Return a claim per verb: the nodes between it and the verbs on either side.

        - In "A affected B and was caused by C", the second verb has no subject of its own after
          "and", so it takes the first one's.
        - In "A set B and C set D", C starts a new clause, so it is not an object of the first verb. In
          "A affected B and C, which depend on D" it is.
        - In "A raised B, which resolved C", "which" is B or the change that A made.
        - In "A resolved B by raising C", A did both.
        - In "the root cause of A is B", both nodes follow the phrase, and B is the subject.
        - In "A was set to 60s by B", the verb is passive, so B is the one that changed A.

        - In "A, owned by B, reads C", B cannot read a config, so A is the subject.
        - In "A was fixed in B", the verb is passive, so B fixed A.

        A verb whose two sides are not clear gives a claim without sides, and stays unchecked.
        """

        def unique(found: Iterable[tuple[int, str]]) -> tuple[str, ...]:
            return tuple(dict.fromkeys(node for _, node in found))

        places = [(start, node) for start, _, node in named]
        ends = {(start, node): end for start, end, node in named}

        def grouped(found: Sequence[tuple[int, str]]) -> list[list[tuple[int, str]]]:
            """Split into lists of names that belong together: "A and B"."""
            groups: list[list[tuple[int, str]]] = []
            for x in found:
                if groups and _LIST.fullmatch(sentence, ends[groups[-1][-1]], x[0]):
                    groups[-1].append(x)
                else:
                    groups.append([x])
            return groups

        claims: list[Claim] = []
        for i, verb in enumerate(verbs):
            phrase = verb[0] if verb[0] in self._types else " ".join(verb[0].lower().split())
            relation, reverse = self.phrases[phrase]
            left = verbs[i - 1].end() if i else 0
            right = verbs[i + 1].start() if i + 1 < len(verbs) else len(sentence)
            before = [(at, node) for at, node in places if left <= at < verb.start()]
            after = [(at, node) for at, node in places if verb.end() <= at < right]
            if i:
                before = before[self._clause_start(sentence, before, verb.start(), left) :]
            if i + 1 < len(verbs):
                after = after[
                    : self._clause_start(sentence, after, right, verb.end()) or len(after)
                ]
            # "In A, B caused C in D" is about B and C.
            groups = grouped(before)
            who = [g for g in groups if not _PREPOSITION.search(sentence[left : g[0][0]])]
            chosen = who[-1] if who else before
            target = next(iter(grouped(after)), [])
            subjects, objects, other = unique(chosen), unique(target), ()
            since = sentence[before[-1][0] if before else left : verb.start()]
            own = (
                before
                and not (
                    before[-1][0] in claims[-1].object_at
                    or before[-1][:1] == claims[-1].named[:1]
                    or _PREPOSITION.search(sentence[left : before[-1][0]])
                )
                if claims
                else False
            )
            if (
                claims
                and not own
                and (
                    re.search(r"\b(?:and|but)\b", since)
                    or (
                        _ASIDE.search(sentence[: claims[-1].at])
                        and re.search(r",\s*(?:\w+\s+)?$", since)
                    )
                )
            ):
                subjects = claims[-1].subjects
            elif claims and phrase.startswith("by "):
                subjects = tuple(
                    i for i in (*claims[-1].subjects, *claims[-1].objects) if self._has(i, PRS)
                )
            elif claims and claims[-1].relation.name == "change" and _RELATIVE_CLAUSE.search(since):
                other = tuple(dict.fromkeys(start for start, _ in claims[-1].pairs))
            elif not before and after and phrase.endswith((" of", " for")):
                copula = _COPULA.search(sentence, after[0][0], right)
                if copula:
                    subjects = unique(x for x in after if x[0] > copula.start())
                    objects = unique(x for x in after if x[0] < copula.start())
            passive = bool(_PASSIVE.search(sentence[: verb.start()]))
            gap = sentence[verb.end() : target[0][0]] if target else ""
            link = _LINKING.search(gap)
            if relation.name == "change" and not reverse:
                reverse = passive
                passive = False
                clear = not link or (reverse and link[1].lower() in _ACTORS)
            elif link and passive:
                reverse = not reverse
                clear = link[1].lower() in _ACTORS
            else:  # "A caused errors in B" is about both, and "errors" stays unchecked
                clear = not link or (
                    relation.name == "causal" and bool(re.match(r"\s+\w+\s+in\b", gap))
                )
            if _SUBORDINATE.search(gap) or _LIMIT_NOUN.search(sentence[left : verb.start()]):
                clear = False
            if relation.name == "causal":  # "which broke ADR-009" is not about a cause
                kinds = {self._label(self.graph.node(i)) for i in (*subjects, *objects)}
                clear = clear and not kinds & {"ADR", "Team"}
                # "Search was slow because of INC-88" is what AFFECTED records, not a cause of INC-88
                causes, effects = (subjects, objects) if reverse else (objects, subjects)
                clear = clear and not any(
                    self._linked(a, "AFFECTED", b) for a in causes for b in effects
                )
            if clear and subjects and objects and not other and relation.name != "causal":
                fits = self._roles(relation, reverse)
                if not fits(subjects, objects):
                    more = [unique(g) for g in reversed(groups)]
                    more += [claims[-1].subjects] if claims else []
                    better = next((x for x in more if x and fits(x, objects)), None)
                    if better:
                        chosen = next((g for g in groups if unique(g) == better), [])
                        subjects = better
                    elif relation.name == "resolution":
                        # A person may be said to have fixed it. A file or a service may not: the
                        # sentence is about something else.
                        kinds = {self._label(self.graph.node(i)) for i in (*subjects, *objects)}
                        clear = kinds <= {"PR", "Person", "Incident", "Issue"}
                    elif relation.name in ("impact", "change") and not verb[0].isupper():
                        # Everyday words: "which affected checkout-api" may be about anything.
                        clear = fits(objects, subjects)
            if not clear:
                subjects = objects = other = ()
            near = [
                *{x[1]: x for x in chosen}.values(),
                *{x[1]: x for x in reversed(after)}.values(),
            ]
            used = [x for x in near if x[1] in {*subjects, *objects}]
            used = [x for x in used if x in chosen or x in target or not before]
            claims.append(
                Claim(
                    phrase,
                    verb.start(),
                    verb.end(),
                    relation,
                    reverse,
                    subjects,
                    objects,
                    other,
                    tuple((at, ends[at, node]) for at, node in used),
                    tuple(at for at, _ in used if at >= verb.end()),
                )
            )
        return claims

    def _roles(
        self, relation: Relation, reverse: bool
    ) -> Callable[[tuple[str, ...], tuple[str, ...]], bool]:
        """Return whether two sides are of kinds that this relationship joins in the records."""
        starts, ends = set(), set()
        for e in self.graph.edges:
            kinds = [self._label(self.graph.node(i)) for i in (e.src_id, e.dst_id)]
            if e.rel_type in relation.follow:
                starts.add(kinds[0])
                ends.add(kinds[1])
            if e.rel_type in relation.against:
                starts.add(kinds[1])
                ends.add(kinds[0])

        def fits(subjects: tuple[str, ...], objects: tuple[str, ...]) -> bool:
            a, b = (objects, subjects) if reverse else (subjects, objects)
            return {self._label(self.graph.node(i)) for i in a} <= starts and {
                self._label(self.graph.node(i)) for i in b
            } <= ends

        return fits

    def _wrong_detail(
        self, sentence: str, nodes: Mapping[str, str], names: _Names, settled: _Settled
    ) -> str | None:
        """Check details in the prompt's notation, "tier=p2", against the entity cited just before
        them, or against the link when they are inside its arrow (D-070)."""
        cited, citations = set(nodes.values()), list(_CITATION.finditer(sentence))
        arrows = [m.span() for m in _ARROW.finditer(sentence)]
        for m in _DETAIL.finditer(sentence):
            if any(a <= m.start(1) < b for a, b in names.spans):
                continue  # "jwt_ttl=900s" is read by _check_values
            if m[1] == "value" and not citations:
                continue  # it may be the value that a change set, not the one now
            if any(start < m.start() < end for start, end in arrows):
                ends = [e for e in self.graph.edges if {e.src_id, e.dst_id} <= cited]
                owner, owners, props = "the link", [], [e.props for e in ends]
            else:
                last = [c[1] for c in citations if c.start() < m.start()][-1:]
                owners = [nodes[a] for text in last for a in re.findall(r"N\d+", text)]
                if not citations:
                    owners = [i for _, _, i in self._owners(*m.span(), sentence, (), names, m[1])]
                    if not owners:
                        continue
                owner = " and ".join(owners)
                props = [n.props for n in self.graph.nodes if n.id in owners]
            rest = sentence[m.start(2) :]
            real = [str(DEFAULT_DISPLAY.value(p[m[1]])) for p in props if m[1] in p]
            right = [v for v in real if rest.startswith(v) and not rest[len(v) :][:1].isalnum()]
            if right:
                near = [p for p in names.places if p[2] in owners and p[1] <= m.start()][-1:]
                settled.add(near, (m.start(), m.start(2) + len(right[0])))
                settled.records.update(owners)
            else:
                said = f"{m[1]}={m[2].strip()}"
                return f"{said} is not what the prompt says about {owner or 'any entity'}"
        return None

    @staticmethod
    def _clause_start(
        sentence: str, between: Sequence[tuple[int, str]], verb: int, left: int
    ) -> int:
        """Return the index of the first node of a new clause before a verb; 0 if there is none."""
        if not between or _RELATIVE_CLAUSE.search(sentence, between[-1][0], verb):
            return 0
        starts = [m.start() for m in _NEW_CLAUSE.finditer(sentence, left, between[-1][0])]
        return sum(at < starts[-1] for at, _ in between) if starts else 0

    def _prove(self, claim: Claim) -> dict[tuple[str, str], tuple[str, ...] | None]:
        by_person = claim.relation.name == "resolution"
        return {
            (a, b): self._path(claim.relation, a, b)
            or (self._fixed_by_person(a, b) if by_person else None)
            for a, b in claim.pairs
        }

    def _fixed_by_person(self, issue: str, person: str) -> tuple[str, ...] | None:
        """A person resolved an issue if they wrote a change that did."""
        for e in self.graph.edges_at(issue):
            if e.rel_type == "RESOLVED_BY" and self._linked(person, "WROTE", e.dst_id):
                return (issue, e.dst_id, person)
        return None

    def _acting(
        self, text: str, places: Sequence[tuple[int, int, str]], settled: _Settled
    ) -> tuple[tuple[int, int, str], ...]:
        """In "fixed by @ann in PR 12" and "@ann fixed issue 5 in PR 12", the pull request acts for
        the person who wrote it, so it takes their place."""
        found = list(places)
        for i, (start, end, change) in enumerate(places):
            link = re.search(r"\b(?:in|with|via|through)\s+$", text[:start])
            if not link or not self._has(change, PRS):
                continue
            for k in range(i - 1, max(-1, i - 3), -1):
                person = places[k]
                between = text[person[1] : link.start()]
                acts = re.match(rf"\s+{_FIXED}\b[^,;]*$", between) or (
                    not between.strip() and re.search(rf"\b{_FIXED}\s+by\s+$", text[: person[0]])
                )
                if acts and self._linked(person[2], "WROTE", change):
                    found[k] = (person[0], person[1], change)
                    found[i] = None
                    settled.spans.append((link.start(), end))
                    break
        return tuple(x for x in found if x)

    def _check_where(
        self,
        text: str,
        at: int,
        owners: Sequence[tuple[int, int, str]],
        names: _Names,
        settled: _Settled,
    ) -> None:
        """In "INC-88 involved slow responses in checkout-api and search-api", "in" says where: it is
        proved if every service named there was affected."""
        link = re.match(r"\s+(?:in|for|on|across|with)\s+(?:(?:the|our)\s+)?", text[at:])
        first = next((k for k, x in enumerate(names.places) if x[0] >= at), None)
        if not link or first is None or names.places[first][0] != at + link.end():
            return
        listed = [names.places[first]]
        for x in names.places[first + 1 :]:
            if not _LIST.fullmatch(text, listed[-1][1], x[0]):
                break
            listed.append(x)
        if all(self._linked(i, "AFFECTED", x[2]) for _, _, i in owners for x in listed):
            settled.spans += [(at, at + link.end()), *(x[:2] for x in listed)]

    def _path(self, relation: Relation, start: str, end: str) -> tuple[str, ...] | None:
        rows = self.db.execute(
            _PATH % relation.max_hops,
            {
                "start": start,
                "end": end,
                "follow": list(relation.follow),
                "against": list(relation.against),
                "last": list(relation.last),
            },
        ).fetchall()
        return tuple(rows[0]["ids"]) if rows else None

    def _recorded_causes(self, effect: str) -> list[str]:
        edges = self.graph.edges_at(effect)
        return sorted(e.dst_id for e in edges if e.rel_type == "CAUSED_BY" and e.src_id == effect)

    def _part_of(self, change: str, causes: Iterable[str]) -> bool:
        """True for a PR that changed the config recorded as the cause, or the reverse."""
        return any(
            self._linked(change, CHANGED_BY, c) or self._linked(c, CHANGED_BY, change)
            for c in causes
        )

    # Time order

    def _has_ended(self, claims: Sequence[Claim], text: str) -> str | None:
        """Report a link that the sentence states as current and that a record has closed."""
        for claim in claims:
            if claim.relation.name == "causal" or _HISTORY.search(
                self._clause(text, claim, claims)
            ):
                continue
            for start, end in claim.pairs:
                path = self._path(claim.relation, start, end) or ()
                for a, b in pairwise(path):
                    for e in self.graph.edges_at(a):
                        if {e.src_id, e.dst_id} == {a, b} and e.key in self._ended:
                            return (
                                f"{e.src_id} {claim.verb} {e.dst_id} ended on {self._ended[e.key]}"
                            )
        return None

    @staticmethod
    def _clause(text: str, claim: Claim, claims: Sequence[Claim]) -> str:
        """Return the words between the verbs around a claim, with its own verb unless that is
        "supersedes": in "B replaced A, and C governs D", "replaced" says nothing about C."""
        start = max((c.end for c in claims if c.at < claim.at), default=0)
        end = min((c.at for c in claims if c.at > claim.at), default=len(text))
        verb = "" if claim.relation.name == "supersession" else text[claim.at : claim.end]
        return f"{text[start : claim.at]}{verb}{text[claim.end : end]}"

    def _has(self, node_id: str, props: Mapping[str, str]) -> bool:
        return any(label in props for label in self.graph.node(node_id).labels)

    def _linked(self, src: str, rel_type: str, dst: str) -> bool:
        return any(e.key == (src, rel_type, dst) for e in self.graph.edges_at(src))

    def _changes(self, config: str) -> list[str]:
        """Return the PRs in the prompt that modified a config."""
        edges = self.graph.edges_at(config)
        ids = {e.src_id for e in edges if e.rel_type == CHANGED_BY and e.dst_id == config}
        return sorted(i for i in ids if self._has(i, PRS))

    def _time_order(
        self, relation: Relation, effect: str, change: str, cited: set[str]
    ) -> tuple[Verdict, str] | None:
        """Compare the change that the sentence cites with the incident.

        For a config, the change is a PR that the sentence also cites; its updated_at is only the
        latest update. A missing time never counts against a claim, as in the packer.
        """
        causal = relation.time is TimeRule.CAUSE_NOT_AFTER_INCIDENT
        events = (
            [change] if self._has(change, PRS) else [i for i in self._changes(change) if i in cited]
        )

        def fits(event: str, incident: str, props: Mapping[str, str] = PRS) -> bool:
            a = node_time(self.graph.node(event), props)
            b = node_time(self.graph.node(incident), INCIDENTS)
            if a is None or b is None:
                return True
            return a[0] <= b[1] if causal else a[1] >= b[0]

        if self._has(effect, INCIDENTS):
            if events and not any(fits(event, effect) for event in events):
                order = "after" if causal else "before"
                return Verdict.CONTRADICTED, f"{' and '.join(events)} was merged {order} {effect}"
            states = self._linked(effect, CLAIM[relation.time], change)
            if self._linked(effect, OPPOSITE[relation.time], change) and not states:
                return Verdict.UNSUPPORTED, f"the prompt links {effect} to {change} as the opposite"
            incidents = [effect]
        else:
            states = False
            edges = self.graph.edges_at(effect)
            incidents = [
                e.src_id for e in edges if self._has(e.src_id, INCIDENTS) and e.src_id != effect
            ]
        # The packer applied the rule to a causal prompt, with the times of the whole store. In any
        # other prompt, something has to show that a change came first.
        if causal and not self.causal and not states and incidents:
            known = [(i, PRS) for i in events or self._changes(change)]
            if not events and self._has(change, CONFIGS):
                known.append((change, CONFIGS))
            if known and not any(fits(i, inc, props) for i, props in known for inc in incidents):
                return (
                    Verdict.UNDETERMINED,
                    f"no change in the prompt is before {', '.join(incidents)}",
                )
        return None

    # Values, dates and details

    def _owners(
        self,
        start: int,
        end: int,
        text: str,
        claims: Sequence[Claim],
        names: _Names,
        prop: str,
        adjective: bool = False,
    ) -> tuple[tuple[int, int, str], ...]:
        """Return where the records are named that the words at start:end describe, if every one has the property.

        - An adjective describes the name right after it: "the SEV-1 incident INC-88".
        - Else it is the name before: "INC-88, a SEV-1 incident", and with "are" or "were" the whole
          list, "INC-88 and INC-91 were ...".
        - After "and", it is the subject again: "INC-88 affected checkout-api and is still open".

        Empty when the grammar does not say, so that a detail is never lent to another record.
        """

        def having(places: Iterable[tuple[int, int, str]]) -> tuple[tuple[int, int, str], ...]:
            places = tuple(places)
            has = all(self.graph.node(i).props.get(prop) is not None for _, _, i in places)
            return places if has else ()

        after = next((x for x in names.places if x[0] >= end), None)
        if adjective and after:
            between = text[end : after[0]]
            if re.fullmatch(
                r"\s*(?:(?:service|incident|issue|config|pr|adr|rule|policy)\s+)?", between
            ):
                return having([after])
        before = [x for x in names.places if x[1] <= start]
        if not before:
            return ()
        nearest = before[-1]
        between = text[nearest[1] : start]
        earlier = [c for c in claims if c.at < start]
        if _JOINS.search(between) and earlier and nearest[0] in earlier[-1].object_at:
            subject = [
                x for x in before if x[2] in earlier[-1].subjects and x[:2] in earlier[-1].named
            ]
            return having(subject)
        group = [nearest]
        for x in reversed(before[:-1]):
            if not _LIST.fullmatch(text, x[1], group[-1][0]):
                break
            group.append(x)
        plural = _PLURAL.search(text[nearest[1] : end])
        return having(group if plural else group[:1])

    def _quotes(
        self, sentence: str, names: _Names, about: Iterable[str]
    ) -> list[tuple[tuple[int, int], tuple[tuple[int, int, str], ...]]]:
        """Find titles, summaries and other texts of a record written out in full, and whose they
        are. Their words are a quotation, not claims."""
        found = []
        for i in sorted(about):
            for prop, value in self.graph.node(i).props.items():
                if prop in _NOT_QUOTED or not isinstance(value, str) or len(value) < 5:
                    continue
                words = re.escape(value)
                if prop == "title" and self._has(i, INCIDENTS):
                    # "a connectivity issue" for "Connectivity issues"
                    words = re.sub(r"\b([a-z]{4,}?)s?\b", r"\1s?", words, flags=re.IGNORECASE)
                    words += r"(?:\s+(?:issue|problem))?"
                m = re.search(rf"(?<!\w){words}(?![\w%+]|[.,]\d)", sentence, re.IGNORECASE)
                if find_days(value) or not m:
                    continue
                text = blank(sentence, names.spans)
                outside = replace(
                    names,
                    places=tuple(p for p in names.places if p[1] <= m.start() or m.end() <= p[0]),
                )
                owners = self._owners(*m.span(), text, (), outside, prop, adjective=True)
                found.append((m.span(), owners if [x[2] for x in owners] == [i] else ()))
        return found

    def _detail_patterns(self) -> list[tuple[str, re.Pattern[str]]]:
        """Return how a sentence states a severity, status, tier or author, by property. The
        statuses and authors are those the records use."""

        def values(*props: str) -> set[str]:
            return {
                str(n.props[p]).lower() for n in self.graph.nodes for p in props if n.props.get(p)
            }

        def either(words: Iterable[str]) -> str:
            return "|".join(map(re.escape, sorted(words, key=lambda w: (-len(w), w))))

        found = [
            ("sev", r"\bsev(?:erity)?[\s-]*(?:level\s*)?(?P<v>\d)\b"),
            ("tier", r"\btier[\s-]*(?:is\s+|of\s+)?(?P<v>p?\d)\b|\b(?P<w>p\d)\b(?=\s+service)"),
        ]
        for prop in ("status", "state"):
            if known := values(prop):
                # Every status word, also one that no record has: all of them may be closed.
                words = either(known.union(*_STATUS_WORDS.values()))
                found.append(
                    (
                        prop,
                        (
                            r"\b(?:(?P<past>was|were)|is|are|remains?|now|still|currently)\s+"
                            rf"(?:(?:still|now|currently|already)\s+)*(?P<v>{words})\b(?!\s+(?:by|with))"
                            rf"|\b(?P<w>{words})\s+(?=(?:incident|issue|adr|pr|rule|policy)\b)"
                        ),
                    )
                )
        if known := values("impact"):
            words = either(known | _IMPACTS)
            found.append(
                (
                    "impact",
                    (
                        rf"\b(?P<v>{words})\s+(?:impact|incident|outage|issue|severity|problem|one|in\s+nature)\b"
                        rf"|\bimpact\s+(?:level\s+)?(?:was|is|of)\s+(?P<w>{words})\b"
                        rf"|\b(?:was|is)\s+(?:(?:classified|rated|categorized)\s+as\s+)?(?P<x>{words})"
                        r"(?=\s*(?:[,.;)]|and\b|$))"
                    ),
                )
            )
        if known := values("author"):
            who = either(known)
            alone = r"(?![\w-]|\s*(?:,|and|or|&)\s*\0)"  # not "by dev-a and PR 415"
            found.append(
                (
                    "author",
                    (
                        rf"\b(?:authored|written|opened)\s+by\s+(?P<v>{who}){alone}"
                        rf"|(?<=\0)\s+by\s+(?P<w>{who}){alone}"
                        rf"|\bauthor(?:\s+of\s+\0+)?\s+(?:is|was)\s+(?P<x>{who}){alone}"
                        rf"|(?<![\w-])(?P<y>{who})\s+(?:wrote|authored|opened)(?=\s+\0)"
                    ),
                )
            )
        links = {
            str(e.props["protocol"]).lower() for e in self.graph.edges if e.props.get("protocol")
        }
        if links:
            found.append(("protocol", rf"\b(?:over|via|using|through)\s+(?P<v>{either(links)})\b"))
        return [(prop, re.compile(pattern, re.IGNORECASE)) for prop, pattern in found]

    def _find_details(self, text: str) -> list[tuple[str, re.Match[str]]]:
        return [(prop, m) for prop, pattern in self._details for m in pattern.finditer(text)]

    def _check_details(
        self,
        text: str,
        details: Sequence[tuple[str, re.Match[str]]],
        claims: Sequence[Claim],
        names: _Names,
        settled: _Settled,
    ) -> None:
        for prop, m in details:
            said = next(v for k, v in m.groupdict().items() if k != "past" and v).lower()
            if prop == "protocol":
                claim = next((c for c in reversed(claims) if c.end <= m.start()), None)
                ends = claim.pairs if claim and claim.relation.name == "dependency" else []
                links = [
                    e for pair in ends for e in self.graph.edges_at(pair[0]) if e.dst_id == pair[1]
                ]
                # "A depends on B and C over http" says it of both.
                known = {f"{e.src_id} to {e.dst_id}": str(e.props.get(prop, "")) for e in links}
                known = known if len(links) == len(ends) and all(known.values()) else {}
                owners = ()
            else:
                owners = self._owners(*m.span(), text, claims, names, prop, adjective=True)
                known = {i: str(self.graph.node(i).props[prop]) for _, _, i in owners}
            if not known:
                continue
            if prop in ("sev", "tier") and not all(re.search(r"\d", v) for v in known.values()):
                continue  # "SEV-1" cannot be compared with a record that says "major"
            if prop in ("sev", "tier"):
                right = {
                    i
                    for i, v in known.items()
                    if int(re.sub(r"\D", "", v)) == int(re.sub(r"\D", "", said))
                }
            else:
                right = {
                    i
                    for i, v in known.items()
                    if said in {v.lower(), *_STATUS_WORDS.get(v.lower(), ())}
                }
            if len(right) == len(known):
                kind = re.match(r"\s+(\w+)", text[m.end() :])
                kinds = [self._kind_words(i) for _, _, i in owners]
                more = kind and kinds and all(kind[1].lower() in words for words in kinds)
                settled.add(owners, (m.start(), m.end() + (kind.end() if more else 0)))
                if prop == "impact":  # "The impact of INC-88 was minor"
                    lead = re.search(r"\bimpact\s+of\s+$", text[: owners[0][0]], re.IGNORECASE)
                    settled.spans += [lead.span()] if lead else []
                settled.values += 1
            elif not right and not (
                m.groupdict().get("past")
                and (
                    said in _STATUS_WORDS["open"]
                    or said in _STATUS_WORDS  # "the cause was identified": a step on the way
                    and "open" in _STATUS_WORDS[said]
                    or "superseded" in known.values()
                )
            ):
                # "was open" may have been true once, and "INC-88 and INC-91 were SEV-1 and SEV-3" is
                # not wrong because one of them differs.
                other = next(i for i in known if i not in right)
                settled.refute(
                    f"{m[0].strip()}, but the record of {other} says {known[other]}", m.span()
                )

    def _find_limits(self, text: str) -> list[tuple[int, int, bool, bool, Quantity]]:
        """Return where a sentence limits a number: start, end, whether from below, and whether the
        number itself is left out."""
        found = []
        for q in find_quantities(text):
            for up, strict, pattern in _LIMITS:
                if m := pattern.search(text[: q.start]):
                    found.append((m.start(), q.end, up, strict, q))
                    break
        return found

    def _check_limits(
        self,
        text: str,
        limits: Sequence[tuple[int, int, bool, bool, Quantity]],
        claims: Sequence[Claim],
        names: _Names,
        settled: _Settled,
    ) -> None:
        """Compare "must stay at or above 900s" with the rule named, or the one rule in force for
        the config named. "PR 415 raised it to at least 900s" states no rule, so it stays unchecked."""
        for start, end, up, strict, q in limits:
            if self._check_bound(text, (start, end, up, strict, q), claims, names, settled):
                continue
            before = [x for x in names.places if x[0] < start]
            named = {x[2]: x for x in before if self.graph.node(x[2]).props.get("rule_text")}
            if len(named) > 1:
                continue  # "ADR-004, superseded by ADR-009, required ..." needs more grammar
            if named:
                ((rule_id, place),) = named.items()
            elif before:
                place = before[-1]
                rules = [
                    e.src_id
                    for e in self.graph.edges_at(place[2])
                    if e.rel_type == "GOVERNS" and e.src_id not in self.superseded
                ]
                if len(rules) != 1:
                    continue
                rule_id = rules[0]
            else:
                continue
            since = place[1]
            if any(since <= c.at < start and c.relation.name != "policy" for c in claims):
                continue
            if not (_RULES if named else _OBLIGES).search(text, since, end) or re.search(
                r"\bto\s+(?:an?\s+)?$", text[:start]
            ):
                continue  # "cut it to a minimum of 20" says what was done, not what the rule is
            rule = str(self.graph.node(rule_id).props.get("rule_text") or "")
            known = self._find_limits(rule)
            if len(known) != 1:
                continue
            rule_start, _, real_up, real_strict, real = known[0]
            if (up, strict) == (real_up, real_strict) and q.same(real):
                about = {w.lower() for w in _WORD.findall(rule[:rule_start])} - _RULE_WORDS
                about -= _NEUTRAL
                said = {w.lower() for w in _WORD.findall(text[since:start])}
                fine = _RULE_WORDS | (about if about <= said else set())
                words = [
                    m.span() for m in _WORD.finditer(text, since, start) if m[0].lower() in fine
                ]
                governed = [
                    x
                    for x in names.places
                    if since <= x[0] < end and self._linked(rule_id, "GOVERNS", x[2])
                ]
                settled.spans += [x[:2] for x in (place, *governed)]
                middle = re.match(r"cap(?:s|ped)?\s+(\S+)\s+at", text[start:end], re.IGNORECASE)
                spans = [(start, end)]
                if middle:  # what is capped is a claim of its own
                    a, b = (start + i for i in middle.span(1))
                    spans = [(start, a), (b, end)]
                settled.add([place], *spans, *words)
            elif up != real_up or not q.same(real):
                settled.refute(f"{text[start:end]}, but {rule_id} says: {rule}", (start, end))

    def _check_bound(
        self,
        text: str,
        limit: tuple[int, int, bool, bool, Quantity],
        claims: Sequence[Claim],
        names: _Names,
        settled: _Settled,
    ) -> bool:
        """Compare "lowered it to less than 900s" with the new value, and "it is below 900s" with
        the value now. Return False if the sentence says neither."""
        start, end, up, strict, q = limit
        claim = next((c for c in reversed(claims) if c.at < start), None)
        last = next((x for x in reversed(names.places) if x[1] <= start), None)
        owners: tuple[tuple[int, int, str], ...] = ()
        known: list[Quantity] = []
        if now := re.search(r"\bis\s+(?:(?:now|currently)\s+)?$", text[:start], re.IGNORECASE):
            owners = self._owners(now.start(), end, text, claims, names, "value")
            for _, _, i in owners:
                known += property_quantities("value", self.graph.node(i).props["value"])
            since = now.start()
        elif claim and last and (last[0] < claim.at or last[0] in claim.object_at):
            since = max(claim.end, last[1])
            if re.fullmatch(r"\s*(?:to\s+(?:an?\s+)?)?", text[since:start], re.IGNORECASE):
                known = [new for _, new in self._diffs(claim)]
        if not known or any(q.kind and q.kind != k.kind for k in known):
            return False

        def meets(k: Quantity) -> bool:
            a, b = (k.size, q.size) if q.kind else (k.number, q.number)
            return (a > b if up else a < b) or (a == b and not strict)

        if all(meets(k) for k in known):
            settled.add(owners, (since, end))
            settled.values += 1
        elif not any(meets(k) for k in known):
            texts = ", ".join(k.text for k in known)
            settled.refute(f"{text[start:end]}, but the recorded value is {texts}", (start, end))
        return True

    def _check_days(
        self, text: str, claims: Sequence[Claim], names: _Names, settled: _Settled
    ) -> None:
        """Compare dates and clock times with the record they are said of.

        "merged on" names the property, so another date is wrong. After "caused" or "resolved" a date
        may mean something else, so there it can only be proved."""
        events = self.verbs.events
        # A verb that joins two records says who did it, not when: "PR 415 resolved INC-88 on ...".
        joining = [
            (c.at, c.end) for c in claims if c.pairs and c.relation.name in ("change", "resolution")
        ]

        def owned(m: re.Match[str], since: int = 0) -> tuple[Any, str]:
            for prop in events[m[0].lower()]:
                span = (since + m.start(), since + m.end())
                if owners := self._owners(*span, text, claims, names, prop):
                    return owners, prop
            return (), ""

        for m in _EVENT_WORD.finditer(text):
            word = m[0].lower()
            if word in events and word not in self.phrases and word != "until":
                owners, _ = owned(m)
                if owners:
                    settled.add(owners, m.span())
        days = find_days(text)
        self._check_period(text, days, claims, names, settled)
        before = 0
        clocks = list(_CLOCK.finditer(text))
        alone = [
            c
            for c in clocks
            if not any(
                c is self._clock_beside(text, d.start, d.end, clocks)
                or d.start <= c.start() < d.end
                for d in days
            )
        ]
        for when in sorted(
            [*days, *alone], key=lambda x: x.start if isinstance(x, Day) else x.start()
        ):
            day = when if isinstance(when, Day) else None
            start, end = (day.start, day.end) if day else when.span()
            since = max([before, *(b for _, b, _ in names.places if b <= start)])
            before = end
            words = _EVENT_WORD.finditer(text[since:start])
            event = next(
                (
                    w
                    for w in reversed(list(words))
                    if w[0].lower() in events
                    and not any(a <= since + w.start() < b for a, b in joining)
                ),
                None,
            )
            if event:
                owners, prop = owned(event, since)
            elif day:
                claim = next((c for c in reversed(claims) if c.at < start and c.pairs), None)
                ends = [i for pair in claim.pairs for i in pair] if claim else []
                changed = claim and claim.relation.name in ("change", "resolution")
                prop = "merged_at" if changed else "occurred_at"
                label = "PR" if changed else "Incident"
                if claim and claim.relation.name == "opening":
                    prop, label = "opened_at", "Issue"
                ids = {i for i in ends if label in self.graph.node(i).labels}
                owners = tuple(x for x in names.places if x[2] in ids and x[:2] in claim.named)
                if any(self.graph.node(i).props.get(prop) is None for i in ids):
                    owners = ()
            else:
                owners = ()
            if not owners:
                continue
            times = [parse_time(self.graph.node(i).props[prop], i, prop) for _, _, i in owners]
            who = " and ".join(i for _, _, i in owners)
            # "until" may be about something that ended earlier, unless the record itself "lasted".
            until = event and event[0].lower() == "until"
            lasted = re.search(r"\blasted\s+$", text[: since + event.start()]) if until else None
            if day and not all(day.same(t) for t in times):
                if event and not any(day.same(t) for t in times) and (lasted or not until):
                    settled.refute(f"{day.text} does not match {prop} of {who}", (start, end))
                continue
            spans = [(start, end)] if day else []
            clock = when if not day else self._clock_beside(text, start, end, clocks)
            if clock:
                zone = re.match(r"\s*UTC\b", text[clock.end() :])
                if all(t[0].strftime("%H:%M") == _hours(clock) for t in times):
                    spans.append((clock.start(), clock.end() + (zone.end() if zone else 0)))
                    began = [
                        self.graph.node(i).props.get("occurred_at") or "" for _, _, i in owners
                    ]
                    same = re.match(
                        r"\s*(?:UTC)?,?\s*(?:on\s+|of\s+)?the\s+(same|next|following)\s+day\b",
                        text[clock.end() :],
                        re.IGNORECASE,
                    )
                    later = timedelta(days=0 if same and same[1].lower() == "same" else 1)
                    if same and all(
                        b[:10] == str((t[0] - later).date()) for b, t in zip(began, times)
                    ):
                        spans.append((clock.end(), clock.end() + same.end()))
                elif event and zone and (lasted or not until):
                    what = f"{clock[0].strip()} UTC does not match {prop} of {who}"
                    settled.refute(what, (clock.start(), clock.end() + zone.end()))
                    continue
            if event:
                spans.append((since + event.start(), since + event.end()))
            if lasted:
                spans.append(lasted.span())
            settled.add(owners, *spans)

    def _check_period(
        self,
        text: str,
        days: Sequence[Day],
        claims: Sequence[Claim],
        names: _Names,
        settled: _Settled,
    ) -> None:
        """Prove "from 23:10 UTC to 01:49 UTC on 12 August". Without a second date, it must have ended
        on the day it started."""
        clock = _CLOCK.pattern
        # The groups of the two times are 1 to 2 and 3 to 4.
        period = rf"\bfrom\s+{clock}(?:\s*UTC)?\s+(?:to|until)\s+{clock}(?:\s*UTC)?"
        for m in re.finditer(period, text, re.IGNORECASE):
            owners = self._owners(*m.span(), text, claims, names, "resolved_at")
            nodes = [self.graph.node(i) for _, _, i in owners]
            if not nodes or not all(n.props.get("occurred_at") for n in nodes):
                continue
            on = re.compile(r"\s*(?:,|on)?\s*(?:the\s+)?")
            last = next(
                (d for d in days if d.start >= m.end() and on.fullmatch(text, m.end(), d.start)),
                None,
            )
            first, second = list(_CLOCK.finditer(m[0]))
            right = []
            for n in nodes:
                began = parse_time(n.props["occurred_at"], n.id, "occurred_at")
                ended = parse_time(n.props["resolved_at"], n.id, "resolved_at")
                right.append(
                    f"{began[0]:%H:%M}" == _hours(first)
                    and f"{ended[0]:%H:%M}" == _hours(second)
                    and (last.same(ended) if last else began[0].date() == ended[0].date())
                )
            if all(right):
                settled.add(owners, (m.start(), last.end if last else m.end()))

    @staticmethod
    def _clock_beside(
        text: str, start: int, end: int, clocks: Sequence[re.Match[str]]
    ) -> re.Match[str] | None:
        """The time next to a date: "29 November at 02:00" or "02:00 UTC on 29 November"."""
        for m in clocks:
            if m.start() >= end and re.fullmatch(r"\s*,?\s*(?:at)?\s*", text[end : m.start()]):
                return m
            if m.end() <= start and re.fullmatch(
                r"\s*(?:UTC\s*)?(?:,|on)?\s*", text[m.end() : start]
            ):
                return m
        return None

    def _diffs(self, claim: Claim) -> list[tuple[Quantity, Quantity]]:
        """Return (old, new) for each change that a claim states, read from "3600s -> 60s". Empty
        if one of them has no such pair, because the sentence speaks of all of them."""
        found = []
        if claim.relation.name != "change":
            return found
        for start, end in claim.pairs:
            for edge in self.graph.edges_at(start):
                if edge.key == (start, CHANGED_BY, end):
                    sides = [
                        find_quantities(x) for x in _DIFF.split(str(edge.props.get("diff", "")))
                    ]
                    if len(sides) != 2 or any(len(side) != 1 for side in sides):
                        return []
                    found.append((sides[0][0], sides[1][0]))
        return found

    def _way(self, claim: Claim) -> int:
        """Return 1 for a verb such as "raised", -1 for "lowered", else 0."""
        return (claim.verb in self.verbs.up) - (claim.verb in self.verbs.down)

    def _way_is_known(self, claim: Claim) -> bool:
        """False for "raised" when the records do not say which way the value went."""
        diffs = self._diffs(claim)
        return not self._way(claim) or (bool(diffs) and all(a.kind == b.kind for a, b in diffs))

    def _says_no_more(self, claim: Claim, text: str) -> bool:
        """False if the verb says something that the link alone does not record."""
        if claim.verb == "restored":  # to what it was before
            return False
        now = claim.verb in ("affects", "affect") or (
            claim.verb == "affecting" and _PASSIVE.search(text[: claim.at])
        )
        if now:
            states = [self.graph.node(i).props.get("status") for i, _ in claim.pairs]
            return all(str(x).lower() in _STATUS_WORDS["open"] for x in states)
        return self._way_is_known(claim)

    def _wrong_way(self, claim: Claim) -> str | None:
        """Report "raised" for a value that went down, or the reverse."""
        for a, b in self._diffs(claim):
            if a.kind == b.kind and (b.size - a.size) * self._way(claim) < 0:
                return f"{claim.verb}, but the change was {a.text} to {b.text}"
        return None

    def _check_values(
        self,
        text: str,
        limits: Sequence[tuple[int, int, bool, bool, Quantity]],
        claims: Sequence[Claim],
        names: _Names,
        settled: _Settled,
    ) -> None:
        """Compare each number with the value it is said to be. A number whose owner is not clear is
        left unchecked, even if some record holds the same number."""
        for claim in claims:
            if wrong := self._wrong_way(claim):
                settled.refute(wrong, (claim.at, claim.end))
        text = blank(text, [m.span() for m in _STATUS_CODE.finditer(text)])
        text = blank(text, [m.span() for m in _CLOCK.finditer(text)])
        text = blank(text, [(start, end) for start, end, *_ in limits])
        told = set()  # the sides of each change that a number was given for
        for q in find_quantities(text):
            before = text[: q.start]

            def compare(
                owners: Iterable[tuple[int, int, str]],
                known: Sequence[Quantity],
                what: str,
                start: int = q.start,
                q: Quantity = q,
            ) -> None:
                if known and all(q.same(k) for k in known):
                    settled.add(owners, (start, q.end))
                elif known and not any(q.same(k) for k in known):
                    texts = ", ".join(k.text for k in known)
                    settled.refute(f"{q.text} is not {what} ({texts})", (q.start, q.end))

            # "from V" and "to V" are the two sides of the change that the last verb states.
            claim = next((c for c in reversed(claims) if c.at < q.start), None)
            diffs = self._diffs(claim) if claim else []
            if side := _OLD.search(before) or _NEW.search(before):
                # In "A cut B to 4 and C to 10s", 10s is not said of B.
                last = next((x for x in reversed(names.places) if x[1] <= q.start), None)
                old = side.re is _OLD
                if (claim, old) in told:
                    continue  # "from 40 to 8 by A, then from 40 to 4 by B" is two changes
                told.add((claim, old))
                if diffs and last and (last[0] < claim.at or last[0] in claim.object_at):
                    what = "the old value" if old else "the new value"
                    compare((), [pair[not old] for pair in diffs], what)
                continue
            # "X is V" is about the value now, not an earlier one.
            if m := _NOW.search(before):
                said = max((b for _, b, _ in names.places if b <= m.start()), default=0)
                if set(re.findall(r"\w+", before[said : m.start()].lower())) - _SAME_SUBJECT:
                    continue  # "cart-ttl is 45s; the floor is 1800s"
                if any(p[1] == said and p[0] in c.object_at for p in names.places for c in claims):
                    continue  # "PR 412 set jwt_ttl value=900s" is about what it set
                for x in self._owners(m.start(), q.end, text, claims, names, "value"):
                    known = property_quantities("value", self.graph.node(x[2]).props["value"])
                    compare([x], known, "the current value", m.start())
                continue
            # "jwt_ttl (900s)" is its value now. An earlier value may fit the story or not, so it is
            # left unchecked; any other number was never its value.
            near = next((x for x in reversed(names.places) if x[1] <= q.start), None)
            if near and re.fullmatch(
                r"[\s\0]*(?:\(|=|:|of|at|(?:a\s+)?value\s+of)\s*",
                text[near[1] : q.start],
                re.IGNORECASE,
            ):
                claim = next((c for c in claims if near[0] in c.object_at), None)
                if claim and claim.relation.name == "change":  # "set it at 60s"
                    compare((), [new for _, new in self._diffs(claim)], "the new value")
                    continue
                if claim and claim.relation.name == "policy":
                    continue
                props = self.graph.node(near[2]).props
                now = property_quantities("value", props.get("value"))
                past = property_quantities("prev_value", props.get("prev_value"))
                for e in self.graph.edges_at(near[2]):
                    if e.rel_type == CHANGED_BY and e.dst_id == near[2]:
                        past += find_quantities(str(e.props.get("diff", "")))
                if any(q.same(k) for k in now) or not any(q.same(k) for k in past):
                    compare([near], now, f"a recorded value of {near[2]}")

    # Supersession

    def _stale(self, sentence: str, claims: Sequence[Claim], cited: set[str]) -> str | None:
        """Report a superseded node that the sentence presents as current."""
        replaced = {end for c in claims if c.relation.name == "supersession" for _, end in c.pairs}
        rules = {
            start: self._clause(sentence, c, claims)
            for c in claims
            if c.relation.name == "policy"
            for start, _ in c.pairs
        }
        for node_id in sorted(self.superseded & cited):
            if node_id in replaced and node_id not in rules:
                continue
            said = rules.get(node_id, sentence)
            implied = _OBLIGES.search(said) or node_id in rules
            if _CURRENT.search(said) or (implied and not _HISTORY.search(said)):
                return f"{node_id} is superseded"
        return None

    def _settle_history(
        self, text: str, claims: Sequence[Claim], names: _Names, settled: _Settled
    ) -> None:
        """The words "previously" and "current" next to "governs" agree with a rule that is, or is
        not, superseded. Next to anything else they stay unchecked."""
        for start, _, i in names.places:  # "the current policy, ADR-009"
            words = _HISTORY if i in self.superseded else _CURRENT
            m = re.search(
                r"\b(\w+)\s+(?:rule|policy|decision|adr)[\s,:]*$", text[:start], re.IGNORECASE
            )
            if m and "ADR" in self.graph.node(i).labels and words.fullmatch(m[1]):
                settled.spans.append((m.start(), start))
        for claim in claims:
            rules = {start for start, _ in claim.pairs}
            if claim.relation.name != "policy" or not rules:
                continue
            old = rules <= self.superseded
            if not old and rules & self.superseded:
                continue
            words = _HISTORY if old else _CURRENT
            for m in words.finditer(text):
                beside = text[m.end() : claim.at] if m.end() <= claim.at else None
                if beside is not None and re.fullmatch(r"\s*(?:is\s+|are\s+)?", beside):
                    settled.spans.append(m.span())


def verify(answer: str, compilation: Mapping[str, Any]) -> Report:
    """Check an answer against a compilation (see Compilation.to_json)."""
    with Verifier(compilation) as verifier:
        return verifier.verify(answer)

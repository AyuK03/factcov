"""Compare what each system said with the labels (docs/EVALUATION.md)."""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

LABELS = ("true", "wrong", "added", "nothing", "unclear")  # "nothing": it states no fact
BAD = ("wrong", "added")  # should not be proved
MOST_BAD_PROVED, LEAST_TRUE_PROVED = 0.05, 0.50


def wilson(k: int, n: int) -> tuple[float, float]:
    """The 95% interval of a share."""
    if not n:
        return 0.0, 1.0
    z, p = 1.959964, k / n
    middle, half = p + z * z / (2 * n), z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5
    return max(0.0, (middle - half) / (1 + z * z / n)), min(1.0, (middle + half) / (1 + z * z / n))


def share(k: int, n: int) -> dict[str, Any]:
    return {"count": k, "of": n, "interval": [round(x, 4) for x in wilson(k, n)]}


def tokens(sentence: str) -> list[tuple[int, int]]:
    """The words that a labeller can mark."""
    return [m.span() for m in re.finditer(r"\S+", sentence)]


def left_green(case: Mapping[str, Any], marked: Sequence[int], green: Sequence[Any]) -> int:
    """How many of the marked words the system left unquestioned, punctuation aside."""
    count = 0
    for i in marked:
        a, b = tokens(case["sentence"])[i]
        inside = [k for k in range(a, b) if case["sentence"][k].isalnum()]
        count += all(any(x <= k < y for x, y in green) for k in inside)
    return count


def score(
    cases: Sequence[Mapping[str, Any]],
    labels: Mapping[str, Mapping[str, Any]],
    said: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Score one system. A label is {"label": …, "marked": [numbers of words]}."""
    rows = [(c, labels[c["id"]], s) for c, s in zip(cases, said, strict=True)]
    bad = [(c, x, s) for c, x, s in rows if x["label"] in BAD]
    true = [s for _, x, s in rows if x["label"] == "true"]
    result = {
        "bad_proved": share(sum(s["proved"] for _, _, s in bad), len(bad)),
        "true_proved": share(sum(s["proved"] for s in true), len(true)),
        "true_refuted": share(sum(s["refuted"] for s in true), len(true)),
        "not scored": sum(x["label"] in ("nothing", "unclear") for _, x, _ in rows),
    }
    if all(s["green"] is not None for s in said):
        result["marked_words_left_green"] = share(
            sum(left_green(c, x["marked"], s["green"]) for c, x, s in bad),
            sum(len(x["marked"]) for _, x, _ in bad),
        )
    if all("verdict" in s for s in said):
        table = Counter((x["label"], s["verdict"]) for _, x, s in rows)
        result["table"] = {f"{a} / {b}": n for (a, b), n in sorted(table.items())}
    return result


def targets(result: Mapping[str, Any]) -> dict[str, str]:
    """Met or missed only if the whole interval is on one side."""
    low, high = result["bad_proved"]["interval"]
    first = (
        "met" if high <= MOST_BAD_PROVED else "missed" if low > MOST_BAD_PROVED else "not settled"
    )
    low, high = result["true_proved"]["interval"]
    second = (
        "met"
        if low >= LEAST_TRUE_PROVED
        else "missed"
        if high < LEAST_TRUE_PROVED
        else "not settled"
    )
    return {"at most 5% of bad sentences proved": first, "at least 50% of true proved": second}


def agreement(first: Mapping[str, Any], second: Mapping[str, Any]) -> dict[str, float]:
    """Raw agreement and Cohen's kappa on the sentences that both people labelled."""
    both = [(first[i]["label"], second[i]["label"]) for i in second if i in first]
    n = len(both)
    same = sum(a == b for a, b in both) / n
    left, right = Counter(a for a, _ in both), Counter(b for _, b in both)
    chance = sum(left[x] * right[x] for x in LABELS) / n**2
    return {
        "sentences": n,
        "raw": round(same, 4),
        "kappa": round((same - chance) / (1 - chance), 4) if chance < 1 else 1.0,
    }

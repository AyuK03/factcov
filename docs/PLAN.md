# Plan

FactCov does one thing: it shows which parts of an AI-written incident report the records prove, contradict or say nothing about. The work is three milestones, and each ends with something live. The next starts only when the last one is finished.

| Milestone | Done when | Status |
| --- | --- | --- |
| 1. A checker you can trust | The sentences that fooled the earlier version get the right result, and the page claims nothing false | Done |
| 2. A demo that explains itself in one minute | Someone who has never seen it can say what it does after a minute, without help | Live. Waiting for an outside reviewer and a first-time user |
| 3. Proof on text we did not write | Results on about 200 frozen sentences are published, good or bad | Tools built and tried on practice data, no real data yet |

## Milestone 2

- The page opens with a short invented report with mistakes put in, already coloured. Selecting a sentence shows the records behind it. Visitors can edit the report or paste their own.
- Clicking a link in the evidence keeps the picture, shows the removed link as a dashed red line, says what broke, and offers to put it back.
- An independent reviewer and a first-time user try it, and what they find is fixed.

## Milestone 3

- About 200 sentences, half true and half false, including real AI-written reports, on records the rules were not tuned on. A person confirms the labels, the set is frozen, and it is scored once.
- The same sentences go to one open text-checking model and one local AI judge.
- [EVALUATION.md](EVALUATION.md) holds the test plan. It was locked on 2026-12-29, and the sentences are now being labelled.

**Decision rule:** at most 5% of false sentences marked proved, and at least half of the true ones proved. If it misses either, or the text-checking model wins on both, the project is published as an evaluation study.

## Not planned

Paid features, a hosted chat, more data sources, checking code changes, and claims about saving tokens.

## History

The hackathon plan, specification and step-by-step changelog are under the tag [`hackathon-version`](https://github.com/AyuK03/factcov/tree/hackathon-version/docs). Step numbers such as "P4.1" in [DECISIONS.md](DECISIONS.md) and [LESSONS.md](LESSONS.md) refer to it.

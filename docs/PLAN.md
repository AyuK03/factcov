# Plan

FactCov does one thing: it shows which parts of an AI-written incident report the records prove, contradict or say nothing about. The work is four milestones, and each ends with something live. The next starts only when the last one is finished.

| Milestone | Done when | Status |
| --- | --- | --- |
| 1. A checker you can trust | The sentences that fooled the earlier version get the right result, and the page claims nothing false | Done |
| 2. A demo that explains itself in one minute | Someone who has never seen it can say what it does after a minute, without help | Live. Waiting for an outside reviewer and a first-time user |
| 3. Proof on text we did not write | Results on about 200 frozen sentences are published, good or bad | Sentences frozen and being labelled |
| 4. A test for fact checkers | One command shows which changed facts a checker misses, with results for open models | In progress |
| 5. FactCov Live | When a fact changes, every open report is checked again and every page shows it | Works on one computer; next: check only what a change can affect, then many teams and load |

## Milestone 2

- The page opens with a short invented report with mistakes put in, already coloured. Selecting a sentence shows the records behind it. Visitors can edit the report or paste their own.
- Clicking a link in the evidence keeps the picture, shows the removed link as a dashed red line, says what broke, and offers to put it back.
- An independent reviewer and a first-time user try it, and what they find is fixed.

## Milestone 3

- About 200 sentences, half true and half false, including real AI-written reports, on records the rules were not tuned on. A person confirms the labels, the set is frozen, and it is scored once.
- The same sentences go to one open text-checking model and one local AI judge.
- [EVALUATION.md](EVALUATION.md) holds the test plan. It was locked on 2026-12-29, and the sentences are now being labelled.

**Decision rule:** at most 5% of false sentences marked proved, and at least half of the true ones proved. If it misses either, or the text-checking model wins on both, the project is published as an evaluation study.

## Milestone 4

- `factcov test-checker` changes one record at a time and shows which changes a fact checker misses.
- The rules prove more true sentences, still without an AI model inside. A second opinion by a model was built and dropped (D-084). This version is locked before any label of milestone 3 is opened, and is scored in a row of its own.
- On the live page, a visitor changes a fact and sees who notices (D-085).
- A visitor checks a report of their own against incidents typed as plain lines (D-086).

## Milestone 5: FactCov Live

1. **It works live** (D-087): facts come in, workers check the reports, open pages change.
2. **It is efficient** (D-088): only text that a change can affect is checked again. The result must equal a full check, and that is measured.
3. **It is safe under load:** signed events, sign-in and separate teams, crashed workers restarted, load numbers.

## Not planned

Paid features, a hosted chat, more data sources, checking code changes, and claims about saving tokens.

## History

The hackathon plan, specification and step-by-step changelog are under the tag [`hackathon-version`](https://github.com/AyuK03/factcov/tree/hackathon-version/docs). Step numbers such as "P4.1" in [DECISIONS.md](DECISIONS.md) and [LESSONS.md](LESSONS.md) refer to it.

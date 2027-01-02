# FactCov

**Test coverage, but for AI writing.** Give it an AI-written incident report and your records. Every sentence comes back as proved, contradicted, or not checked, and the words that no record speaks to are listed.

[![CI](https://github.com/AyuK03/factcov/actions/workflows/ci.yml/badge.svg)](https://github.com/AyuK03/factcov/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) ![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)

**[Try it in your browser](https://ayuk03.github.io/factcov/).** It opens on a coloured report. Select a sentence to see the records behind it, or remove a link to see what loses its proof. To check your own report, choose “Your own incidents”, type what really happened, and paste the report. Then change one fact in the records and see which AI checkers notice. Nothing to install, no account, no key.

Built by Ayushi and Harshit Kandpal.

## The problem

Teams let AI write incident reports, and the reports can contain invented facts. In [a study at Google](https://www.usenix.org/system/files/soups2025-kramer.pdf), 18 analysts reviewed summaries of 50 real security incidents and noted factual errors in 42% of the comparisons that involved AI-only summaries. The engineer who signs the report has to find them.

A second AI can check the first, but its verdict can be wrong too: [we measured how often](#test-an-ai-fact-checker) a checker misses a changed fact. FactCov uses fixed rules instead, and shows what it could not check.

## What it does

```bash
uvx --python 3.11 --from git+https://github.com/AyuK03/factcov factcov check
```

That checks a [short sample report](src/factcov/sample_report.md) against 10 invented records. An online shop gives customers a limited time to pay, and one evening payments fail:

```text
proved         Outage 7 affected the payment page on 27 November 2026.
partly proved  Update 12 cut the time to pay from 10 minutes to 1 minute, and nobody had tested it.
               not checked: nobody had tested
partly proved  Update 12 caused Outage 7.
               possible cause: outage-7 - payment-page - time-to-pay - update-12; no record says that update-12 caused outage-7
contradicted   Update 15 fixed Outage 7 by raising the time to pay to 30 minutes.
               30 minutes is not the new value (15 minutes)
proved         Rule 3 says the time to pay must be at least 10 minutes.
contradicted   Outage 7 is still open.
               is still open, but the record of outage-7 says resolved

Records prove 64% of the words that carry meaning.
```

Two rules do most of the work:

- **Nothing is skipped in silence.** A sentence is *proved* only when a record settles every word that carries meaning. Anything left over is listed as not checked.
- **A possible cause is not a recorded cause.** "Update 12 caused Outage 7" is proved only if a record names that cause. If the links and dates merely fit, FactCov says so.

## How it works

```mermaid
flowchart LR
  T["Report"] --> S["Split into sentences"]
  S --> N["Find the records<br/>it names"]
  R[("Your records<br/>as a graph")] --> N
  N --> C["Compare links, direction,<br/>dates, numbers, severity,<br/>status, limits"]
  C --> L["List the words<br/>nothing settled"]
  L --> V["Proved, contradicted<br/>or not checked"]
```

No model is involved, so the same text and records always give the same result. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains each step.

## Use it on your own records

FactCov does not search the internet. It needs two things: the facts you already have, and the report. The simplest way to write down the facts is a text file with one block for each incident. Leave out any line you do not know, and write times in UTC:

```text
INC-42
title: Customers could not log in
severity: major
status: resolved
started: 2026-01-05 09:15
resolved: 2026-01-05 12:00
services: Login
caused by: PR 412
fixed by: PR 415
```

```bash
factcov check report.md --store incidents.txt    # exit code 1 if a sentence is contradicted or not on record
```

Or use the issues and pull requests of a public repository:

```bash
factcov github owner/name --out repo.rl
factcov check report.md --store repo.rl
```

- `--store` also takes any [Relate](https://github.com/relatedb/relate) store or folder of Markdown notes that follows the [data guide](docs/DATA_GUIDE.md).
- `--json` prints the result for another program. `-` reads the report from standard input.
- **In an AI app:** `factcov-mcp` offers the same check as one MCP tool, `check_report`. Copy [mcp_config.example.json](mcp_config.example.json) into the app's settings, and set `FACTCOV_STORE` to use your own records.

## FactCov Live: reports that stay checked

Facts change while an incident is being worked on: the cause is corrected, the end time moves. FactCov Live keeps the facts and the reports of a team together. When a fact changes, the paragraphs that can depend on it are checked again, in every report, and every open page shows the sentences that changed.

```bash
uv sync --extra live
docker compose up -d --wait      # PostgreSQL, only reachable from this computer
uv run factcov live              # http://127.0.0.1:8600
```

Time from one saved fact until 100 reports of three paragraphs are up to date, on one laptop with one worker ([eval/live_speed.py](eval/live_speed.py), made-up incidents):

| Incidents on record | Check everything again | Check only what can change | If every report names the changed incident |
| --: | --: | --: | --: |
| 200 | 1.5 s | 0.08 s | 0.54 s |
| 1,000 | 5.1 s | 0.20 s | 0.48 s |
| 3,000 | 14.6 s | 0.49 s | 0.93 s |

Skipping work is only worth it if nothing is missed. So a test makes random changes to facts and reports, and compares each result with a full check. In the longest runs, 123,400 comparisons found no difference.

Several workers share the checks, a crashed one loses nothing, and a page that was offline gets exactly what it missed. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#factcov-live) explains how. It has one team and no sign-in yet, so it runs on your own computer only.

## Test an AI fact checker

An AI that approves a report may not have compared it with the records. `test-checker` finds out: it changes **one record**, so that a sentence the checker just approved is no longer true, and asks again. Software teams test their tests in the same way, by breaking the code on purpose (mutation testing).

```bash
export OLLAMA_HOST=127.0.0.1:11434
uv run factcov test-checker report.md --store repo.rl --checker "python examples/ollama_checker.py qwen3:8b"
```

It lists each change that went unnoticed. It exits with 1 if there is one, or if the checker approved nothing. [On the live page](https://ayuk03.github.io/factcov/#change) you can change a fact yourself and see what five AI checkers said, recorded beforehand. Any program can be the checker: it reads one JSON line a question, and prints `supported` or `not supported`. [The example](examples/ollama_checker.py) is short enough to copy.

**Result on AI-written reports about invented incidents.** Every checker got the same sentences, each from another incident and with one changed record:

<!-- checkers:start -->
| Checker | True sentences approved | Changed records noticed | Seconds an answer |
| --- | --- | --- | --- |
| lettucedetect | 39 of 50 | 18 of 39 (32% to 61%) | 0.2 |
| granite4:micro | 50 of 50 | 17 of 50 (22% to 48%) | 0.4 |
| qwen2.5:3b | 49 of 50 | 20 of 49 (28% to 55%) | 0.4 |
| qwen3:8b | 50 of 50 | 28 of 50 (42% to 69%) | 1.0 |
| qwen3:8b, thinking first | 50 of 50 | 50 of 50 (93% to 100%) | 22.4 |

**The same model, on the same 50 sentences, noticed 28 changes when it answered at once and 50 when it could think first.**
<!-- checkers:end -->

- The range is the 95% interval.
- These are small, free models that run on a laptop. Large hosted ones were not tested.
- FactCov is not in the table. Its rules choose the changes, so it would score full marks by design.
- Only sentences that the rules prove can be tested: 75 of the 578 sentences in these reports, with the rules of 31 December 2026 (commit `fa30d10`). They are the simply worded ones.
- It shows whether a checker sees a changed fact. It does not show whether a checker sees an invented cause.
- A fair change makes the sentence untrue. An automated reviewer found unfair ones in earlier versions, such as a moved date that the sentence never gave. Those kinds are now left out, and every change behind this table was read one by one. There may be others, so read what the command prints before you blame a checker.
- `granite4:micro` also wrote the reports. LettuceDetect reads the whole report; the other models see one sentence and what "this incident" means.

Changing the evidence to test a fact checker is not a new idea: see [VitaminC](https://arxiv.org/abs/2103.08541), a fixed set of examples from Wikipedia, and [Can We Trust the Judges?](https://arxiv.org/abs/2609.15561), which changes the answer instead. What FactCov adds is a command that does it with your own records, report and checker.

## How well does it work?

**In two exams it approved no false sentence, and it missed more than half of the true ones.** Local AI models wrote reports about invented incidents. Every sentence was labelled before the checker read it, and the rules were committed before any report was opened:

<!-- exam:start -->
| Exam | Checker | True ones approved | False ones approved | Small untruths approved |
| --- | --- | --- | --- | --- |
| 1 | FactCov | 10 of 33 (17% to 47%) | 0 of 96 (0% to 4%) | 0 of 16 (0% to 19%) |
| 2 | FactCov | 21 of 47 (31% to 59%) | 0 of 84 (0% to 4%) | 0 of 38 (0% to 9%) |
| 2 | qwen3:8b | 46 of 47 (89% to 100%) | 38 of 84 (35% to 56%) | 31 of 38 (67% to 91%) |
| 2 | qwen3:8b, thinking first | 44 of 47 (83% to 98%) | 8 of 40 (10% to 35%) | 6 of 38 (7% to 30%) |
<!-- exam:end -->

- **"False" mostly means invented:** 80 of the 84 false sentences in exam 2 say something no record holds, such as "This incident had no impact on users". 4 contradict a record.
- **The AI judges find far more of the true sentences.** The thinking one approved 44 of 47, FactCov 21. But it also approved 14 of the 78 false sentences and small untruths it read, and FactCov none of those. So use FactCov where an approval has to hold, and expect it to leave a lot for a person to read.
- `qwen3:8b` also wrote some of the reports, so it judged some of its own sentences. The 6 small untruths that the thinking one approved are all mild: an added "swiftly" or "quickly".
- **A small untruth** is a true sentence to which another AI added an invented detail, such as "due to a storm" or "swiftly".
- The range is the 95% interval. The thinking model takes about 22 seconds a sentence, so it got 40 of the false sentences, drawn by lot.
- **Our own target was half of the true sentences, and it is not reached.** On sentences we had already seen, the same version proved about seven in ten. Trust the exam, not the practice.
- 19 of the 150 sentences in exam 2, and 21 of the 150 in exam 1, are not scored: the records leave open whether they are true, or they claim nothing.
- In both exams the AI models were already writing when the last rules were committed. No report was opened before that, but the exams would be stronger the other way round.
- Exam 1 showed which words were missing. They were added before exam 2, which has other companies and one more writer.
- **The labels are not independent.** They were made by an AI assistant that also helped to write the rules. A test with 200 other sentences, labelled by two people outside the project, is prepared; its result will be published whether it is good or bad.
- "Not proved" is not an accusation: such a sentence is shown as not checked. The exams did show two false alarms, both on true sentences. "A non-critical issue" was read as critical, which is fixed. The other is listed under the known limits.

There is also a regression test. It holds true and false sentences about [invented software records](src/factcov/seed.cypher). We wrote many of them, the rest come from the review below, and we changed the rules with all of them in view, so this table shows that known mistakes stay fixed. It is not an accuracy score.

<!-- verifier-results:start -->
| Kind of sentence | False: refuted | False: part or all not checked | False: proved | True: proved | True: part or all not checked | True: refuted |
| --- | --- | --- | --- | --- | --- | --- |
| Who did what to whom | 11 of 11 | 0 | 0 | 14 of 14 | 0 | 0 |
| Numbers and dates | 7 of 7 | 0 | 0 | 10 of 10 | 0 | 0 |
| Severity, status, author, protocol | 5 of 5 | 0 | 0 | 5 of 5 | 0 | 0 |
| Rules and limits | 6 of 6 | 0 | 0 | 5 of 5 | 0 | 0 |
| True link, invented addition | 0 of 10 | 10 | 0 | – | – | – |
| Two facts mixed up in one sentence | 3 of 16 | 13 | 0 | – | – | – |
| **All** | 32 of 55 | 23 | 0 | 34 of 34 | 0 | 0 |
<!-- verifier-results:end -->

**Automated adversarial review, 27 December 2026.** A reviewer that had not written the rules, but had attacked an earlier version, tried to get false sentences past them on two sets of invented records (commit `fd89760`):

| Sentences | Called proved | Called false |
| --- | --- | --- |
| 149 false, written before reading the code | 0 | 105 |
| 100 true, written the same way | 71 | 3 |
| 104 false, written after reading the code, to hit weak rules | 69 | – |

The last row matters most: someone who knows the rules can find sentences that slip through. The causes it found were fixed afterwards, and examples of each became tests.

**Two more rounds, 31 December 2026,** with more than 400 sentences written to fool the newest rules, found 19 more kinds of false sentences that were called proved, such as "Incident 6 was reported by monitoring" for an incident with the status "monitoring". All are fixed and are now tests. The version after the last round has not been attacked again, so expect more gaps of this kind.

### Known limits

- It knows only what is recorded. A true sentence about something nobody recorded is "not checked".
- It reads English sentences that name the records: "Outage 7", "PR 412", "checkout-api". "This incident", "the outage", "the issue" and "this PR" mean the one named last in the same paragraph, and the result says which one it took. "It" and "the service" are not followed.
- Unusual wording is reported as not checked, even when it is true: more than half of the true sentences in the exams above.
- A true sentence can be called "not on record". Three forms are known: "Outage 3 affected the Video and Chat services and was caused by Release 88" (the cause is looked up for Chat), "The resolution of INC-7 happened at 09:05" (the time is compared with the start), and an incident called by its title when a service has the same word in its name.
- Reports that say "it" or "the incident" score low. In a small trial, two local models wrote six reports from typed incidents with the page's prompt, and 20 of 64 sentences were at least partly proved.
- "The issue" is the incident named last, also if it was only named to compare: after "similar to Incident 17", a sentence about "the issue" is checked against incident 17.
- "Began on 22 April at 16:30 and was resolved by 10:55" is called proved, although it hides that the end was a day later.
- It compares text with records. If a record is wrong, a sentence that repeats it is still "proved".
- Two true statements side by side can suggest a link that no record holds: "Outage 7 is resolved: Update 12 cut the time to pay" is called proved.
- A wrong date is called contradicted only after a word such as "started" or "merged". In "Outage 7 affected the payment page on 28 November 2026" it is only "not checked".
- Headings are not weighed. A true sentence under the heading "Rejected ideas" is still "proved".
- "The value broke the rule" is only partly understood: the numbers are checked, the word "broke" is not.

## How it differs from similar tools

| Tool | Checks against | Who judges | What it reports |
| --- | --- | --- | --- |
| [Factlight](https://github.com/openbailey/factlight) | Your source files, or the web pages a report links to | Your AI agent; a script then checks passages and numbers and can overrule it | A mark per claim, including "unconfirmed" and "no source" |
| [Facts&Evidence](https://arxiv.org/abs/2503.14797) | Web search results | A language model | A credibility score per sentence, with evidence |
| **FactCov** | Structured records: incidents, changes, services, rules | Fixed rules, no AI | A verdict per sentence, and the exact words left unchecked |

The price of using no AI is that FactCov understands fewer ways of saying things, and needs records rather than documents. For a report based on ordinary documents, use Factlight.

## Cost

Nothing. There is no server, account, key or paid model. The records live in [Relate](https://github.com/relatedb/relate), a free embedded graph database. FactCov is an independent project built on Relate by Neo4j; it is not affiliated with or endorsed by Neo4j.

## Earlier experiment

The project began as RelatePack, a way to help small models answer questions from a graph. Plain search answered more: 20 of 32 questions against 8. [The full result](docs/earlier-experiment.md) stays published, and the complete earlier version is under the tag [`hackathon-version`](https://github.com/AyuK03/factcov/tree/hackathon-version).

## Work on it

```bash
git clone https://github.com/AyuK03/factcov.git && cd factcov
uv sync && uv run pytest    # FactCov Live is tested too if FACTCOV_TEST_DB names a PostgreSQL database
```

| Folder | What it holds |
| --- | --- |
| `src/factcov/` | The checker (`verifier.py`), the command, the MCP server and the GitHub reader |
| `site/` | The live page, which runs the same Python in your browser |
| `examples/` | A fact checker to test, for local models |
| `eval/` | The regression sentences, the test of AI checkers, and the earlier experiment |
| `data/` | Invented engineering records, and Relate's documentation as a graph |
| `docs/` | [Design](docs/ARCHITECTURE.md), [plan](docs/PLAN.md), [decisions](docs/DECISIONS.md), [data guide](docs/DATA_GUIDE.md), [lessons](docs/LESSONS.md), [tested Relate syntax](docs/relate-dialect-findings.md) |

[CONTRIBUTING.md](CONTRIBUTING.md) has the rules every change follows.

## License

[MIT](LICENSE). The Relate documentation graph in `data/external/d2/` is under the Apache License 2.0; see [its notice](data/external/d2/README.md).

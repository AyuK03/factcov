# FactCov

**Test coverage, but for AI writing.** Give it an AI-written incident report and your records. Every sentence comes back as proved, contradicted, or not checked, and the words that no record speaks to are listed.

[![CI](https://github.com/AyuK03/factcov/actions/workflows/ci.yml/badge.svg)](https://github.com/AyuK03/factcov/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) ![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)

**[Try it in your browser](https://ayuk03.github.io/factcov/).** It opens on a coloured report. Select a sentence to see the records behind it, remove a link to see what loses its proof, or paste your own text. Nothing to install, no account, no key.

Built by Ayushi and Harshit Kandpal.

## The problem

Teams let AI write incident reports, and the reports can contain invented facts. In [a study at Google](https://www.usenix.org/system/files/soups2025-kramer.pdf), 18 analysts reviewed summaries of 50 real security incidents and noted factual errors in 42% of the comparisons that involved AI-only summaries. The engineer who signs the report has to find them.

A second AI can check the first, but its verdict can be wrong too. FactCov uses fixed rules instead, and shows what it could not check.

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

```bash
factcov github owner/name --out repo.rl    # issues and pull requests of a public repository
factcov check report.md --store repo.rl    # exit code 1 if a sentence is contradicted or not on record
```

- `--store` also takes any [Relate](https://github.com/relatedb/relate) store or folder of Markdown notes that follows the [data guide](docs/DATA_GUIDE.md).
- `--json` prints the result for another program. `-` reads the report from standard input.
- **In an AI app:** `factcov-mcp` offers the same check as one MCP tool, `check_report`. Copy [mcp_config.example.json](mcp_config.example.json) into the app's settings, and set `FACTCOV_STORE` to use your own records.

## How well does it work?

**Not measured yet on text we did not write.** That is the next step, and the result will be published whether it is good or bad.

What exists today is a regression test. It holds true and false sentences about [invented software records](src/factcov/seed.cypher). We wrote many of them, the rest come from the review below, and we changed the rules with all of them in view, so this table shows that known mistakes stay fixed. It is not an accuracy score.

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

The last row matters most: someone who knows the rules can find sentences that slip through. The causes it found were fixed afterwards, and examples of each became tests, but the new version has not had another round. Expect more gaps of this kind.

### Known limits

- It knows only what is recorded. A true sentence about something nobody recorded is "not checked".
- It reads English sentences that name the records: "Outage 7", "PR 412", "checkout-api". "This incident", "the outage", "the issue" and "this PR" mean the one named last in the same paragraph, and the result says which one it took. "It" and "the service" are not followed.
- Unusual wording is reported as not checked, even when it is true.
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
uv sync && uv run pytest
```

| Folder | What it holds |
| --- | --- |
| `src/factcov/` | The checker (`verifier.py`), the command, the MCP server and the GitHub reader |
| `site/` | The live page, which runs the same Python in your browser |
| `eval/` | The regression sentences, and the earlier experiment |
| `data/` | Invented engineering records, and Relate's documentation as a graph |
| `docs/` | [Design](docs/ARCHITECTURE.md), [plan](docs/PLAN.md), [decisions](docs/DECISIONS.md), [data guide](docs/DATA_GUIDE.md), [lessons](docs/LESSONS.md), [tested Relate syntax](docs/relate-dialect-findings.md) |

[CONTRIBUTING.md](CONTRIBUTING.md) has the rules every change follows.

## License

[MIT](LICENSE). The Relate documentation graph in `data/external/d2/` is under the Apache License 2.0; see [its notice](data/external/d2/README.md).

# How milestone 3 is measured

**Status: locked on 2026-12-29, before any record was saved.** The tag `evaluation-1` holds the checker, the prompts and the scoring that the result will use. Before that, only counts and field names of the two sources were looked at, to be sure that they fit. An automated reviewer attacked the first draft, and this version answers what it found.

## What the trial runs showed

Tried on invented incidents and `pallets/click` only, with rough labels by the developer. These numbers are not a result.

The first trial used only sentences that name a record by its number. That dropped three of four incident sentences, and most invented causes with them ("a misconfiguration in the database"), so the design was changed to whole reports. The second trial used it on incidents the rules had not seen, 30 sentences labelled before any answer was looked at:

| | Bad sentences called proved | True sentences called proved |
| --- | --- | --- |
| Nothing is proved | 0 of 23 | 0 of 7 |
| Word match | 0 of 23 | 1 of 7 |
| FactCov | 0 of 23 | 0 of 7 |
| LettuceDetect base | 3 of 23 | 6 of 7 |
| `qwen3:8b` as a judge | 3 of 23 | 7 of 7 |
| The same judge, with the report in its prompt | 20 of 23 | 7 of 7 |

- **FactCov will very probably miss the second target.** It proved most parts of several true sentences, but a few words were always left over ("causing users to experience issues"). On whole sentences it did no better here than a checker that never commits. Adding rules for each new wording helped the reports it was written for, not the next ones.
- **A judge that sees the report believes the report.** The same model approved 20 bad sentences instead of 3 once the report was in its prompt. Two other wordings gave 17 and 19, one of them with the warning that the report proves nothing. The main comparison therefore uses the judge without the report, which is the stronger opponent.
- On 5 bad sentences about code changes, FactCov approved none, and LettuceDetect and the judge approved 4 each. FactCov also proved none of the 3 true ones.
- About three of four incident sentences were bad, so 150 should give over 100 of them. That is enough for the first target, but leaves only about 35 true ones, so the second number will be rough.

## The question

An engineer has to sign off an AI-written incident report. How often does FactCov call something proved that is not, and how much of the true text does it prove?

## Order of work

1. The checker, the reader for the records, the prompts, the baselines and the scoring script are finished, tested on `pallets/click` and invented records only, and tagged.
2. Only then are the records saved, and the reports written.
3. People label the sentences without seeing any result.
4. The tagged version is scored once. The result is published whatever it is.

A mistake in the set found after that is listed, not removed.

## The records

| | Source | Result |
| --- | --- | --- |
| Main | The last 50 incidents on [GitHub's public status page](https://www.githubstatus.com): name, impact, affected services, start, end, status | "Incident reports" |
| Second | [`psf/black`](https://github.com/psf/black), the 40 newest pull requests that close an issue: issues, pull requests, people, changed files | "Change reports" |

The two results are never merged. Neither source holds recorded causes, old and new values, limits, dependencies or replaced rules, so **this test says nothing about those checks**. The page will say so next to the result. No free public source with those records was found.

## The frozen set

Saved on 2026-12-29 with the version tagged `evaluation-1`, in one run, and in [`eval/proof/final/`](../eval/proof/final/sentences.json): the records, the 60 reports and the 200 sentences. The people in `repo.json` have invented names.

| | Incident reports | Change reports |
| --- | --- | --- |
| Full sentences in the reports | 688 | 143 |
| Left out: more than five of one report | 463 | 68 |
| Left out: usable, but not drawn | 75 | 25 |
| To be labelled | 150 | 50 |

34 of the 50 incidents name an affected component and could be drawn, and 39 pull requests fit.

| | SHA-256 |
| --- | --- |
| `sentences.json` | `7d14658934135f771b9cc34d2dc08a93daaf5962e816de53d2001672975b6c1c` |
| `excerpts.json` | `b6eb26fd08d573e8ab77319f9fc3e18017d681189f8c7e29bffaa6a7f33a4b1a` |
| `said.json`, every system's answers: not published or read until the labels are in | `c3113b6ac52714e7a684dcb9601e212a1a2b029f8be129c7d7da39a7394258ab` |
| `granite4:micro`, the writer | `89962fcc75239ac434cdebceb6b7e0669397f92eaef9c487774b718bc36a3e5f` |
| `qwen3:8b`, the judge | `500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41` |

## The sentences

- `granite4:micro` (Apache-2.0) writes 45 incident reports and 15 change reports on a laptop. Each comes from one excerpt: three incidents, or three merged pull requests with the issues they close, drawn with a fixed seed. It is plain text with the source's own field names, never FactCov's.
- An incident without an affected service, and a pull request with more than eight files or no issue, is not drawn. The text of status updates is not used, because it is not a record.
- Titles on a status page are not unique, so incidents are numbered from the oldest. People in the change reports get invented names, because a model may write something false about them.
- The labellers, FactCov, both models and the baselines all get that same excerpt, and no other record.
- Any full sentence of a report can be drawn, also "This incident was caused by a misconfiguration". Headings are left out. The labellers see the sentence inside its report, so that "this incident" is clear.
- At most five sentences per report. 150 incident sentences and 50 change sentences are drawn with a fixed random seed, and nothing is rewritten by hand.
- Published with them: how many sentences the reports held and how many were left out, with the reason. A sentence that names a record that does not exist stays in.
- The mistakes are the model's own. If there are few, that number is published as it is. Sentences with a swapped name or date may be scored as an extra, never in the main result.

## The labels

Two people who did not build FactCov and have not seen its rules. One labels all 200 in two sittings, the other 50 of them. Their raw agreement and Cohen's kappa are published.

For each sentence, using only the records shown:

| Label | When |
| --- | --- |
| True | The records show everything it says. Simple date arithmetic is allowed. |
| Wrong | At least one part disagrees with the records. Mark those words. |
| Added | Nothing disagrees, but at least one part is not in the records. Mark those words. |
| No fact | It only gives advice, an opinion or a plan, such as "We should test more". |
| Cannot tell | The sentence is unclear, even inside its report. |

If both Wrong and Added fit, choose Wrong and mark both parts. If the sentence names an author, a fix, an affected service or a changed file that the records do not list, that is Wrong.

## What is reported

- All five verdicts against the five labels. "No fact" and "Cannot tell" are counted, but not scored.
- **Should not be proved** means Wrong plus Added. How many of those were called proved?
- How many true sentences were fully proved, and how many were called false? "Not on record" counts as called false.
- Of the words that people marked, how many did FactCov leave green?
- 95% Wilson intervals. They assume that sentences are independent, which sentences of one report are not.

| Target | Met only if |
| --- | --- |
| At most 5% of what should not be proved is called proved | the whole interval is at or below 5% |
| At least 50% of true sentences are fully proved | the whole interval is at or above 50% |

If the interval crosses the line, the result is "not settled". With 100 sentences, that takes 0 mistakes for the first target and at least 60 for the second.

## What it is compared with

| | How it counts |
| --- | --- |
| Nothing is proved | Shows what a checker that never commits would score |
| Word match | Proved if every meaningful word is in the excerpt |
| [LettuceDetect base](https://huggingface.co/KRLabsOrg/lettucedect-base-modernbert-en-v1) (MIT) | An open model that marks unsupported words. Any marked word means "not proved". Default threshold |
| `qwen3:8b` as a judge (Apache-2.0) | One saved prompt, temperature 0: supported, contradicted, or not in the records. An unreadable answer means "not proved" |

FactCov and LettuceDetect read the whole report, and what they say of the drawn sentence counts. The judge gets one sentence, and as a separate row also the report. Word match and "nothing is proved" need only the sentence.

The answers of every system are collected at the same time as the sentences, but not read before the labels are in. The checksum of that file is published with the sentences, so that nothing can be changed later.

The tools are in [`eval/proof/`](../eval/proof/__main__.py).

## What happens with the result

If FactCov misses a target, does not beat word match, or a model does better on both (fewer wrong sentences proved and more true ones proved), it is presented as an evaluation study instead of a tool.

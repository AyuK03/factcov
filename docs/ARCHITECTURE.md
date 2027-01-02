# Architecture

FactCov compares a text with a graph of records and reports what each record settles. The code is [src/factcov/verifier.py](../src/factcov/verifier.py); the phrases it understands are in [verbs.yaml](../src/factcov/profiles/verbs.yaml).

## The checker

```mermaid
flowchart TD
  S["Sentence"] --> I{"Names a record?"}
  I -->|"no"| UND["UNDETERMINED"]
  I -->|"a name nobody recorded"| UNK["Listed as not checked"]
  I -->|"yes"| P{"Stated link exists,<br/>in that direction?"}
  P -->|"no"| UNS["UNSUPPORTED"]
  P -->|"another cause is recorded"| CON["CONTRADICTED"]
  P -->|"yes, or no link stated"| T{"Order of events holds?"}
  T -->|"no"| CON
  T -->|"yes"| V{"Dates, numbers, details<br/>and limits match?"}
  V -->|"no"| CON
  V -->|"yes"| U{"Still current?"}
  U -->|"no"| CON
  U -->|"yes"| L{"Any meaningful word<br/>left unsettled?"}
  L -->|"all of them"| UND
  L -->|"some"| PAR["PARTIAL"]
  L -->|"none"| SUP["SUPPORTED"]
```

| Verdict | Shown as | Meaning |
| --- | --- | --- |
| SUPPORTED | Proved | A record settles every word that carries meaning |
| PARTIAL | Partly proved | Records settle some words; the rest are listed |
| CONTRADICTED | Contradicted | A record says something else |
| UNSUPPORTED | Not on record | The stated link, or a record it names, is not in the records |
| UNDETERMINED | Not checked | No record settles any of it |

**Coverage works by claiming words.** Each check marks the words it compared with a record. Afterwards, every unmarked word is reported, except for a short closed list of words that carry no claim, such as "the" and "was" (`_NEUTRAL`). An unknown word is therefore reported, never ignored. Proof belongs to a place in the sentence, not to a record: if INC-88 is proved in one clause and named again in another, the second mention still needs its own proof. In a list, a value has to be true of every member. This is the design decision the project rests on: a gap in the rules shows up as "not checked" instead of "proved".

**What is compared:**

- **Names:** ids, names and usual spellings ("PR 412", "PR #412", "pr-412"). Tags such as `[N570]` also work, for text written from a FactCov prompt.
- **Links:** a verb becomes a relationship type and a direction, and a Cypher path query looks for it.
- **Causes:** only a `CAUSED_BY` record settles "caused". A chain that fits gives "possible cause". If the records name another cause, the sentence is contradicted.
- **Time:** a change cannot cause an incident that happened before it, or fix one that happened after it.
- **Values:** numbers with units, dates, old and new values, severity, status, tier, author and protocol. One hour equals 3600s.
- **Limits:** "must stay at or above 900s" is compared with the rule's own wording, including its direction. "Lowered it to less than 900s" is compared with the recorded value, so a broken rule can be reported.
- **Current or past:** a superseded rule cannot be described as the current one.

Negated sentences, questions and suppositions are never proved. They are UNDETERMINED.

## Sentences in free wording

The checks above read known sentence forms. Reports written by an AI use many others: "Incident 5, a minor issue where Checkout was slow, was first noticed on 1 May". For a sentence that is left at PARTIAL or UNDETERMINED, [wording.py](../src/factcov/wording.py) takes a second look. There is no AI model in it.

It can only turn the result into SUPPORTED, and only if all of this holds:

1. **One incident.** The sentence names exactly one, or opens with "it", "this" or "the issue" right after a sentence about that incident.
2. **No unknown word.** Every word is a fact on the record of that incident, a word of its whole title, or on a short list of words that claim nothing alone, such as "issue" and "impact". One other word, such as "swiftly" or "breach", and the sentence stays as it was.
3. **Every known word stands where it means what the record says.** "A critical issue" can be proved by the impact; "critical services" cannot. "Resolved on 2 May" needs the end time, not the start.
4. **Small words are checked too.** "Only" needs every affected part to be named, "another" a second such incident on record, and "still" an incident that is open.

Rule 3 is there because an automated reviewer found false sentences made of known words, such as "Incident 6 was reported by monitoring" for an incident with the status "monitoring". Its examples are tests (`tests/attacks.txt`, `tests/test_wording.py`).

An earlier version asked an AI model about the last few unknown words. It was dropped: the reviewer got "Incident 5, a security breach, was reported on May 1" past it.

## Testing other checkers

`mutate.py` tests a fact checker by changing the records under it:

1. The rules above find the sentences of a report that the records prove.
2. For each record such a sentence uses, one fact is changed at a time: a day, a time, a severity, status, tier or author, the limit of a rule, or the record that a link leads to.
3. The rules check the report again. A change that ends the proof of a sentence becomes a test of that sentence.
4. The checker answers for the original records and for the changed ones. Only sentences it approved at first count.

A checker must never be blamed for approving a sentence that is still true, so many changes are left out:

- A day or a time is moved only under a sentence that gives it, and not if another record behind the sentence has the same one. "PR 9 fixed incident 5" stays true whenever PR 9 was merged.
- A link or a value is left alone if a text tells it too, such as the title "Fix #5" or "SEV-1: payments down".
- A status changes only between open and over, not if a fix is linked and not under a sentence such as "was open". A record that is opened again loses its end time.
- The limit of a rule becomes looser. After a stricter one, "at least 10 minutes" would still follow.

These cases came from reading the changes and from two rounds of automated review, and each is a test in `tests/test_mutate.py`. More may exist: read the changes that `test-checker` prints before you blame a checker.

## Where it runs

```mermaid
flowchart LR
  G["GitHub's public records"] --> S[("Relate store")]
  M["Markdown notes"] --> S
  S --> K["Checker<br/>in-memory store"]
  K --> A["factcov check"]
  K --> B["MCP tool: check_report"]
  K --> C["Live page"]
```

- **One implementation:** the command, the MCP tool and the page call the same Python. The page runs it with Pyodide and Relate's WebAssembly build (D-071).
- **The page colours words, not only sentences.** `explorer.coloured` returns the report in order, with the unchecked words of each sentence apart. A sentence that a record contradicts is red as a whole, because the verdict belongs to the sentence.
- **Removing a link on the page** checks the same report against a second copy of the records without it. The picture is always drawn from the full records, so the missing link stays visible.
- **The checker works on a copy** of the records in memory, so nothing it does can change a store.

## The compiler (earlier experiment)

`factcov compile` belongs to the [earlier experiment](earlier-experiment.md). It turns a question into a small prompt of cited facts. The live page no longer uses it (D-078).

```mermaid
flowchart LR
  Q["Question"] --> C["Classify intent<br/>and target"]
  C --> A["Find the named records"]
  S[("Relate store")] --> A
  A --> B["Find the paths<br/>between them"]
  B --> E["Expand neighbourhood"]
  E --> P["Pack to budget"]
  P --> I["Prompt with hash,<br/>or NO_GROUNDED_PATH"]
```

### Packing

#### Proof core selection

The proof core is the smallest set of facts that still connects the question's entities, or the paths to the best candidates when the question names one entity and asks for another.

```mermaid
flowchart TD
  S["Anchors, intent, target"] --> K{"One anchor<br/>with target?"}
  K -->|"no"| B["Shortest valid bridges"]
  K -->|"yes"| T["Rank target paths"]
  B --> C{"All anchors joined?"}
  T --> F{"Any valid path?"}
  C -->|"no"| N["NO_GROUNDED_PATH<br/>with gaps report"]
  F -->|"no"| N
  C -->|"yes"| D["Drop unneeded edges"]
  F -->|"yes"| H["Keep best candidates"]
  D --> O["Proof core"]
  H --> O
```

#### Budget fill

The fill adds the best-scoring facts next to what is already packed, so the prompt never contains a disconnected fragment.

```mermaid
flowchart TD
  O["Proof core"] --> X{"Over budget?"}
  X -->|"yes"| W["Keep whole<br/>and warn"]
  X -->|"no"| Q["Score adjacent edges"]
  Q --> L{"Any edge left?"}
  L -->|"yes"| P["Take the best"]
  P --> T{"Time, budget<br/>both OK?"}
  T -->|"no"| L
  T -->|"yes"| A["Add edge"]
  A --> Q
  L -->|"no"| R["Render and hash"]
  W --> R
```

## How we know it's right

The path searches used by the compiler are checked against independent ones, on seeded random graphs, on every commit:

| Check | Compared with | Test |
| --- | --- | --- |
| Python bridge search, with both time rules | An exhaustive search over every simple path, with the time rule written a second time | `tests/test_bridges.py` |
| Python path lengths, without a time rule | Relate's `SHORTEST 1` | `tests/test_bridges.py` |
| Relate's constrained `ALL SHORTEST`, as the compiler uses it | The Python search: same paths, same tie-breaks, same missing pairs | `tests/test_compiler.py` |
| Relate's `SHORTEST k` on its own | An exhaustive search | `tests/test_relate_dialect.py` |

- **Same prompt every time:** the end-to-end tests compile each question twice and compare the files byte for byte, also from a new process and from a store on disk.
- **Packer and verifier agree:** every proof path that the packer finds on random graphs is put into words, and the verifier must accept it (`tests/test_verifier_invariant.py`).
- **Same facts:** before checking an answer, the verifier renders the facts again and compares the prompt and hash.
- **What this does not show:** how often the checker is right on text we did not write. That is [milestone 3](PLAN.md).

## FactCov Live

```mermaid
flowchart LR
  P["Open pages"] -->|"facts and edits (HTTP)"| W["Server"]
  W -->|"one transaction each"| D[("PostgreSQL")]
  D -->|"reports that are due"| K["Workers"]
  K -->|"results"| D
  D -->|"NOTIFY, then the new log entries"| W
  W -->|"numbered log entries (WebSocket)"| P
```

The code is in [src/factcov/live](../src/factcov/live). The design rests on four choices:

- **One numbered log for each team.** Every fact, edit and result first locks the team's row, and then takes the next number. So numbers follow the order in which changes are saved, without gaps. A page that has seen number 7 asks for "after 7" when it reconnects, and misses nothing. The price: a team's changes are saved one at a time.
- **A report is its own job.** There is no separate queue. A report is due while the facts or the text are newer than its last check. A change can therefore not be saved without its check, and ten quick changes need one check.
- **Workers can crash or be slow.** A worker takes a due report with `FOR UPDATE SKIP LOCKED`, so no two get the same one, and holds it for 30 seconds. If it crashes, another one takes over after that. If it is only slow, its old result is refused, because a newer one is there.
- **Bad facts are stopped at the door.** A time such as "yesterday" would stop the check of every report, so the incident is read with the new fact before that is saved. One name cannot be both an incident and a service or change. A fact carries an event id, and the same event sent twice counts once.

### Checking only what a change can affect

Following each sentence back to the records it used is not enough. "INC-42 is deferred" changes its result when *another* incident gets the status "deferred", because only then is it known as a status word. So the question is turned around:

1. A report is cut into paragraphs, where the checker forgets what "this incident" meant.
2. [inputs.py](../src/factcov/live/inputs.py) picks the facts that a paragraph can depend on: the records it may name, all that they link to, and the words that only some other record makes known. When it is unsure, it picks too many.
3. The paragraph is checked against those facts alone. The result is kept under a hash of the paragraph, those facts and the checker's code ([recheck.py](../src/factcov/live/recheck.py)). Build tools such as Bazel reuse results in the same way.

After a change, a paragraph with the same hash keeps its result. There is no list of what to throw away, which is where such caches usually go wrong. The results are stored with the report, so a worker that has just started can use them too.

This is right only if the picked facts give the same result as all facts. `verifier.py` stays as it is, so the rule in `inputs.py` follows it by hand and could miss something. `tests/test_inputs.py` therefore compares the two on random records, texts and changes. To test the test, each of nine parts of the rule was broken on purpose, and the comparison noticed all nine. Two of them, titles and "another", showed up only once or twice in 7,000 texts, so short runs could miss a mistake there.

The limits: each change still reads all facts of the team and looks through all names, so time grows with the number of incidents (0.5 s at 3,000, which is the most a team may have). And a new version of the checker is used from the next change on, not at once.

Each page reads the newest entries from the server's memory at its own speed. A page that missed more than 500 gets everything anew.

**Not built yet:** more than one team, sign-in, signed events, and restarting a crashed worker. Until there is a sign-in, the server answers only its own computer, and refuses pages of other websites.

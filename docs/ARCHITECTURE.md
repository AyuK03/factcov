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

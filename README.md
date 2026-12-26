![RelatePack: a graph compiler and a sentence checker](docs/diagrams/relatepack-banner.svg)

# RelatePack

**Compares the names, links, dates and numbers in an AI answer with a graph of records, without a second model.**

[![CI](https://github.com/AyuK03/relatepack/actions/workflows/ci.yml/badge.svg)](https://github.com/AyuK03/relatepack/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) ![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg) ![Relate 1.5.0](https://img.shields.io/badge/relate--db-1.5.0-green.svg)

**[Try it in your browser](https://ayuk03.github.io/relatepack/)**: ask a question, cut a link in the evidence, and try to get a false answer past the checker. Or paste any public GitHub repository and ask who fixed what. Nothing to install, no account, no key.

Built by Ayushi and Harshit Kandpal.

RelatePack gives a small model running on a laptop (3B to 7B) a short, cited prompt built from a local Relate graph: the facts, and the path that connects the question's entities. The model writes the answer from those facts. RelatePack then compares the names, links, dates and numbers in each sentence with them, with no second model.

**Known gap:** the other words in a sentence are not checked. "PR 412 caused INC-88 by deleting the production database" is accepted, because only the link is compared. An outside review wrote 16 false sentences to probe for gaps like this, and 11 were accepted. Fixing it is the current work.
 The benchmark below is reported as measured, including where Relate's own hybrid search answers more.

RelatePack is an independent project built on Relate by Neo4j; it is not affiliated with or endorsed by Neo4j.

**Status:** built for the Relate by Neo4j Hackathon. What works today is listed under [Project status](#project-status); measured results are under [Results](#results).

## The idea in one picture

```mermaid
flowchart LR
  Q["Question"] --> A
  subgraph R["Runs on Relate (embedded)"]
    A["Find anchors"] --> E["Find bridges<br/>and expand"]
    V["Check claims<br/>in Cypher"]
  end
  E --> P["Proof core,<br/>budget fill"]
  P --> I["Prompt IR<br/>with hash"]
  I --> M["Local model"]
  M --> V
  V --> D["Verdict per sentence"]
  classDef relate stroke-width:3px;
  class A,E,V relate;
```

1. **Find** the entities the question names, then the shortest graph paths that connect them, under the rules of the question: a cause must not be later than its effect, and a fix must not be earlier than the incident.
2. **Pack** those paths first, then the best nearby facts, into a prompt with a token budget. The same question on the same graph always gives the same prompt, and its hash proves it.
3. **Check** every sentence of the answer against the facts in the prompt: the cited entities, the type and direction of each relationship, time order, values and supersession.

## Use case

Small local models are cheap, private and fast, but they fail on multi-hop questions. The facts that connect a symptom to its cause rarely share its words, so similarity search misses them, and the text it does return fills the prompt. RelatePack replaces thousands of tokens of loosely related text with the few facts that form the explanation, and tells the user which claims the graph supports.

| Who | What they get |
| --- | --- |
| Developers of local AI tools and agents | Compact, cited context for small models, through a CLI and an MCP server |
| Backend and platform engineers | Root causes and policy questions answered from their own notes, with the path shown and checked |
| Privacy-sensitive teams | Answers that run fully offline, with no cloud call and no database server |

Engineering incidents are the demo domain; the compiler and verifier work on any Relate store.

## 60-second tour

| Time | Do this | What it shows |
| --- | --- | --- |
| 0–15 s | Open the [live explorer](https://ayuk03.github.io/relatepack/) | The path that answers a question, a checked answer, and what a small model really wrote from the same facts |
| 15–40 s | Run `uv sync`, then `uv run relatepack serve`, and open http://localhost:8000 | The same thing as a chat page on your own computer, offline |
| 40–60 s | Read [Verifier results](#verifier-results) | Which kinds of wrong claim the verifier catches, from a generated table |

The explorer runs this repository's own Python code and Relate's WebAssembly build in your browser, on invented data or on a public GitHub repository. It compiles each example again and shows that the prompt is identical to the command line's (D-071). To run it yourself: `uv run python scripts/build_site.py`, then `python -m http.server -d build/site`.

## Quick start

Requirements: Python 3.11 and [uv](https://docs.astral.sh/uv/). No model, key or network is needed after `uv sync`. [JUDGES.md](JUDGES.md) walks through the same steps with the output to expect.

The whole pipeline in one command (compile, answer, check):

```bash
uv sync
uv run relatepack demo
```

Ask a question and get one checked answer, or chat in the browser:

```bash
uv run relatepack ask "Which PR caused INC-88?"
uv run relatepack serve --store data/eng_vault.rl
```

```text
PR #412 caused INC-88. PR #412 modified jwt_ttl. session-cache reads jwt_ttl. ...

[Likely]
...
Missing:
  - No record states the cause directly; the answer is the most strongly linked change.
```

Every answer has one of four labels: **Confirmed**, **Likely**, **Couldn't establish**, or **Which one did you mean?** With no model set, the graph answers by itself. With a local model, each sentence it writes is checked, and only supported ones are shown; if none is, the graph answers instead (D-076).

Or step by step:

```bash
uv run relatepack compile "Which PR caused INC-88?" --store fixture --max-tokens 450 --answer answer.txt
uv run relatepack verify --answer answer.txt --compilation compilation.json
```

`compile` prints the prompt. Each fact is a relationship between cited entities, and the proof comes first (excerpt):

```text
# RelatePack IR  hash=94096ba396ae  intent=causal  target=PR  budget=450  used=447  proof_edges=4  fill_edges=3  as_of=2026-11-29T02:00:00Z
[N695] Incident:INC-88 "504 spike at checkout" (occurred_at=2026-11-29T02:00:00Z, ...) --AFFECTED--> [N851] Service:svc-checkout "checkout-api" ...
[N570] PR:pr-412 "Reduce auth token TTL" (merged_at=2026-11-28T10:00:00Z, ...) --MODIFIED (diff=3600s -> 60s)--> [N950] Config:cfg-jwt-ttl ...
[N227] Service:svc-cache "session-cache" ... --READS--> [N950] Config:cfg-jwt-ttl
[N851] Service:svc-checkout --DEPENDS_ON (protocol=http)--> [N227] Service:svc-cache
```

`verify` checks the answer sentence by sentence. A correct answer is supported; a fix that came after the incident, or a relationship stated backwards, is not:

```text
SUPPORTED     PR pr-412 [N570] modified Config cfg-jwt-ttl [N950].
CONTRADICTED  PR 415 [N395] caused INC-88 [N695].
              id_exists: not in the prompt: N395
UNSUPPORTED   INC-88 [N695] caused PR 412 [N570].
              relation: INC-88 caused pr-412: the direction is wrong
```

- `--store fixture` loads the small synthetic graph in [src/relatepack/seed.cypher](src/relatepack/seed.cypher).
- The default answer is a deterministic stub that states the proof as cited sentences. It shows the pipeline working, not how well a model answers. `--answerer ollama` uses a local model instead (settings in [.env.example](.env.example)).
- `verify` exits with 1 when a sentence is unsupported or contradicted. `--gate drop` prints the answer without those sentences; `--gate flag` marks them.
- `uv run relatepack github owner/name --out repo.rl` builds a store from any public GitHub repository, and prints questions to ask it; see [Your own repository](#your-own-repository).
- `uv run relatepack doctor` checks this machine: Python, the Relate pin, the stores, and (optional) Ollama and its models.
- `uv run relatepack graph --store data/eng_vault.rl` draws the store as a Mermaid diagram; [docs/graph-d1.md](docs/graph-d1.md) is D1, drawn by that command, and GitHub shows it as a picture. `--around <id>` draws one node's neighbourhood.
- `uv run relatepack-mcp` gives an AI app that supports MCP three tools: `ask`, `compile_context` and `verify_citations`. Copy [mcp_config.example.json](mcp_config.example.json) into the app's MCP settings; it needs uv and no clone. Set `RELATEPACK_STORE` to use your own store.
- `relatepack serve` also answers at `/v1/chat/completions`, so a chat app that takes an OpenAI-style address can use `http://localhost:8000/v1`. It listens on this computer only, and refuses requests from websites.
- More questions to try: "Did PR 415 fix INC-88?", "Why did checkout-api return 504s after PR 412?", and "Did PR 420 cause INC-88?", which has no grounded path and is answered "Not enough information".

### Your own repository

```bash
uv run relatepack github pallets/click --out click.rl
uv run relatepack demo --store click.rl --question "Who changed core.py?"
```

It reads recent issues, pull requests, people and files from GitHub's public API and keeps only the links GitHub records, so "Which PR fixed #3822?" is answered from a merged pull request that says it fixes that issue. When nothing on record answers a question, it says "Not enough information". It does not read the code, commits without a pull request, or discussions. GitHub allows 60 free requests an hour; one read uses 22, plus 2 searches. A `GITHUB_TOKEN` is optional and only raises that limit. The [live explorer](https://ayuk03.github.io/relatepack/) does the same in your browser.

## What it costs to run

Nothing, and nothing expires. There is no server, account, API key, trial or paid model behind it.

| Part | What it is |
| --- | --- |
| Graph database, Python packages | Relate (Apache 2.0), tiktoken, PyYAML and MCP (MIT), all run locally |
| Optional local model | Qwen 2.5 through Ollama, on your own machine: 7B is Apache 2.0; the default 3B is free for research and other non-commercial use. The live explorer runs no model |
| Live explorer | Static files on GitHub Pages, free for public repositories. Python (Pyodide, MPL 2.0) and the fonts (OFL) are published with the page, so it loads nothing from any other site |
| Reading a repository | GitHub's public API, with each visitor's own free allowance |

## How it uses Relate

RelatePack uses Relate as an embedded library, in three storage modes, each for a reason:

| Mode | Where | Why this mode |
| --- | --- | --- |
| Directory (Markdown vault) | `data/vault/`, D1's notes | People write and review readable Markdown in Git; Relate opens the folder as a graph with `--snapshot-format markdown`, so the notes are the source of truth |
| Single file (`.rl`) | `data/eng_vault.rl` (D1, committed), `data/d2_docs.rl` (D2, built in 2 s), `data/d2_chunks.rl` (the baselines' search index) | One portable file that a judge can open and query read-only in milliseconds; `relate clone` makes it from the vault |
| In memory (`:memory:`) | The verifier's copy of each prompt's facts, the seed graph, the tests | Each answer is checked against exactly the facts the model saw, and nothing touches a store on disk |

**What the graph models.** D1 is an engineering team's notes: services, configs, PRs, incidents, decision records and teams, with the dependencies, reads, changes, causes, fixes, policies and supersessions between them. D2 is Relate's own documentation: pages, sections, commands, flags, glossary terms, capabilities and cookbook recipes, and the links between them. RelatePack follows these links to explain an answer; the baselines read the same nodes as plain text.

### What is in the graph

Every node also has the label `:Entity` and a unique `id`.

```mermaid
flowchart LR
  TEAM["Team"] -->|"OWNS"| SVC["Service"]
  INC["Incident"] -->|"AFFECTED"| SVC
  INC -->|"CAUSED_BY"| PR["PR"]
  INC -->|"CAUSED_BY"| CFG["Config"]
  INC -->|"RESOLVED_BY"| PR
  PR -->|"MODIFIED"| SVC
  PR -->|"MODIFIED"| CFG
  SVC -->|"DEPENDS_ON"| SVC
  SVC -->|"READS"| CFG
  ADR["ADR"] -->|"GOVERNS"| SVC
  ADR -->|"GOVERNS"| CFG
  ADR -->|"SUPERSEDES"| ADR
```

One example from the small graph. PR 412 is found as the cause through four links, and PR 415 cannot be, because it was merged after the incident:

![INC-88 affected checkout-api, which depends on session-cache, which reads jwt_ttl, which PR 412 changed; PR 415 fixed it later](docs/diagrams/causal-chain-example.svg)

### Relate in every stage

| Stage | Relate feature | Why |
| --- | --- | --- |
| Load | Embedded library: `relate.connect(path, read_only=True)`, or `:memory:` for the seed graph | No server, and a compile cannot change the store |
| Classify | `CALL db.labels()`, `CALL db.relationshipTypes()` | A question can only target labels, and follow types, that the store has |
| Resolve anchors | Unique constraint on `:Entity(id)`, then Relate's hybrid search (`SEARCH ... COMBINE` of a vector and a full-text index, fused with `WRRF`) | Exact lookups across all labels; an entity the question describes instead of naming is still found (D-050) |
| Find bridges | `ALL SHORTEST` over a quantified path pattern with inline predicates, inside the nodes near both ends | Relate searches around changes that came too late, so it finds the longer valid path, and stays fast around hubs |
| Expand | One hop at a time from the nodes found so far, sorted before `LIMIT` | The candidate graph is the same on every run, in milliseconds even on a 4,000-node store |
| Verify | A separate `:memory:` database per compilation, and a quantified pattern with a direction for each type | Each claim is checked against exactly the facts the model saw |

Every Cypher form above is pinned by a test against `relate-db` 1.5.0; the results are recorded in [docs/relate-dialect-findings.md](docs/relate-dialect-findings.md).

## Setup and run

```bash
git clone https://github.com/AyuK03/relatepack.git
cd relatepack
uv sync
uv run pytest
```

On Windows, if Smart App Control blocks the Python that uv downloads, run the same commands in WSL.

Without uv: `python3.11 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt && pip install -e .` (`requirements.txt` is generated from `uv.lock`, and a test keeps them in step).

To run on the Relate documentation graph (D2), a real store of about 4,300 nodes:

```bash
uv run python -m relatepack.d2 build
uv run relatepack compile "Which flags does relate query have?" --store data/d2_docs.rl --answer answer.txt
uv run relatepack verify --answer answer.txt --compilation compilation.json
```

`--store` takes any Relate store whose nodes have the label `:Entity` and an `id`, or a folder of markdown notes such as `data/vault`, which is built into a temporary store first (it needs the Relate CLI, and the notes are never changed). A store with its own schema gets a generic profile: every question is a lookup, and targets come from its labels.

To run the benchmark yourself, install [Ollama](https://ollama.com), pull the models, build the baselines' index and run a split. The test split runs only once, under the committed protocol; the dev split can be run any time:

```bash
ollama pull qwen2.5:3b && ollama pull nomic-embed-text
uv run python -m relatepack.baselines index D2
uv run python eval/run_benchmark.py D2 --split dev --model qwen2.5:3b
uv run python eval/make_report.py
```

## Where the data lives

| Path | What it is |
| --- | --- |
| `src/relatepack/seed.cypher` | A small synthetic graph with the D1 schema, used by the quick start and the tests |
| `data/vault/` and `data/eng_vault.rl` | D1, the synthetic engineering vault and its committed single-file store (in progress) |
| `data/external/d2/graph.cypher` | D2, the Relate documentation graph, published by the Relate project under Apache-2.0 ([details](data/external/d2/README.md)); built into `data/d2_docs.rl` |
| `eval/questions/` | Benchmark questions, frozen before any tuning ([format](eval/questions/README.md)) |
| `eval/results/` | Measured results; every table in this README is generated from them |

## How it works

- **[Pipeline](docs/ARCHITECTURE.md#pipeline):** everything up to the prompt runs in one process, with no model.
- **[Packing](docs/ARCHITECTURE.md#packing):** the paths that prove the connection go in first and are never cut; the rest of the budget goes to the best facts next to them.
- **[Verifier](docs/ARCHITECTURE.md#verifier):** a sentence is SUPPORTED only if it passes every check that applies to it.
- **[Correctness](docs/ARCHITECTURE.md#how-we-know-its-right):** every path search is checked against an independent one on random graphs, on every commit, and the verifier must accept every path the packer proves.

### Verifier checks

Relationships, values and dates are checked; other words in a SUPPORTED sentence are not.

| Check | What it verifies | Verdict on failure |
| --- | --- | --- |
| ID exists | Every cited reference is in the prompt, and belongs to the entity named | CONTRADICTED |
| Relation type and direction | A path with the stated relationship types and direction joins the cited nodes | UNSUPPORTED |
| Time order | The cited change is not later than the incident it is said to cause, or earlier than the one it is said to fix | CONTRADICTED |
| Values and numbers | Numbers, units, dates and copied details such as `tier=p2` match the cited facts (1 hour is 3600s) | CONTRADICTED |
| Supersession | A superseded policy or config is not described as current | CONTRADICTED |
| Coverage | A factual sentence has a citation | UNDETERMINED |
| Abstention | No cause is asserted when the prompt says `NO_GROUNDED_PATH` | UNSUPPORTED |

### Verifier results

Correct and wrong one-sentence answers, checked on the seed graph. **This is a regression test, not an accuracy result:** the authors wrote the sentences for this verifier, and it misses other kinds of error (see the known gap at the top). Generated by `uv run python eval/verifier_eval.py` from [eval/verifier_cases.yaml](eval/verifier_cases.yaml).

<!-- verifier-results:start -->
| Check | Wrong answers detected | Correct answers rejected | Correct answers left undetermined |
| --- | --- | --- | --- |
| ID exists | 4 of 4 (100%) | 0 of 3 (0%) | 0 |
| Relation type and direction | 7 of 7 (100%) | 0 of 8 (0%) | 1 |
| Time order | 3 of 3 (100%) | 0 of 4 (0%) | 0 |
| Values and numbers | 8 of 8 (100%) | 0 of 8 (0%) | 0 |
| Supersession | 4 of 4 (100%) | 0 of 4 (0%) | 1 |
| Coverage | 2 of 2 (100%) | 0 of 2 (0%) | 0 |
| Abstention | 3 of 3 (100%) | 0 of 2 (0%) | 0 |
| **All** | 31 of 31 (100%) | 0 of 31 (0%) | 2 |
<!-- verifier-results:end -->

## Results

The benchmark compares the same small model given each kind of context below, on frozen questions, scored by gold entity ids with no model as judge. The tables are generated from `eval/results/`; no number in them is typed by hand.

| Arm | Context given to the model |
| --- | --- |
| A | Vector top-8 chunks |
| B | Relate hybrid search (full-text plus vector), top-8 |
| C | Naive two-hop neighbourhood, cut to the same budget as RelatePack |
| D | Vector top-8 plus one-hop graph expansion |
| E | Every note (synthetic dataset only) |
| F | Text-to-Cypher with the same model (stretch goal) |
| G | RelatePack |
| H | RelatePack plus the verifier gate |
| I | The graph's own draft answer, without a model |
| J | RelatePack without constrained output |

Test-split results, generated by `uv run python eval/make_report.py`. The method has changed since (D-067 to D-070); the test split runs only once, so these numbers stay those of the commit named above each table:

<!-- benchmark-results:start -->
**D2, test split, qwen2.5:3b** (32 questions, 3 runs; Apple M5, 16 GB; method commit `bbb0504`).

| Arm | Correct, first run | Mean over runs | Questions that need the chain | Unanswerable, declined (strict) | Declined or denied (lenient) | Median prompt tokens | Median time to first token |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A: Vector top-8 | 15 of 32 (47%) | 47% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 2,001.5 | 1,608 ms |
| B: Relate hybrid search top-8 | 20 of 32 (62%) | 62% | 1 of 7 (14%) | 5 of 5 (100%) | 5 of 5 (100%) | 2,528.5 | 1,886 ms |
| C: Two-hop dump at the same budget | 8 of 32 (25%) | 25% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 246.5 | 195 ms |
| D: Vector top-8 plus one hop | 17 of 32 (53%) | 53% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 2,742.5 | 596 ms |
| G: RelatePack | 8 of 32 (25%) | 25% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 613.0 | 487 ms |
| H: RelatePack with verifier gate | 8 of 32 (25%) | 25% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 613.0 | 487 ms |

Arm D's time to first token here is too low: its prompt begins with arm A's chunks, which the model server still had cached. Runs after D-056 unload the model after every call.

On documentation questions, Relate hybrid search top-8 (B) answers more (20 of 32 against 8), while RelatePack's prompts are about a quarter of the size.

**D2, test split, qwen2.5:7b** (32 questions, 3 runs; Apple M5, 16 GB; method commit `913b9a8`).

| Arm | Correct, first run | Mean over runs | Questions that need the chain | Unanswerable, declined (strict) | Declined or denied (lenient) | Median prompt tokens | Median time to first token |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A: Vector top-8 | 17 of 32 (53%) | 53% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 2,001.5 | 4,229 ms |
| B: Relate hybrid search top-8 | 20 of 32 (62%) | 62% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 2,528.5 | 5,826 ms |
| C: Two-hop dump at the same budget | 7 of 32 (22%) | 22% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 246.5 | 417 ms |
| D: Vector top-8 plus one hop | 19 of 32 (59%) | 59% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 2,742.5 | 6,244 ms |
| G: RelatePack | 6 of 32 (19%) | 19% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 613.0 | 1,129 ms |
| H: RelatePack with verifier gate | 6 of 32 (19%) | 19% | 0 of 7 (0%) | 5 of 5 (100%) | 5 of 5 (100%) | 613.0 | 1,129 ms |

On documentation questions, Relate hybrid search top-8 (B) answers more (20 of 32 against 6), while RelatePack's prompts are about a quarter of the size.
<!-- benchmark-results:end -->

## Project status

| Area | Status |
| --- | --- |
| Compiler: anchors (exact names, then Relate hybrid search), bridge search in Relate, expansion, packing, prompt hash | Working on the seed graph, D1 and D2; every D2 benchmark question compiles in under 2 seconds |
| Verifier: all seven checks, grounding score, gate | Working; measured on the seed graph |
| CLI: `ask`, `serve`, `compile`, `verify`, `demo`, `doctor`, `graph`, `github` | Working, in CI on every push |
| MCP server: `ask`, `compile_context`, `verify_citations`, schema and node resources | Working, tested through an MCP client |
| `ask` and the local chat page | Working (D-076), tried with qwen2.5:3b; how often its labels are right is not measured |
| Benchmark: runner, baselines A to E inside Relate, aliases, generated report | Working; D2 measured on 3B and 7B; D1 not run yet |
| D2, Relate documentation graph; 46 questions frozen | Committed and loading on `relate-db` 1.5.0 |
| D1, synthetic engineering vault (100 notes) | Committed; its 42 questions are written and wait to be confirmed and frozen |
| Causal direction: a cause must reach the effect the way an effect spreads | Working (D-058), shared by the packer and the verifier |
| Time-valid facts: a causal question sees only what was true when the incident happened | Working (D-061) |
| Graph-drafted answer: the graph's own checked answer, with no model (arm I) | Working (D-062) |
| Constrained output: the model may cite only the prompt's own facts (arm G on D1; arm J without it) | Built (D-063), tested against a stand-in server; not yet measured on a real model |
| Prevention points: the links whose removal would cut every valid route from cause to incident | Working (D-064) in the compilation file and `compile` output; not yet benchmarked |
| Any public GitHub repository as a graph: `relatepack github`, and in the explorer | Working (D-073); reads issues, pull requests, people and files, not code |
| [Live explorer](https://ayuk03.github.io/relatepack/): the compiler and verifier in the browser | Working (D-071); used in Chrome by a workflow before every publish |

[docs/PLAN.md](docs/PLAN.md) has every module, step, owner and status.

## What is in each folder

| Folder | What it holds |
| --- | --- |
| `src/relatepack/` | The package: compiler, packer, verifier, `ask`, chat page, MCP server, CLI and the GitHub reader |
| `site/` | The live explorer; `scripts/build_site.py` builds it and `scripts/check_site.mjs` tests it in Chrome |
| `tests/` | The test suite, run on every push |
| `eval/` | Benchmark questions, runner, recorded results and generated report |
| `data/` | The invented engineering notes and the Relate documentation graph |
| `docs/` | Specification, plan, decisions, lessons and submission texts |

## Documentation

| Document | What it covers |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Detailed diagrams and how correctness is checked |
| [docs/SPEC.md](docs/SPEC.md) | The full technical specification |
| [docs/PLAN.md](docs/PLAN.md) | Build plan, owners and status |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Decisions and open questions, with reasons |
| [docs/DATA_GUIDE.md](docs/DATA_GUIDE.md) | How the D1 vault is written and built |
| [docs/relate-dialect-findings.md](docs/relate-dialect-findings.md) | Cypher and CLI forms tested against the pinned Relate version |
| [docs/LESSONS.md](docs/LESSONS.md) | What went wrong, why, and what now prevents it |
| [CONTRIBUTING.md](CONTRIBUTING.md) | How the team works: rules, branches and checks |

## License

[MIT](LICENSE). The Relate documentation graph in `data/external/d2/` is distributed under the Apache License 2.0; see [its notice](data/external/d2/README.md).

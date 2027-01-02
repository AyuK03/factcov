# Contributing to FactCov

The quality bar, the rules every change follows, and the workflow from branch to merge.
[docs/PLAN.md](docs/PLAN.md) says what is being built and what is done.

## Quality bar

FactCov does one thing: it shows which parts of an AI-written incident report the records prove,
contradict or say nothing about. Cut anything that does not serve that.

1. **A false "proved" is the worst bug.** When a rule is unsure, the words are reported as not
   checked. Never add a word to the neutral list to make a sentence pass.
2. **Few features, each done well.** `main` always works.
3. **Honest.** Numbers come only from committed results, misses are reported, and a planned feature is
   never described as built.
4. **Clear in 60 seconds.** Plain words and short sentences. Say what every number means ("7 of 10
   answered correctly", not a bare "70%").
5. **Deterministic.** Same text and records, same result.

## Commands

```bash
git config core.hooksPath .githooks                                       # once per clone
uv sync                                                                   # install (Python 3.11)
uv run pytest                                                             # tests
uv run ruff check .                                                       # lint
uv run ruff format .                                                      # format
uv run factcov check                                                     # the sample report
uv run factcov check report.md --store data/eng_vault.rl                 # your own report
uv run python eval/verifier_eval.py                                       # verifier results table
uv run python scripts/build_site.py                                       # live page, in build/site
docker compose up -d --wait && uv run factcov live                        # FactCov Live (uv sync --extra live)
uv run python -m factcov.d2 build                                      # build the D2 store
relate query -d data/eng_vault.rl --read-only                             # inspect the D1 store
```

## Golden rules

1. **Docs sync.** Every change updates every file it affects, in the same change (see
   [Docs sync](#docs-sync)).
2. **No hand-typed numbers.** Results come only from `eval/results/*.json` through generated
   tables; until then, use `[measured]` placeholders.
3. **Tested Relate syntax only.** Use only forms recorded as working in
   [docs/relate-dialect-findings.md](docs/relate-dialect-findings.md); for anything new, add a probe
   test first and record the result there (see [Cypher rules](#cypher-rules)).
4. **Determinism.** `ORDER BY` before every `LIMIT`; ties broken on `(src_id, rel_type, dst_id)`;
   anchors resolved through `:Entity(id)`; no unseeded randomness.
5. **Offline and zero-key.** The check and the MCP tool run with no network and no keys. The live
   page loads from the network, then sends nothing you type (D-071).
   Model steps are optional; keys come only from `.env` and are never committed.
6. **Every behaviour change ships with tests,** and pytest and ruff pass (see [Tests](#tests)).
7. **Scope.** One milestone at a time. A new dependency needs an entry in
   [docs/DECISIONS.md](docs/DECISIONS.md).
8. **Positioning.** Say what is different without claiming to be first, and name the closest tools.
   The regression table is never called accuracy.
9. **Data honesty.** D1 is synthetic and labelled so. Files in `eval/questions/` are never edited
   once frozen. The trap list is never read or used when writing questions.
10. **Independence notice.** README.md keeps this line: "FactCov is an independent project built
    on Relate by Neo4j; it is not affiliated with or endorsed by Neo4j."
11. **Lessons.** Read [docs/LESSONS.md](docs/LESSONS.md) before starting a task. When something goes
    wrong, add an entry and turn it into a rule or a test where possible.
12. **Professional and neutral.** The repository, its commit messages, pull requests and comments
    describe the work, not the tools used to produce it. Ayushi Kandpal is the only author of new
    commits (D-072): never add a co-author, human or tool. No `Co-Authored-By` lines, "Generated with"
    notes or tool credits, for any assistant or editor; `.githooks/commit-msg` rejects them.

## Docs sync

Every change ships with its documentation in the same pull request:

1. List what changed: behaviour, CLI commands or flags, schema, Cypher, data, benchmark, setup or
   dependencies.
2. Update every file it affects:
   - `README.md`: the sample output, commands, regression table and known limits.
   - `docs/ARCHITECTURE.md`: any change to a flow that its diagrams show.
   - `docs/PLAN.md`: milestone status.
   - `docs/DECISIONS.md`: any new decision or changed assumption.
   - `docs/relate-dialect-findings.md`: any newly tested Cypher form.
   - `docs/LESSONS.md`: when a mistake was fixed or a gotcha found.
   - `.env.example`, `mcp_config.example.json`, `data/MANIFEST.json`: when commands,
     configuration or data change.
   - `tests/`: new or changed behaviour.
3. The pull request description lists each file updated and why, or says why none was needed.

Never leave a diagram, command or status that no longer matches the code.

## Cypher rules

- Use only forms recorded as working in
  [docs/relate-dialect-findings.md](docs/relate-dialect-findings.md). For a new form, add a probe to
  `tests/test_relate_dialect.py` that runs it against the pinned `relate-db`, then record the result
  (works or fails, with the exact error) in the findings.
- Sort on a stable key before every `LIMIT`; `tests/test_query_lint.py` fails otherwise.
- Break ties on `(src_id, rel_type, dst_id)`.
- Resolve anchors through `:Entity(id)`, never by scanning labels.
- Pass values as parameters (`$name`); never build a query from question text.

```cypher
// Wrong: LIMIT without ORDER BY returns an arbitrary subset, so the prompt hash changes
MATCH (s:Entity {id: $anchor})-[r]-(n:Entity) RETURN n.id AS id LIMIT 50;

// Right
MATCH (s:Entity {id: $anchor})-[r]-(n:Entity) RETURN n.id AS id, type(r) AS rel ORDER BY id, rel LIMIT 50;
```

## Tests

The suite grows with behaviours, not with examples.

- One test per behaviour. A new example of a behaviour that is already tested is a new row in that
  test's table, not a new test.
- A verifier example sentence goes in `eval/verifier_cases.yaml` (published and measured) or in a
  unit test, never in both.
- When a test is rewritten or a behaviour removed, the old test is deleted in the same change.
- Watch the number of test functions, not pytest's item count, which counts every table row. A pull
  request that changes either by more than ten says so.
- `uv run pytest` stays under 30 seconds on a laptop. A slow test loops over its cases inside one test
  or shares a module-scoped fixture.

## Workflow

The project was built by Ayushi and Harshit Kandpal (D-074); Ayushi now owns all of it (D-072).
Nothing in `data/traps/` is opened, read or quoted: its planted traps are only useful while the
rules are written without knowing them.

**Before starting,** read this file, [docs/PLAN.md](docs/PLAN.md), [docs/LESSONS.md](docs/LESSONS.md)
and [docs/DECISIONS.md](docs/DECISIONS.md).

1. **One step at a time.** State the plan and the definition of done before starting.
2. **Branches** are named `m1/<topic>` and start from an up-to-date `main`. Nobody
   works on `main` directly.
3. **Done** means: the definition of done is met, `uv run pytest` and `uv run ruff check .` pass, the docs are synced.
4. **Commits and pull requests.** Commit messages start with `feat:`, `fix:`, `docs:`, `test:` or
   `chore:`. Pushed history is never rewritten; the two exceptions are recorded as D-023 and D-037 in
   [docs/DECISIONS.md](docs/DECISIONS.md). Every change reaches `main` through a pull request.
5. **Ask first** before adding a dependency, changing a recorded decision, or changing scope.
6. **If a step is blocked** or much larger than expected, say so and propose a split.

## Documentation map

| File | Documents |
| --- | --- |
| [README.md](README.md) | What it is, how to use it, results and limits |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How the checker works and how correctness is checked |
| [docs/PLAN.md](docs/PLAN.md) | The three milestones and their status |
| [docs/earlier-experiment.md](docs/earlier-experiment.md) | The question-answering benchmark that search won |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Decisions and open questions, with reasons |
| [docs/DATA_GUIDE.md](docs/DATA_GUIDE.md) | How to write and build the D1 markdown vault |
| [docs/relate-dialect-findings.md](docs/relate-dialect-findings.md) | Cypher and CLI forms tested against the pinned `relate-db` |
| [docs/LESSONS.md](docs/LESSONS.md) | What went wrong, why, and what now prevents it |
| `data/MANIFEST.json` | Store counts, content hash and versions |
| [.env.example](.env.example) | Local model address and name, and an optional GitHub token |
| `mcp_config.example.json` | Example MCP client configuration |
| `CONTRIBUTING.md` | This file |

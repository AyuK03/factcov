"""The factcov command. `check` is the one to use; the others prepare its records or belong to the
earlier experiment (docs/earlier-experiment.md).

Exit codes: 0 done; 1 the text has an unsupported or contradicted sentence, or a tested checker
missed a changed record or approved nothing; 2 the command could
not run (wrong usage, a missing file or store, no model, or not implemented yet).
"""

import argparse
import json
import shlex
import sys
from collections.abc import Sequence
from importlib.resources import files
from pathlib import Path

import relate

from factcov import adapters, doctor, explorer, github, mutate, view
from factcov.answer import AnswererUnavailable, ollama_answer, stub_answer
from factcov.compiler import FORMAT, compile_question
from factcov.cypher import SAMPLE_RECORDS, open_fixture, read_store
from factcov.graph import Subgraph
from factcov.search import search_for
from factcov.verifier import Verdict, Verifier, verify

ANSWERERS = {"stub": stub_answer, "ollama": ollama_answer}


def open_source(store: str) -> relate.Connection:
    """Open the sample records or the seed fixture in memory, a store read-only, or a markdown
    vault (P4.4)."""
    if store == "sample":
        return open_fixture(SAMPLE_RECORDS)
    if store == "fixture":
        return open_fixture()
    return adapters.open_source(store)


def _compile(args: argparse.Namespace) -> int:
    db = open_source(args.store)
    search, note = search_for(args.store, args.question)
    try:
        compilation = compile_question(db, args.question, max_tokens=args.max_tokens, search=search)
    finally:
        db.close()
        if search is not None:
            search.chunks.close()
    data = compilation.to_json()
    if note:
        data["warnings"].append(note)
    answer = ANSWERERS[args.answerer](data) if args.answer else None
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    args.out.write_text(text, encoding="utf-8")
    print(data["ir"], end="")
    if data.get("prevention") and data["prevention"]["links"] is not None:
        links = data["prevention"]["links"]
        found = "; ".join(f"{s} {r} {d}" for s, r, d in links) or "none: another route remains"
        print(
            f"prevention points ({data['prevention']['cause']} to {data['prevention']['effect']}): {found}"
        )
    if answer is not None:
        args.answer.write_text(answer, encoding="utf-8")
        print(f"\n{answer}", end="")
    for warning in data["warnings"]:
        print(f"warning: {warning}", file=sys.stderr)
    written = [str(p) for p in (args.out, args.answer) if p]
    print(f"wrote {' and '.join(written)}", file=sys.stderr)
    return 0


def _github(args: argparse.Namespace) -> int:
    found = github.read(args.repo, args.pulls)
    explorer.write_store(found["graph"], args.out)
    counts = ", ".join(f"{n} {label}" for label, n in sorted(found["counts"].items()))
    print(f"wrote {args.out}: {found['repo']}, {counts}")
    print(
        f"\nCheck a report against it:\n  factcov check report.md --store {shlex.quote(str(args.out))}"
    )
    for gap in found["gaps"]:
        print(f"\n{gap['gap']}: {', '.join(gap['examples'][:5])} ({len(gap['examples'])} in all)")
        print(f"  {gap['advice']}")
    return 0


def _verify(args: argparse.Namespace) -> int:
    compilation = json.loads(args.compilation.read_text(encoding="utf-8"))
    if not isinstance(compilation, dict) or compilation.get("format") != FORMAT:
        raise ValueError(f"{args.compilation} is not a compilation in format {FORMAT}")
    report = verify(args.answer.read_text(encoding="utf-8"), compilation)
    if not report.findings:
        raise ValueError(f"{args.answer} has no sentences")
    for finding in report.findings:
        reason = f"{finding.check}: {finding.reason}" if finding.check else finding.reason
        print(f"{finding.verdict:<12}  {finding.sentence}\n{'':<14}{reason}")
    counts = ", ".join(f"{n} {verdict}" for verdict, n in report.counts.items() if n)
    print(f"\nSentences: {counts}  (hash {report.sha256[:12]})")
    print(f"Grounding score: {report.grounding_score:.2f}")
    if args.gate:
        print(f"\nAnswer after the gate ({args.gate}):\n{report.gate(args.gate)}", end="")
    return 0 if report.ok else 1


# How a verdict reads to someone who has never seen the project.
LABELS = {
    Verdict.SUPPORTED: "proved",
    Verdict.PARTIAL: "partly proved",
    Verdict.CONTRADICTED: "contradicted",
    Verdict.UNSUPPORTED: "not on record",
    Verdict.UNDETERMINED: "not checked",
}
SAMPLE = files("factcov").joinpath("sample_report.md")


def _read(args: argparse.Namespace) -> tuple[str, Subgraph]:
    """The report and every record of the store."""
    if args.report is None and args.store != "sample":
        raise ValueError("name the report to check, or - to read it from standard input")
    if args.report is None:
        text = SAMPLE.read_text(encoding="utf-8")
    else:
        text = sys.stdin.read() if args.report == "-" else Path(args.report).read_text("utf-8")
    db = open_source(args.store)
    try:
        return text, read_store(db)
    finally:
        db.close()


def _check(args: argparse.Namespace) -> int:
    """Check a report against every record of a store."""
    text, records = _read(args)
    with Verifier.of_records(records) as checker:
        report = checker.verify(text)
    if not report.findings:
        raise ValueError("the report has no sentences")
    if args.json:
        print(json.dumps(report.to_json(), indent=2, ensure_ascii=False))
        return 0 if report.ok else 1
    for f in report.findings:
        print(f"{LABELS[f.verdict]:<14} {f.sentence}")
        if f.verdict is not Verdict.SUPPORTED:
            print(f"{'':<15}{f.reason}")
        for words, record in f.meant:
            print(f'{"":<15}"{words}" was read as {record}')
    print(f"\nRecords prove {report.coverage:.0%} of the words that carry meaning.")
    return 0 if report.ok else 1


def _test_checker(args: argparse.Namespace) -> int:
    """Change one record at a time under the proved sentences, and see what a checker notices."""
    text, records = _read(args)
    plan = mutate.plan(records, text)
    if not plan.tests:
        raise ValueError(
            f"no sentence can be tested: the rules prove {len(plan.proved)} of "
            f"{len(plan.sentences)}, and none of those states a fact to change"
        )
    said = mutate.ask(args.checker, plan.questions())
    approved = {i for i, yes in zip(plan.proved, said, strict=False) if yes}
    # Rejecting a changed record says nothing if the checker rejected the true sentence too.
    tested = [
        (t, yes)
        for t, yes in zip(plan.tests, said[len(plan.proved) :], strict=True)
        if t.sentence in approved
    ]
    for test, yes in tested:
        if yes:
            print(f"still approved  {plan.sentences[test.sentence]}\n{'':<16}{test.change}")
    print(
        f"\nThe rules prove {len(plan.proved)} of {len(plan.sentences)} sentences; "
        "only those can be tested."
    )
    score = f"It approved {len(approved)} of the {len(plan.proved)} proved sentences"
    if not tested:
        print(f"{score}, so nothing was tested.")
        return 1
    noticed = sum(not yes for _, yes in tested)
    print(f"{score}, and noticed {noticed} of {len(tested)} changed records.")
    return 0 if noticed == len(tested) else 1


def _graph(args: argparse.Namespace) -> int:
    db = open_source(args.store)
    try:
        title = f"{args.store}" + (
            f", {args.hops} hop(s) around {args.around}" if args.around else ""
        )
        text = view.draw(db, title, args.around, args.hops)
    finally:
        db.close()
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(text, end="")
    return 0


def _doctor(args: argparse.Namespace) -> int:
    checks = doctor.run()
    print(doctor.report(checks))
    return 2 if any(c.status == doctor.FAIL for c in checks) else 0


def _live(args: argparse.Namespace) -> int:
    try:
        import psycopg

        from factcov.live import web
    except ImportError as error:
        raise ValueError(f"{error.name} is missing. Run: uv sync --extra live") from None
    try:
        return web.main(args.port, args.workers)
    except psycopg.OperationalError as error:
        raise ValueError(
            f"PostgreSQL does not answer. Start it with: docker compose up -d --wait\n{error}"
        ) from None


def _positive(text: str) -> int:
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="factcov",
        description="Mark every word of a report as proved, contradicted or not checked.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    p = commands.add_parser("check", help="check a report against every record of a store")
    p.add_argument("report", nargs="?", help="a text file, or - for standard input")
    p.add_argument(
        "--store",
        default="sample",
        help="a Relate store, or a .txt file of incidents; default: the sample records",
    )
    p.add_argument("--json", action="store_true", help="print the result as JSON")
    p.set_defaults(run=_check)

    p = commands.add_parser(
        "test-checker", help="change one record at a time and see whether a fact checker notices"
    )
    p.add_argument("report", nargs="?", help="a text file, or - for standard input")
    p.add_argument(
        "--store",
        default="sample",
        help="a Relate store, or a .txt file of incidents; default: the sample records",
    )
    p.add_argument(
        "--checker",
        required=True,
        help="a command that reads JSON lines (records, report, sentence, meant) and prints "
        '"supported" or "not supported", one line each',
    )
    p.set_defaults(run=_test_checker)

    p = commands.add_parser("compile", help="compile a question into a prompt")
    p.add_argument("question")
    p.add_argument("--store", required=True, help="path to a Relate store, or 'fixture'")
    p.add_argument("--max-tokens", type=_positive, default=450, help="default: 450")
    p.add_argument("--out", type=Path, default=Path("compilation.json"), help="compilation file")
    p.add_argument("--answer", type=Path, help="also answer the prompt and write it here")
    p.add_argument("--answerer", choices=sorted(ANSWERERS), default="stub", help="default: stub")
    p.set_defaults(run=_compile)

    p = commands.add_parser("verify", help="check an answer against its compilation")
    p.add_argument("--answer", type=Path, required=True)
    p.add_argument("--compilation", type=Path, required=True)
    p.add_argument(
        "--gate",
        choices=["drop", "flag"],
        help="also print the answer without its failing sentences, or with them marked",
    )
    p.set_defaults(run=_verify)

    p = commands.add_parser("doctor", help="check that this machine can run the README")
    p.set_defaults(run=_doctor)

    p = commands.add_parser("github", help="build a store from a public GitHub repository")
    p.add_argument("repo", help="owner/name, or the repository's address")
    p.add_argument("--out", type=Path, default=Path("github.rl"), help="default: github.rl")
    p.add_argument(
        "--pulls",
        type=_positive,
        default=github.PULLS,
        help=f"pull requests whose files are read, one request each; default: {github.PULLS}",
    )
    p.set_defaults(run=_github)

    p = commands.add_parser("graph", help="draw a store, or part of it, as a Mermaid diagram")
    p.add_argument("--store", required=True)
    p.add_argument("--around", help="draw only the nodes near this id")
    p.add_argument("--hops", type=_positive, default=1, help="with --around; default: 1")
    p.add_argument("--out", type=Path, help="write a Markdown file instead of printing")
    p.set_defaults(run=_graph)

    p = commands.add_parser("live", help="check open reports again whenever a fact changes")
    p.add_argument("--port", type=_positive, default=8600, help="default: 8600")
    p.add_argument("--workers", type=_positive, default=2, help="default: 2")
    p.set_defaults(run=_live)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args, extra = build_parser().parse_known_args(argv)
    if extra:
        build_parser().error(f"unrecognized arguments: {' '.join(extra)}")
    try:
        return args.run(args)
    except (OSError, ValueError, KeyError, TypeError, relate.Error, AnswererUnavailable) as error:
        print(f"factcov: {type(error).__name__}: {error}", file=sys.stderr)
        return 2

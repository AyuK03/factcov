"""factcov check: the command, on the bundled sample report and on a file."""

import json

from factcov.cli import main
from factcov.datasets import ROOT


def test_the_sample_report_shows_every_outcome(capsys):
    assert main(["check"]) == 1  # it holds two false sentences
    lines = capsys.readouterr().out.splitlines()
    marks = [line[:14].strip() for line in lines[:-2] if not line.startswith(" ")]
    assert marks == [
        *("proved", "proved", "partly proved", "partly proved"),
        *("contradicted", "proved", "contradicted"),
    ]
    assert any(line.endswith("not checked: nobody had reviewed") for line in lines)
    assert lines[-1].startswith("Records prove ")


def test_the_readme_shows_the_real_output(capsys):
    main(["check"])
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"```text\n{capsys.readouterr().out}```" in readme


def test_a_file_as_json(tmp_path, capsys):
    report = tmp_path / "report.md"
    report.write_text("- PR 420 caused INC-91.\n- INC-88 is resolved.\n")
    assert main(["check", str(report), "--json"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert found["ok"] and found["coverage"] == 1
    assert [s["verdict"] for s in found["sentences"]] == ["SUPPORTED", "SUPPORTED"]


def test_errors_exit_2(tmp_path, capsys):
    empty = tmp_path / "empty.md"
    empty.write_text("\n")
    assert main(["check", str(empty)]) == 2
    assert main(["check", str(tmp_path / "none.md")]) == 2
    assert main(["check", "--store", "data/eng_vault.rl"]) == 2
    assert "Traceback" not in capsys.readouterr().err

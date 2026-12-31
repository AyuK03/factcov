"""A fact checker for `factcov test-checker`: a local model, through Ollama.

    export OLLAMA_HOST=127.0.0.1:11434
    uv run factcov test-checker report.md --store repo.rl \\
        --checker "python examples/ollama_checker.py qwen3:8b"

Add --think to let the model think first, which takes far longer. To test another checker, keep the
loop and replace `check`.
"""

import json
import sys

from factcov.answer import generate

PROMPT = """Compare the sentence with the records. Use only the records.

Records:
{records}

Sentence: {sentence}
{meant}
Answer "supported" if the records show everything the sentence says, "contradicted" if a part of it \
disagrees with the records, and "not in the records" if a part of it is not in the records."""
ANSWERS = ["supported", "contradicted", "not in the records"]
SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string", "enum": ANSWERS}},
    "required": ["answer"],
}


def check(question: dict, model: str, think: bool) -> str:
    # What "This incident" refers to cannot be seen in the sentence alone.
    meant = "".join(
        f'Here "{words}" means {record}.\n' for words, record in question["meant"].items()
    )
    said = generate(
        PROMPT.format(records=question["records"], sentence=question["sentence"], meant=meant),
        model=model,
        schema=SCHEMA,
        think=think,
    )
    return "supported" if json.loads(said.text)["answer"] == ANSWERS[0] else "not supported"


for line in sys.stdin:
    print(check(json.loads(line), sys.argv[1], "--think" in sys.argv[2:]), flush=True)

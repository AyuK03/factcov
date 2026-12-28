"""Mark the words that LettuceDetect finds unsupported. It runs in its own environment, reads
[{"text": …, "report": …}] on standard input and prints the marked spans of each report."""

import json
import os
import sys

os.environ["HF_HUB_OFFLINE"] = "1"

from lettucedetect.models.inference import HallucinationDetector

detector = HallucinationDetector(method="transformer", model_path=sys.argv[1])
found = [
    [
        (span["start"], span["end"])
        for span in detector.predict(
            context=[case["text"]],
            question="Write a report about these records.",
            answer=case["report"],
            output_format="spans",
        )
    ]
    for case in json.load(sys.stdin)
]
print(json.dumps(found))

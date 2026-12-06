"""Build and validate the synthetic cybersecurity instruction dataset.

Writes cybersec_synthetic_dataset.jsonl to the current directory.
"""
import json
import sys
from collections import Counter

import examples_response  # noqa: F401  (fill EX in order)
from records import EX
from validation import check_constants, validate

check_constants()
errors = validate(EX)
if errors:
    print("\n".join(errors))
    sys.exit(1)

with open("cybersec_synthetic_dataset.jsonl", "w") as f:
    for e in EX:
        out = {k: v for k, v in e.items() if not k.startswith("_")}
        f.write(json.dumps(out, ensure_ascii=False) + "\n")

print(len(EX), "examples OK")
print(Counter(e["category"] for e in EX))
print(Counter(e["difficulty"] for e in EX))

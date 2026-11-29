"""Retired legacy v1 eval worker stub.

The legacy v1 ReAct agent engine (`app.services.agent`) and ChromaDB RAG layer
were deleted in Milestone 4/M0-C after capturing the frozen baseline in
`backend/eval/baselines/v1_baseline.json` and `v1_baseline.md`.
"""

import json
import sys
from pathlib import Path

from .schema import Usage

RETIRED_MESSAGE = (
    "Legacy v1 engine was retired after M4 cutover; "
    "run --engine v2 and compare against backend/eval/baselines/v1_baseline.json."
)


def main() -> int:
    if len(sys.argv) >= 3:
        state = Path(sys.argv[2])
        state.write_text(
            json.dumps({"usage": Usage().model_dump(), "error": RETIRED_MESSAGE}),
            encoding="utf-8",
        )
    print(RETIRED_MESSAGE, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

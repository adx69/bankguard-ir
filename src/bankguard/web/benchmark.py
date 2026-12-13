"""Read committed benchmark results. Nothing here computes or fills in a number."""

import json
from pathlib import Path

RESULTS_FILE = "benchmark.json"


def load_results(folder: Path) -> tuple[dict | None, str | None]:
    path = folder / RESULTS_FILE
    if not path.exists():
        return None, f"No results file at {path}. Run `bankguard benchmark` to produce one."
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"The results file could not be read: {exc}"
    if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
        return None, "The results file has no sections to show."
    return data, None

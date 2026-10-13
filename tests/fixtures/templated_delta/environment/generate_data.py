#!/usr/bin/env python3
"""Generate deterministic cold-chain fixtures."""
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

SEED = 55219
GATES = [f"S{i:03d}" for i in range(1, 13)]
SOURCES = ("sensor", "manual", "replay")


def record_for(index: int, rng: random.Random):
    base = datetime(2026, 2, 1, 4, 0, 0) + timedelta(minutes=index * 91)
    return {
        "gate_id": GATES[index % len(GATES)],
        "parcel_id": f"P{index:04d}",
        "chill_minutes": rng.choice([90, 180, 240]),
        "source": SOURCES[index % len(SOURCES)],
        "report_at": base.strftime("%Y-%m-%d %H:%M:%S"),
        "revision": index % 4 + 1,
        "batch": index % 6 + 1,
    }


def main(root_text: str) -> None:
    root = Path(root_text)
    root.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    rows = [record_for(index, rng) for index in range(60)]
    with (root / "records.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    (root / "DATA_SOURCE.txt").write_text(
        "seed = 55219\n"
        "generator = environment/generate_data.py\n"
        "distribution: 60 deterministic records across 12 sites; values are synthetic.\n"
        "duplicate policy: identical revisions may repeat.\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main(sys.argv[1])

"""Report the mutation score of the last ``mutmut run`` and apply the minimum score, if set.

Score = (killed + timeout) / (total - skipped), as ``mutmut badge`` computes it. The minimum
is ``min_score`` (a fraction from 0 to 1) in ``[tool.kota.mutation]`` of ``pyproject.toml``.
``min_score_source`` and ``min_score_approved`` name the source of the value and its approval;
the script prints them with the gate. The script exits 1 when the score is below ``min_score``.
When ``min_score`` is not set, the script reports the score and exits 0.

    python scripts/mutation_score.py [--stats mutants/mutmut-cicd-stats.json] [--pyproject pyproject.toml]
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

COUNTS = ("killed", "survived", "timeout", "suspicious", "no_tests", "skipped", "segfault", "total")


def score(stats: dict) -> float | None:
    tested = int(stats.get("total", 0)) - int(stats.get("skipped", 0))
    if tested <= 0:
        return None
    return (int(stats.get("killed", 0)) + int(stats.get("timeout", 0))) / tested


def mutation_config(pyproject: Path) -> dict:
    with open(pyproject, "rb") as f:
        cfg = tomllib.load(f)
    return cfg.get("tool", {}).get("kota", {}).get("mutation", {})


def min_score(pyproject: Path) -> float | None:
    value = mutation_config(pyproject).get("min_score")
    return None if value is None else float(value)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--stats", type=Path, default=Path("mutants") / "mutmut-cicd-stats.json")
    ap.add_argument("--pyproject", type=Path, default=Path("pyproject.toml"))
    args = ap.parse_args(argv)
    stats = json.loads(args.stats.read_text())
    s = score(stats)
    print(" ".join(f"{k}={stats.get(k, 0)}" for k in COUNTS))
    if s is None:
        print("score: none (no mutant was tested)")
        return 1
    print(f"score: {s:.4f}")
    m = min_score(args.pyproject)
    if m is None:
        print("min_score: not set (the author decides it); no gate")
        return 0
    cfg = mutation_config(args.pyproject)
    print(f"min_score: {m:.4f} (source: {cfg.get('min_score_source', 'not given')}; "
          f"approved: {cfg.get('min_score_approved', 'not given')})")
    if s < m:
        print("FAIL: the score is below min_score")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

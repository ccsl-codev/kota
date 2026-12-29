"""The mutation score gate of ``scripts/mutation_score.py``."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("mutation_score", REPO / "scripts" / "mutation_score.py")
ms = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ms)

SOURCE = 'min_score_source = "a named source"\nmin_score_approved = "author, 2026-12-29"\n'


def _run(tmp_path, killed: int, total: int, mutation: str, capsys) -> tuple[int, str]:
    stats = tmp_path / "stats.json"
    stats.write_text(json.dumps({"killed": killed, "total": total, "skipped": 0}))
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[tool.kota.mutation]\n" + mutation)
    status = ms.main(["--stats", str(stats), "--pyproject", str(pyproject)])
    return status, capsys.readouterr().out


@pytest.mark.parametrize("killed, status", [(79, 1), (80, 0), (95, 0)])
def test_gate_on_min_score(tmp_path, capsys, killed, status):
    got, out = _run(tmp_path, killed, 100, "min_score = 0.80\n" + SOURCE, capsys)
    assert got == status
    assert "source: a named source" in out and "approved: author, 2026-12-29" in out
    assert ("FAIL" in out) == (status == 1)


def test_no_min_score_gives_no_gate(tmp_path, capsys):
    assert _run(tmp_path, 1, 100, "", capsys)[0] == 0


def test_repository_sets_the_approved_minimum():
    cfg = ms.mutation_config(REPO / "pyproject.toml")
    assert cfg["min_score"] == 0.80
    assert "stryker-mutator.io" in cfg["min_score_source"]
    assert cfg["min_score_approved"].startswith("author")

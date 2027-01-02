"""The comparison rules of ``scripts/lean_oracle_compare.py`` (no Lean needed)."""

from __future__ import annotations

import importlib.util
from collections import Counter
from fractions import Fraction
from pathlib import Path

import duckdb

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("lean_oracle_compare", REPO / "scripts" / "lean_oracle_compare.py")
cmp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cmp)


def test_counts_must_be_equal():
    assert cmp.agree(3, Fraction(3), "elephant_factor")
    assert not cmp.agree(3, Fraction(4), "major_owners")


def test_floats_agree_within_the_relative_tolerance():
    assert cmp.agree(1 / 3, Fraction(1, 3), "hhi")
    assert cmp.agree(1 / 3 + 1e-12, Fraction(1, 3), "hhi")
    assert not cmp.agree(1 / 3 + 1e-6, Fraction(1, 3), "hhi")
    assert not cmp.agree(float("nan"), Fraction(1, 3), "gini")


def test_missing_values_agree_only_with_missing_values():
    assert cmp.agree(None, None, "cr1")
    assert not cmp.agree(None, Fraction(1), "cr1")
    assert not cmp.agree(0.5, None, "cr1")


def test_log2_ratio_against_the_exact_ratio():
    assert cmp.agree_log2(1.0, Fraction(2))
    assert not cmp.agree_log2(1.1, Fraction(2))
    assert cmp.agree_log2(None, None) and cmp.agree_log2(None, Fraction(0))
    assert not cmp.agree_log2(0.0, None)


def test_export_maps_groups_to_ids_and_takes_the_top_share(tmp_path):
    con = duckdb.connect()
    con.execute("CREATE TABLE h (release VARCHAR, attribution VARCHAR, identity VARCHAR, affiliation VARCHAR, "
                "tie_break VARCHAR, subsystem_rule VARCHAR, subsystem VARCHAR, layer VARCHAR, holder VARCHAR, "
                "units BIGINT)")
    base = ("r", "a", "i", "f", "units", "rule")
    con.executemany("INSERT INTO h VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
        (*base, "S\tA", "person", "h00", 3), (*base, "S\tA", "person", "h01", 1),
        (*base, "S\tA", "firm", "firm-a.example.org", 4), (*base, "B", "person", "h00", 2)])
    ids: dict[str, str] = {}
    n, top = cmp.export_holders(con, tmp_path / "h.tsv", ids)
    lines = (tmp_path / "h.tsv").read_text().splitlines()
    assert n == 4 and len(ids) == 2
    assert all(len(line.split("\t")) == 4 for line in lines)
    g = cmp.SEP.join((*base, "S\tA"))
    assert top[(g, "person")] == 0.75 and top[(g, "firm")] == 1.0


def test_report_shows_the_nearest_float_and_the_largest_deviation():
    counts = {m: Counter() for m in cmp.MEASURES}
    counts["hhi"].update(agree=2, nearest=1)
    counts["units_all"].update(agree=2)
    worst = {m: Fraction(0) for m in cmp.MEASURES}
    worst["hhi"] = Fraction(1, 10**17)
    res = {"rows": 1, "groups": 1, "counts": counts, "diffs": {m: [] for m in cmp.MEASURES},
           "worst": worst, "subsystems": 1, "subsystems_agree": 1}
    text = cmp.report(res, Path("run"), "tables", "all", 5)
    assert "| hhi | 2 | 0 | 0 | 0 | 1 | 1e-17 |" in text
    assert "| units_all | 2 | 0 | 0 | 0 | - | - |" in text

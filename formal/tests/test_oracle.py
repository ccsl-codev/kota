"""The Lean oracle against the Python measures on seeded fixtures.

Runs through ``kota-lean-test`` (it needs the built ``kota-oracle``, path in ``KOTA_ORACLE``,
and the built ``Kota`` library for ``OracleDoa.lean``, which ``lake env lean --run`` runs from
``formal/``); it is not in the default suite.
"""

from __future__ import annotations

import math
import os
import random
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

from kota.adapters.base import NON_FIRMS
from kota.metrics import core, doa, exact

ORACLE = Path(os.environ["KOTA_ORACLE"])
FORMAL = Path(__file__).resolve().parents[1]
DOA_CMD = ["lake", "env", "lean", "--run", "OracleDoa.lean"]
IDS = [f"h{i:02d}" for i in range(12)] + ["firm-a.example.org", "firm-b.example.org"]
FIRM_IDS = IDS + sorted(NON_FIRMS)
REL = 1e-9


def _oracle(mode: str, rows: list[tuple], *args: str) -> list[dict]:
    text = "".join("\t".join(map(str, r)) + "\n" for r in rows)
    cmd = [*DOA_CMD, *args] if mode == "doa" else [str(ORACLE), mode, *args]
    out = subprocess.run(cmd, input=text, capture_output=True, text=True, check=True,
                         cwd=FORMAL).stdout.splitlines()
    head = out[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in out[1:]]


def _q(s: str) -> Fraction | None:
    return None if s == "null" else Fraction(s)


def _close(py, lean: Fraction | None) -> bool:
    if py is None or lean is None:
        return py is None and lean is None
    return abs(float(py) - float(lean)) <= REL * max(1.0, abs(float(lean)))


def _holder_tables(seed: int, n: int) -> list[tuple[str, str, dict[str, int]]]:
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        layer = rnd.choice(["person", "firm"])
        ids = FIRM_IDS if layer == "firm" else IDS
        size = rnd.choice([0, 1, 2, 3, 5, 8, 14])
        big = rnd.choice([1, 3, 10, 1000, 10**7])
        units = {h: rnd.randint(0, big) for h in rnd.sample(ids, min(size, len(ids)))}
        if rnd.random() < 0.2 and units:
            v = rnd.randint(1, big)
            units = {h: v for h in units}
        out.append((f"g{i}", layer, units))
    return out


def _cr_ref(kept: dict[str, int], k: int) -> float | None:
    vals = [v for v in kept.values() if v > 0]
    total = sum(vals)
    return sum(sorted((v / total for v in vals), reverse=True)[:k]) if total else None


TABLES = _holder_tables(7, 400)


def test_holder_measures_equal_the_python_measures():
    rows = [(g, layer, h, u) for g, layer, units in TABLES for h, u in units.items()]
    got = {(r["group"], r["layer"]): r for r in _oracle("holders", rows)}
    for g, layer, units in TABLES:
        if not units:
            assert (g, layer) not in got
            continue
        o = got[(g, layer)]
        ex = NON_FIRMS if layer == "firm" else frozenset()
        s = core.summary({"f": units}, exclude=ex)
        kept = {h: v for h, v in units.items() if h not in ex}
        for c in ("units_all", "units_kept", "holders_all", "holders_kept", "elephant_factor",
                  "major_owners", "minor_owners"):
            assert int(o[c]) == s[c], (g, c)
        assert o["pony_factor"] == (str(s["elephant_factor"]) if layer == "person" else "null")
        for c in ("coverage", "hhi", "effective_holders", "gini", "major_density", "minor_density"):
            assert _close(s[c], _q(o[c])), (g, c, s[c], o[c])
        for k in (1, 4, 10):
            assert _close(_cr_ref(kept, k), _q(o[f"cr{k}"])), (g, k)
        assert _close(_cr_ref(kept, 1), _q(o["top_share"])), g


def test_repeated_holder_rows_are_summed():
    got = _oracle("holders", [("g", "person", "h00", 2), ("g", "person", "h00", 3), ("g", "person", "h01", 5)])
    assert (got[0]["units_kept"], got[0]["holders_kept"], got[0]["hhi"]) == ("10", "2", "1/2")


def _file_tables(seed: int, n: int) -> list[tuple[str, str, dict[str, dict[str, int]]]]:
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        layer = rnd.choice(["person", "firm"])
        ids = FIRM_IDS if layer == "firm" else IDS
        pool = rnd.sample(ids, rnd.choice([3, 6, len(ids)]))
        fh = {}
        for j in range(rnd.choice([1, 2, 3, 5, 9])):
            hs = rnd.sample(pool, rnd.randint(1, min(5, len(pool))))
            fh[f"f{j}.c"] = {h: rnd.choice([0, 1, 1, 2, 3, 20, 100]) for h in hs}
        out.append((f"t{i}", layer, fh))
    return out


def _wide_tables(seed: int, n: int) -> list[tuple[str, str, dict[str, dict[str, int]]]]:
    """Files with many small holders, so that no holder reaches τ and the fallback applies."""
    rnd = random.Random(seed)
    wide = [f"w{i:02d}" for i in range(30)]
    out = []
    for i in range(n):
        fh = {f"f{j}.c": {h: rnd.choice([1, 1, 2]) for h in rnd.sample(wide, rnd.randint(21, 30))}
              for j in range(rnd.choice([1, 2, 4, 7]))}
        out.append((f"w{i}", "person", fh))
    return out


FILES = _file_tables(11, 300) + _wide_tables(13, 60)


@pytest.mark.parametrize("tie", core.TIE_BREAKS)
@pytest.mark.parametrize("fallback", [True, False])
def test_truck_factor_equals_the_python_truck_factor(tie, fallback):
    rows = [(g, layer, f, h, u) for g, layer, fh in FILES for f, hc in fh.items() for h, u in hc.items()]
    args = ["--tie", tie] + ([] if fallback else ["--no-fallback"])
    got = {(r["group"], r["layer"]): r for r in _oracle("files", rows, *args)}
    for g, layer, fh in FILES:
        o = got[(g, layer)]
        ex = NON_FIRMS if layer == "firm" else frozenset()
        tf, removed = core.truck_factor(fh, exclude=ex, fallback_largest=fallback, tie_break=tie)
        files = len(core.file_experts(fh, exclude=ex, fallback_largest=fallback, tie_break=tie))
        assert (int(o["files"]), int(o["truck_factor"])) == (files, tf), g
        assert (o["truck_factor_removed"].split(",") if o["truck_factor_removed"] else []) == removed, g


def test_tf_ratio_equals_the_python_ratio():
    pairs = [(p, f) for p in range(0, 7) for f in range(0, 7)]
    got = _oracle("ratio", [(f"r{p}_{f}", p, f) for p, f in pairs])
    for (p, f), o in zip(pairs, got):
        assert _close(core.tf_ratio(p, f), _q(o["tf_ratio"]))
        r = _q(o["tf_ratio"])
        lg = core.log2_ratio(p, f)
        assert (lg is None) == (not r)
        if lg is not None:
            assert math.isclose(lg, math.log2(r), rel_tol=0, abs_tol=REL)


def _change_tables(seed: int, n: int) -> list[tuple[str, str, dict[str, dict[str, tuple[int, int]]]]]:
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        layer = rnd.choice(["person", "firm"])
        ids = FIRM_IDS if layer == "firm" else IDS
        pool = rnd.sample(ids, rnd.choice([2, 4, len(ids)]))
        big = rnd.choice([3, 50, 1000, 10**6])
        fc = {}
        for j in range(rnd.choice([1, 2, 4, 7])):
            hs = rnd.sample(pool, rnd.randint(1, min(8, len(pool))))
            fc[f"f{j}.c"] = {h: (rnd.randint(0, 1), rnd.choice([0, 1, 2, rnd.randint(0, big)]))
                             for h in hs}
        out.append((f"d{i}", layer, fc))
    return out


def _doa_oracle(tables, *args: str) -> dict:
    rows = [(g, layer, f, h, fa, dl) for g, layer, fc in tables
            for f, c in fc.items() for h, (fa, dl) in c.items()]
    return {(r["group"], r["layer"], r["file"]): set(filter(None, r["authors"].split(",")))
            for r in _oracle("doa", rows, *args)}


def test_doa_authors_equal_the_python_authors():
    tables = _change_tables(11, 300)
    got = _doa_oracle(tables)
    n = 0
    for g, layer, fc in tables:
        ex = NON_FIRMS if layer == "firm" else frozenset()
        want = doa.file_authors(fc, exclude=ex)
        for f, a in want.items():
            assert got[(g, layer, f)] == a, (g, layer, f)
            n += 1
    assert n == len(got)


def test_doa_authors_equal_the_python_authors_for_other_limits():
    tables = _change_tables(12, 150)
    for k, m in [(0.5, 3.0), (0.9381250557873881, 3.293), (0.0, 0.0), (1, 6.0)]:
        kn, kd = exact.ratio(k)
        mn, md = exact.ratio(m)
        got = _doa_oracle(tables, "--k", f"{kn}/{kd}", "--m", f"{mn}/{md}")
        for g, layer, fc in tables:
            ex = NON_FIRMS if layer == "firm" else frozenset()
            for f, a in doa.file_authors(fc, exclude=ex, k=k, m=m).items():
                assert got[(g, layer, f)] == a, (k, m, g, f)


@pytest.mark.parametrize(("changes", "k", "m"), [
    ({"a": (0, 62), "x": (0, 57110691746429)}, 0.75, 3.293),
    ({"a": (0, 55)}, 0.75, 12.313),
    ({"a": (1, 27)}, 0.75, 8.819),
    ({"a": (0, 55)}, 0.75, 12.3130001),
    ({"a": (0, 5), "b": (0, 4)}, 0.9381250557873881, 3.293),
    ({"a": (0, 5), "b": (0, 4)}, 0.9381250557873882, 3.293),
    ({"a": (0, 3)}, 1, 3.293),
    ({"a": (0, 3), "b": (0, 3)}, 1, 3.293),
    ({"a": (0, 3), "b": (0, 3)}, 0.999, 3.293),
    ({"a": (0, 0)}, 0.75, 3.293),
])
def test_doa_authors_at_the_limits(changes, k, m):
    kn, kd = exact.ratio(k)
    mn, md = exact.ratio(m)
    for layer, ex in (("person", frozenset()), ("firm", frozenset({"x"}) & NON_FIRMS)):
        got = _doa_oracle([("g", layer, {"f": changes})], "--k", f"{kn}/{kd}", "--m", f"{mn}/{md}")
        assert got[("g", layer, "f")] == doa.authors(changes, exclude=ex, k=k, m=m)


def test_doa_excludes_the_pseudo_holders_on_the_firm_layer():
    u = sorted(NON_FIRMS)[0]
    fc = {"a.c": {"p1": (1, 1)}, "b.c": {"org-a": (0, 1), u: (1, 99)}}
    assert _doa_oracle([("g", "firm", fc)]) == {("g", "firm", "a.c"): {"p1"}, ("g", "firm", "b.c"): set()}
    assert _doa_oracle([("g", "person", fc)])[("g", "person", "b.c")] == doa.authors(fc["b.c"])


def test_doa_absolute_limit_with_an_excluded_holder():
    u = sorted(NON_FIRMS)[0]
    for dl in (61, 62, 63):
        c = {"a": (0, dl), u: (0, 57110691746429)}
        got = _doa_oracle([("g", "firm", {"f": c})])
        assert got[("g", "firm", "f")] == doa.authors(c, exclude=NON_FIRMS), dl

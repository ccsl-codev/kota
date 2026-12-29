"""Property and metamorphic tests of the measures in ``kota.metrics``.

Properties: the order of holders and files does not change a result; a scale of all units by
k > 0 keeps the share-based measures; a merge of two holders moves a measure only in the
direction that its definition gives; holders with zero units do not change the share-based
measures; empty input gives a defined result.

Also covered: CR1, CR4 and CR10 (the SQL of ``kota.site.build.subsystem_tables``), the top share
of ``kota.stages.patchflow`` (``_conc``), DOA (``kota.metrics.doa``) and the deprecated aliases
``fold_ratio`` and ``gdi``.

Directions that the definitions do not give are not tested: the Gini coefficient under a merge
(the holder count changes too) and the greedy truck factor under a merge. DOA has no scale or
merge property: it is an affine function of FA and DL with a log of AC, so a scale of the changes
moves the normalized DOA of each developer in no fixed direction, and the paper defines no merge
of developers. Its order, zero-change and threshold properties are tested.
"""

from __future__ import annotations

import math
import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import duckdb

from kota.adapters.base import NON_FIRMS
from kota.metrics import core, doa, owners
from kota.site import build as site
from kota.stages import patchflow

SETTINGS = settings(max_examples=120, deadline=None, derandomize=True, database=None)
IDS = [f"h{i:02d}" for i in range(24)]

holder_ids = st.sampled_from(IDS)
units = st.dictionaries(holder_ids, st.integers(1, 10**6), max_size=16)
units_with_zeros = st.dictionaries(holder_ids, st.integers(0, 10**6), max_size=16)
files = st.dictionaries(st.sampled_from([f"f{i}.c" for i in range(12)]),
                        st.dictionaries(holder_ids, st.integers(1, 500), min_size=1, max_size=6),
                        max_size=10)
scales = st.integers(1, 1000)
seeds = st.integers(0, 2**32 - 1)

SHARE_MEASURES = {
    "hhi": core.hhi,
    "effective_holders": core.effective_holders,
    "gini": core.gini,
    "elephant_factor": core.elephant_factor,
    "lorenz_curve": core.lorenz_curve,
    "major_owners": owners.major_owners,
}
SUMMARY_SHARE_KEYS = ("files", "holders", "holders_all", "holders_kept", "coverage", "truck_factor",
                      "truck_factor_removed", "elephant_factor", "hhi", "effective_holders", "gini",
                      "lorenz_x", "lorenz_y", "major_owners", "minor_owners")


def _shuffle(d: dict, seed: int) -> dict:
    items = list(d.items())
    random.Random(seed).shuffle(items)
    return dict(items)


def _shuffle_files(fh: dict, seed: int) -> dict:
    return _shuffle({f: _shuffle(hc, seed + i) for i, (f, hc) in enumerate(fh.items())}, seed)


def _close(a, b):
    if isinstance(a, float) or isinstance(b, float):
        return a == pytest.approx(b, rel=1e-9, abs=1e-12)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_close(a[k], b[k]) for k in a)
    return a == b


def _merge(u: dict, a: str, b: str) -> dict:
    out = {h: v for h, v in u.items() if h != b}
    out[a] = u[a] + u[b]
    return out


def _two(u: dict, data) -> tuple[str, str]:
    hs = sorted(u)
    a = data.draw(st.sampled_from(hs))
    b = data.draw(st.sampled_from([h for h in hs if h != a]))
    return a, b


# ---------- order of holders ----------

@SETTINGS
@given(units, seeds)
def test_order_of_holders_does_not_change_holder_measures(u, seed):
    v = _shuffle(u, seed)
    for name, f in SHARE_MEASURES.items():
        assert _close(f(u), f(v)), name
    assert owners.minor_owners(u) == owners.minor_owners(v)
    assert _close(owners.owner_density(u), owners.owner_density(v))
    assert _close(owners.owner_counts(u), owners.owner_counts(v))


@SETTINGS
@given(files, seeds, st.sampled_from(core.TIE_BREAKS), st.booleans())
def test_order_of_holders_and_files_does_not_change_file_measures(fh, seed, tie, fallback):
    gh = _shuffle_files(fh, seed)
    assert core.holder_units(fh) == core.holder_units(gh)
    assert core.file_experts(fh, fallback_largest=fallback, tie_break=tie) == \
        core.file_experts(gh, fallback_largest=fallback, tie_break=tie)
    assert core.truck_factor(fh, fallback_largest=fallback, tie_break=tie) == \
        core.truck_factor(gh, fallback_largest=fallback, tie_break=tie)
    assert _close(core.summary(fh, fallback_largest=fallback, tie_break=tie),
                  core.summary(gh, fallback_largest=fallback, tie_break=tie))


changes = st.dictionaries(holder_ids, st.tuples(st.integers(0, 1), st.integers(0, 50)),
                          min_size=1, max_size=8)


@SETTINGS
@given(st.dictionaries(st.sampled_from(["a.c", "b.c", "c.c"]), changes, max_size=3), seeds)
def test_order_of_holders_does_not_change_doa_authors(fc, seed):
    gc = {f: _shuffle(c, seed) for f, c in _shuffle(fc, seed).items()}
    assert doa.file_authors(fc) == doa.file_authors(gc)
    fh = {f: {h: dl for h, (_, dl) in c.items() if dl} for f, c in fc.items()}
    fh = {f: hc for f, hc in fh.items() if hc}
    gh = {f: {h: dl for h, (_, dl) in c.items() if dl} for f, c in gc.items()}
    gh = {f: hc for f, hc in gh.items() if hc}
    ex, ey = doa.file_authors(fc), doa.file_authors(gc)
    assert core.truck_factor(fh, experts=ex) == core.truck_factor(gh, experts=ey)


# ---------- scale of units ----------

@SETTINGS
@given(units, scales)
def test_scale_keeps_share_measures(u, k):
    v = {h: c * k for h, c in u.items()}
    for name, f in SHARE_MEASURES.items():
        assert _close(f(u), f(v)), name
    assert owners.minor_owners(u) == owners.minor_owners(v)
    cu, cv = owners.owner_counts(u), owners.owner_counts(v)
    assert (cu["major_owners"], cu["minor_owners"]) == (cv["major_owners"], cv["minor_owners"])
    du, dv = owners.owner_density(u), owners.owner_density(v)
    if du is not None:
        assert _close({kk: x / k for kk, x in du.items()}, dv)


@SETTINGS
@given(files, scales, st.sampled_from(core.TIE_BREAKS), st.booleans())
def test_scale_keeps_file_measures(fh, k, tie, fallback):
    gh = {f: {h: c * k for h, c in hc.items()} for f, hc in fh.items()}
    assert core.file_experts(fh, fallback_largest=fallback, tie_break=tie) == \
        core.file_experts(gh, fallback_largest=fallback, tie_break=tie)
    assert core.truck_factor(fh, fallback_largest=fallback, tie_break=tie) == \
        core.truck_factor(gh, fallback_largest=fallback, tie_break=tie)
    s, t = (core.summary(x, fallback_largest=fallback, tie_break=tie) for x in (fh, gh))
    for key in SUMMARY_SHARE_KEYS:
        assert _close(s[key], t[key]), key
    for key in ("units", "units_all", "units_kept"):
        assert t[key] == k * s[key], key


@SETTINGS
@given(st.integers(0, 200), st.integers(0, 200), st.integers(1, 50))
def test_scale_keeps_tf_ratio_and_log2_ratio(p, f, k):
    assert _close(core.tf_ratio(p, f), core.tf_ratio(k * p, k * f))
    assert _close(core.log2_ratio(p, f), core.log2_ratio(k * p, k * f))
    if p and f:
        assert core.log2_ratio(p, f) == pytest.approx(-core.log2_ratio(f, p))
        assert core.log2_ratio(p, f) == pytest.approx(math.log2(core.tf_ratio(p, f)))


# ---------- merge and split of holders ----------

@SETTINGS
@given(units.filter(lambda u: len(u) >= 2), st.data())
def test_merge_moves_holder_measures_in_the_defined_direction(u, data):
    a, b = _two(u, data)
    m = _merge(u, a, b)
    assert core.hhi(m) > core.hhi(u) or math.isclose(core.hhi(m), core.hhi(u))
    assert core.effective_holders(m) < core.effective_holders(u) or \
        math.isclose(core.effective_holders(m), core.effective_holders(u))
    assert core.elephant_factor(m) <= core.elephant_factor(u)
    assert len(owners.major_owners(m)) <= len(owners.major_owners(u))
    assert len(owners.minor_owners(m)) <= len(owners.minor_owners(u))
    assert len(owners.major_owners(u)) <= len(owners.major_owners(m)) + 1
    assert core.hhi(m) >= core.hhi(u) - 1e-12


@SETTINGS
@given(units.filter(lambda u: len(u) >= 2), st.data())
def test_merge_raises_hhi_by_the_cross_term(u, data):
    a, b = _two(u, data)
    total = sum(u.values())
    assert core.hhi(_merge(u, a, b)) - core.hhi(u) == pytest.approx(
        2 * u[a] * u[b] / total**2, rel=1e-6, abs=1e-12)


@SETTINGS
@given(units.filter(bool), st.data())
def test_split_moves_holder_measures_in_the_defined_direction(u, data):
    a = data.draw(st.sampled_from(sorted(u)))
    if u[a] < 2:
        return
    new = next(h for h in [*IDS, "zz"] if h not in u)
    part = data.draw(st.integers(1, u[a] - 1))
    s = {**u, a: u[a] - part, new: part}
    assert core.hhi(s) <= core.hhi(u) + 1e-12
    assert core.effective_holders(s) >= core.effective_holders(u) - 1e-9
    assert core.elephant_factor(s) >= core.elephant_factor(u)
    assert len(owners.major_owners(s)) >= len(owners.major_owners(u))


@SETTINGS
@given(files, st.data())
def test_merge_keeps_units_and_coverage_and_counts_one_holder_less(fh, data):
    hs = sorted(core.holder_units(fh))
    if len(hs) < 2:
        return
    a = data.draw(st.sampled_from(hs))
    b = data.draw(st.sampled_from([h for h in hs if h != a]))
    gh = {}
    for f, hc in fh.items():
        g = {h: c for h, c in hc.items() if h != b}
        if b in hc:
            g[a] = g.get(a, 0) + hc[b]
        gh[f] = g
    s, t = core.summary(fh), core.summary(gh)
    assert (t["units"], t["units_all"], t["files"]) == (s["units"], s["units_all"], s["files"])
    assert t["coverage"] == s["coverage"]
    assert t["holders"] == s["holders"] - 1
    assert t["hhi"] >= s["hhi"] - 1e-12
    assert t["elephant_factor"] <= s["elephant_factor"]
    sx, tx = (core.summary(x, exclude={a}) for x in (fh, gh))
    assert tx["coverage"] <= sx["coverage"] + 1e-12


# ---------- holders with zero units ----------

@SETTINGS
@given(units, st.lists(holder_ids, max_size=6))
def test_zero_unit_holders_do_not_change_share_measures(u, zeros):
    z = {**{h: 0 for h in zeros}, **u}
    for name, f in SHARE_MEASURES.items():
        assert _close(f(u), f(z)), name
    assert core.holder_units({"f": z}) == core.holder_units({"f": u})


@SETTINGS
@given(files, st.lists(holder_ids, max_size=6), st.sampled_from(core.TIE_BREAKS), st.booleans())
def test_zero_unit_holders_do_not_change_file_measures(fh, zeros, tie, fallback):
    gh = {f: {**{h: 0 for h in zeros}, **hc} for f, hc in fh.items()}
    assert core.file_experts(fh, fallback_largest=fallback, tie_break=tie) == \
        core.file_experts(gh, fallback_largest=fallback, tie_break=tie)
    assert core.truck_factor(fh, fallback_largest=fallback, tie_break=tie) == \
        core.truck_factor(gh, fallback_largest=fallback, tie_break=tie)
    s, t = (core.summary(x, fallback_largest=fallback, tie_break=tie) for x in (fh, gh))
    assert _close(s, t)


@SETTINGS
@given(units_with_zeros)
def test_measure_bounds(u):
    kept = [v for v in u.values() if v > 0]
    n = len(kept)
    h, g = core.hhi(u), core.gini(u)
    x, y = core.lorenz_curve(u)
    assert (x[0], y[0]) == (0.0, 0.0) and x[-1] == 1.0 and y[-1] == pytest.approx(1.0)
    assert all(b >= a for a, b in zip(y, y[1:]))
    assert all(yy <= xx + 1e-12 for xx, yy in zip(x, y))
    if n:
        assert 1 / n - 1e-12 <= h <= 1 + 1e-12
        assert 1 - 1e-9 <= core.effective_holders(u) <= n + 1e-9
        assert -1e-12 <= g <= 1 - 1 / n + 1e-12
        assert 1 <= core.elephant_factor(u) <= n
    else:
        assert (h, g, core.effective_holders(u), core.elephant_factor(u)) == (0.0, 0.0, 0.0, 0)


@SETTINGS
@given(units.filter(bool))
def test_elephant_factor_is_the_fewest_holders_with_half(u):
    vals = sorted(u.values(), reverse=True)
    ef = core.elephant_factor(u)
    total = sum(vals)
    assert sum(vals[:ef]) >= 0.5 * total
    assert ef == 1 or sum(vals[:ef - 1]) < 0.5 * total


@SETTINGS
@given(files, st.sampled_from(core.TIE_BREAKS))
def test_truck_factor_orphans_more_than_half(fh, tie):
    tf, removed = core.truck_factor(fh, tie_break=tie)
    assert tf == len(removed) == len(set(removed))
    experts = core.file_experts(fh, tie_break=tie)
    if not experts:
        assert tf == 0
        return
    orphaned = sum(1 for s in experts.values() if not (s - set(removed)))
    assert orphaned > 0.5 * len(experts)
    shorter = set(removed[:-1])
    assert sum(1 for s in experts.values() if not (s - shorter)) <= 0.5 * len(experts)


# ---------- owner counts: holders with zero units ----------

@SETTINGS
@given(units, st.lists(holder_ids, max_size=6), st.booleans(), st.one_of(st.none(), st.integers(1, 10**7)))
def test_zero_unit_holders_do_not_change_owner_counts(u, zeros, strict, total):
    z = {**{h: 0 for h in zeros}, **u}
    assert owners.major_owners(z, total, strict) == owners.major_owners(u, total, strict)
    assert owners.minor_owners(z, total, strict) == owners.minor_owners(u, total, strict)
    assert owners.owner_density(z, total, strict) == owners.owner_density(u, total, strict)
    assert owners.owner_counts(z, total, strict) == owners.owner_counts(u, total, strict)


def test_owner_counts_of_only_zero_unit_holders_are_empty():
    z = {"h00": 0, "h01": 0}
    assert owners.major_owners(z, total=5) == [] and owners.minor_owners(z, total=5) == []
    assert owners.owner_counts(z, total=5) == {"major_owners": 0, "minor_owners": 0,
                                               "major_density": 0.0, "minor_density": 0.0}


# ---------- CR1, CR4, CR10 (SQL of the site build) ----------

CR_K = (1, 4, 10)
firm_units = st.dictionaries(st.sampled_from(IDS + sorted(NON_FIRMS)), st.integers(1, 10**6), max_size=16)


def _cr_ref(u: dict, k: int) -> float | None:
    total = sum(u.values())
    return sum(sorted((v / total for v in u.values()), reverse=True)[:k]) if total else None


def _cr_sql(person: dict, firm: dict, seed: int = 0) -> dict:
    """CR1, CR4 and CR10 of both layers from ``site.subsystem_tables`` on a one-subsystem table."""
    rows = []
    tp, tf = sum(person.values()), sum(firm.values())
    tk = sum(v for h, v in firm.items() if h not in NON_FIRMS)
    for h, v in person.items():
        rows.append(("person", h, v, v / tp if tp else 0.0, None))
    for h, v in firm.items():
        real = h not in NON_FIRMS
        rows.append(("firm", h, v, v / tf if tf else 0.0, (v / tk if tk else 0.0) if real else None))
    random.Random(seed).shuffle(rows)
    base = ("a", "i", "f", "r", site.KERNEL)
    with duckdb.connect() as con:
        con.execute("CREATE TABLE h (attribution VARCHAR, identity VARCHAR, affiliation VARCHAR, "
                    "subsystem_rule VARCHAR, subsystem VARCHAR, layer VARCHAR, holder VARCHAR, "
                    "units BIGINT, share DOUBLE, share_firm DOUBLE)")
        if rows:
            con.executemany("INSERT INTO h VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [(*base, *r) for r in rows])
        con.execute("CREATE TABLE mdef AS SELECT * FROM (VALUES "
                    + ", ".join(f"('a', 'i', 'f', 'r', '{site.KERNEL}', '{layer}')" for layer in ("person", "firm"))
                    + ") t(attribution, identity, affiliation, subsystem_rule, subsystem, layer)")
        for c in ("files", "units_all", "holders_kept", "units_kept", "truck_factor", "elephant_factor",
                  "major_owners"):
            con.execute(f"ALTER TABLE mdef ADD COLUMN {c} BIGINT DEFAULT 1")
        for c in ("coverage", "hhi", "gini", "effective_holders"):
            con.execute(f"ALTER TABLE mdef ADD COLUMN {c} DOUBLE DEFAULT 0.5")
        _, kernel = site.subsystem_tables(con, {"r": []})
    row = kernel["a|i|f|r"]
    return {(layer, k): row[f"{layer}_cr{k}"] for layer in ("p", "f") for k in CR_K}


def _firm_kept(firm: dict) -> dict:
    return {h: v for h, v in firm.items() if h not in NON_FIRMS}


def _approx_ge(a, b):
    return a >= b - 1e-5 * max(1.0, abs(b))


@SETTINGS
@given(units, firm_units, seeds)
def test_cr_sql_equals_the_definition_and_ignores_row_order(person, firm, seed):
    got = _cr_sql(person, firm, seed)
    assert got == _cr_sql(person, firm, seed + 1)
    for k in CR_K:
        for layer, u in (("p", person), ("f", _firm_kept(firm))):
            want = _cr_ref(u, k)
            assert (got[(layer, k)] is None) == (want is None)
            if want is not None:
                assert got[(layer, k)] == pytest.approx(want, rel=1e-5)


@SETTINGS
@given(units.filter(bool), firm_units)
def test_cr_is_ordered_and_bounded(person, firm):
    got = _cr_sql(person, firm)
    for layer, u in (("p", person), ("f", _firm_kept(firm))):
        if not u:
            continue
        c1, c4, c10 = (got[(layer, k)] for k in CR_K)
        assert c1 == pytest.approx(max(u.values()) / sum(u.values()), rel=1e-5)
        assert 1 / len(u) - 1e-5 <= c1 and c1 <= c4 + 1e-12 <= c10 + 2e-12 and c10 <= 1 + 1e-5
        for k, c in zip(CR_K, (c1, c4, c10)):
            if len(u) <= k:
                assert c == pytest.approx(1.0, rel=1e-5)


@SETTINGS
@given(units, firm_units, scales)
def test_scale_keeps_cr(person, firm, k):
    a = _cr_sql(person, firm)
    b = _cr_sql({h: v * k for h, v in person.items()}, {h: v * k for h, v in firm.items()})
    for key in a:
        assert (a[key] is None) == (b[key] is None)
        if a[key] is not None:
            assert b[key] == pytest.approx(a[key], rel=1e-5)


@SETTINGS
@given(units.filter(lambda u: len(u) >= 2), st.data())
def test_merge_does_not_lower_cr_and_split_does_not_raise_it(u, data):
    a, b = _two(u, data)
    before, merged = _cr_sql(u, {}), _cr_sql(_merge(u, a, b), {})
    for k in CR_K:
        assert _approx_ge(merged[("p", k)], before[("p", k)])
    if u[a] >= 2:
        new = next(h for h in [*IDS, "zz"] if h not in u)
        split = _cr_sql({**u, a: u[a] - 1, new: 1}, {})
        for k in CR_K:
            assert _approx_ge(before[("p", k)], split[("p", k)])


@SETTINGS
@given(units, firm_units, st.lists(holder_ids, max_size=6))
def test_zero_unit_holders_do_not_change_cr(person, firm, zeros):
    a = _cr_sql(person, firm)
    b = _cr_sql({**{h: 0 for h in zeros}, **person}, {**{h: 0 for h in zeros}, **firm})
    for key in a:
        assert (a[key] is None) == (b[key] is None)
        if a[key] is not None:
            assert b[key] == pytest.approx(a[key], rel=1e-5)


def test_cr_of_empty_input_is_null():
    assert all(v is None for v in _cr_sql({}, {}).values())
    only_pseudo = _cr_sql({"h00": 3}, {h: 2 for h in NON_FIRMS})
    assert all(only_pseudo[("f", k)] is None for k in CR_K)
    assert all(only_pseudo[("p", k)] == 1.0 for k in CR_K)


# ---------- top share (patch flow) ----------

def _top_share(u: dict, layer: str = "person"):
    return patchflow._conc(patchflow.Counter(u), layer)["top_share"]


@SETTINGS
@given(units, seeds, st.sampled_from(["person", "firm"]))
def test_top_share_is_cr1_and_ignores_order(u, seed, layer):
    t = _top_share(u, layer)
    assert t == _top_share(_shuffle(u, seed), layer)
    kept = {h: v for h, v in u.items() if h not in patchflow.LAYERS[layer]}
    want = _cr_ref(kept, 1)
    assert (t is None) == (want is None)
    if want is not None:
        assert t == pytest.approx(want, rel=1e-12)
        assert 1 / len(kept) - 1e-12 <= t <= 1


@SETTINGS
@given(units, scales, st.lists(holder_ids, max_size=6))
def test_top_share_keeps_scale_and_ignores_zero_unit_holders(u, k, zeros):
    t = _top_share(u)
    assert _close(t, _top_share({h: v * k for h, v in u.items()}))
    assert _close(t, _top_share({**{h: 0 for h in zeros}, **u}))


@SETTINGS
@given(units.filter(lambda u: len(u) >= 2), st.data())
def test_merge_does_not_lower_top_share(u, data):
    a, b = _two(u, data)
    assert _top_share(_merge(u, a, b)) >= _top_share(u) - 1e-12


def test_top_share_of_empty_input_is_null():
    assert _top_share({}) is None and _top_share({"h00": 0}) is None
    assert _top_share({h: 4 for h in NON_FIRMS}, "firm") is None


# ---------- DOA ----------

@SETTINGS
@given(st.integers(0, 1), st.integers(0, 500), st.integers(0, 500))
def test_doa_follows_its_coefficients(fa, dl, ac):
    assert doa.doa(fa, dl + 1, ac) - doa.doa(fa, dl, ac) == pytest.approx(0.164)
    assert doa.doa(1, dl, ac) - doa.doa(0, dl, ac) == pytest.approx(1.098)
    assert doa.doa(fa, dl, ac + 1) < doa.doa(fa, dl, ac)
    assert doa.doa(0, 0, 0) == pytest.approx(doa.ABSOLUTE_MIN)


@SETTINGS
@given(changes, st.lists(holder_ids, max_size=4))
def test_doa_authors_pass_both_thresholds(c, ex):
    got = doa.authors(c, exclude=ex)
    total = sum(dl for _, dl in c.values())
    scores = {h: doa.doa(fa, dl, total - dl) for h, (fa, dl) in c.items() if h not in ex}
    assert got <= set(scores)
    if scores:
        top = max(scores.values())
        assert got == {h for h, s in scores.items() if s / top > doa.NORMALIZED_MIN and s >= doa.ABSOLUTE_MIN}
        best = {h for h, s in scores.items() if s == top}
        assert best <= got if top >= doa.ABSOLUTE_MIN else not (best & got)


@SETTINGS
@given(changes, st.floats(0.0, 0.99), st.floats(0.0, 0.99), st.floats(0.0, 6.0), st.floats(0.0, 6.0))
def test_higher_doa_thresholds_give_fewer_authors(c, k1, k2, m1, m2):
    k1, k2 = sorted((k1, k2))
    m1, m2 = sorted((m1, m2))
    assert doa.authors(c, k=k2, m=m2) <= doa.authors(c, k=k1, m=m1)


@SETTINGS
@given(changes.filter(lambda c: any(dl for _, dl in c.values())), st.lists(holder_ids, max_size=6))
def test_zero_change_developers_are_no_authors_and_change_nothing(c, zeros):
    z = {**{h: (0, 0) for h in zeros}, **c}
    got = doa.authors(z)
    assert got == doa.authors(c)
    assert not (got & (set(zeros) - set(c)))


@SETTINGS
@given(st.dictionaries(st.sampled_from(["a.c", "b.c", "c.c"]), changes, max_size=3), st.lists(holder_ids, max_size=3))
def test_file_authors_are_the_authors_of_each_file(fc, ex):
    assert doa.file_authors(fc, ex) == {f: doa.authors(c, ex) for f, c in fc.items()}


# ---------- deprecated aliases ----------

@SETTINGS
@given(st.integers(0, 500), st.integers(0, 500))
def test_fold_ratio_and_gdi_equal_the_measures_they_alias(p, f):
    with pytest.deprecated_call():
        assert core.fold_ratio(p, f) == core.tf_ratio(p, f)
    with pytest.deprecated_call():
        assert core.gdi(p, f) == core.log2_ratio(p, f)


# ---------- empty input ----------

def test_empty_input_gives_defined_results():
    assert core.holder_units({}) == {}
    assert core.hhi({}) == 0.0
    assert core.effective_holders({}) == 0.0
    assert core.gini({}) == 0.0
    assert core.elephant_factor({}) == 0
    assert core.lorenz_curve({}) == ([0.0, 1.0], [0.0, 1.0])
    assert core.file_experts({}) == {}
    assert core.truck_factor({}) == (0, [])
    assert core.truck_factor({}, experts={}) == (0, [])
    assert core.tf_ratio(0, 0) is None and core.log2_ratio(0, 0) is None
    assert core.log2_ratio(0, 3) is None
    assert owners.major_owners({}) == [] and owners.minor_owners({}) == []
    assert owners.owner_density({}) is None
    assert owners.owner_counts({}) == {"major_owners": 0, "minor_owners": 0,
                                       "major_density": None, "minor_density": None}
    assert doa.authors({}) == set() and doa.file_authors({}) == {}
    s = core.summary({})
    assert (s["files"], s["units"], s["holders"], s["coverage"], s["truck_factor"],
            s["elephant_factor"], s["hhi"], s["effective_holders"], s["gini"]) == \
        (0, 0, 0, 0.0, 0, 0, 0.0, 0.0, 0.0)


@pytest.mark.parametrize("fh", [{"a.c": {}}, {"a.c": {"h00": 0}}, {"a.c": {"x": 5}}])
def test_files_with_no_kept_unit_give_defined_results(fh):
    s = core.summary(fh, exclude={"x"})
    assert (s["files"], s["units_kept"], s["truck_factor"], s["coverage"]) == (0, 0, 0, 0.0)
    assert core.elephant_factor(core.holder_units(fh, {"x"})) == 0

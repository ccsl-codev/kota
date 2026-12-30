import importlib.util
import random
from collections import Counter
from pathlib import Path

import pytest

from kota.adapters import NON_FIRMS, PRE_GIT_IMPORT
from kota.adapters.identity import pseudonym
from kota.metrics import (
    effective_holders,
    elephant_factor,
    file_experts,
    gini,
    hhi,
    holder_units,
    lorenz_curve,
    summary,
    truck_factor,
)

MSR_CODE = Path.home() / "Projects/ellians-master/2026.2-estudos-pesquisa-sistemas/msr-code"
OLD_METRICS = MSR_CODE / "ctf/metrics.py"
OLD_SIGNALS = MSR_CODE / "vendor/cbsoft-vem2026-corporate-truck-factor/analysis/signals.py"


def _load(name, path):
    if not path.exists():
        pytest.skip(f"old code not found: {path}")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIRM_FILES = {
    "a.c": {"org-a": 10, "unknown": 90},
    "b.c": {"independent": 50, "unknown": 50},
    "c.c": {"org-a": 4, "org-b": 1, "unknown": 1000},
}


def test_empty_input():
    assert file_experts({}) == {}
    assert truck_factor({}) == (0, [])
    assert truck_factor({"a.c": {}}) == (0, [])
    assert elephant_factor({}) == 0
    assert hhi({}) == 0.0
    assert effective_holders({}) == 0.0
    assert gini({}) == 0.0
    assert lorenz_curve({}) == ([0.0, 1.0], [0.0, 1.0])
    s = summary({})
    assert (s["files"], s["units"], s["holders"], s["truck_factor"], s["elephant_factor"]) == (
        0, 0, 0, 0, 0)


def test_one_holder():
    files = {"a.c": {"p1": 10}, "b.c": {"p1": 3}}
    s = summary(files)
    assert s["truck_factor"] == 1
    assert s["truck_factor_removed"] == ["p1"]
    assert s["elephant_factor"] == 1
    assert s["hhi"] == 1.0
    assert s["effective_holders"] == 1.0
    assert s["gini"] == 0.0
    assert (s["lorenz_x"], s["lorenz_y"]) == ([0.0, 1.0], [0.0, 1.0])
    assert (s["files"], s["units"], s["holders"]) == (2, 13, 1)


def test_ties_break_by_holder_id_and_loop_does_not_stop_early():
    files = {"a.c": {"p1": 50, "p2": 50}, "b.c": {"p1": 50, "p2": 50}}
    assert truck_factor(files) == (2, ["p2", "p1"])
    files = {f: {"p1": 1, "p2": 1, "p3": 1} for f in ("a.c", "b.c", "c.c")}
    assert truck_factor(files) == (3, ["p3", "p2", "p1"])


def test_sole_expert_goes_first():
    files = {
        "a.c": {"p1": 100},
        "b.c": {"p1": 100},
        "c.c": {"p2": 100},
        "d.c": {"p2": 50, "p3": 50},
    }
    assert truck_factor(files) == (2, ["p1", "p2"])


def test_threshold_edge():
    assert file_experts({"a.c": {"p1": 95, "p2": 5}}) == {"a.c": {"p1", "p2"}}
    assert file_experts({"a.c": {"p1": 1901, "p2": 100}}) == {"a.c": {"p1"}}
    twenty = {f"p{i}": 1 for i in range(20)}
    assert file_experts({"a.c": twenty}) == {"a.c": set(twenty)}
    assert file_experts({"a.c": {"p1": 90, "p2": 10}}, threshold=0.1) == {"a.c": {"p1", "p2"}}


def test_no_holder_reaches_threshold_falls_back_to_largest():
    holders = {f"p{i:02}": 1 for i in range(25)}
    assert file_experts({"a.c": holders}) == {"a.c": {"p24"}}
    holders["p03"] = 2
    assert file_experts({"a.c": holders}) == {"a.c": {"p03"}}


def test_no_fallback_leaves_file_without_expert():
    holders = {f"p{i:02}": 1 for i in range(25)}
    files = {"a.c": holders, "b.c": {"p00": 100}}
    assert file_experts(files, fallback_largest=False) == {"a.c": set(), "b.c": {"p00"}}
    assert truck_factor(files, fallback_largest=False) == (1, ["p00"])
    assert truck_factor(files, tie_break="id") == (2, ["p24", "p00"])
    assert truck_factor(files) == (1, ["p00"])
    assert truck_factor({"a.c": holders}, fallback_largest=False) == (0, [])
    s = summary(files, fallback_largest=False)
    assert (s["files"], s["truck_factor"], s["truck_factor_removed"]) == (2, 1, ["p00"])


def test_no_fallback_at_majority_tau_changes_the_truck_factor():
    files = {"a.c": {"p1": 4, "p2": 3, "p3": 3}, "b.c": {"p2": 10}, "c.c": {"p3": 10}}
    assert file_experts(files, tau=0.5, fallback_largest=False)["a.c"] == set()
    assert file_experts(files, tau=0.5)["a.c"] == {"p1"}
    off = summary(files, tau=0.5, fallback_largest=False)["truck_factor"]
    on = summary(files, tau=0.5, fallback_largest=True)["truck_factor"]
    assert (off, on) == (1, 2)


def test_summary_coverage_on_firm_layer():
    s = summary(FIRM_FILES, exclude=NON_FIRMS)
    assert (s["units_all"], s["units_kept"]) == (1205, 15)
    assert s["coverage"] == pytest.approx(15 / 1205)
    assert (s["holders_all"], s["holders_kept"]) == (4, 2)
    s = summary({"b.c": FIRM_FILES["b.c"]}, exclude=NON_FIRMS)
    assert (s["units_all"], s["units_kept"], s["coverage"]) == (100, 0, 0.0)
    assert summary({})["coverage"] == 0.0


def test_pre_git_import_is_a_person_but_not_a_firm():
    files = {"a.c": {PRE_GIT_IMPORT: 60, "p1": 40}}
    person = summary(files)
    assert (person["holders"], person["units"]) == (2, 100)
    assert person["truck_factor_removed"] == [PRE_GIT_IMPORT, "p1"]
    firm = summary(files, exclude=NON_FIRMS)
    assert (firm["holders"], firm["units"], firm["coverage"]) == (1, 40, 0.4)
    assert firm["truck_factor_removed"] == ["p1"]


def test_firm_layer_rule():
    assert file_experts(FIRM_FILES, exclude=NON_FIRMS) == {
        "a.c": {"org-a"},
        "c.c": {"org-a", "org-b"},
    }
    assert truck_factor(FIRM_FILES, exclude=NON_FIRMS) == (2, ["org-a", "org-b"])
    assert truck_factor({"b.c": FIRM_FILES["b.c"]}, exclude=NON_FIRMS) == (0, [])
    s = summary(FIRM_FILES, exclude=NON_FIRMS)
    assert (s["files"], s["units"], s["holders"]) == (2, 15, 2)
    assert s["elephant_factor"] == 1
    assert s["hhi"] == pytest.approx(197 / 225)
    assert s["effective_holders"] == pytest.approx(225 / 197)
    assert holder_units(FIRM_FILES, exclude=NON_FIRMS) == Counter({"org-a": 14, "org-b": 1})


def test_elephant_factor():
    assert elephant_factor({"org-a": 50, "org-b": 30, "org-c": 20}) == 1
    assert elephant_factor({"org-a": 49, "org-b": 31, "org-c": 20}) == 2
    assert elephant_factor({"org-a": 25, "org-b": 25, "org-c": 25, "org-d": 25}) == 2
    assert elephant_factor({"org-a": 50, "org-b": 30, "org-c": 20}, share=0.8) == 2
    assert elephant_factor({"unknown": 900, "org-a": 10, "org-b": 10}, exclude=NON_FIRMS) == 1


def test_concentration_values():
    assert hhi({"p1": 1, "p2": 1}) == 0.5
    assert effective_holders({"p1": 1, "p2": 1, "p3": 1, "p4": 1}) == pytest.approx(4)
    assert gini({"p1": 1, "p2": 1}) == 0.0
    assert gini({"p1": 1, "p2": 3}) == pytest.approx(0.25)
    assert gini({"p1": 1, "p2": 3, "p3": 0}) == pytest.approx(0.25)


def test_lorenz_matches_old_code_hard_coded():
    # Expected values from ctf/lorenz.py lorenz_curve (numpy is not a KOTA dependency).
    assert lorenz_curve({"p1": 3, "p2": 1}) == ([0.0, 0.5, 1.0], [0.0, 0.25, 1.0])
    x, y = lorenz_curve({"org-a": 6, "org-b": 2, "org-c": 2, "unknown": 90}, exclude=NON_FIRMS)
    assert x == pytest.approx([0, 1 / 3, 2 / 3, 1])
    assert y == pytest.approx([0, 0.2, 0.4, 1])


def _random_files(rng, firm_layer):
    pool = (["org-a", "org-b", "org-c", "org-d", *sorted(NON_FIRMS)] if firm_layer
            else [f"p{i}" for i in range(8)])
    files = {}
    for i in range(rng.randint(0, 12)):
        holders = rng.sample(pool, rng.randint(1, len(pool)))
        files[f"f{i}.c"] = {h: rng.choice([1, 2, 5, 20, 100]) for h in holders}
    return files


@pytest.mark.parametrize("firm_layer", [False, True])
def test_parity_with_old_ctf_code(firm_layer):
    old = _load("old_ctf_metrics", OLD_METRICS)
    signals = _load("old_signals", OLD_SIGNALS)
    exclude = NON_FIRMS if firm_layer else frozenset()
    rng = random.Random(20261130 + firm_layer)
    for _ in range(300):
        files = _random_files(rng, firm_layer)
        totals = Counter()
        for hc in files.values():
            totals.update(hc)
        for t in (0.05, 0.2):
            assert file_experts(files, t, exclude, tie_break="id") == old.file_experts(files, t, exclude)
            removed = old.greedy_removals(files, totals, t, exclude)
            assert truck_factor(files, t, exclude, tie_break="id") == (len(removed), removed)
        kept = [v for h, v in totals.items() if h not in exclude]
        assert hhi(totals, exclude) == pytest.approx(signals.hhi(kept))
        assert gini(totals, exclude) == pytest.approx(signals.gini(kept))


def test_units_tie_break_prefers_more_units():
    files = {"a.c": {"p1": 50}, "b.c": {"p2": 10}, "c.c": {"p3": 1}, "d.c": {"p4": 1}}
    assert truck_factor(files, tie_break="id") == (3, ["p4", "p3", "p2"])
    assert truck_factor(files) == (3, ["p1", "p2", "p4"])
    assert file_experts({"a.c": {f"p{i:02}": 1 for i in range(25)}, "b.c": {"p07": 3}},
                        fallback_largest=True)["a.c"] == {"p07"}
    with pytest.raises(ValueError):
        truck_factor(files, tie_break="name")


def _rekey(files, secret):
    return {f: {pseudonym(h, secret): c for h, c in hc.items()} for f, hc in files.items()}


def test_units_tie_break_does_not_depend_on_the_pseudonym_key():
    keys = (b"kota-test-key-one", b"kota-test-key-two")
    rng = random.Random(7)
    id_differs = 0
    checked = 0
    while checked < 200:
        files = _random_files(rng, False)
        totals = holder_units(files)
        if len(set(totals.values())) < len(totals):
            continue
        checked += 1
        back = [{pseudonym(h, k): h for h in totals} for k in keys]
        for tb in ("units", "id"):
            runs = []
            for k, b in zip(keys, back):
                m = summary(_rekey(files, k), tie_break=tb)
                m["truck_factor_removed"] = [b[h] for h in m["truck_factor_removed"]]
                runs.append(m)
            if tb == "units":
                assert runs[0] == runs[1]
            else:
                id_differs += runs[0] != runs[1]
    assert id_differs > 0


def test_summary_owners_use_the_kept_units():
    s = summary({"a.c": {"p1": 50, "p2": 30}, "b.c": {"p3": 20}})
    assert s["elephant_factor"] == 1
    assert (s["major_owners"], s["minor_owners"]) == (2, 1)
    assert (s["major_density"], s["minor_density"]) == (2 / 100, 1 / 100)
    f = summary({"a.c": {"unknown": 100, "org-a": 30, "org-b": 10}}, exclude=NON_FIRMS)
    assert (f["major_owners"], f["minor_owners"], f["major_density"]) == (1, 1, 1 / 40)
    e = summary({})
    assert (e["major_owners"], e["minor_owners"], e["major_density"], e["minor_density"]) == (
        0, 0, None, None)


def test_tf_ratio_and_log2_ratio():
    import math

    from kota.metrics.core import log2_ratio, tf_ratio
    assert tf_ratio(654, 15) == pytest.approx(43.6)
    assert log2_ratio(654, 15) == pytest.approx(math.log2(43.6))
    assert log2_ratio(4, 4) == 0.0
    assert log2_ratio(2, 8) == -2.0
    assert tf_ratio(3, 0) is None and log2_ratio(3, 0) is None
    assert tf_ratio(0, 2) == 0.0 and log2_ratio(0, 2) is None


def test_fold_ratio_and_gdi_are_deprecated_aliases():
    from kota.metrics.core import fold_ratio, gdi, log2_ratio, tf_ratio
    for p, f in ((654, 15), (2, 8), (3, 0), (0, 2)):
        with pytest.deprecated_call():
            assert fold_ratio(p, f) == tf_ratio(p, f)
        with pytest.deprecated_call():
            assert gdi(p, f) == log2_ratio(p, f)


def test_tau_is_the_threshold():
    from kota.metrics.core import EXPERT_THRESHOLD, SHARE_RULE
    files = {"a.c": {"p1": 70, "p2": 20, "p3": 10}, "b.c": {"p2": 85, "p3": 15}}
    assert file_experts(files, tau=0.2) == file_experts(files, 0.2) == {"a.c": {"p1", "p2"}, "b.c": {"p2"}}
    assert truck_factor(files, tau=0.2) == truck_factor(files, 0.2)
    assert summary(files, tau=0.3) == summary(files, 0.3)
    s = summary(files)
    assert list(s)[:2] == ["expert_rule", "tau"]
    assert (s["expert_rule"], s["tau"]) == (SHARE_RULE, EXPERT_THRESHOLD)
    assert summary(files, 0.9, tau=0.2)["tau"] == 0.2


def test_experts_replace_the_share_rule():
    files = {"a.c": {"p1": 90, "p2": 10}, "b.c": {"p1": 90, "p2": 10}, "c.c": {"p3": 5}}
    experts = {"a.c": {"p2"}, "b.c": {"p2", "p4"}}
    tf, removed = truck_factor(files, experts=experts)
    assert (tf, removed) == (1, ["p2"])
    s = summary(files, experts=experts, expert_rule="doa-avelino-2016")
    assert (s["expert_rule"], s["tau"], s["files"], s["truck_factor"]) == ("doa-avelino-2016", None, 3, 1)
    assert s["units"] == summary(files)["units"]
    with pytest.raises(ValueError):
        summary(files, experts=experts)


def test_external_experts_drop_excluded_holders_and_unkept_files():
    files = {"a.c": {"org-a": 5, "unknown": 5}, "b.c": {"unknown": 9}}
    experts = {"a.c": {"org-a", "unknown"}, "b.c": {"unknown"}}
    assert truck_factor(files, exclude=NON_FIRMS, experts=experts) == (1, ["org-a"])
    assert summary(files, exclude=NON_FIRMS, experts=experts, expert_rule="x")["files"] == 1


def test_exact_ratio_reads_a_float_as_its_decimal():
    from fractions import Fraction

    from kota.metrics.exact import ratio

    assert ratio(0.05) == (1, 20)
    assert ratio(0.7) == (7, 10)
    assert ratio(0.5) == (1, 2)
    assert ratio(Fraction(1, 3)) == (1, 3)
    assert ratio(3) == (3, 1)
    assert ratio(Fraction(-2, 4)) == (-1, 2)


def _ids(units):
    return {f"h{i:02d}": u for i, u in enumerate(units)}


def test_major_owners_strict_does_not_pass_at_exactly_one_half():
    from kota.metrics.owners import major_owners, owner_counts

    units = _ids([46, 44, 39, 39, 27, 25, 25, 22, 21, 20, 17, 11])
    assert sum(units.values()) == 2 * (46 + 44 + 39 + 39)
    assert len(major_owners(units)) == 5
    assert owner_counts(units)["major_owners"] == 5
    assert owner_counts(units)["minor_owners"] == 7


def test_major_owners_not_strict_stops_at_exactly_one_half():
    from kota.metrics.owners import major_owners

    units = _ids([36, 23, 22, 22, 21, 17, 12, 6, 3])
    assert sum(units.values()) == 2 * (36 + 23 + 22)
    assert len(major_owners(units, strict=False)) == 3
    assert len(major_owners(units)) == 4


def test_major_owners_at_one_half_of_two_equal_holders():
    from kota.metrics.owners import major_owners

    assert major_owners({"a": 1, "b": 1}) == ["a", "b"]
    assert major_owners({"a": 1, "b": 1}, strict=False) == ["a"]
    assert major_owners({"a": 2, "b": 1, "c": 1}) == ["a", "b"]
    assert major_owners({"a": 2, "b": 1, "c": 1}, strict=False) == ["a"]


def test_major_owners_with_a_total_above_the_units():
    from kota.metrics.owners import major_owners

    assert major_owners({"a": 5, "b": 5}, total=20) == ["a", "b"]
    assert major_owners({"a": 5, "b": 5}, total=19) == ["a", "b"]
    assert major_owners({"a": 10, "b": 5}, total=20, strict=False) == ["a"]
    assert major_owners({"a": 10, "b": 5}, total=20) == ["a", "b"]


def test_elephant_factor_compares_exact_integers_above_float_precision():
    assert elephant_factor({"a": 2**53, "b": 2**53, "c": 1}) == 2
    assert elephant_factor({"a": 2**53, "b": 2**53}) == 1


def test_elephant_factor_at_an_exact_share():
    assert elephant_factor({"a": 7, "b": 3}, share=0.7) == 1
    assert elephant_factor({"a": 69, "b": 21}, share=0.7) == 1
    assert elephant_factor({"a": 62, "b": 28}, share=0.7) == 2
    from fractions import Fraction

    assert elephant_factor({"a": 1, "b": 1, "c": 1}, share=Fraction(1, 3)) == 1
    assert elephant_factor({"a": 1, "b": 1, "c": 1}, share=Fraction(2, 3)) == 2


def test_file_experts_at_exactly_tau_and_just_below():
    assert file_experts({"f": {"a": 1, "b": 19}}, tau=0.05)["f"] == {"a", "b"}
    assert file_experts({"f": {"a": 1, "b": 20}}, tau=0.05)["f"] == {"b"}
    assert file_experts({"f": {"a": 3, "b": 7}}, tau=0.3)["f"] == {"a", "b"}


def test_file_experts_just_below_tau_beyond_float_precision():
    k = 2**52
    assert file_experts({"f": {"a": k, "b": 19 * k + 1}}, tau=0.05)["f"] == {"b"}
    assert file_experts({"f": {"a": k, "b": 19 * k}}, tau=0.05)["f"] == {"a", "b"}


def test_truck_factor_orphan_share_is_exact():
    files = {f"f{i:02d}": {f"h{i:02d}": 1} for i in range(90)}
    assert truck_factor(files, orphan_share=0.7)[0] == 64
    assert truck_factor(files, orphan_share=0.5)[0] == 46
    files10 = {f"f{i}": {f"h{i}": 1} for i in range(10)}
    assert truck_factor(files10, orphan_share=0.3)[0] == 4


def test_sign_minus_logs_without_a_logarithm_is_the_sign_of_r():
    from fractions import Fraction

    from kota.metrics.exact import sign_minus_logs

    assert sign_minus_logs(0, []) == 0
    assert sign_minus_logs(Fraction(-5, 7), [(3, 1)]) == -1
    assert sign_minus_logs(Fraction(1, 10**30), [(0, 7), (2, 1)]) == 1


def test_sign_minus_logs_finds_exact_zeros():
    from fractions import Fraction

    from kota.metrics.exact import sign_minus_logs

    assert sign_minus_logs(0, [(Fraction(1, 3), 27), (-1, 3)]) == 0
    assert sign_minus_logs(0, [(4, 8), (-3, 16)]) == 0
    assert sign_minus_logs(0, [(1, 6), (-1, 2), (-1, 3)]) == 0
    assert sign_minus_logs(0, [(1, Fraction(4, 9)), (-2, Fraction(2, 3))]) == 0
    assert sign_minus_logs(0, [(Fraction(3, 4), 16), (-1, 8)]) == 0
    assert sign_minus_logs(0, [(Fraction(10**17 + 1, 10**17), 2), (-1, 2)]) == -1
    assert sign_minus_logs(0, [(1, Fraction(9, 4)), (2, Fraction(2, 3))]) == 0
    assert sign_minus_logs(0, [(1, Fraction(8, 27)), (-3, Fraction(2, 3))]) == 0
    assert sign_minus_logs(0, [(Fraction(1, 3), 27), (-1, 3 + Fraction(1, 10**30))]) == 1
    assert sign_minus_logs(0, [(Fraction(1, 3), 27), (-1, 3 - Fraction(1, 10**30))]) == -1
    assert sign_minus_logs(Fraction(1, 10**40), [(4, 8), (-3, 16)]) == 1
    assert sign_minus_logs(-Fraction(1, 10**40), [(4, 8), (-3, 16)]) == -1


def test_sign_minus_logs_near_one_and_for_large_arguments():
    from fractions import Fraction

    from kota.metrics.exact import sign_minus_logs

    eps = Fraction(1, 10**20)
    assert sign_minus_logs(eps, [(1, 1 + eps)]) == 1
    assert sign_minus_logs(eps - eps**2 / 2, [(1, 1 + eps)]) == -1
    assert sign_minus_logs(0, [(1, 1 + eps)]) == -1
    assert sign_minus_logs(0, [(1, 1 - eps)]) == 1
    ln2 = "0.69314718055994530941723212145817656807550013436025"
    assert sign_minus_logs(Fraction(ln2[:-1]), [(1, 2)]) == -1
    assert sign_minus_logs(Fraction(ln2[:-1]) + Fraction(1, 10**49), [(1, 2)]) == 1
    ln10_100 = Fraction("230.25850929940456840179914546843642076011014886287")
    assert sign_minus_logs(ln10_100, [(1, 10**100)]) == -1
    assert sign_minus_logs(ln10_100 + Fraction(1, 10**47), [(1, 10**100)]) == 1
    assert sign_minus_logs(-ln10_100, [(-1, 10**100)]) == 1
    assert sign_minus_logs(0, [(1, 2**10), (-1, 1025)]) == 1


def test_sign_minus_logs_needs_positive_arguments():
    from kota.metrics.exact import sign_minus_logs

    with pytest.raises(ValueError, match="ln needs x > 0"):
        sign_minus_logs(1, [(1, 0)])
    with pytest.raises(ValueError, match="ln needs x > 0"):
        sign_minus_logs(1, [(1, -2)])
    with pytest.raises(ValueError, match="ln needs x > 0"):
        sign_minus_logs(1, [(0, 0)])


def test_ln_bounds_hold_and_are_tight():
    from decimal import Decimal, localcontext

    from kota.metrics.exact import _ln_int_bounds

    raw = _ln_int_bounds.__wrapped__
    with localcontext() as ctx:
        ctx.prec = 120
        for n in [2, 3, 5, 10, 1000, 2**61 - 1, 2**64, 10**30 + 7]:
            lo, hi = raw(n, 300)
            assert (lo, hi) == _ln_int_bounds(n, 300)
            v = Decimal(n).ln() * Decimal(2) ** 300
            assert lo <= v <= hi and hi - lo <= 2
    assert raw(1, 64) == (0, 0)
    with pytest.raises(ValueError):
        raw(0, 64)


def test_atanh_bounds_hold_and_are_tight():
    from decimal import Decimal, localcontext
    from fractions import Fraction

    from kota.metrics.exact import _atanh_bounds

    assert _atanh_bounds(Fraction(0), 64) == (0, 0)
    with localcontext() as ctx:
        ctx.prec = 80
        for z in [Fraction(1, 3), Fraction(1, 5), Fraction(1, 1000), Fraction(7, 22)]:
            lo, hi = _atanh_bounds(z, 200)
            d = Decimal(z.numerator) / Decimal(z.denominator)
            v = ((1 + d) / (1 - d)).ln() / 2
            assert Decimal(lo.numerator) / lo.denominator <= v <= Decimal(hi.numerator) / hi.denominator
            assert 0 < hi - lo <= Fraction(1, 2**200)


def test_coprime_base_splits_shared_factors():
    from math import gcd, prod

    from kota.metrics.exact import _coprime_base

    vals = [12, 18, 1, 35, 49, 10]
    base = _coprime_base(vals)
    assert sorted(base) == [2, 3, 5, 7]
    assert all(gcd(a, b) == 1 for i, a in enumerate(base) for b in base[i + 1:])
    for v in vals:
        for b in base:
            while v % b == 0:
                v //= b
        assert v == 1
    assert sorted(_coprime_base([6, 10, 15])) == [2, 3, 5]
    assert _coprime_base([1, 1]) == []
    assert prod(_coprime_base([2**5])) == 2**5


# ---- relative position (kota.metrics.position) ----

from fractions import Fraction as _F  # noqa: E402

from kota.metrics.position import Position, exact_values, positions, ranks  # noqa: E402


def test_positions_empty_and_single():
    assert positions([]) == []
    assert positions([None, None]) == [None, None]
    assert positions([7]) == [Position(rank=1, n=1, lower=0, equal=1)]
    assert positions([7])[0].percentile == _F(1, 2)
    assert positions([7])[0].higher == 0


def test_positions_ties_share_a_rank_and_skip_places():
    p = positions([3, 5, 5, 1, None, 5])
    assert [x and x.rank for x in p] == [4, 1, 1, 5, None, 1]
    assert p[0] == Position(rank=4, n=5, lower=1, equal=1)
    assert p[1] == Position(rank=1, n=5, lower=2, equal=3)
    assert p[3] == Position(rank=5, n=5, lower=0, equal=1)
    assert p[1].higher == 0 and p[0].higher == 3
    assert p[1].percentile == _F(2 * 2 + 3, 10)
    assert p[3].percentile == _F(1, 10)
    assert p[0].percentile == _F(3, 10)
    assert ranks([3, 5, 5, 1, None, 5]) == [4, 1, 1, 5, None, 1]


def test_positions_all_equal():
    p = positions([2, 2, 2])
    assert all(x == Position(rank=1, n=3, lower=0, equal=3) for x in p)
    assert p[0].percentile == _F(1, 2)


def test_positions_are_exact_at_the_float_boundary():
    a, b = _F(1, 3), _F(1, 10) + _F(1, 10) + _F(1, 10) + _F(1, 30)
    assert a == b
    assert ranks([a, b, _F(1, 3) + _F(1, 10**30)]) == [2, 2, 1]
    big = 2**60
    assert ranks([big, big + 1, big]) == [2, 1, 2]
    assert ranks([_F(0), 0, _F(-1, 2)]) == [1, 1, 3]


def test_positions_refuse_floats_and_bools():
    with pytest.raises(TypeError, match="^a position needs an int or a Fraction, not float$"):
        positions([0.5, _F(1, 2)])
    with pytest.raises(TypeError, match="not bool$"):
        positions([True, 1])


def test_positions_percentile_bounds_and_order():
    rng = random.Random(5)
    vals = [rng.randint(0, 6) for _ in range(40)]
    p = positions(vals)
    assert all(0 < x.percentile < 1 for x in p)
    for x, v in zip(p, vals):
        assert x.lower == sum(1 for w in vals if w < v)
        assert x.equal == sum(1 for w in vals if w == v)
        assert x.rank == 1 + sum(1 for w in vals if w > v)
        assert x.n == len(vals)


def _sums(units):
    vals = sorted(u for u in units if u > 0)
    desc = vals[::-1]
    return (len(vals), sum(vals), sum(v * v for v in vals), sum(i * v for i, v in enumerate(vals, 1)),
            {k: sum(desc[:k]) for k in (1, 4, 10)})


def test_exact_values_match_the_float_measures():
    rng = random.Random(11)
    for _ in range(30):
        units = {f"h{i}": rng.randint(0, 500) for i in range(rng.randint(1, 15))}
        n, t, s2, w, tops = _sums(units.values())
        ex = exact_values(n, t, s2, w, tops)
        if not t:
            assert ex is None
            continue
        assert float(ex["hhi"]) == pytest.approx(hhi(units), rel=1e-12)
        assert float(ex["eff"]) == pytest.approx(effective_holders(units), rel=1e-12)
        assert float(ex["gini"]) == pytest.approx(gini(units), abs=1e-12)
        kept = sorted((v for v in units.values() if v > 0), reverse=True)
        for k in (1, 4, 10):
            assert ex[f"cr{k}"] == _F(sum(kept[:k]), t)


def test_exact_values_fixed_cases():
    assert exact_values(0, 0, 0, 0, {}) is None
    assert exact_values(2, 0, 0, 0, {}) is None
    assert exact_values(0, 5, 25, 5, {}) is None
    assert exact_values(1, 1, 1, 1, {1: 1}) == {"hhi": 1, "eff": 1, "gini": 0, "cr1": 1}
    one = exact_values(1, 5, 25, 5, {1: 5})
    assert one == {"hhi": 1, "eff": 1, "gini": 0, "cr1": 1}
    two = exact_values(*_sums([1, 3]))
    assert two["hhi"] == _F(10, 16) and two["eff"] == _F(16, 10)
    assert two["gini"] == _F(2 * 7, 2 * 4) - _F(3, 2) == _F(1, 4)
    assert two["cr1"] == _F(3, 4) and two["cr4"] == 1 and two["cr10"] == 1
    eq = exact_values(*_sums([4, 4, 4]))
    assert eq["eff"] == 3 and eq["gini"] == 0 and eq["hhi"] == _F(1, 3)
    assert all(isinstance(v, _F) or isinstance(v, int) for v in eq.values())

from fractions import Fraction

import pytest

from kota.adapters import identity
from kota.adapters.identity import (
    PiloneAlias2026,
    PiloneAlias2026Exact,
    indel_ratio,
    indel_ratio_exact,
    jaro,
    jaro_exact,
    jaro_winkler,
    jaro_winkler_exact,
    pseudonym,
)

KEY = b"kota-test-key-not-secret"


def gate_kinds(limit: int = 80) -> list[tuple[int, int, int, int]]:
    """The (len a, len b, matches, half-transpositions) where the float Jaro and the exact Jaro
    give other results for ``> 7/10``, for both lengths below ``limit``."""
    out = []
    for la in range(1, limit):
        for lb in range(1, limit):
            for m in range(1, min(la, lb) + 1):
                for h in range(m // 2 + 1):
                    exact = 10 * (m * m * lb + m * m * la + (m - h) * la * lb) > 21 * la * lb * m
                    if ((m / la + m / lb + (m - h) / m) / 3 > 0.7) != exact:
                        out.append((la, lb, m, h))
    return out


KINDS = gate_kinds()


def build(la: int, lb: int, m: int, h: int) -> tuple[str, str]:
    """Two strings with ``m`` Jaro matches and ``h`` half-transpositions: the matches are at the
    start of both, the last ``2 h`` of them as swapped neighbours in ``b``, the rest of each
    string is characters that the other string does not have."""
    common = [chr(0x4E00 + i) for i in range(m)]
    swapped = list(common)
    for i in range(m - 2 * h, m, 2):
        swapped[i], swapped[i + 1] = swapped[i + 1], swapped[i]
    a = "".join(common) + "".join(chr(0x3041 + i) for i in range(la - m))
    b = "".join(swapped) + "".join(chr(0xAC00 + i) for i in range(lb - m))
    return a, b


def test_there_are_209_kinds_and_each_has_exact_jaro_7_10():
    assert len(KINDS) == 209
    assert len(set(KINDS)) == 209
    for la, lb, m, h in KINDS:
        assert (Fraction(m, la) + Fraction(m, lb) + Fraction(m - h, m)) / 3 == Fraction(7, 10)


@pytest.mark.parametrize("kind", KINDS, ids=lambda k: "la{}-lb{}-m{}-h{}".format(*k))
def test_each_kind_the_float_adds_the_prefix_and_the_exact_does_not(kind):
    la, lb, m, h = kind
    a, b = build(*kind)
    assert (len(a), len(b)) == (la, lb)
    assert identity._jaro_parts(a, b) == (m, h, la, lb)
    assert jaro_exact(a, b) == Fraction(7, 10)
    assert jaro(a, b) > 0.7
    prefix = identity._prefix(a, b)
    assert prefix == min(4, m - 2 * h)
    assert jaro_winkler_exact(a, b) == Fraction(7, 10)
    assert jaro_winkler(a, b) == jaro(a, b) + prefix * 0.1 * (1 - jaro(a, b))
    if prefix:
        assert jaro_winkler(a, b) > 0.7 + 0.03 * prefix - 1e-9
    assert (jaro_winkler(a, b) > 0.9) is (jaro_winkler_exact(a, b) > Fraction(9, 10)) is False
    fl, ex = identity._alias_tests("ann example", "anne exampel", a, b)
    assert ex == (False, True, False, False, False)
    assert [t for t, f, e in zip(identity.ALIAS_TESTS, fl, ex) if f != e] == ["email_jaro_gt_7_10"]
    assert fl[-1] == ex[-1]


def test_exact_helpers_agree_with_the_floats_away_from_the_limits():
    assert jaro_winkler_exact("martha", "marhta") == Fraction(173, 180)
    assert float(jaro_winkler_exact("martha", "marhta")) == pytest.approx(jaro_winkler("martha", "marhta"))
    assert jaro_exact("", "") == 1 and jaro_exact("abc", "") == 0 and jaro_exact("abc", "xyz") == 0
    assert jaro_winkler_exact("", "") == 1
    assert jaro("abc", "xyz") == 0.0 and jaro("", "") == 1.0 and jaro("", "a") == 0.0
    assert indel_ratio_exact("abcd", "abce") == Fraction(3, 4)
    assert indel_ratio_exact("", "") == 1 and indel_ratio_exact("abc", "") == 0
    for a, b in (("abcdefghij", "abcdefghix"), ("ann example", "ann exampel"), ("bob", "rob")):
        assert float(indel_ratio_exact(a, b)) == pytest.approx(indel_ratio(a, b))


def test_the_ratio_limits_are_exact():
    nine = "abcdefghi"
    assert indel_ratio_exact(nine + "xy", nine) == Fraction(9, 10)
    assert identity._alias_tests(nine + "xy", nine, "p@q.test", "r@s.test")[1] == (True, True, False, False, True)
    assert indel_ratio_exact("abcdefghij", "abcdefgxyz") == Fraction(7, 10)
    assert identity._alias_tests("abcdefghij", "abcdefgxyz", "p@q.test", "p@q.test")[1] == (False, True, True, True, True)
    assert identity._alias_tests("abcdefghij", "abcdefgxyz", "p@q.test", "r@s.test")[1] == (False, True, True, False, False)
    assert identity._alias_tests("abcdefghij", "abcdefxyzw", "p@q.test", "p@q.test")[1] == (False,) * 5
    for args in ((nine + "xy", nine, "p@q.test", "r@s.test"), ("abcdefghij", "abcdefgxyz", "p@q.test", "p@q.test"),
                 ("abcdefghij", "abcdefgxyz", "p@q.test", "r@s.test"), ("abcdefghij", "abcdefxyzw", "p@q.test", "p@q.test")):
        fl, ex = identity._alias_tests(*args)
        assert fl == ex
        assert fl[-1] == (indel_ratio(*args[:2]) >= 0.9
                          or (indel_ratio(*args[:2]) >= 0.7 and jaro_winkler(*args[2:]) > 0.9))


def test_the_float_tests_are_the_float_identity_tests():
    import random

    rng = random.Random(7)
    for _ in range(3000):
        words = ["".join(rng.choice("abcde") for _ in range(rng.randint(0, 9))) for _ in range(4)]
        fl, _ = identity._alias_tests(*words)
        ratio = indel_ratio(words[0], words[1])
        assert fl[:2] == (ratio >= 0.9, ratio >= 0.7)
        if 0.7 <= ratio < 0.9:
            assert fl[2:4] == (jaro(words[2], words[3]) > 0.7, jaro_winkler(words[2], words[3]) > 0.9)
        assert fl[-1] == (ratio >= 0.9 or (ratio >= 0.7 and jaro_winkler(words[2], words[3]) > 0.9))


def rows_for(kind):
    a, b = build(*kind)
    return [("a.c", "Ann Example", a, 2), ("b.c", "Anne Exampel", b, 1)], a, b


def test_both_identities_give_the_same_persons_on_a_gate_kind_and_the_exact_lists_the_pair():
    kind = next(k for k in KINDS if min(4, k[2] - 2 * k[3]) > 0)
    rows, a, b = rows_for(kind)
    fl, ex = PiloneAlias2026(rows, KEY), PiloneAlias2026Exact(rows, KEY)
    assert fl.name == "pilone-alias-2026" and ex.name == "pilone-alias-2026-exact"
    assert ex.settings()["adapter"] == "pilone-alias-2026-exact"
    assert fl.canonicals() == ex.canonicals() == 2
    for name, mail in (("Ann Example", a), ("Anne Exampel", b)):
        assert fl.person(name, mail) == ex.person(name, mail)
    assert ex.differences == [{
        "person": pseudonym(f"anne exampel <{b}>", KEY), "canonical": pseudonym(f"ann example <{a}>", KEY),
        "tests": "email_jaro_gt_7_10", "merge_float": False, "merge_exact": False}]
    assert not hasattr(fl, "differences")


def test_no_difference_is_listed_when_the_tests_agree():
    rows = [("a.c", "Ann Example", "ann@one.test", 2), ("b.c", "Ann Exampel", "ann@one.tset", 1),
            ("c.c", "Bob Sample", "bob@two.test", 1)]
    ex = PiloneAlias2026Exact(rows, KEY)
    assert ex.differences == []
    assert ex.canonicals() == PiloneAlias2026(rows, KEY).canonicals() == 2


def test_the_exact_identity_follows_the_exact_merge(monkeypatch):
    rows = [("a.c", "Ann Example", "ann@one.test", 2), ("b.c", "Ann Exampel", "zzz@two.test", 1)]
    assert PiloneAlias2026Exact(rows, KEY).canonicals() == 1
    real = identity._alias_tests
    assert real("ann exampel", "ann example", "zzz@two.test", "ann@one.test")[0][-1] is True
    monkeypatch.setattr(identity, "_alias_tests", lambda *a: (real(*a)[0], (False,) * 5))
    ex = PiloneAlias2026Exact(rows, KEY)
    assert ex.canonicals() == 2
    assert ex.person("Ann Example", "ann@one.test") != ex.person("Ann Exampel", "zzz@two.test")
    assert ex.differences == [{
        "person": pseudonym("ann exampel <zzz@two.test>", KEY), "canonical": pseudonym("ann example <ann@one.test>", KEY),
        "tests": "name_ratio_ge_9_10,name_ratio_ge_7_10,merge", "merge_float": True, "merge_exact": False}]
    assert PiloneAlias2026(rows, KEY).canonicals() == 1


def test_agrees_with_the_float_identity_on_invented_identities():
    import random

    rng = random.Random(3)
    syll = ["an", "bo", "ki", "lu", "ma", "ne", "ro", "si", "ta", "vi", "x", ""]
    for trial in range(10):
        rows = []
        for f in range(150):
            first = "".join(rng.choice(syll) for _ in range(rng.randint(0, 3)))
            last = "".join(rng.choice(syll) for _ in range(rng.randint(0, 3)))
            name = (first + " " + last).strip() if rng.random() > 0.05 else ""
            mail = (first or "q") + rng.choice(["", ".", "_"]) + last + "@" + rng.choice(["a.test", "b.test"])
            rows.append((f"d{rng.randint(0, 40)}/f.c", name, mail, rng.randint(1, 4)))
        fl, ex = PiloneAlias2026(rows, KEY), PiloneAlias2026Exact(rows, KEY)
        assert [d for d in ex.differences if d["merge_float"] != d["merge_exact"]] == [], trial
        assert ex.canonicals() == fl.canonicals(), trial
        for _, name, mail, _ in rows:
            assert ex.person(name, mail) == fl.person(name, mail), trial

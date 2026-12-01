import math

import pytest

from kota.adapters.base import NON_FIRMS, UNKNOWN
from kota.metrics.doa import ABSOLUTE_MIN, DOA_RULE, NORMALIZED_MIN, authors, doa, file_authors


def test_constants_follow_avelino_2016():
    assert DOA_RULE == "doa-avelino-2016"
    assert (NORMALIZED_MIN, ABSOLUTE_MIN) == (0.75, 3.293)


def test_formula():
    assert doa(0, 0, 0) == pytest.approx(3.293)
    assert doa(1, 3, 7) == pytest.approx(3.293 + 1.098 + 0.164 * 3 - 0.321 * math.log(8))


def test_creator_and_heavy_changer_are_both_authors():
    # creator: 3.293 + 1.098 + 0.164 - 0.321 ln 6 = 3.980; b: 3.293 + 0.82 - 0.321 ln 2 = 3.890
    assert authors({"a": (1, 1), "b": (0, 5)}) == {"a", "b"}


def test_normalized_bound():
    # a: 3.293 + 1.098 + 0.164 * 30 - 0.321 ln 3 = 8.96; b: 3.293 + 0.164 * 2 - 0.321 ln 31 = 2.52
    assert authors({"a": (1, 30), "b": (0, 2)}) == {"a"}


def test_absolute_bound_and_excluded_changes_count_in_ac():
    # org-a is the only firm: normalized 1, but 3.293 + 0.164 - 0.321 ln 100 = 1.98 < 3.293
    assert authors({"org-a": (0, 1), UNKNOWN: (1, 99)}, exclude=NON_FIRMS) == set()
    assert authors({"org-a": (0, 1), UNKNOWN: (1, 99)}) == {UNKNOWN}


def test_excluded_holders_are_never_authors_nor_the_maximum():
    # org-a: 3.293 + 0.656 - 0.321 ln 7 = 3.324; unknown: 4.858, so org-a is 0.68 of the maximum
    changes = {"org-a": (0, 4), UNKNOWN: (1, 6)}
    assert authors(changes, exclude=NON_FIRMS) == {"org-a"}
    assert authors(changes) == {UNKNOWN}


def test_file_authors_keeps_files_without_authors():
    out = file_authors({"a.c": {"p1": (1, 1)}, "b.c": {"org-a": (0, 1), UNKNOWN: (1, 99)}},
                       exclude=NON_FIRMS)
    assert out == {"a.c": {"p1"}, "b.c": set()}

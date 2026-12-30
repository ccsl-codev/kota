"""Relative position of a value among the values of a population, with exact comparisons.

A population is the values of one measure for all subsystems of one subsystem rule, at one
release, attribution, identity, affiliation and layer. A value is an int or a ``Fraction``.
``None`` means that the subsystem has no value; it is not in the population. A float is not
accepted, so no float comparison decides an order or a tie.

- ``rank``: 1 + the number of values that are strictly higher. Rank 1 holds the highest value.
  Equal values share one rank, and the next rank skips the shared places (1, 2, 2, 4).
- ``lower``, ``equal``: the number of values that are strictly lower and the number that are
  equal (the value itself included).
- ``percentile``: ``(lower + equal / 2) / n``, a ``Fraction`` from 0 to 1. Each tie counts one
  half below and one half above the value.

The exact values of the share measures come from integer sums of the holder units
(``exact_values``), never from the stored floats.
"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from numbers import Rational


@dataclass(frozen=True)
class Position:
    rank: int
    n: int
    lower: int
    equal: int

    @property
    def higher(self) -> int:
        return self.rank - 1

    @property
    def percentile(self) -> Fraction:
        return Fraction(2 * self.lower + self.equal, 2 * self.n)


def _exact(v: object) -> Rational:
    if isinstance(v, bool) or not isinstance(v, Rational):
        raise TypeError(f"a position needs an int or a Fraction, not {type(v).__name__}")
    return v


def positions(values: Sequence[Rational | None]) -> list[Position | None]:
    """The position of each value among the values that are not ``None``."""
    present = sorted(_exact(v) for v in values if v is not None)
    n = len(present)
    out: list[Position | None] = []
    for v in values:
        if v is None:
            out.append(None)
            continue
        lower = bisect.bisect_left(present, v)
        upper = bisect.bisect_right(present, v)
        out.append(Position(rank=n - upper + 1, n=n, lower=lower, equal=upper - lower))
    return out


def ranks(values: Sequence[Rational | None]) -> list[int | None]:
    """Only the rank of each value (``None`` for no value)."""
    return [None if p is None else p.rank for p in positions(values)]


def exact_values(n: int, total: int, sum_sq: int, weighted: int,
                 tops: dict[int, int]) -> dict[str, Fraction] | None:
    """HHI, effective holders, Gini and the CR-k shares of one subsystem at one layer, exact.

    ``n`` is the number of holders with at least 1 unit, ``total`` their units, ``sum_sq`` the
    sum of the squared units, ``weighted`` the sum of ``i * units`` with the holders in
    ascending order of units (``i`` from 1), and ``tops[k]`` the units of the ``k`` largest
    holders. ``None`` when there is no holder. The formulas are those of
    ``kota.metrics.core``: HHI = ``sum_sq / total^2``, effective holders = 1 / HHI, Gini =
    ``2 weighted / (n total) - (n + 1) / n``, CR-k = ``tops[k] / total``.
    """
    if n <= 0 or total <= 0:
        return None
    hhi = Fraction(sum_sq, total * total)
    out = {"hhi": hhi, "eff": 1 / hhi,
           "gini": Fraction(2 * weighted, n * total) - Fraction(n + 1, n)}
    for k, v in sorted(tops.items()):
        out[f"cr{k}"] = Fraction(v, total)
    return out

"""Exact limits for the measures: a share or a limit as a ratio of two integers.

A measure compares an integer count or sum with ``limit * total`` as ``count * d`` against
``n * total``, where ``n / d`` is the limit. No float sum or float share takes part.
A limit on a score with a logarithm (DOA) is the sign of a rational minus rational multiples of
logarithms of rationals (``sign_minus_logs``).
"""

from __future__ import annotations

import functools
import math
from collections.abc import Iterable
from fractions import Fraction
from numbers import Rational


def ratio(limit: float | Rational) -> tuple[int, int]:
    """``(n, d)`` with ``n / d`` equal to ``limit``, ``d`` > 0.

    An int or a Fraction is taken as it is. A float is taken as its shortest decimal
    (``repr``), so 0.05 is 1/20 and 0.7 is 7/10, not the binary value of the float.
    """
    if isinstance(limit, Rational):
        f = Fraction(limit)
    else:
        f = Fraction(repr(float(limit)))
    return f.numerator, f.denominator


def _atanh_bounds(z: Fraction, bits: int) -> tuple[Fraction, Fraction]:
    """``lo <= atanh(z) <= hi`` for 0 <= z <= 1/3, with ``hi - lo`` <= 2^-bits.

    atanh(z) = sum of z^(2j+1) / (2j+1) for j >= 0. All terms are >= 0. The rest after the
    term j is at most z^(2j+3) / ((2j+3) (1 - z^2)), because 1 / (2i+1) <= 1 / (2j+3) for each
    later term and the powers form a geometric series of ratio z^2.
    """
    if z == 0:
        return Fraction(0), Fraction(0)
    z2, p, s, j = z * z, z, Fraction(0), 0
    eps = Fraction(1, 1 << bits)
    while True:
        s += p / (2 * j + 1)
        p *= z2
        rest = p / ((2 * j + 3) * (1 - z2))
        if rest <= eps:
            return s, s + rest
        j += 1


@functools.lru_cache(maxsize=1 << 16)
def _ln_int_bounds(n: int, bits: int) -> tuple[int, int]:
    """Integers ``lo``, ``hi`` with ``lo <= ln(n) * 2^bits <= hi`` and ``hi - lo`` <= 2, for an
    integer n >= 1.

    n = 2^e * y with 1 <= y < 2, so ln(n) = e ln(2) + ln(y), ln(y) = 2 atanh((y-1)/(y+1)) with
    (y-1)/(y+1) < 1/3, and ln(2) = 2 atanh(1/3).
    """
    if n < 1:
        raise ValueError(f"ln needs an integer >= 1: {n}")
    if n == 1:
        return 0, 0
    e = n.bit_length() - 1
    b = bits + e.bit_length() + 2
    l2lo, l2hi = _atanh_bounds(Fraction(1, 3), b)
    ylo, yhi = _atanh_bounds(Fraction(n - (1 << e), n + (1 << e)), b)
    q = 1 << bits
    return math.floor(2 * (e * l2lo + ylo) * q), math.ceil(2 * (e * l2hi + yhi) * q)


def _ln_bounds(x: Fraction, bits: int) -> tuple[int, int]:
    """Integers ``lo``, ``hi`` with ``lo <= ln(x) * 2^bits <= hi`` for a rational x > 0."""
    nlo, nhi = _ln_int_bounds(x.numerator, bits)
    dlo, dhi = _ln_int_bounds(x.denominator, bits)
    return nlo - dhi, nhi - dlo


def _coprime_base(values: Iterable[int]) -> list[int]:
    """Pairwise coprime integers > 1 such that each value is a product of their powers."""
    base = [v for v in values if v > 1]
    i = 0
    while i < len(base):
        j = i + 1
        while j < len(base):
            g = math.gcd(base[i], base[j])
            if g > 1:
                a, b = base[i] // g, base[j] // g
                base[i] = g
                del base[j]
                base.extend(v for v in (a, b) if v > 1)
                j = i + 1
            else:
                j += 1
        i += 1
    return base


def _log_sum_is_zero(terms: list[tuple[Fraction, Fraction]]) -> bool:
    """True if the sum of c * ln(x) over ``terms`` is exactly 0.

    With the common denominator D of the c, the sum is 0 if and only if the product of
    x^(c D) is 1. Over a coprime base of all numerators and denominators, the product is 1 if
    and only if the exponent sum of each base element is 0. No large power is computed.
    """
    dd = math.lcm(*(c.denominator for c, _ in terms))
    parts = [(int(c * dd), x) for c, x in terms]
    base = _coprime_base(v for _, x in parts for v in (x.numerator, x.denominator))
    for b in base:
        total = 0
        for k, x in parts:
            for v, sign in ((x.numerator, 1), (x.denominator, -1)):
                while v % b == 0:
                    v //= b
                    total += sign * k
        if total:
            return False
    return True


def sign_minus_logs(r: Rational, terms: Iterable[tuple[Rational, Rational]]) -> int:
    """The exact sign (-1, 0 or 1) of ``r - sum(c * ln(x) for c, x in terms)``.

    r and each c are rationals, each x is a rational > 0. The value is 0 only if the sum of the
    logarithms is 0 and r is 0: if the product P of x^(c D) is not 1, ln(P) / D is not
    rational (Hermite-Lindemann: e^a is transcendental for each algebraic a != 0), so it
    differs from r. ``_log_sum_is_zero`` decides that case on integers. Otherwise r and the c
    are scaled to integers, and the scaled value times 2^bits lies between two integers from
    the bounds on each logarithm (``_ln_bounds``). bits doubles until both have the same sign.
    """
    ts = list(terms)
    if any(x <= 0 for _, x in ts):
        raise ValueError("ln needs x > 0")
    ts = [(c, x) for c, x in ts if c and x != 1]
    if not ts:
        return (r > 0) - (r < 0)
    if type(r) is not int or any(type(c) is not int or type(x) is not int for c, x in ts):
        r = Fraction(r)
        ts = [(Fraction(c), Fraction(x)) for c, x in ts]
        d = math.lcm(r.denominator, *(c.denominator for c, _ in ts))
        r = r.numerator * (d // r.denominator)
        ts = [(c.numerator * (d // c.denominator), x) for c, x in ts]
        ln = _ln_bounds
    else:
        ln = _ln_int_bounds
    zero_checked = False
    bits = 64
    while True:
        lo = hi = r << bits
        for c, x in ts:
            llo, lhi = ln(x, bits)
            if c > 0:
                lo -= c * lhi
                hi -= c * llo
            else:
                lo -= c * llo
                hi -= c * lhi
        if lo > 0:
            return 1
        if hi < 0:
            return -1
        if not zero_checked:
            if r == 0 and _log_sum_is_zero([(Fraction(c), Fraction(x)) for c, x in ts]):
                return 0
            zero_checked = True
        bits *= 2

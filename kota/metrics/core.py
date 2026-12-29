"""Ownership concentration metrics for one subsystem at one layer.

A holder is a person id (person layer) or an organization id (firm layer). For the firm
layer pass ``exclude=NON_FIRMS``: excluded holders are dropped before every computation.

Ported from msr-code ``ctf/metrics.py`` and ``ctf/lorenz.py``; ties break by holder id.

Expert rules: ``share`` (the default) makes a holder an expert of a file when it holds >= τ of
the file's kept units; τ is the ``tau`` argument, with ``threshold`` as its older name. Another
rule (``kota.metrics.doa``) passes its experts per file as ``experts``.

Every limit (τ, ``orphan_share``, ``share``) is an exact ratio (``kota.metrics.exact``): the
tests compare integer units and counts, never a float share.
"""

from __future__ import annotations

import math
import warnings
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping

from kota.metrics.exact import ratio
from kota.metrics.owners import owner_counts

FileHolders = Mapping[str, Mapping[str, int]]

EXPERT_THRESHOLD = 0.05
SHARE_RULE = "share"
ORPHAN_SHARE = 0.5
ELEPHANT_SHARE = 0.5
TIE_BREAKS = ("units", "id")


def holder_units(file_holders: FileHolders, exclude: Iterable[str] = frozenset()) -> Counter:
    """Total units of each holder over all files, without the excluded holders."""
    exclude = frozenset(exclude)
    totals: Counter = Counter()
    for hc in file_holders.values():
        for h, c in hc.items():
            if h not in exclude:
                totals[h] += c
    return totals


def _tau(threshold: float, tau: float | None) -> float:
    return threshold if tau is None else tau


def _kept_files(file_holders: FileHolders, exclude: frozenset) -> list[str]:
    return [f for f, hc in file_holders.items() if sum(c for h, c in hc.items() if h not in exclude)]


def _tie_key(file_holders: FileHolders, exclude: frozenset, tie_break: str) -> Callable[[str], tuple]:
    """``units``: more total units over all files wins, then the id. ``id``: the id only."""
    if tie_break == "id":
        return lambda h: (h,)
    if tie_break == "units":
        totals = holder_units(file_holders, exclude)
        return lambda h: (totals[h], h)
    raise ValueError(f"tie_break must be one of {TIE_BREAKS}, not {tie_break!r}")


def file_experts(
    file_holders: FileHolders,
    threshold: float = EXPERT_THRESHOLD,
    exclude: Iterable[str] = frozenset(),
    fallback_largest: bool = True,
    tie_break: str = "units",
    *,
    tau: float | None = None,
) -> dict[str, set[str]]:
    """Experts of each file: holders with >= τ of the file's non-excluded units.

    ``tau`` is τ; ``threshold`` is the same value under its older name, used when ``tau`` is None.

    A file with no non-excluded unit is left out. When nobody reaches the threshold, the
    largest holder is the expert if ``fallback_largest``; otherwise the file has no expert.
    A tie for the largest holder breaks by ``tie_break``.
    """
    n, d = ratio(_tau(threshold, tau))
    exclude = frozenset(exclude)
    tie = _tie_key(file_holders, exclude, tie_break)
    experts = {}
    for f, hc in file_holders.items():
        hc = {h: c for h, c in hc.items() if h not in exclude}
        total = sum(hc.values())
        if not total:
            continue
        e = {h for h, c in hc.items() if c * d >= n * total}
        if not e and fallback_largest:
            e = {max(sorted(hc), key=lambda h: (hc[h], *tie(h)))}
        experts[f] = e
    return experts


def truck_factor(
    file_holders: FileHolders,
    threshold: float = EXPERT_THRESHOLD,
    exclude: Iterable[str] = frozenset(),
    orphan_share: float = ORPHAN_SHARE,
    fallback_largest: bool = True,
    tie_break: str = "units",
    *,
    tau: float | None = None,
    experts: Mapping[str, Iterable[str]] | None = None,
) -> tuple[int, list[str]]:
    """Greedy file truck factor and the removed holders, in removal order.

    Each step removes the holder who is the sole expert of the most files; when nobody is a
    sole expert, the holder who is an expert of the most files that still have an expert.
    The loop stops once more than ``orphan_share`` of the files have no expert. Files with
    no expert from the start (only when not ``fallback_largest``) count as orphaned.
    Ties break by ``tie_break``: ``units`` (the default) prefers the holder with more units
    over all the files, then the id, so the result does not depend on the pseudonym key;
    ``id`` is the rule of the old ctf code.

    ``experts`` replaces the share rule: the experts of each file with kept units, without the
    excluded holders; a file it leaves out has no expert. ``fallback_largest`` and τ do not apply.
    """
    exclude = frozenset(exclude)
    tie = _tie_key(file_holders, exclude, tie_break)
    if experts is None:
        experts = file_experts(file_holders, threshold, exclude, fallback_largest, tie_break, tau=tau)
    else:
        experts = {f: set(experts.get(f, ())) - exclude for f in _kept_files(file_holders, exclude)}
    n_files = len(experts)
    if n_files == 0:
        return 0, []
    alive = {f: set(s) for f, s in experts.items()}
    holder_files: dict[str, set[str]] = defaultdict(set)
    sole: dict[str, set[str]] = defaultdict(set)
    for f, s in alive.items():
        for h in s:
            holder_files[h].add(f)
        if len(s) == 1:
            sole[next(iter(s))].add(f)
    candidates = ({h for hc in file_holders.values() for h in hc} | set(holder_files)) - exclude
    orphaned = {f for f, s in alive.items() if not s}
    removed: list[str] = []
    on, od = ratio(orphan_share)
    while candidates and len(orphaned) * od <= on * n_files:
        best = max(sorted(candidates), key=lambda h: (len(sole.get(h) or ()), *tie(h)))
        if not sole.get(best):
            best = max(sorted(candidates), key=lambda h: (
                sum(1 for f in holder_files.get(h) or () if f not in orphaned), *tie(h)))
        removed.append(best)
        candidates.discard(best)
        orphaned.update(sole.pop(best, ()))
        for f in holder_files.pop(best, ()):
            s = alive[f]
            s.discard(best)
            if f in orphaned:
                continue
            if len(s) == 1:
                sole[next(iter(s))].add(f)
            elif not s:
                orphaned.add(f)
    return len(removed), removed


def _kept(holders: Mapping[str, int], exclude: Iterable[str]) -> list[int]:
    exclude = frozenset(exclude)
    return [v for h, v in holders.items() if h not in exclude and v > 0]


def elephant_factor(
    holders: Mapping[str, int],
    share: float = ELEPHANT_SHARE,
    exclude: Iterable[str] = frozenset(),
) -> int:
    """The fewest holders whose units together reach >= ``share`` of all units."""
    vals = sorted(_kept(holders, exclude), reverse=True)
    total = sum(vals)
    if not total:
        return 0
    sn, sd = ratio(share)
    cum = 0
    for n, v in enumerate(vals, 1):
        cum += v
        if cum * sd >= sn * total:
            return n
    return len(vals)


def hhi(holders: Mapping[str, int], exclude: Iterable[str] = frozenset()) -> float:
    """Herfindahl-Hirschman index: the sum of squared unit shares (0 when empty)."""
    vals = _kept(holders, exclude)
    total = sum(vals)
    return sum((v / total) ** 2 for v in vals) if total else 0.0


def effective_holders(holders: Mapping[str, int], exclude: Iterable[str] = frozenset()) -> float:
    """1 / HHI (0 when empty)."""
    h = hhi(holders, exclude)
    return 1 / h if h else 0.0


def gini(holders: Mapping[str, int], exclude: Iterable[str] = frozenset()) -> float:
    """Gini coefficient of the holders' units (0 when empty or one holder)."""
    vals = sorted(_kept(holders, exclude))
    n, total = len(vals), sum(vals)
    if not n:
        return 0.0
    return 2 * sum(i * v for i, v in enumerate(vals, 1)) / (n * total) - (n + 1) / n


def lorenz_curve(
    holders: Mapping[str, int], exclude: Iterable[str] = frozenset()
) -> tuple[list[float], list[float]]:
    """Lorenz curve (x, y), holders ascending by units, from (0, 0) to (1, 1)."""
    vals = sorted(_kept(holders, exclude))
    n, total = len(vals), sum(vals)
    if not n:
        return [0.0, 1.0], [0.0, 1.0]
    x, y, cum = [0.0], [0.0], 0
    for i, v in enumerate(vals, 1):
        cum += v
        x.append(i / n)
        y.append(cum / total)
    return x, y


def tf_ratio(person_tf: int, firm_tf: int) -> float | None:
    """The ratio person-TF / firm-TF; None when firm-TF is 0.

    A subsystem is reversed when firm-TF is above person-TF, that is when the ratio is below 1.
    """
    return person_tf / firm_tf if firm_tf else None


def log2_ratio(person_tf: int, firm_tf: int) -> float | None:
    """log2(person-TF / firm-TF); None when the ratio is None or 0. Negative when reversed."""
    r = tf_ratio(person_tf, firm_tf)
    return math.log2(r) if r else None


def fold_ratio(person_tf: int, firm_tf: int) -> float | None:
    """Deprecated alias of ``tf_ratio``; to be removed in the next version."""
    warnings.warn("fold_ratio() is deprecated; use tf_ratio()", DeprecationWarning, stacklevel=2)
    return tf_ratio(person_tf, firm_tf)


def gdi(person_tf: int, firm_tf: int) -> float | None:
    """Deprecated alias of ``log2_ratio``; to be removed in the next version."""
    warnings.warn("gdi() is deprecated; use log2_ratio()", DeprecationWarning, stacklevel=2)
    return log2_ratio(person_tf, firm_tf)


def summary(
    file_holders: FileHolders,
    threshold: float = EXPERT_THRESHOLD,
    orphan_share: float = ORPHAN_SHARE,
    elephant_share: float = ELEPHANT_SHARE,
    exclude: Iterable[str] = frozenset(),
    fallback_largest: bool = True,
    tie_break: str = "units",
    *,
    tau: float | None = None,
    experts: Mapping[str, Iterable[str]] | None = None,
    expert_rule: str | None = None,
) -> dict:
    """All metrics of one subsystem at one layer.

    ``expert_rule``, ``tau`` and ``fallback`` open the row: ``share``, τ and
    ``fallback_largest``, or, with ``experts`` (see ``truck_factor``), the name of that rule,
    which is then required, a null τ and a null fallback.

    ``units``/``holders`` equal ``units_kept``/``holders_kept``; ``coverage`` is
    ``units_kept / units_all``. ``elephant_factor`` is the fewest holders with >= 50% of the
    kept units. ``major_owners``/``minor_owners`` and their densities follow Pilone &
    Meirelles (strict > 50%, ``owners.owner_counts``) with ``units_kept`` as the denominator.
    """
    if experts is not None and not expert_rule:
        raise ValueError("experts need the name of their expert_rule")
    threshold = _tau(threshold, tau)
    exclude = frozenset(exclude)
    totals_all = holder_units(file_holders)
    totals = holder_units(file_holders, exclude)
    tf, removed = truck_factor(file_holders, threshold, exclude, orphan_share, fallback_largest,
                               tie_break, experts=experts)
    n_files = (len(file_experts(file_holders, threshold, exclude, fallback_largest, tie_break))
               if experts is None else len(_kept_files(file_holders, exclude)))
    lx, ly = lorenz_curve(totals)
    units_all, units_kept = sum(totals_all.values()), sum(totals.values())
    holders_kept = sum(1 for v in totals.values() if v > 0)
    return {
        "expert_rule": SHARE_RULE if experts is None else expert_rule,
        "tau": float(threshold) if experts is None else None,
        "fallback": bool(fallback_largest) if experts is None else None,
        "files": n_files,
        "units": units_kept,
        "holders": holders_kept,
        "units_all": units_all,
        "units_kept": units_kept,
        "coverage": units_kept / units_all if units_all else 0.0,
        "holders_all": sum(1 for v in totals_all.values() if v > 0),
        "holders_kept": holders_kept,
        "truck_factor": tf,
        "truck_factor_removed": removed,
        "elephant_factor": elephant_factor(totals, elephant_share),
        "hhi": hhi(totals),
        "effective_holders": effective_holders(totals),
        "gini": gini(totals),
        "lorenz_x": lx,
        "lorenz_y": ly,
        **owner_counts({h: v for h, v in totals.items() if v > 0}, units_kept),
    }

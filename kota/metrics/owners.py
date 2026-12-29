"""Major and minor owners and owner density, as Pilone & Meirelles (VEM 2026) compute them.

Input is one node's holder -> units (lines); for a directory, sum its files first
(``holder_units``), as their ``parse_repo_data.py:98-125`` does.

Source: ``repo_mining/prepare_tf_viz.py:6,36-49`` (abridged)::

    PF_THRESHOLD = 0.5
    for contributor in contributions:
        contribution_pcntgs.append(contributions[contributor]/size_lines)
    contribution_pcntgs.sort(reverse=True)
    for pcntg in contribution_pcntgs:
        summed_contribs +=  pcntg
        tf +=1
        if summed_contribs > PF_THRESHOLD:
            break

``size_lines`` is ``wc -l`` of the file (``path_to_blame.sh:12``), or the sum over the
files of a directory; pass it as ``total``. Without ``total`` the denominator is the sum
of the kept units. Their code has no tie rule; holders sort by (units desc, holder asc).
A node with ``total`` of 0 is skipped by their code; here it has no major owner.
A holder has at least 1 unit: holders with 0 units are dropped before the count.
Change: their code adds float shares; here the test is exact, on the integer units
(``2 * cum > total`` for 50%), so a share of exactly 1/2 never passes by a rounding error.

Owner density (``subsystems.ipynb`` cell 4) uses both owner kinds::

    major_density = pony_factor / node_len_lines
    minor_density = (no_contributors - pony_factor) / node_len_lines
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from kota.metrics.exact import ratio

MAJOR_SHARE = 0.5


def _kept(units: Mapping[str, int], exclude: Iterable[str]) -> dict[str, int]:
    exclude = frozenset(exclude)
    return {h: c for h, c in units.items() if h not in exclude and c > 0}


def major_owners(
    units: Mapping[str, int],
    total: int | None = None,
    strict: bool = True,
    exclude: Iterable[str] = frozenset(),
) -> list[str]:
    """The fewest holders, by descending units, whose share passes 50% of ``total``.

    ``strict`` stops at a share > 0.5 (their code); ``strict=False`` stops at >= 0.5 (the
    paper's Equation 1). If the share never passes, every holder is a major owner.
    """
    kept = _kept(units, exclude)
    if total is None:
        total = sum(kept.values())
    if total <= 0:
        return []
    n, d = ratio(MAJOR_SHARE)
    owners = []
    cum = 0
    for h in sorted(kept, key=lambda h: (-kept[h], h)):
        cum += kept[h]
        owners.append(h)
        if cum * d > n * total or (not strict and cum * d >= n * total):
            break
    return owners


def minor_owners(
    units: Mapping[str, int],
    total: int | None = None,
    strict: bool = True,
    exclude: Iterable[str] = frozenset(),
) -> list[str]:
    """Every kept holder that is not a major owner, sorted by holder."""
    kept = _kept(units, exclude)
    major = set(major_owners(kept, total, strict))
    return sorted(h for h in kept if h not in major)


def owner_density(
    units: Mapping[str, int],
    total: int | None = None,
    strict: bool = True,
    exclude: Iterable[str] = frozenset(),
) -> dict[str, float] | None:
    """``{"major": major / total, "minor": minor / total}``; None when ``total`` < 1.

    The notebook drops nodes with fewer than 1 line before it divides.
    """
    kept = _kept(units, exclude)
    if total is None:
        total = sum(kept.values())
    if total < 1:
        return None
    major = len(major_owners(kept, total, strict))
    return {"major": major / total, "minor": (len(kept) - major) / total}


def owner_counts(
    units: Mapping[str, int],
    total: int | None = None,
    strict: bool = True,
    exclude: Iterable[str] = frozenset(),
) -> dict[str, int | float | None]:
    """Major and minor owner counts and their densities; the densities are None when ``total`` < 1."""
    kept = _kept(units, exclude)
    if total is None:
        total = sum(kept.values())
    major = len(major_owners(kept, total, strict))
    minor = len(kept) - major
    big = total >= 1
    return {"major_owners": major, "minor_owners": minor,
            "major_density": major / total if big else None,
            "minor_density": minor / total if big else None}

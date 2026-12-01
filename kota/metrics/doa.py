"""Degree of Authorship (DOA) file authors, Avelino et al. 2016.

Avelino, Passos, Hora, Valente, "A novel approach for estimating truck factors", ICPC 2016,
doi:10.1109/ICPC.2016.7503718, arXiv:1604.06766, section III-A, step 4 ("Define Authorship"):

    DOA(d, f) = 3.293 + 1.098 * FA + 0.164 * DL - 0.321 * ln(1 + AC)

FA is 1 if d created f, else 0; DL is the number of changes to f by d; AC is the number of
changes to f by any developer except d. The normalized DOA is DOA / the highest DOA among the
developers of f; d is an author of f if the normalized DOA is greater than k = 0.75 and the
DOA is not lower than m = 3.293 (thresholds from section IV-B). The change history is that of
step 3, ``git log --find-renames`` (``kota.stages.history``).

Firm extension (ours, not in the paper): the developer is a firm. FA_firm is 1 if the author
of the creating commit maps to the firm, DL_firm counts the changes by the firm's developers,
AC_firm the changes by everyone else, non-firm pseudo holders included. The same k and m hold.
Excluded holders (``NON_FIRMS`` on the firm layer) are never authors and do not set the
maximum, but their changes count in AC.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping

DOA_RULE = "doa-avelino-2016"
NORMALIZED_MIN = 0.75
ABSOLUTE_MIN = 3.293

FileChanges = Mapping[str, Mapping[str, tuple[int, int]]]


def doa(fa: int, dl: int, ac: int) -> float:
    """The absolute DOA of one developer in one file."""
    return 3.293 + 1.098 * fa + 0.164 * dl - 0.321 * math.log(1 + ac)


def authors(
    changes: Mapping[str, tuple[int, int]],
    exclude: Iterable[str] = frozenset(),
    k: float = NORMALIZED_MIN,
    m: float = ABSOLUTE_MIN,
) -> set[str]:
    """Authors of one file from ``{holder: (FA, DL)}``; AC is the file's other changes."""
    exclude = frozenset(exclude)
    total = sum(dl for _, dl in changes.values())
    scores = {h: doa(1 if fa else 0, dl, total - dl) for h, (fa, dl) in changes.items()
              if h not in exclude}
    top = max(scores.values(), default=0.0)
    if top <= 0:
        return set()
    return {h for h, s in scores.items() if s / top > k and s >= m}


def file_authors(
    file_changes: FileChanges,
    exclude: Iterable[str] = frozenset(),
    k: float = NORMALIZED_MIN,
    m: float = ABSOLUTE_MIN,
) -> dict[str, set[str]]:
    """DOA authors of each file; a file may have none."""
    exclude = frozenset(exclude)
    return {f: authors(c, exclude, k, m) for f, c in file_changes.items()}

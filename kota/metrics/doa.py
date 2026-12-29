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

The two limits are exact. The coefficients are their decimals, so 1000 DOA = A - 321 ln(a)
with the integers A = 3293 + 1098 FA + 164 DL and a = 1 + AC. With m = mn / md and
k = kn / kd (``kota.metrics.exact.ratio``), ``s >= m`` is the sign of
(md A - 1000 mn) - 321 md ln(a), and ``s / top > k`` (top > 0) is the sign of
(kd A - kn A_top) - 321 kd ln(a) + 321 kn ln(a_top). ``kota.metrics.exact.sign_minus_logs``
gives these signs exactly. The float ``doa`` is the value for display only.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping

from kota.metrics.exact import ratio, sign_minus_logs

DOA_RULE = "doa-avelino-2016"
NORMALIZED_MIN = 0.75
ABSOLUTE_MIN = 3.293

_SCALE, _BASE, _FA, _DL, _AC = 1000, 3293, 1098, 164, 321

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
    scores = {h: (_BASE + _FA * (1 if fa else 0) + _DL * dl, 1 + total - dl)
              for h, (fa, dl) in changes.items() if h not in exclude}
    if not scores:
        return set()
    top = None
    for s in scores.values():
        if top is None or sign_minus_logs(s[0] - top[0], [(_AC, s[1]), (-_AC, top[1])]) > 0:
            top = s
    if sign_minus_logs(top[0], [(_AC, top[1])]) <= 0:
        return set()
    kn, kd = ratio(k)
    mn, md = ratio(m)
    return {h for h, (a, n) in scores.items()
            if sign_minus_logs(kd * a - kn * top[0], [(kd * _AC, n), (-kn * _AC, top[1])]) > 0
            and sign_minus_logs(md * a - _SCALE * mn, [(md * _AC, n)]) >= 0}


def file_authors(
    file_changes: FileChanges,
    exclude: Iterable[str] = frozenset(),
    k: float = NORMALIZED_MIN,
    m: float = ABSOLUTE_MIN,
) -> dict[str, set[str]]:
    """DOA authors of each file; a file may have none."""
    exclude = frozenset(exclude)
    return {f: authors(c, exclude, k, m) for f, c in file_changes.items()}

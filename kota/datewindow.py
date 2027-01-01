"""Date windows for the contribution values (``kota.sources.token_history.HISTORY_ATTRIBUTIONS``).

A date window keeps only the units whose author time ``t`` is inside it. The default window is
``ALL``: the whole history up to the tag, every unit, a null or invalid author time too. A named
window ``<start>..<end>`` holds start < t <= end, the same ends as the age slices of
``kota.stages.ages``: the start is left out and the end is in. An empty start or end leaves
that side open (``..2020-01-01``, ``2020-01-01..``). A unit with a null author time is in no
named window. Each end is a date (``2020-01-01`` is 00:00:00 of that day) or a date and time
(``2020-01-01T12:00:00``), on the same clock as the author times of the units (UTC, as in
``kota.stages.ages``).

The surviving-code values (authorship concentration at the tag) get no date window.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

ALL = "all"
_END = re.compile(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}:\d{2})?")


@dataclass(frozen=True)
class DateWindow:
    name: str
    start: datetime | None
    end: datetime | None

    def contains(self, t: datetime | None) -> bool:
        if t is None:
            return False
        return (self.start is None or t > self.start) and (self.end is None or t <= self.end)

    def sql(self, column: str = "author_time") -> str:
        """SQL: true for a row inside the window."""
        preds = [f"{column} IS NOT NULL"]
        if self.start is not None:
            preds.append(f"{column} > TIMESTAMP '{self.start.isoformat(sep=' ')}'")
        if self.end is not None:
            preds.append(f"{column} <= TIMESTAMP '{self.end.isoformat(sep=' ')}'")
        return "(" + " AND ".join(preds) + ")"


def _end(text: str) -> datetime | None:
    if text == "":
        return None
    if not _END.fullmatch(text):
        raise ValueError(f"a window end must be YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS, not {text!r}")
    return datetime.fromisoformat(text)


def date_window(text: str) -> DateWindow | None:
    """The window ``<start>..<end>``, or None for ``ALL`` (the whole history)."""
    if text == ALL:
        return None
    if text.count("..") != 1:
        raise ValueError(f"a date window is '{ALL}' or '<start>..<end>', not {text!r}")
    a, b = text.split("..")
    start, end = _end(a), _end(b)
    if start is None and end is None:
        raise ValueError(f"the window {text!r} has no start and no end: use '{ALL}' for the whole history")
    if start is not None and end is not None and start >= end:
        raise ValueError(f"the window {text!r} is empty: its start is not before its end")
    return DateWindow(text, start, end)

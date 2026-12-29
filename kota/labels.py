"""Label tracing: a judgement word in an output needs an approved limit entry.

KOTA makes no judgement of its own. A judgement word (``JUDGEMENT_WORDS``) can be in an output
only when an approved limits file has an entry for that word with a method version. This module
scans a built output (HTML, Markdown, JSON or other text) and reports each word that has no such
entry.

Before the scan:

- Each base64 run of ``BASE64_MIN`` or more characters is decoded when it is gzip data (the
  embedded bundles of the explorer); the run is removed and the decoded text is scanned too.
  A run that follows ``;base64,`` (a data URI) is removed. Each other run (for example a long
  path) stays and is scanned.
- The exact text of each vendored file (``--vendor-dir``, default ``kota/site/vendor``) is
  removed.
- The technical names in ``TECHNICAL_NAMES`` (for example the SVG property
  ``dominant-baseline``) are removed only in attribute or CSS context, that is before ``=`` or
  ``:``. In prose they are scanned.

Words match whole words, case-insensitive. "concentration" is the name of a measure family and
is not a judgement word; only "concentrated" is.

Limits file (JSON). This module does not supply one and sets no limit::

    {"limits": [{"label": "<judgement word>", "method_version": "<id of the written method>",
                 "approved_by": "<who approved it>", "approved_on": "YYYY-MM-DD"}]}

An entry is approved when all four fields are non-empty strings and ``approved_on`` is an ISO
date. Other fields are kept and not read.

Command: ``python -m kota.labels OUTPUT... [--limits FILE] [--vendor-dir DIR]``. Exit status 0
when every judgement word has an approved entry, 1 otherwise.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import gzip
import json
import re
import sys
import zlib
from collections.abc import Iterable, Mapping
from datetime import date
from pathlib import Path

JUDGEMENT_WORDS = ("concentrated", "healthy", "unhealthy", "risky", "at risk", "dangerous",
                   "oligopoly", "monopoly", "dominant", "captured")
TECHNICAL_NAMES = ("dominant-baseline",)
BASE64_MIN = 200
LIMIT_FIELDS = ("label", "method_version", "approved_by", "approved_on")
DEFAULT_VENDOR = Path(__file__).parent / "site" / "vendor"

_B64 = re.compile(rf"[A-Za-z0-9+/]{{{BASE64_MIN},}}={{0,2}}")
_DATA_URI = re.compile(r";base64,\s*$", re.IGNORECASE)
_TECHNICAL = re.compile("(" + "|".join(re.escape(n) for n in TECHNICAL_NAMES) + r")(?=\s*[=:])",
                        re.IGNORECASE)
_WORDS = re.compile(r"\b(" + "|".join(w.replace(" ", r"\s+") for w in JUDGEMENT_WORDS) + r")\b",
                    re.IGNORECASE)


class LimitsError(ValueError):
    pass


def _gunzip_b64(run: str) -> str | None:
    try:
        return gzip.decompress(base64.b64decode(run, validate=True)).decode("utf-8")
    except (binascii.Error, OSError, EOFError, zlib.error, UnicodeDecodeError, ValueError):
        return None


def scan_texts(text: str, vendor_texts: Iterable[str] = ()) -> list[str]:
    """The text to scan: ``text`` without vendored files, gzip and data-URI base64 runs and
    technical names in attribute or CSS context, then the decoded text of each gzip base64 run,
    each prepared the same way."""
    for v in vendor_texts:
        if v:
            text = text.replace(v, "")
    out: list[str] = []
    decoded: list[str] = []

    def drop(m: re.Match) -> str:
        d = _gunzip_b64(m.group(0))
        if d is not None:
            decoded.append(d)
            return " "
        if _DATA_URI.search(m.string, max(0, m.start() - 16), m.start()):
            return " "
        return m.group(0)

    text = _B64.sub(drop, text)
    text = _TECHNICAL.sub(" ", text)
    out.append(text)
    for d in decoded:
        out.extend(scan_texts(d, vendor_texts))
    return out


def judgement_words(text: str, vendor_texts: Iterable[str] = ()) -> dict[str, int]:
    """Each judgement word in ``text`` (lower case, one space) and its number of hits."""
    hits: dict[str, int] = {}
    for t in scan_texts(text, vendor_texts):
        for m in _WORDS.finditer(t):
            w = " ".join(m.group(1).lower().split())
            hits[w] = hits.get(w, 0) + 1
    return hits


def _approved(entry: Mapping) -> bool:
    if not all(isinstance(entry.get(f), str) and entry[f].strip() for f in LIMIT_FIELDS):
        return False
    try:
        date.fromisoformat(entry["approved_on"])
    except ValueError:
        return False
    return True


def approved_labels(limits: Mapping | None) -> set[str]:
    """The labels that have an approved entry in a parsed limits file."""
    if limits is None:
        return set()
    entries = limits.get("limits") if isinstance(limits, Mapping) else None
    if not isinstance(entries, list):
        raise LimitsError('a limits file needs a "limits" list')
    return {" ".join(e["label"].lower().split()) for e in entries
            if isinstance(e, Mapping) and _approved(e)}


def load_limits(path: str | Path | None) -> dict | None:
    if path is None:
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def vendor_texts(vendor_dir: str | Path | None) -> list[str]:
    if vendor_dir is None or not Path(vendor_dir).is_dir():
        return []
    return [p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(Path(vendor_dir).iterdir()) if p.is_file()]


def untraced(text: str, limits: Mapping | None = None, vendor: Iterable[str] = ()) -> dict[str, int]:
    """The judgement words in ``text`` that have no approved limit entry, with their hits."""
    ok = approved_labels(limits)
    return {w: n for w, n in judgement_words(text, vendor).items() if w not in ok}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kota.labels",
                                 description="Fail when an output has a judgement word with no "
                                             "approved limit entry.")
    ap.add_argument("outputs", nargs="+", type=Path, help="built output files to scan")
    ap.add_argument("--limits", type=Path, help="approved limits file (JSON); none by default")
    ap.add_argument("--vendor-dir", type=Path, default=DEFAULT_VENDOR,
                    help="folder of vendored files to remove before the scan")
    args = ap.parse_args(argv)
    try:
        limits = load_limits(args.limits)
        approved_labels(limits)
    except (OSError, ValueError) as e:
        print(f"limits file: {e}", file=sys.stderr)
        return 2
    vendor = vendor_texts(args.vendor_dir)
    status = 0
    for path in args.outputs:
        bad = untraced(path.read_text(encoding="utf-8", errors="replace"), limits, vendor)
        if bad:
            status = 1
            for w, n in sorted(bad.items()):
                print(f"{path}: {w!r} x{n} has no approved limit entry")
        else:
            print(f"{path}: no untraced judgement word")
    return status


if __name__ == "__main__":
    sys.exit(main())

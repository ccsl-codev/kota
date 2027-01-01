"""Identity adapters. Every person id is a keyed pseudonym (HMAC-SHA256), never a name."""

from __future__ import annotations

import bisect
import hashlib
import hmac
import os
import re
import secrets
import unicodedata
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import Iterable

_COMBINING = re.compile("[\u0300-\u036f]")
_EXTRA = (("ø", "o"), ("ß", "ss"), ("æ", "ae"), ("ð", "o"))


KEY_ENV = "KOTA_PSEUDONYM_KEY"
KEY_PATH = Path.home() / ".config" / "kota" / "pseudonym.key"


class PseudonymKeyError(RuntimeError):
    pass


def load_key() -> bytes:
    """The secret from ``KOTA_PSEUDONYM_KEY``, else from ``KEY_PATH``. No key is an error."""
    value = os.environ.get(KEY_ENV, "").strip()
    if not value and KEY_PATH.is_file():
        value = KEY_PATH.read_text().strip()
    if not value:
        raise PseudonymKeyError(
            f"no pseudonym key: set {KEY_ENV} or run `kota pseudonym-key init` to write {KEY_PATH}"
        )
    return value.encode("utf-8")


def init_key(path: Path | None = None) -> Path:
    """Write 32 random bytes, in hex, to a new file of mode 600. Never overwrite."""
    path = Path(path or KEY_PATH)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise PseudonymKeyError(f"{path} exists; refusing to overwrite it") from None
    with os.fdopen(fd, "w") as handle:
        handle.write(secrets.token_hex(32) + "\n")
    return path


def _resolve(secret: bytes | None) -> bytes:
    secret = load_key() if secret is None else secret
    if not secret:
        raise PseudonymKeyError("the pseudonym key is empty")
    return secret


def pseudonym(key: str, secret: bytes) -> str:
    return hmac.new(secret, key.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def strip_accents(text: str) -> str:
    text = _COMBINING.sub("", unicodedata.normalize("NFD", text))
    for old, new in _EXTRA:
        text = text.replace(old, new)
    return text


def name_key(name: str, email: str) -> str:
    """cregit ``dealWithSingleWords``: a one-word name becomes "name at e-mail"."""
    plain = strip_accents(name)
    return (plain if " " in plain else f"{plain} at {email}").lower()


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[object, object] = {}

    def find(self, x: object) -> object:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: object, b: object) -> None:
        self.parent[self.find(a)] = self.find(b)


class CregitUnify:
    """cregit ``persons/unifyPersons.scala``: merge by name key, then by shared e-mail.

    The group's canonical key is the key that the most distinct (name, e-mail) pairs have;
    a tie takes the smallest key. The person id is the pseudonym of that key.
    ``empty_email="merge"`` joins all pairs with an empty e-mail, as cregit does;
    ``"separate"`` does not.
    Differences that stay: cregit breaks a tie arbitrarily, not by the smallest key.
    cregit also reads committer identities: the caller must pass committer pairs too.
    """

    name = "cregit-unify"

    def __init__(
        self,
        pairs: Iterable[tuple[str, str]],
        secret: bytes | None = None,
        empty_email: str = "merge",
    ) -> None:
        if empty_email not in ("merge", "separate"):
            raise ValueError(f"empty_email must be 'merge' or 'separate', not {empty_email!r}")
        self._secret = _resolve(secret)
        uf = _UnionFind()
        keys: Counter[str] = Counter()
        for author_name, author_email in set(pairs):
            key = name_key(author_name, author_email)
            keys[key] += 1
            uf.find(("k", key))
            if author_email or empty_email == "merge":
                uf.union(("k", key), ("e", author_email.lower()))
        best: dict[object, str] = {}
        for key, count in keys.items():
            root = uf.find(("k", key))
            held = best.get(root)
            if held is None or (-count, key) < (-keys[held], held):
                best[root] = key
        self._uf = uf
        self._ids = {root: pseudonym(key, self._secret) for root, key in best.items()}

    def person(self, author_name: str, author_email: str) -> str:
        key = name_key(author_name, author_email)
        for node in (("k", key), ("e", (author_email or "").lower())):
            if node in self._uf.parent:
                return self._ids[self._uf.find(node)]
        return pseudonym(key, self._secret)


_ENTRY = re.compile(r"([^<]*)<([^>]*)>")


class Mailmap:
    """gitmailmap(5): the four line forms, matched case-insensitively as git does.

    The person id is the pseudonym of the canonical e-mail in lower case (of the canonical
    name when the e-mail is blank).
    """

    name = "mailmap"

    def __init__(self, text: str, secret: bytes | None = None) -> None:
        self._secret = _resolve(secret)
        self._by_email: dict[str, list[str | None]] = {}
        self._by_pair: dict[tuple[str, str], list[str | None]] = {}
        for line in text.splitlines():
            if line.startswith("#"):
                continue
            found = _ENTRY.findall(line)
            if not found:
                continue
            new_name, new_email = found[0][0].strip() or None, found[0][1].strip()
            if len(found) == 1:
                old_name, old_email, new_email = None, new_email, None
            else:
                old_name, old_email = found[1][0].strip() or None, found[1][1].strip()
            if old_name is None:
                entry = self._by_email.setdefault(old_email.lower(), [None, None])
            else:
                entry = self._by_pair.setdefault((old_email.lower(), old_name.lower()), [None, None])
            if new_name:
                entry[0] = new_name
            if new_email:
                entry[1] = new_email

    def canonical(self, author_name: str, author_email: str) -> tuple[str, str]:
        email = (author_email or "").lower()
        entry = self._by_pair.get((email, (author_name or "").lower())) or self._by_email.get(email)
        if entry is None:
            return author_name, author_email
        return entry[0] or author_name, entry[1] or author_email

    def person(self, author_name: str, author_email: str) -> str:
        name, email = self.canonical(author_name, author_email)
        return pseudonym(email.lower() if email else name.lower(), self._secret)


_BLANKS = re.compile(r"[ \t\n]+")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def pilone_key(name: str, email: str) -> str:
    """Their per-line key (``repo_mining/path_to_blame.sh:15-19``): ``awk`` joins the name fields
    with one space and keeps the first field of ``<e-mail>``; ``tr '[:upper:]' '[:lower:]'``
    lowers ASCII only. U+FFFD is removed, as their ``errors='ignore'`` read drops bad bytes."""
    fields = [f for f in _BLANKS.split(name.replace("�", "")) if f]
    mail = [f for f in _BLANKS.split("<" + email.replace("�", "") + ">") if f]
    return (" ".join(fields) + " " + (mail[0] if mail else "")).translate(_ASCII_LOWER)


def _lcs(a: str, b: str) -> int:
    masks: dict[str, int] = {}
    for i, ch in enumerate(a):
        masks[ch] = masks.get(ch, 0) | (1 << i)
    full = (1 << len(a)) - 1
    v = full
    for ch in b:
        u = v & masks.get(ch, 0)
        v = ((v + u) | (v - u)) & full
    return len(a) - v.bit_count()


def _ratio_parts(a: str, b: str) -> tuple[int, int]:
    """The Levenshtein ratio as numerator and denominator: (2 LCS, len a + len b)."""
    if not a and not b:
        return 1, 1
    if not a or not b:
        return 0, len(a) + len(b)
    return 2 * _lcs(a, b), len(a) + len(b)


def indel_ratio(a: str, b: str) -> float:
    """``Levenshtein.ratio``: 1 - InDel distance / (len a + len b), from a bit-parallel LCS."""
    n, total = _ratio_parts(a, b)
    return 1 - (total - n) / total


def indel_ratio_exact(a: str, b: str) -> Fraction:
    """The value of ``indel_ratio`` as a Fraction: 2 LCS / (len a + len b)."""
    return Fraction(*_ratio_parts(a, b))


def _jaro_parts(a: str, b: str) -> tuple[int, int, int, int]:
    """The matches, the half-transpositions and the two lengths of the Jaro similarity."""
    window = max(0, max(len(a), len(b)) // 2 - 1)
    used = [False] * len(b)
    hits_a = []
    for i, ch in enumerate(a):
        for j in range(max(0, i - window), min(len(b), i + window + 1)):
            if not used[j] and b[j] == ch:
                used[j] = True
                hits_a.append(ch)
                break
    hits_b = [b[j] for j in range(len(b)) if used[j]]
    return len(hits_a), sum(x != y for x, y in zip(hits_a, hits_b)) // 2, len(a), len(b)


def _prefix(a: str, b: str) -> int:
    prefix = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        prefix += 1
    return prefix


def _jaro_float(m: int, half: int, la: int, lb: int) -> float:
    if not la and not lb:
        return 1.0
    if not m:
        return 0.0
    return (m / la + m / lb + (m - half) / m) / 3


def _jaro_fraction(m: int, half: int, la: int, lb: int) -> Fraction:
    if not la and not lb:
        return Fraction(1)
    if not m:
        return Fraction(0)
    return (Fraction(m, la) + Fraction(m, lb) + Fraction(m - half, m)) / 3


def jaro(a: str, b: str) -> float:
    """The Jaro similarity with floats, as ``Levenshtein.jaro_winkler`` computes it."""
    return _jaro_float(*_jaro_parts(a, b))


def jaro_exact(a: str, b: str) -> Fraction:
    """The Jaro similarity as a Fraction."""
    return _jaro_fraction(*_jaro_parts(a, b))


JW_GATE = Fraction(7, 10)
JW_PREFIX_WEIGHT = Fraction(1, 10)


def _winkler_float(sim: float, prefix: int, prefix_weight: float = 0.1) -> float:
    if sim > 0.7:
        sim += prefix * prefix_weight * (1 - sim)
    return sim


def _winkler_fraction(sim: Fraction, prefix: int, prefix_weight: Fraction = JW_PREFIX_WEIGHT) -> Fraction:
    if sim > JW_GATE:
        sim += prefix * prefix_weight * (1 - sim)
    return sim


def jaro_winkler(a: str, b: str, prefix_weight: float = 0.1) -> float:
    """``Levenshtein.jaro_winkler``: Jaro, plus the common prefix (at most 4) when Jaro > 0.7."""
    return _winkler_float(jaro(a, b), _prefix(a, b), prefix_weight)


def jaro_winkler_exact(a: str, b: str, prefix_weight: Fraction = JW_PREFIX_WEIGHT) -> Fraction:
    """``jaro_winkler`` with Fractions: the prefix is added when Jaro > 7/10, compared exactly.

    With floats, a Jaro of exactly 7/10 can round to 0.7000000000000001, so ``jaro_winkler``
    adds the prefix and this function does not."""
    return _winkler_fraction(jaro_exact(a, b), _prefix(a, b), prefix_weight)


class PiloneAlias2026:
    """Pilone & Meirelles' alias merge, ``dealias`` (``repo_mining/parse_repo_data.py:63-93``).

    Each new key is compared with the canonical keys in the order they were made; the first
    match wins (line 73), else the key becomes canonical (line 91). A match (lines 77-89): one
    name is a substring of the other, or the e-mails are equal, or the Levenshtein ratio of the
    names is >= 0.9, or it is in [0.7, 0.9) and the Jaro-Winkler of the e-mails (prefix weight
    0.1) is > 0.9. Keys are ``pilone_key``. As in ``read_blame_info`` (lines 26-30), a key with
    ``[bot]`` or without ``<`` ends its file: the keys after it in that file are not merged.

    Change: their file order is ``os.listdir`` (line 14), not recorded. Here files are taken by
    path, sorted by UTF-8 bytes (``file_order``). Inside a file, keys go as ``sort -rn`` in the
    C locale gives them (``path_to_blame.sh:19``): line count down, then key bytes down
    (``author_order``).

    ``rows`` are ``(path, author_name, author_email, lines)``, from the ``plain`` preset, whose
    blame already applies ``.mailmap``. The person id is the pseudonym of the canonical key; a
    key never merged (after a ``[bot]`` key) is its own pseudonym.
    """

    name = "pilone-alias-2026"
    file_order = "path-utf8-bytes"
    author_order = "lines-desc-key-bytes-desc"

    def __init__(self, rows: Iterable[tuple[str, str, str, int]], secret: bytes | None = None) -> None:
        self._secret = _resolve(secret)
        files: dict[str, Counter] = {}
        for path, author_name, author_email, lines in rows:
            files.setdefault(path, Counter())[pilone_key(author_name, author_email)] += lines
        self._keys: list[str] = []
        self._names: list[str] = []
        self._emails: list[str] = []
        self._joined = ""
        self._starts: list[int] = []
        self._first_name: dict[str, int] = {}
        self._first_email: dict[str, int] = {}
        self._canon: dict[str, int] = {}
        self.dropped_files: list[str] = []
        for path in sorted(files, key=_bytes):
            keys = sorted(files[path].items(), key=lambda kv: (kv[1], _bytes(kv[0])), reverse=True)
            for key, _ in keys:
                if "[bot]" in key or "<" not in key:
                    self.dropped_files.append(path)
                    break
                self._resolve_key(key)
        self._ids = [pseudonym(key, self._secret) for key in self._keys]

    def settings(self) -> dict:
        return {"adapter": self.name, "file_order": self.file_order, "author_order": self.author_order}

    def _resolve_key(self, key: str) -> int:
        if key in self._canon:
            return self._canon[key]
        i = key.index("<")
        name, email = key[:i - 1], key[i + 1:-1]
        n = len(self._keys)
        best = n
        pos = self._joined.find(name)
        if pos >= 0 and n:
            best = bisect.bisect_right(self._starts, pos) - 1
        for a in range(len(name) + 1):
            for b in range(a, len(name) + 1):
                k = self._first_name.get(name[a:b])
                if k is not None and k < best:
                    best = k
        k = self._first_email.get(email)
        if k is not None and k < best:
            best = k
        for k in range(best):
            other = self._names[k]
            if 20 * min(len(name), len(other)) < 7 * (len(name) + len(other)):
                continue
            if self._merges(key, k, name, email):
                best = k
                break
        if best == n:
            self._keys.append(key)
            self._names.append(name)
            self._emails.append(email)
            self._starts.append(len(self._joined))
            self._joined += name + "\x00"
            self._first_name.setdefault(name, n)
            self._first_email.setdefault(email, n)
        self._canon[key] = best
        return best

    def _merges(self, key: str, k: int, name: str, email: str) -> bool:
        ratio = indel_ratio(name, self._names[k])
        return ratio >= 0.9 or (ratio >= 0.7 and jaro_winkler(email, self._emails[k]) > 0.9)

    def canonicals(self) -> int:
        return len(self._keys)

    def person(self, author_name: str, author_email: str) -> str:
        key = pilone_key(author_name, author_email)
        k = self._canon.get(key)
        return pseudonym(key, self._secret) if k is None else self._ids[k]


ALIAS_TESTS = ("name_ratio_ge_9_10", "name_ratio_ge_7_10", "email_jaro_gt_7_10", "email_jw_gt_9_10", "merge")


def _alias_tests(name: str, other: str, email: str, other_email: str) -> tuple[tuple[bool, ...], tuple[bool, ...]]:
    """The limit tests of the fuzzy match, in the order of ``ALIAS_TESTS``: first with floats, as
    ``PiloneAlias2026`` makes them, then exact (integers and Fractions, no float compared with
    a limit). The LCS and the Jaro counts are computed once for both."""
    n, total = _ratio_parts(name, other)
    ratio = 1 - (total - n) / total
    fl = [ratio >= 0.9, ratio >= 0.7, False, False]
    ex = [10 * n >= 9 * total, 10 * n >= 7 * total, False, False]
    if (fl[1] and not fl[0]) or (ex[1] and not ex[0]):
        parts, prefix = _jaro_parts(email, other_email), _prefix(email, other_email)
        if fl[1] and not fl[0]:
            sim = _jaro_float(*parts)
            fl[2:] = sim > 0.7, _winkler_float(sim, prefix) > 0.9
        if ex[1] and not ex[0]:
            sim = _jaro_fraction(*parts)
            ex[2:] = sim > JW_GATE, _winkler_fraction(sim, prefix) > Fraction(9, 10)
    return (*fl, fl[0] or (fl[1] and fl[3])), (*ex, ex[0] or (ex[1] and ex[3]))


class PiloneAlias2026Exact(PiloneAlias2026):
    """``PiloneAlias2026`` with exact limit tests: the Levenshtein ratio and the Jaro-Winkler
    value are Fractions, and each compare with 7/10 or 9/10 is exact.

    Each compared pair where a float test of ``PiloneAlias2026`` gives another result is kept
    in ``differences``, with the two keys as pseudonyms. The merge itself follows the exact
    tests, so the canonical keys after a differing merge can differ from the float identity."""

    name = "pilone-alias-2026-exact"

    def __init__(self, rows: Iterable[tuple[str, str, str, int]], secret: bytes | None = None) -> None:
        self._pairs: list[tuple[str, str, tuple[bool, ...], tuple[bool, ...]]] = []
        super().__init__(rows, secret)
        self.differences = [
            {"person": pseudonym(key, self._secret), "canonical": pseudonym(other, self._secret),
             "tests": ",".join(t for t, f, e in zip(ALIAS_TESTS, fl, ex) if f != e),
             "merge_float": fl[-1], "merge_exact": ex[-1]}
            for key, other, fl, ex in self._pairs]

    def _merges(self, key: str, k: int, name: str, email: str) -> bool:
        fl, ex = _alias_tests(name, self._names[k], email, self._emails[k])
        if fl != ex:
            self._pairs.append((key, self._keys[k], fl, ex))
        return ex[-1]


def _bytes(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")

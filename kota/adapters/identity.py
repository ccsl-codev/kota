"""Identity adapters. Every person id is a truncated SHA-256 pseudonym, never a name."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from typing import Iterable

_COMBINING = re.compile("[\u0300-\u036f]")
_EXTRA = (("ø", "o"), ("ß", "ss"), ("æ", "ae"), ("ð", "o"))


def pseudonym(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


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
    """

    name = "cregit-unify"

    def __init__(self, pairs: Iterable[tuple[str, str]]) -> None:
        uf = _UnionFind()
        keys: Counter[str] = Counter()
        for author_name, author_email in set(pairs):
            key = name_key(author_name, author_email)
            keys[key] += 1
            uf.find(("k", key))
            if author_email:
                uf.union(("k", key), ("e", author_email.lower()))
        best: dict[object, str] = {}
        for key, count in keys.items():
            root = uf.find(("k", key))
            held = best.get(root)
            if held is None or (-count, key) < (-keys[held], held):
                best[root] = key
        self._uf = uf
        self._ids = {root: pseudonym(key) for root, key in best.items()}

    def person(self, author_name: str, author_email: str) -> str:
        key = name_key(author_name, author_email)
        for node in (("k", key), ("e", (author_email or "").lower())):
            if node in self._uf.parent:
                return self._ids[self._uf.find(node)]
        return pseudonym(key)


_ENTRY = re.compile(r"([^<]*)<([^>]*)>")


class Mailmap:
    """gitmailmap(5): the four line forms, matched case-insensitively as git does.

    The person id is the pseudonym of the canonical e-mail in lower case (of the canonical
    name when the e-mail is blank).
    """

    name = "mailmap"

    def __init__(self, text: str) -> None:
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
        return pseudonym(email.lower() if email else name.lower())

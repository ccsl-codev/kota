"""Subsystem adapters: map a kernel file path to its subsystems.

``maintainers-list`` and ``maintainers-section`` match files to MAINTAINERS sections as
the kernel's ``scripts/get_maintainer.pl`` does (read_maintainer_file and
file_match_pattern):

- ``F:``/``X:`` values: ``.`` is literal, ``*`` any run of characters, ``?`` one
  character, ``**`` any run across ``/``; a value that names a directory of the tree
  gets a trailing ``/``.
- A pattern with a trailing ``/`` matches every file below it. Any other pattern matches
  from the start of the path only when the file has the same number of ``/``, unless it
  has ``**``.
- A section is left out for a file when one of its ``X:`` patterns matches. An ``N:``
  regex matches anywhere in the path, at depth 0.
- Pattern depth: the number of ``/`` plus 1 when the pattern does not end in ``/``; a
  pattern that starts with ``*`` (``THE REST``) has depth -1. A section's depth for a
  file is its largest matching depth. Only the sections with the largest depth win;
  ties keep all.

To know which values name a directory, pass ``files`` (every file path of the tree at
the same revision). Without ``files``, a ``path`` constructor looks at the directory that
holds the MAINTAINERS file, and a ``text`` constructor adds no trailing ``/``.
"""

from __future__ import annotations

import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

ROOT_LABEL = "(root)"

_TYPE_LINE = re.compile(r"^([A-Z]):\t?\s*(.*)$")


@dataclass
class _Section:
    title: str
    globs: list[str] = field(default_factory=list)
    excludes: list[str] = field(default_factory=list)
    regexes: list[str] = field(default_factory=list)
    lists: list[str] = field(default_factory=list)
    line: int = 0
    entries: list[tuple[str, str]] = field(default_factory=list)


def parse_maintainers(text: str) -> list[_Section]:
    sections: list[_Section] = []
    cur: _Section | None = None

    def close() -> None:
        if cur is not None and (cur.globs or cur.regexes or cur.lists):
            sections.append(cur)

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip("\n")
        if not line.strip():
            close()
            cur = None
            continue
        m = _TYPE_LINE.match(line)
        if m and cur is not None:
            kind, value = m.group(1), m.group(2).strip()
            cur.entries.append((kind, value))
            if kind == "F" and value:
                cur.globs.append(value)
            elif kind == "X" and value:
                cur.excludes.append(value)
            elif kind == "N" and value:
                cur.regexes.append(value)
            elif kind == "L" and value:
                cur.lists.append(value.split("(")[0].strip().lower())
        elif not m and not line.startswith((" ", "\t")):
            close()
            cur = _Section(title=line.strip(), line=lineno)
    close()
    return sections


def _convert(value: str, is_dir: Callable[[str], bool]) -> str:
    v = value.replace(".", "\\.").replace("**", "\x00").replace("*", ".*")
    v = v.replace("?", ".").replace("\x00", "(?:.*)")
    if is_dir(v):
        v = re.sub(r"([^/])$", r"\1/", v)
    return v


def _depth(v: str) -> int:
    if re.match(r"^(\.\*|\(\?:\.\*\))", v):
        return -1
    return v.count("/") + (0 if v.endswith("/") else 1)


class _Pattern:
    def __init__(self, v: str):
        self.v = v
        m = re.search(r"\.\*|\(\?:|(?<!\\)\.|\[", v)
        self.lit = (v[: m.start()] if m else v).replace("\\.", ".")
        self.dir = self.lit[: self.lit.rfind("/") + 1]
        self.slashes = v.count("/")
        self.deep = "(?:" in v
        self.depth = _depth(v)
        try:
            self.rx = re.compile("^" + v)
        except re.error:
            self.rx = re.compile("^" + re.escape(v))

    def match(self, f: str) -> bool:
        if not f.startswith(self.lit) or not self.rx.match(f):
            return False
        if self.v.endswith("/"):
            return True
        return f.count("/") == self.slashes or self.deep


class _Matcher:
    def __init__(self, sections: list[_Section], is_dir: Callable[[str], bool]):
        self.sections = sections
        self.index: dict[str, list[tuple[int, _Pattern]]] = defaultdict(list)
        self.excludes: list[list[_Pattern]] = []
        self.regexes: list[tuple[int, list[re.Pattern]]] = []
        for sid, sec in enumerate(sections):
            for g in sec.globs:
                p = _Pattern(_convert(g, is_dir))
                self.index[p.dir].append((sid, p))
            self.excludes.append([_Pattern(_convert(x, is_dir)) for x in sec.excludes])
            rxs = []
            for n in sec.regexes:
                try:
                    rxs.append(re.compile(n, re.X))
                except re.error:
                    pass
            if rxs:
                self.regexes.append((sid, rxs))

    def depths(self, f: str) -> dict[int, int]:
        depth: dict[int, int] = {}
        dirs = [""] + [f[: i + 1] for i, c in enumerate(f) if c == "/"]
        for d in dirs:
            for sid, p in self.index.get(d, ()):
                if p.depth > depth.get(sid, -2) and p.match(f):
                    depth[sid] = p.depth
        for sid, rxs in self.regexes:
            if any(r.search(f) for r in rxs):
                depth[sid] = max(depth.get(sid, -2), 0)
        for sid in list(depth):
            if any(x.match(f) for x in self.excludes[sid]):
                del depth[sid]
        return depth

    def best(self, f: str) -> list[_Section]:
        depth = self.depths(f)
        if not depth:
            return []
        top = max(depth.values())
        return [self.sections[sid] for sid, d in depth.items() if d == top]


def _dir_test(path: str | os.PathLike | None, files: Iterable[str] | None) -> Callable[[str], bool]:
    if files is not None:
        dirs: set[str] = set()
        for f in files:
            parts = f.split("/")
            for i in range(1, len(parts)):
                dirs.add("/".join(parts[:i]))
        return lambda v: v.rstrip("/") in dirs
    if path is not None:
        root = Path(path).resolve().parent
        return lambda v: (root / v).is_dir()
    return lambda v: False


def _read(text: str | None, path: str | os.PathLike | None) -> str:
    if (text is None) == (path is None):
        raise ValueError("give exactly one of text or path")
    if text is not None:
        return text
    return Path(path).read_text(encoding="utf-8", errors="replace")


class MaintainersListAdapter:
    """A subsystem is a mailing list (``L:``). Sections with no list take no part.

    A section's depth is its largest matching depth; get_maintainer.pl keeps the depth
    of the last matching ``F:`` line, and an ``N:`` match there sets 0 even after an ``F:``.
    """

    name = "maintainers-list"

    def __init__(self, text: str | None = None, *, path: str | os.PathLike | None = None,
                 files: Iterable[str] | None = None):
        sections = [s for s in parse_maintainers(_read(text, path)) if s.lists]
        self._matcher = _Matcher(sections, _dir_test(path, files))

    def subsystems(self, path: str) -> list[str]:
        return sorted({lst for sec in self._matcher.best(path) for lst in sec.lists})

    def all_lists(self, path: str) -> list[str]:
        """The lists of every matching section, as get_maintainer.pl reports them."""
        secs = self._matcher.sections
        return sorted({lst for sid in self._matcher.depths(path) for lst in secs[sid].lists})


class MaintainersSectionAdapter:
    """A subsystem is a MAINTAINERS section title. Every section with F: or N: counts."""

    name = "maintainers-section"

    def __init__(self, text: str | None = None, *, path: str | os.PathLike | None = None,
                 files: Iterable[str] | None = None):
        sections = parse_maintainers(_read(text, path))
        self._matcher = _Matcher(sections, _dir_test(path, files))

    def subsystems(self, path: str) -> list[str]:
        return sorted({sec.title for sec in self._matcher.best(path)})


class TopDirAdapter:
    """A subsystem is the first ``depth`` directory levels of the path.

    A file with fewer directory levels gets all of them; a file at the root gets
    ``ROOT_LABEL``. The name carries the depth: ``top-dir-2``.
    """

    def __init__(self, depth: int = 2):
        if depth < 1:
            raise ValueError("depth must be at least 1")
        self.depth = depth
        self.name = f"top-dir-{depth}"

    def subsystems(self, path: str) -> list[str]:
        dirs = path.split("/")[:-1][: self.depth]
        return ["/".join(dirs) if dirs else ROOT_LABEL]


PILONE_MEIRELLES_2026 = (
    ("/drivers/gpu/drm/i915", "i915"),
    ("/drivers/gpu/drm", "drm"),
    ("/drivers/media", "media"),
    ("/arch/arm/mach-", "armSoC"),
    ("/arch/arm/plat-", "armSoC"),
    ("Documentation/ABI/testing/configfs-iio", "iio"),
    ("Documentation/ABI/testing/sysfs-bus-iio", "iio"),
    ("Documentation/devicetree/bindings/iio/", "iio"),
    ("Documentation/iio/", "iio"),
    ("drivers/iio/", "iio"),
    ("drivers/staging/iio/", "iio"),
    ("include/dt-bindings/iio/", "iio"),
    ("include/linux/iio/", "iio"),
    ("tools/iio/", "iio"),
    ("kernel/", "kernel"),
    ("/fs/", "fss"),
)


class PiloneMeirelles2026Adapter:
    """The 7 subsystems of Pilone & Meirelles (VEM 2026), copied from their package.

    Source: ``server/src/analysis/subsystems.ipynb``, cell 3, lines 1-18
    (``subsystem_mappings``) and 20-24 (``find_node_subsystem``)::

        for possible_key in subsystem_mappings:
            if possible_key in node_identifier:
                return subsystem_mappings[possible_key]
        return "other"

    Their identifiers start with ``/``, so the path gets one before matching. The first
    substring found anywhere in the path wins; ``other`` is an empty list. Substring
    matching puts ``arch/*/kernel/`` and ``rust/kernel/`` in ``kernel``, and leaves the
    top directories ``kernel`` and ``fs`` (no trailing ``/``) unmatched.
    """

    name = "pilone-meirelles-2026"

    def subsystems(self, path: str) -> list[str]:
        ident = "/" + path.lstrip("/")
        for key, sub in PILONE_MEIRELLES_2026:
            if key in ident:
                return [sub]
        return []


ADAPTERS = {
    MaintainersListAdapter.name: MaintainersListAdapter,
    MaintainersSectionAdapter.name: MaintainersSectionAdapter,
    "top-dir": TopDirAdapter,
    PiloneMeirelles2026Adapter.name: PiloneMeirelles2026Adapter,
}


def make_subsystem_adapter(name: str, **kwargs):
    """Build an adapter by name; ``top-dir-N`` is ``top-dir`` with ``depth=N``."""
    m = re.fullmatch(r"top-dir-(\d+)", name)
    if m:
        depth = int(m.group(1))
        if kwargs.setdefault("depth", depth) != depth:
            raise ValueError(f"{name!r} conflicts with depth={kwargs['depth']}")
        name = "top-dir"
    try:
        cls = ADAPTERS[name]
    except KeyError:
        raise ValueError(f"unknown subsystem adapter {name!r}; known: {sorted(ADAPTERS)}") from None
    return cls(**kwargs)

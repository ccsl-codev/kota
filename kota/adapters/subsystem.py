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
from typing import Callable, Iterable, Mapping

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


OTHER_LABEL = "(other)"
ADAPTIVE_MIN_UNITS = 50_000
ADAPTIVE_MAX_UNITS = 2_000_000
ADAPTIVE_HARD_FACTOR = 4


def format_units(n: int) -> str:
    """``50000`` -> ``50k``, ``2000000`` -> ``2m``; other counts stay digits."""
    for div, suffix in ((1_000_000, "m"), (1_000, "k")):
        if n >= div and n % div == 0:
            return f"{n // div}{suffix}"
    return str(n)


def parse_units(text: str) -> int:
    m = re.fullmatch(r"(\d+)([km]?)", text)
    if not m:
        raise ValueError(f"bad unit count {text!r}; use digits with an optional k or m")
    return int(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(2)]


class AdaptiveDirAdapter:
    """A subsystem is a folder, split from the root down until each part holds at most
    ``max_units``; parts below ``min_units`` are grouped into one ``<parent>/(other)``.

    ``sizes`` maps each file path to its units at the release. A folder above
    ``max_units`` is split into its subfolders and its own direct files; a folder at or
    below it is one subsystem (labelled by its path; a large single file by its path).
    The children of a split folder below ``min_units`` form ``<parent>/(other)``
    (``(root)/(other)`` at the root). When that group is itself below ``min_units``, the
    smallest sibling that is not split again joins it, as long as one sibling stays out.
    A split folder whose children are all below ``min_units`` stays one subsystem. A file
    not in ``sizes`` counts as 0 units.

    With ``respect_maintainers`` (``text`` or ``path`` gives MAINTAINERS), a folder stays
    one subsystem up to ``hard_max_units`` when one section has an ``F:`` value naming
    that folder and the files where the section wins (as in ``maintainers-section``) are
    exactly the files of the folder. ``files`` (every path of the tree) joins the paths of
    ``sizes`` for that test and for telling folders from files in ``F:`` values.

    The name carries the parameters: ``adaptive-dir-50k-2m``, plus ``-hard<N>`` when
    ``hard_max_units`` is not ``4 * max_units`` and ``-nomnt`` without the override.
    """

    def __init__(self, sizes: Mapping[str, int] | None = None, *,
                 min_units: int = ADAPTIVE_MIN_UNITS, max_units: int = ADAPTIVE_MAX_UNITS,
                 respect_maintainers: bool = True, hard_max_units: int | None = None,
                 text: str | None = None, path: str | os.PathLike | None = None,
                 files: Iterable[str] | None = None):
        if hard_max_units is None:
            hard_max_units = ADAPTIVE_HARD_FACTOR * max_units
        if not 0 <= min_units <= max_units <= hard_max_units:
            raise ValueError("need 0 <= min_units <= max_units <= hard_max_units")
        self.min_units, self.max_units = min_units, max_units
        self.hard_max_units = hard_max_units
        self.respect_maintainers = respect_maintainers
        name = f"adaptive-dir-{format_units(min_units)}-{format_units(max_units)}"
        if not respect_maintainers:
            name += "-nomnt"
        elif hard_max_units != ADAPTIVE_HARD_FACTOR * max_units:
            name += f"-hard{format_units(hard_max_units)}"
        self.name = name

        self._sizes = {p: int(u) for p, u in (sizes or {}).items()}
        self._units: dict[str, int] = defaultdict(int)
        self._children: dict[str, set[str]] = defaultdict(set)
        for p, u in self._sizes.items():
            parts = p.split("/")
            parent = ""
            for i in range(1, len(parts) + 1):
                node = "/".join(parts[:i])
                self._children[parent].add(node)
                if i < len(parts):
                    self._units[node] += u
                parent = node
            self._units[""] += u
        self._protected = self._maintained_folders(text, path, files) if respect_maintainers else set()

        self._kept: dict[str, dict[str, str | None]] = {}
        self._decide("")

    def _maintained_folders(self, text, path, files) -> set[str]:
        if text is None and path is None:
            return set()
        universe = sorted(set(self._sizes) | set(files or ()))
        folders: dict[str, int] = defaultdict(int)
        for f in universe:
            parts = f.split("/")
            for i in range(1, len(parts)):
                folders["/".join(parts[:i])] += 1
        sections = parse_maintainers(_read(text, path))
        candidates: dict[int, set[str]] = {}
        for sid, sec in enumerate(sections):
            dirs = {g.rstrip("/") for g in sec.globs} & folders.keys()
            if dirs:
                candidates[sid] = dirs
        if not candidates:
            return set()
        matcher = _Matcher(sections, _dir_test(None, universe))
        sid_of = {id(sec): sid for sid, sec in enumerate(sections)}
        covered: dict[int, list[str]] = defaultdict(list)
        for f in universe:
            for sec in matcher.best(f):
                sid = sid_of[id(sec)]
                if sid in candidates:
                    covered[sid].append(f)
        out = set()
        for sid, dirs in candidates.items():
            got = covered.get(sid, [])
            for d in dirs:
                if len(got) == folders[d] and all(f.startswith(d + "/") for f in got):
                    out.add(d)
        return out

    def _is_split(self, node: str) -> bool:
        units = self._units.get(node)
        if units is None or units <= self.max_units or not self._children.get(node):
            return False
        return not (node in self._protected and units <= self.hard_max_units)

    def _size(self, node: str) -> int:
        return self._units[node] if node in self._units else self._sizes.get(node, 0)

    def _decide(self, d: str) -> bool:
        """Split ``d`` and its descendants; return False when ``d`` stays one subsystem."""
        if not self._is_split(d):
            return False
        kids = sorted(self._children[d])
        small = [c for c in kids if self._size(c) < self.min_units]
        big = [c for c in kids if self._size(c) >= self.min_units]
        if not big:
            return False
        if small and sum(self._size(c) for c in small) < self.min_units and len(big) > 1:
            leaves = [c for c in big if not self._is_split(c)]
            if leaves:
                big.remove(min(leaves, key=lambda c: (self._size(c), c)))
        kept: dict[str, str | None] = {}
        self._kept[d] = kept
        for c in big:
            kept[c] = None if self._decide(c) else c
        return True

    @staticmethod
    def _other(folder: str) -> str:
        return f"{folder or ROOT_LABEL}/{OTHER_LABEL}"

    def subsystems(self, path: str) -> list[str]:
        folder = ""
        if folder not in self._kept:
            return [ROOT_LABEL]
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            node = "/".join(parts[:i])
            kept = self._kept[folder]
            if node not in kept:
                return [self._other(folder)]
            label = kept[node]
            if label is not None:
                return [label]
            folder = node
        return [self._other(folder)]

    def units(self) -> dict[str, int]:
        """Units per subsystem over the paths of ``sizes``."""
        out: dict[str, int] = defaultdict(int)
        for p, u in self._sizes.items():
            out[self.subsystems(p)[0]] += u
        return dict(out)


NO_RECENT_PATCH = "(no recent patch)"
PATCHFLOW_TREE_LEVELS = ("top", "leaf")


class PatchflowTreeAdapter:
    """One subsystem per maintainer git tree (``kota.stages.patchflow_tree``).

    ``trees`` maps each file that a patch of the window touched to its tree. A file not in
    ``trees`` goes to the tree that most files of its folder have (ties: the tree id), else to
    ``NO_RECENT_PATCH``. ``path`` reads the ``source = 'patch'`` rows of this rule from a
    ``file_trees.parquet`` instead. The name is ``patchflow-tree-<level>-<years>y``.
    """

    def __init__(self, trees: Mapping[str, str] | None = None, *, path: str | os.PathLike | None = None,
                 level: str = "top", years: int = 2):
        if level not in PATCHFLOW_TREE_LEVELS:
            raise ValueError(f"level must be one of {PATCHFLOW_TREE_LEVELS}, not {level!r}")
        self.name = f"patchflow-tree-{level}-{years}y"
        self.level, self.years = level, years
        if trees is None:
            if path is None:
                raise ValueError(f"{self.name} needs trees or the path of file_trees.parquet")
            import duckdb

            rows = duckdb.connect().execute(
                "SELECT path, tree FROM read_parquet(?) WHERE rule = ? AND source = 'patch'",
                [str(path), self.name]).fetchall()
            if not rows:
                raise ValueError(f"{path} has no rows for {self.name}")
            trees = dict(rows)
        self._trees = dict(trees)
        votes: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for f, t in self._trees.items():
            votes[os.path.dirname(f)][t] += 1
        self._folder = {d: min(c.items(), key=lambda kv: (-kv[1], kv[0]))[0] for d, c in votes.items()}

    def source(self, path: str) -> str:
        """``patch``, ``folder`` or ``none``: how ``path`` got its tree."""
        if path in self._trees:
            return "patch"
        return "folder" if os.path.dirname(path) in self._folder else "none"

    def subsystems(self, path: str) -> list[str]:
        t = self._trees.get(path)
        if t is None:
            t = self._folder.get(os.path.dirname(path), NO_RECENT_PATCH)
        return [t]


ADAPTERS = {
    MaintainersListAdapter.name: MaintainersListAdapter,
    MaintainersSectionAdapter.name: MaintainersSectionAdapter,
    "top-dir": TopDirAdapter,
    PiloneMeirelles2026Adapter.name: PiloneMeirelles2026Adapter,
    "adaptive-dir": AdaptiveDirAdapter,
    "patchflow-tree": PatchflowTreeAdapter,
}

_ADAPTIVE_NAME = re.compile(r"adaptive-dir-(\d+[km]?)-(\d+[km]?)(?:-hard(\d+[km]?))?(-nomnt)?")
_PATCHFLOW_TREE_NAME = re.compile(r"patchflow-tree-(top|leaf)-(\d+)y")


def _name_kwargs(name: str, kwargs: dict, values: dict) -> None:
    for key, value in values.items():
        if kwargs.setdefault(key, value) != value:
            raise ValueError(f"{name!r} conflicts with {key}={kwargs[key]!r}")


def make_subsystem_adapter(name: str, **kwargs):
    """Build an adapter by name; ``top-dir-N`` is ``top-dir`` with ``depth=N``, and
    ``adaptive-dir-<min>-<max>[-hard<N>][-nomnt]`` is ``adaptive-dir`` with those settings, and
    ``patchflow-tree-<top|leaf>-<N>y`` is ``patchflow-tree`` with that level and window (it needs
    ``trees`` or ``path``)."""
    m = re.fullmatch(r"top-dir-(\d+)", name)
    if m:
        _name_kwargs(name, kwargs, {"depth": int(m.group(1))})
        name = "top-dir"
    m = _ADAPTIVE_NAME.fullmatch(name)
    if m:
        lo, hi, hard, nomnt = m.groups()
        values = {"min_units": parse_units(lo), "max_units": parse_units(hi),
                  "respect_maintainers": not nomnt}
        if hard:
            if nomnt:
                raise ValueError(f"{name!r}: -hard needs the MAINTAINERS override")
            values["hard_max_units"] = parse_units(hard)
        _name_kwargs(name, kwargs, values)
        name = "adaptive-dir"
    m = _PATCHFLOW_TREE_NAME.fullmatch(name)
    if m:
        _name_kwargs(name, kwargs, {"level": m.group(1), "years": int(m.group(2))})
        name = "patchflow-tree"
    try:
        cls = ADAPTERS[name]
    except KeyError:
        raise ValueError(f"unknown subsystem adapter {name!r}; known: {sorted(ADAPTERS)}") from None
    return cls(**kwargs)

"""File types of kernel paths, and the unit filters built on them.

Each path gets one type from an ordered list of path patterns: the first pattern that matches
decides, and a path that no pattern matches is ``other``. The approach follows gitdm's
FileTypeMap; no gitdm code or rule data is used. The rules below were written for KOTA from
the file names of the kernel tree itself (v7.3).

Types: ``code`` (C, Rust, assembly and parser sources), ``header`` (C headers), ``build``
(Makefile, Kbuild, Kconfig, defconfigs, linker scripts), ``documentation`` (``Documentation/``
and README-like files), ``devicetree`` (device tree sources, bindings and their headers),
``script`` (``scripts/`` and shell, Python, Perl and Coccinelle files), ``image`` and
``other``.

A unit filter names a set of types; ``all`` keeps every file.
"""

from __future__ import annotations

import re
from collections.abc import Callable

CODE, HEADER, BUILD, DOCUMENTATION, DEVICETREE, SCRIPT, IMAGE, OTHER = (
    "code", "header", "build", "documentation", "devicetree", "script", "image", "other")
TYPES = (CODE, HEADER, BUILD, DOCUMENTATION, DEVICETREE, SCRIPT, IMAGE, OTHER)

RULES: tuple[tuple[str, str], ...] = (
    (IMAGE, r"\.(png|jpe?g|gif|svg|ico|bmp|xpm|ppm|pbm|pgm|eps)$"),
    (DEVICETREE, r"\.(dts|dtsi|dtso)$"),
    (DEVICETREE, r"^Documentation/devicetree/"),
    (DEVICETREE, r"^include/dt-bindings/"),
    (DOCUMENTATION, r"^Documentation/"),
    (DOCUMENTATION, r"^LICENSES/"),
    (DOCUMENTATION, r"(^|/)((?i:readme)|TODO|CREDITS|MAINTAINERS|COPYING)([._-][^/]*)?$"),
    (DOCUMENTATION, r"\.(rst|txt|md|tex|[1-8])$"),
    (BUILD, r"(^|/)(Makefile|Kbuild|Kconfig|Build|Platform)([._-][^/]*)?$"),
    (BUILD, r"(^|/)([^/]*_)?defconfig$"),
    (BUILD, r"(^|/)configs/"),
    (BUILD, r"(^|/)config$"),
    (BUILD, r"\.(mk|lds|lds\.S|config|kunitconfig|toml)$"),
    (SCRIPT, r"^scripts/"),
    (SCRIPT, r"\.(sh|bash|py|pl|pm|awk|sed|tcl|rb|cocci|tc|bt)$"),
    (HEADER, r"\.(h|h_shipped)$"),
    (CODE, r"\.(c|rs|S|s|asm|cc|cpp|y|l|uc|fuc[0-9]*)$"),
)
_COMPILED = tuple((t, re.compile(p)) for t, p in RULES)

UNIT_FILTERS: dict[str, frozenset[str] | None] = {"all": None, CODE: frozenset({CODE})}


def filetype(path: str) -> str:
    """The type of ``path``: the type of the first rule that matches, else ``other``."""
    for t, rx in _COMPILED:
        if rx.search(path):
            return t
    return OTHER


def unit_filter(name: str) -> tuple[str, Callable[[str], bool]] | None:
    """``(name, keep)`` for the measure stage, or None for ``all``."""
    try:
        types = UNIT_FILTERS[name]
    except KeyError:
        raise ValueError(f"unknown unit filter {name!r}; known: {sorted(UNIT_FILTERS)}") from None
    if types is None:
        return None
    return name, lambda path: filetype(path) in types

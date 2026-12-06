"""gitdm ``treeplot`` images of a release for the explorer (``<run>/patchflow/gitdm/``).

The SVG comes from graphviz, with repository paths as labels. ``sanitize_svg`` rebuilds it from an
allowlist: shapes, text and presentation attributes only. It drops scripts, ``foreignObject``,
links (``<a>`` keeps its children), event handlers, ``id`` attributes (they would clash with the
page), ``style`` and every value with ``url(``, ``javascript:`` or a markup character.
``gitdm_view`` adds the facts of the README next to the image: the gitdm commit, the window and
the commands.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
ELEMENTS = {"svg", "g", "title", "path", "polygon", "polyline", "ellipse", "circle", "rect", "line", "text", "tspan"}
UNWRAP = {"a"}
ATTRS = {"class", "d", "points", "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "width", "height",
         "viewBox", "transform", "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-opacity",
         "fill-opacity", "opacity", "font-family", "font-size", "font-weight", "font-style", "text-anchor",
         "dominant-baseline", "preserveAspectRatio"}
BAD_VALUE = re.compile(r"url\s*\(|javascript:|expression\s*\(|[<>]|&#", re.I)
MAX_SVG = 2 * 1024 * 1024


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _copy(src: ET.Element, dst: ET.Element) -> None:
    for child in src:
        name = _local(child.tag)
        if name in UNWRAP:
            _copy(child, dst)
            continue
        if name not in ELEMENTS or name == "svg":
            continue
        node = ET.SubElement(dst, name, _attrs(child))
        node.text = child.text if name in ("title", "text", "tspan") else None
        _copy(child, node)
        node.tail = None


def _attrs(el: ET.Element) -> dict[str, str]:
    out = {}
    for k, v in el.attrib.items():
        k = _local(k)
        if k in ATTRS and not BAD_VALUE.search(v):
            out[k] = v
    return out


def sanitize_svg(text: str) -> str | None:
    """The SVG rebuilt from the allowlist, or None when it is not an SVG document."""
    if "<!ENTITY" in text.upper():
        return None
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text, flags=re.I)
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    if _local(root.tag) != "svg":
        return None
    out = ET.Element("svg", {"xmlns": SVG_NS, **_attrs(root)})
    _copy(root, out)
    return ET.tostring(out, encoding="unicode")


def _section(readme: str, title: str) -> str | None:
    m = re.search(rf"^## {re.escape(title)}\s*\n(.*?)(?=^## |\Z)", readme, re.S | re.M)
    return m.group(1).strip() if m else None


def readme_facts(readme: str, tag: str) -> dict:
    """The gitdm commit, the window and the command block of a gitdm README."""
    commit = re.search(r"gitdm[^\n]*?commit `([0-9a-f]{7,40})`", readme)
    window = re.search(rf"`patchflow-{re.escape(tag)}-gitdm\.svg`[^|\n]*\|\s*`([^`]+)`", readme)
    cmds = _section(readme, "Commands") or ""
    block = re.search(r"```(?:sh)?\n(.*?)```", cmds, re.S)
    return {"commit": commit.group(1) if commit else None, "window": window.group(1) if window else None,
            "commands": block.group(1).rstrip() if block else None, "tools": _section(readme, "Tools")}


def gitdm_view(run: Path) -> dict | None:
    """The sanitized treeplot SVG of ``run`` and the README facts, when they exist."""
    root = run / "patchflow" / "gitdm"
    svg_p = root / f"patchflow-{run.name}-gitdm.svg"
    if not svg_p.is_file() or svg_p.stat().st_size > MAX_SVG:
        return None
    svg = sanitize_svg(svg_p.read_text(errors="replace"))
    if svg is None:
        return None
    readme_p = root / "README.md"
    facts = readme_facts(readme_p.read_text(errors="replace"), run.name) if readme_p.is_file() else {}
    m = re.search(r'viewBox="([\d.\s-]+)"', svg)
    return {"svg": svg, "source": str(svg_p.relative_to(run)),
            "readme": str(readme_p.relative_to(run)) if readme_p.is_file() else None,
            "viewbox": [float(x) for x in m.group(1).split()] if m else None,
            "red": len(re.findall(r'<g class="node"><title>[^<]*</title><(?:polygon|ellipse)[^>]*stroke="red"', svg)),
            **facts}

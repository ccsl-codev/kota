"""Reference text of the explorer that changes with KOTA, not with the app: limits and adapters."""

from __future__ import annotations

import re
from pathlib import Path

ADAPTERS = {
    "cregit-tokens": "units are tokens of the source code; each token belongs to the commit that "
                     "added it, as cregit computes it",
    "git-blame-lines-c100": "units are lines; each line belongs to the commit that git blame -C100 "
                            "gives (moved and copied lines keep their first author)",
    "git-blame-lines-plain": "units are lines; each line belongs to the commit that plain git blame gives",
    "cregit-unify": "persons merged by name and e-mail (cregit-unify)",
    "pilone-alias-2026": "persons merged by the alias list of Pilone and Meirelles (pilone-alias-2026)",
    "dataset-person": "persons as the cregit dataset gives them (dataset-person)",
    "orgdb-4.9": "firms from the organization database v4.9 (orgdb-4.9)",
    "orgdb-4.9-parent": "same with subsidiaries rolled up to the top parent (orgdb-4.9-parent)",
    "dataset-firm": "firms as the cregit dataset gives them (dataset-firm)",
    "maintainers-list": "a subsystem is a mailing list (L:) of MAINTAINERS; this is a community",
    "maintainers-section": "a subsystem is a section of MAINTAINERS (a title with F: or N: lines)",
    "top-dir-2": "a subsystem is a folder two levels below the root (for example drivers/net)",
    "pilone-meirelles-2026": "the subsystems of Pilone and Meirelles (ICSME 2026)",
    "adaptive-dir": "a subsystem is a folder, split from the root down until each part holds at most "
                    "the upper size; the small parts of a split folder form <folder>/(other); a folder "
                    "that one MAINTAINERS section covers exactly stays whole up to 4 times the upper "
                    "size; sizes are cregit-tokens units (adaptive-dir-<lower>-<upper>, here 50 k and 2 M)",
    "patchflow-tree-top-2y": "a subsystem is a maintainer git tree: each file belongs to the tree that Linus "
                             "pulled that carried most of the patches touching it in the releases of the 2 "
                             "years before the tag (ties: more patches, the latest patch, the tree id); a file "
                             "with no patch in the window takes the tree of most files of its folder, else "
                             "(no recent patch) (kota.stages.patchflow_tree)",
    "patchflow-tree-leaf-2y": "as patchflow-tree-top-2y, with the tree that applied each patch (the leaf of "
                              "the merge walk) in place of the tree that Linus pulled",
    "share": "a holder is an expert of a file when it holds at least tau of the file's units",
    "doa-avelino-2016": "a holder is an expert of a file when its Degree of Authorship (Avelino et "
                        "al., ICPC 2016) is high enough",
}

LIMITATIONS = [
    ("History and attribution", "No pre-2005 history.",
     "KOTA uses the git history only, which starts at v2.6.12 (2005). All code from before 2005 "
     "belongs to the first git commit 1da177e4. On the person layer that commit is one holder; on "
     "the firm layer it is the pseudo id pre-git-import, which is not a firm. At v6.18 this is 4.8% "
     "of the lines (1.97 M lines in 8,025 files)."),
    ("History and attribution", "Surviving code only.",
     "Each release shows the code that is alive at its tag. Code that was deleted before the tag "
     "is not in that release's measures."),
    ("History and attribution", "Two attributions differ.",
     "cregit tokens and line blame (-C100 or plain) credit moved and copied code in different ways, "
     "so their numbers are not the same measure. A -C100 blame that runs longer than 3,600 s on one "
     "file falls back to plain blame (0 files at v7.3)."),
    ("History and attribution", "Bad author dates.",
     "One commit in the kernel history has an author date in 2085. Queries on the latest author "
     "time must filter it."),
    ("Identity and firms", "Undated affiliation.",
     "The organization database v4.9 has no dates: an e-mail domain keeps one organization in all "
     "releases. A developer who changes employer but keeps a kernel.org or gmail address is not "
     "seen to move. This limits the change over releases."),
    ("Identity and firms", "Code with no firm.",
     "At the ICSME tip (2f0c1cf7), with orgdb-4.9, 9.6% of the tokens come from free mail "
     "providers, 10.0% from independent developers and 7.7% from the pre-git import. Firm coverage "
     "is 72.8%."),
    ("Identity and firms", "Person merges.",
     "cregit-unify merges by name and by shared e-mail. Against the kernel .mailmap, 5.7% of its "
     "persons with 2 or more addresses are split in two, and 0.3% of cregit persons are 2 or more "
     "people. Two people with the same name are one person."),
    ("Identity and firms", "Parent roll-up changes firm numbers.",
     "orgdb-4.9-parent joins subsidiaries to their top parent. Kernel firm-TF is 18 without it and "
     "13 with it; netdev firm-TF is 17 and 11. Every result must name the affiliation adapter."),
    ("Metrics", "Truck factor ties.",
     "The greedy loop must break ties. KOTA breaks them by units (more units first), then by holder "
     "id, so a new pseudonym key gives the same result. The ICSME page broke ties by holder id "
     "only. The kernel person-TF is 654 with the KOTA rule and 655 with the ICSME rule; 24 "
     "communities change person-TF and 9 change firm-TF."),
    ("Metrics", "Expert fallback.",
     "When no holder reaches 5% of a file, the largest holder is its expert. This copies the code "
     "behind the published ICSME numbers (fallback_largest, on by default)."),
    ("Metrics", "Owner thresholds.",
     "Major owners use strictly more than 50%, as the Pilone & Meirelles code does (their paper "
     "says at least 50%). The Pony Factor uses at least 50%. On an exact half, major owners are one "
     "more than the Pony Factor."),
    ("Metrics", "Local metrics.",
     "The files table gives the first and last author time and the commits of the surviving units "
     "only. Creation date, last change and commit counts over the full history need the git log; "
     "they are not in the table yet."),
    ("Metrics", "Firm DOA is our extension.",
     "Avelino et al. (ICPC 2016, section III-A, step 4) define the Degree of Authorship for "
     "developers. KOTA also applies it to firms: FA is 1 if the author of the creating commit maps "
     "to the firm, DL counts the changes by the firm's developers, and AC counts all other changes, "
     "non-firm pseudo holders included. The 0.75 and 3.293 bounds are the paper's, not validated for "
     "firms. Pseudo holders are never firm authors."),
    ("Metrics", "DOA history is approximate.",
     "The DOA rule reads git log --no-merges --find-renames from the tag. Renames made only in "
     "merges break a file's trace. git's default rename limit skips inexact rename detection in "
     "very large commits. The 2005 import commit counts as the creation (FA = 1) of every file it "
     "holds."),
]

_ITEM = re.compile(r"^(\d+)\.\s+\*\*(.+?)\*\*\s*(.*)$")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def _plain(text: str) -> str:
    text = _LINK.sub(r"\1", text)
    text = text.replace("`", "")
    text = re.sub(r"\s*Source:.*?(?=(Decision|$))", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_limitations(markdown: str) -> list[dict]:
    """The numbered items of a LIMITATIONS.md, with the ``##`` heading above each."""
    items: list[dict] = []
    group = ""
    for line in markdown.splitlines():
        if line.startswith("## "):
            group = line[3:].strip()
            continue
        m = _ITEM.match(line)
        if m:
            items.append({"n": int(m.group(1)), "group": group, "title": m.group(2).strip(),
                          "text": m.group(3)})
        elif items and line.startswith("   ") and line.strip():
            items[-1]["text"] += " " + line.strip()
    for it in items:
        it["text"] = _plain(it["text"])
    return items


def limitations(path: Path | None = None) -> list[dict]:
    if path is not None and Path(path).is_file():
        items = parse_limitations(Path(path).read_text())
        if items:
            return items
    return [{"n": i, "group": g, "title": t, "text": x} for i, (g, t, x) in enumerate(LIMITATIONS, 1)]

"""Reference text of the explorer that changes with KOTA, not with the app: limits and adapters."""

from __future__ import annotations

import re
from pathlib import Path

ADAPTERS = {
    "cregit-tokens": "authorship concentration (surviving code at the tag): units are tokens of the "
                     "source code; each token belongs to the commit that added it, as cregit computes it",
    "git-blame-lines-c100": "authorship concentration (surviving code at the tag): units are lines; each "
                            "line belongs to the commit that git blame -C100 gives (moved and copied lines "
                            "keep their first author)",
    "git-blame-lines-plain": "authorship concentration (surviving code at the tag): units are lines; each "
                             "line belongs to the commit that plain git blame gives",
    "history-token-lineages": "contribution concentration (activity; date window: the whole history up to "
                              "the tag): units are token lineages of the token history (a token and "
                              "its moves count once), alive or deleted; each lineage belongs to the commit "
                              "of its first birth. Deleted code counts the same as surviving code. A deleted "
                              "file takes the subsystems of its nearest folder that exists at the tag, else "
                              "(deleted path), also in the extra subsystem rules and the code unit filter. "
                              "The expert-rule sweep (the τ values and the DOA rule), the age slices and the "
                              "heat tree do not apply",
    "history-commits": "contribution concentration (activity; date window: the whole history up to the "
                       "tag): a unit is one file change, a commit that added or removed tokens of "
                       "one file (moves too); a commit that changes n files counts n times. Deleted files "
                       "count the same as files at the tag, and take the subsystems of their nearest "
                       "folder that exists at the tag, else (deleted path), also in the extra subsystem "
                       "rules and the code unit filter. The truck factor counts the commits of each file. "
                       "The expert-rule sweep (the τ values and the DOA rule), the age slices and the heat "
                       "tree do not apply",
    "cregit-unify": "persons merged by name and e-mail (cregit-unify)",
    "pilone-alias-2026": "persons merged by the alias list of Pilone and Meirelles (pilone-alias-2026)",
    "pilone-alias-2026-exact": "persons merged as in pilone-alias-2026, with exact limit tests "
                               "(pilone-alias-2026-exact)",
    "dataset-person": "persons as the cregit dataset gives them (dataset-person)",
    "orgdb-4.9": "firms from the organization database v4.9 (orgdb-4.9)",
    "orgdb-4.9-parent": "same with subsidiaries rolled up to the top parent (orgdb-4.9-parent)",
    "dataset-firm": "firms as the cregit dataset gives them (dataset-firm)",
    "maintainers-list": "a subsystem is a mailing list (L:) of MAINTAINERS; this is a community",
    "maintainers-section": "a subsystem is a section of MAINTAINERS (a title with F: or N: lines)",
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
     "The attributions cregit-tokens, git-blame-lines-c100 and git-blame-lines-plain show the code "
     "that is alive at the tag (authorship concentration). Code that was deleted before the tag "
     "is not in their measures. The attributions history-token-lineages and history-commits count "
     "the activity up to the tag, deleted code too (contribution concentration; date window: the "
     "whole history up to the tag)."),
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


ADELMAN_1969 = ('M. A. Adelman, "Comment on the \'H\' Concentration Measure as a Numbers-Equivalent", '
                "The Review of Economics and Statistics 51(1), 1969, p. 99, doi:10.2307/1926955")

MEANINGS = {
    "units": "The units of the subsystem at the release tag. On the firm layer, the firm units: the "
             "units of the pseudo holders are left out.",
    "holders": "The persons or firms that hold at least 1 unit of the subsystem. Holders with 0 units "
               "are dropped: they are not counted in any measure.",
    "tf": "The truck factor is the number of holders that KOTA removes, one by one, until more than "
          "half of the files have no expert. Each step removes the holder who is the only expert of the "
          "most files; when no holder is the only expert of a file, the expert of the most files. A "
          "higher value means that more holders are removed before more than half of the "
          "files have no expert.",
    "ef": "The fewest holders, largest first, whose units together reach at least 50% of the kept "
          "units. On the person layer it is the Pony Factor; on the firm layer it is the Elephant "
          "Factor. A higher value means that more holders together hold half of the units.",
    "major": "The fewest holders, largest first, whose units together are strictly more than 50% of "
             "the kept units. On an exact half it is 1 more than the Pony Factor or the Elephant Factor.",
    "hhi": "The Herfindahl-Hirschman index (HHI) is the sum of the squared unit shares of the holders. "
           "It is 1 when one holder has all units and goes toward 0 when many holders have small shares. "
           "N holders with equal shares give HHI = 1/N. A higher value means fewer equal holders.",
    "eff": "Effective holders = 1 / HHI: the number of holders with equal shares that give the same "
           "HHI (the numbers-equivalent of the HHI, " + ADELMAN_1969 + "). The value is from 1 to the "
           "number of holders. It is equal to the number of holders only when all shares are equal. "
           "A higher value means more equal holders.",
    "gini": "The Gini coefficient compares the units of each holder with the units of each other holder. "
            "It is 0 when all holders have the same units. With n holders (2 or more) it stays below "
            "(n - 1)/n and comes near that value when one holder has nearly all units. Two equal holders and 1,000 equal holders both give 0.",
    "cr1": "CR1 is the share of the kept units that the largest holder holds.",
    "cr4": "CR4 is the share of the kept units that the 4 largest holders hold together. With 4 holders "
           "or fewer it is 100%.",
    "cr10": "CR10 is the share of the kept units that the 10 largest holders hold together. With 10 "
            "holders or fewer it is 100%.",
    "coverage": "Firm coverage is the share of the units of the subsystem that firms hold: firm units / all "
                "units. The pseudo holders (independent, free-provider, unknown, pre-git-import) are not firms, "
                "so their units are not firm units. Firm coverage tells how much of the code the firm-layer "
                "measures count. It does not tell how the units spread over the firms.",
    "ratio": "The ratio is person-TF / firm-TF. It is empty when firm-TF is 0. It is 1 when person-TF and "
             "firm-TF are equal. A higher value means that more persons than firms are removed before more "
             "than half of the files have no expert.",
    "log2_ratio": "The log2 ratio is log2(person-TF / firm-TF). It is 0 when person-TF = firm-TF, 1 when "
                  "person-TF is 2 times firm-TF, and below 0 when person-TF < firm-TF. It is empty when "
                  "person-TF or firm-TF is 0. It has the same order as the ratio.",
    "reversed": "Reversed means person-TF < firm-TF: fewer persons than firms are removed before more than "
                "half of the files have no expert. It is a yes or no value, so it has no position.",
    "alltime": "All-time values count every token that was ever added to the code and reached the mainline, "
               "alive or deleted at the tag. Surviving values count the tokens alive at the tag. Both come "
               "from the full token history, with the same measures as the other pages.",
    "tokens": "Tokens ever added, alive at the tag and deleted: counts of tokens of the full token history. "
              "Deleted share = deleted tokens / tokens ever added.",
    "self_deletion": "Self-deletion: of the removed tokens of firm code, the share that the same firm removed "
                     "(same firm / firm code). Removed by their author: the share of the removed tokens that the "
                     "person who added them removed.",
    "fate": "Fate of the code of a group of holders: of the tokens that the group added, the shares that are "
            "alive, removed by the same firm, removed by another firm, removed by a non-firm, and removed with "
            "no known remover. Leavers have no commit in the months before the tag; active holders have one.",
    "survival": "Survival ratio of a holder: the tokens of the holder that are alive at the tag (surviving "
                "units) / the tokens that the holder ever added (contributed units). Both counts are token "
                "lineages of the full token history, with the credit to the first birth, so they count the same "
                "unit and the ratio is from 0 to 1. It is 1 when all tokens of the holder are alive and 0 when "
                "none are. A holder with 0 tokens added has no ratio (none). The surviving count is the token "
                "lineages alive at the tag, not the surviving code of cregit-tokens or of the blame values. "
                "KOTA sets no limit on it.",
    "slice": "An age slice holds the surviving units whose author time is in one period. The measures of a "
             "slice use the units of that slice only, with the same definitions as for the whole subsystem.",
    "slice_share": "Share of a slice: the units of the slice / all units of the subsystem.",
    "top_firm_share": "Share of the largest firm: the units (or commits, or trailers) of the firm with the most "
                      "/ those of all firms. It is CR1 on the firm layer for that count.",
    "commits": "Commits: the commits of the year that change at least one file of the subsystem, merges "
               "left out.",
    "active": "Active holders: the persons or firms with at least 1 commit in the year that changes a file of "
              "the subsystem.",
    "top1_commits": "Share of the top firm: the commits of the firm with the most commits in the year / the "
                    "commits of all firms in the year (pseudo holders left out). It is CR1 on commits.",
    "trailers": "Trailers: the count of trailer lines of one kind (for example Reviewed-by) in the commits "
                "of the subsystem.",
    "trailer_ef": "Persons or firms with 50%: the fewest holders, largest first, whose trailers together "
                  "reach at least 50% of the trailers. It is the Pony Factor or the Elephant Factor on trailers.",
    "self_review": "Self-review share = same firm / firm pairs. Firm pairs are the trailers where the "
                   "reviewer and the author both map to a firm and the reviewer is not the author.",
    "pf_folder": "The PF of a folder is the Pony Factor (persons) or the Elephant Factor (firms) of the units "
                 "of all files below the folder: the fewest holders whose units reach at least 50% of them.",
    "patches": "Patches: the non-merge commits of the release window that change at least one file of the "
               "subsystem.",
    "trees": "Trees: the git trees that carried the patches of the subsystem into the mainline. The hop "
             "\"applied\" takes the tree that applied the patch; the hop \"top\" takes the tree that sent it "
             "to the mainline.",
    "top_tree_share": "Top tree share: the patches that the tree with the most patches carried / all patches "
                      "of the subsystem.",
    "owner_holders": "Holders of a patch flow row: the owners of the trees that carried the patches (persons, "
                     "or their firms on the firm layer). The truck factor, the Elephant Factor, the HHI, the "
                     "effective holders and the top share of the row use the patches of each owner as units.",
    "alignment": "Overlap, cosine, top match, code share of owner firms and owner share of code firms compare "
                 "the firm shares of the code with the firm shares of the tree owners. Overlap is the sum of "
                 "the smaller of the two shares of each firm; cosine is the cosine of the two share vectors; "
                 "top match is yes when the largest firm is the same for both.",
    "same_firm_share": "Same-firm share: the patches whose author firm is the owner firm of the tree they "
                       "flowed out by / the patches with a firm owner (the base).",
    "top10_share": "Share of the 10 largest: the count (changesets, lines or trailers) of the 10 firms or the "
                   "10 persons with the most / the whole count. For firms the pseudo holders are not among the 10, "
                   "but their count is in the whole count. It is CR10 on that count.",
}

MEANING_NAMES = {
    "units": "units", "holders": "holders", "tf": "truck factor (TF)", "ef": "Pony Factor / Elephant Factor",
    "major": "major owners", "hhi": "HHI", "eff": "effective holders (1/HHI)", "gini": "Gini",
    "cr1": "CR1", "cr4": "CR4", "cr10": "CR10", "coverage": "firm coverage", "ratio": "ratio",
    "log2_ratio": "log2 ratio", "reversed": "reversed", "alltime": "all-time and surviving",
    "tokens": "tokens added, alive, deleted", "self_deletion": "self-deletion and removal by the author",
    "fate": "fate of the code", "survival": "survival ratio", "slice": "age slice", "slice_share": "share of a slice",
    "top_firm_share": "share of the largest firm", "commits": "commits", "active": "active holders",
    "top1_commits": "share of the top firm (commits)", "trailers": "trailers",
    "trailer_ef": "persons or firms with 50%", "self_review": "self-review share", "pf_folder": "PF of a folder",
    "patches": "patches", "trees": "trees and hops", "top_tree_share": "top tree share",
    "owner_holders": "holders of a patch flow row", "alignment": "overlap, cosine and top match",
    "same_firm_share": "same-firm share", "top10_share": "share of the 10 largest",
}

POSITION = ("Position: rank r of n compares the value of the subsystem with the values of all subsystems "
            "of the same subsystem rule, release, attribution, identity, affiliation, unit filter and "
            "layer, not only the included ones. Rank 1 holds the highest value. Subsystems with the same "
            "value share one rank (a tie), and the next rank skips the shared places. Percentile = "
            "(subsystems with a lower value + half of the subsystems with the same value) / n. The "
            "comparisons use exact values (integers, and fractions of integer units), not rounded "
            "decimals. The positions that the page computes (the truck factor of another expert rule, the "
            "ratio, and the measures of the History and patch flow tables) compare integers or fractions "
            "of integers in the same way. A subsystem with no holder on a layer has no position on that layer. The position "
            "states an order only; KOTA sets no limit on it.")

EQUAL_HOLDERS = ("Equal-holders unit: \"behaves like N equal holders\" means that N holders with equal "
                 "shares give the same HHI as the real holders (N = 1 / HHI, effective holders). N is "
                 "not a count of persons or firms; the counts are in the row \"holders\".")

HOLDER_RULE = "A holder has at least 1 unit. Holders with 0 units are dropped from the counts and from every measure."

KERNEL_POSITION = ("Kernel-wide values have no position. A position compares the value of one subsystem with "
                   "the values of the other subsystems of the rule; the kernel-wide row is one value, not a "
                   "member of that population.")

SELECTION_POSITION = ("The values of the selection have no position. They come from the units of the included "
                      "subsystems summed together, so they are one value, not the value of one subsystem "
                      "among the others.")

DECIMAL_ONLY = ("Some values have no position: the run tables hold them as rounded decimals only, with no "
                "integer counts to compute them from. KOTA does not order rounded decimals, so it shows no "
                "rank for them.")

FOLDER_POSITION = ("Position of a folder: rank r of n compares the value of the folder with the values of all "
                   "folders of the tree table at the same depth. A folder is not a subsystem of a rule, so the "
                   "page compares folders with folders. Rank 1 holds the highest value; ties share a rank.")

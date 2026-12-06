"""The History block of the explorer (kota.site.alltime) and the gitdm treeplot image (kota.site.gitdm)."""

from __future__ import annotations

import json

import duckdb
import pytest
from test_site import PERSONS, _write, block, decode, make_run
from test_site_views import make_flow

from kota.site import build as site
from kota.site.alltime import OTHER, matrix
from kota.site.gitdm import gitdm_view, readme_facts, sanitize_svg

K = {"release": "vt", "attribution": "cregit-history-moves", "credit": "origin", "identity": "cregit-unify"}
RULES = ("maintainers-list", "maintainers-section")
FIRMS = ["acme", "globex", "initech", "hooli", "umbrella", "wayne", "stark", "tyrell"]
# (subsystem, holder, layer, added, alive)
CONTRIB = [("(all)", "acme", "firm", 600, 400), ("(all)", "globex", "firm", 300, 100), ("(all)", "independent", "firm", 100, 20),
           ("(all)", PERSONS[0], "person", 700, 450), ("(all)", PERSONS[1], "person", 300, 70),
           ("net", "acme", "firm", 500, 350), ("net", PERSONS[0], "person", 500, 350),
           ("(deleted path)", PERSONS[1], "person", 40, 0), ("(deleted path)", "globex", "firm", 40, 0)]


def _metrics(aff, rule, sub, layer, k):
    row = {**K, "affiliation": aff, "tie_break": "units", "subsystem_rule": rule, "subsystem": sub, "layer": layer,
           "expert_rule": "share", "tau": 0.05}
    for w, base in (("alltime", 10 + k), ("surviving", 5 + k)):
        row.update({f"{w}_files": 3, f"{w}_units": base * 10, f"{w}_holders": base, f"{w}_units_all": base * 10,
                    f"{w}_coverage": 1.0, f"{w}_truck_factor": base, f"{w}_elephant_factor": 2, f"{w}_hhi": 0.25,
                    f"{w}_effective_holders": 4.0, f"{w}_gini": 0.5, f"{w}_major_owners": 1, f"{w}_minor_owners": 2,
                    f"{w}_pony_factor": 3 if layer == "person" else None,
                    f"{w}_tf_ratio": 0.5 if layer == "firm" else None, f"{w}_log2_ratio": -1.0 if layer == "firm" else None})
    return row


def make_alltime(run, affs=("orgdb-4.9", "orgdb-4.9-parent")):
    root = run / "history-views" / "alltime"
    for aff in affs:
        d = root / aff
        a = {**K, "affiliation": aff}
        _write(d / "contribution.parquet", [
            {**a, "subsystem_rule": rule, "subsystem": sub, "layer": layer, "holder": h, "is_firm": h in FIRMS,
             "added": ad, "alive": al, "deleted": ad - al, "deleted_share": (ad - al) / ad, "added_share": 0.5, "alive_share": 0.5}
            for rule in RULES for sub, h, layer, ad, al in CONTRIB])
        _write(d / "metrics.parquet", [_metrics(aff, rule, sub, layer, k) for rule in RULES
                                       for sub in ("(all)", "net", "(deleted path)") for k, layer in enumerate(("person", "firm"))])
        dels = [("acme", "acme", 150), ("globex", "acme", 50), ("acme", "globex", 120), ("independent", "globex", 80),
                ("(no remover)", "acme", 7)] + [(f, "acme", 10 - k) for k, f in enumerate(FIRMS[2:])]
        _write(d / "deletions.parquet", [
            {**a, "subsystem_rule": rule, "subsystem": sub, "remover": r, "original": o, "remover_is_firm": r in FIRMS,
             "original_is_firm": o in FIRMS, "removed": n, "share_of_original": 0.1}
            for rule in RULES for sub in ("(all)", "net") for r, o, n in dels])
        _write(d / "self_deletion.parquet", [
            {**a, "subsystem_rule": rule, "subsystem": sub, "removed": 480, "removed_firm_code": 400, "same_firm": 150,
             "same_firm_share": 0.375, "same_person": 90, "no_remover": 7} for rule in RULES for sub in ("(all)", "net")])
        _write(d / "fate.parquet", [
            {**a, "subsystem_rule": rule, "subsystem": sub, "layer": layer, "group": g, "holders": 2, "units": 100,
             "alive": 50, "same_firm": 10, "other_firm": 20, "unaffiliated": 15, "no_remover": 5, "alive_share": 0.5,
             "same_firm_share": 0.1, "other_firm_share": 0.2, "unaffiliated_share": 0.15, "no_remover_share": 0.05}
            for rule in RULES for sub in ("(all)", "net") for layer in ("person", "firm") for g in ("leaver", "active")])
        fh = [{**a, "layer": layer, "holder": h, "is_firm": h in FIRMS, "last_commit": "2024-05-01 00:00:00",
               "leaver": h in (PERSONS[1], "globex"), "added": ad, "alive": al, "same_firm": 1, "other_firm": 2,
               "unaffiliated": 3, "no_remover": 0, "removed_same_person": 4}
              for sub, h, layer, ad, al in CONTRIB if sub == "(all)"]
        _write(d / "fate_holders.parquet", fh)
        p = d / "fate_holders.parquet"
        with duckdb.connect() as con:
            con.execute(f"COPY (SELECT * REPLACE (last_commit::TIMESTAMP AS last_commit) FROM '{p}') TO '{p}.t' (FORMAT parquet)")
        (d / "fate_holders.parquet.t").replace(p)
    (root / "stats.json").write_text(json.dumps({
        "tag_time": "2026-10-18T23:14:58", "leaver_cutoff": "2025-10-18T23:14:58", "leaver_months": 12,
        "tokens": {"added": 1000, "alive": 520, "no_remover": 7}, "paths": {"all": 9, "at_tag": 5},
        "path_sources": {r: {"tag": 5, "folder": 3, "none": 1} for r in RULES}}))


SVG = """<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">
<svg width="200pt" height="100pt" viewBox="0.00 0.00 200.00 100.00" xmlns="http://www.w3.org/2000/svg"
 xmlns:xlink="http://www.w3.org/1999/xlink" onload="evil()">
<g id="graph0" class="graph" transform="translate(4 96)"><title>mainline</title>
<script>alert(1)</script>
<g id="node1" class="node"><title>$KORG/net/net-next</title>
<polygon fill="none" stroke="red" points="0,0 10,0 10,10" onclick="evil()"/>
<text text-anchor="middle" x="5" y="5" font-family="Times-Roman" font-size="14.00">$KORG/net/net-next</text></g>
<a xlink:href="https://example.org/x"><g class="node"><title>t2</title><ellipse fill="none" stroke="black" cx="1" cy="1" rx="2" ry="2"/></g></a>
<rect width="5" height="5" fill="url(https://example.org/p)" style="fill:red"/>
<foreignObject><div>x</div></foreignObject><image href="https://example.org/i.png"/>
</g></svg>
"""
README = """---
author: someone
---

## Tools

- gitdm: commit `78325ccd38c97e5bc6f812406c29e059c6f3b226`.

## Commands

```sh
git log --pretty="%H %P" v0.9..vt > work/log.txt
```

## Windows

| Output | Window | Commits in log |
|---|---|---|
| `patchflow-vt-gitdm.svg` / `.gv` | `v0.9..vt` | 12 |
"""


@pytest.fixture
def histpage(tmp_path):
    run = make_run(tmp_path / "runs")
    make_alltime(run)
    make_flow(run)
    g = run / "patchflow" / "gitdm"
    g.mkdir(parents=True)
    (g / "patchflow-vt-gitdm.svg").write_text(SVG)
    (g / "README.md").write_text(README)
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    html = out.read_text()
    return html, decode(html)["releases"][0], block(html, "kota-alltime", "vt")["alltime"]


def _rows(t: dict) -> list[dict]:
    cols = list(t)
    return [dict(zip(cols, v)) for v in zip(*(t[c] for c in cols))]


def test_alltime_block_is_lazy(histpage):
    html, rel, at = histpage
    assert rel["alltime"] == {"lazy": True, "source": ["history-views/alltime/orgdb-4.9", "history-views/alltime/orgdb-4.9-parent"],
                              "affs": ["orgdb-4.9", "orgdb-4.9-parent"], "rules": list(RULES)}
    assert html.count('class="kota-alltime"') == 1
    assert at["meta"]["leaver_months"] == 12 and at["meta"]["tokens"]["added"] == 1000


def test_alltime_subsystem_rows(histpage):
    _, rel, at = histpage
    a = at["affs"]["orgdb-4.9"]
    assert (a["attribution"], a["credit"], a["identity"], a["tau"], a["detail"]) == ("cregit-history-moves", "origin", "cregit-unify", 0.05, True)
    t = a["rules"]["maintainers-list"]
    rows = {r["i"]: r for r in _rows(t["subs"])}
    net = rel["names"]["maintainers-list"].index("net")
    # totals from the person layer; -1 is the kernel and -2 the deleted paths
    assert (rows[-1]["added"], rows[-1]["alive"], rows[-1]["deleted"]) == (1000, 520, 480)
    assert (rows[net]["added"], rows[-2]["added"], rows[-2]["alive"]) == (500, 40, 0)
    # all-time next to surviving, person (k = 0) and firm (k = 1) layers
    k = rows[-1]
    assert (k["a_p_tf"], k["s_p_tf"], k["a_f_tf"], k["s_f_tf"]) == (10, 5, 11, 6)
    assert (k["a_p_pony"], k["a_f_ef"], k["a_f_ratio"], k["a_f_log2"], k["a_p_ratio"] if "a_p_ratio" in k else None) == (3, 2, 0.5, -1.0, None)
    sd = {r["i"]: r for r in _rows(t["selfdel"])}
    assert sd[-1] == {"i": -1, "removed": 480, "firm_code": 400, "same_firm": 150, "same_firm_share": 0.375,
                      "same_person": 90, "no_remover": 7}
    fate = {r["i"]: r for r in _rows(t["fate"]["firm|leaver"])}
    assert set(t["fate"]) == {"person|leaver", "person|active", "firm|leaver", "firm|active"}
    assert (fate[net]["h"], fate[net]["u"], fate[net]["alive"], fate[net]["other"], fate[net]["unaff"]) == (2, 100, 0.5, 0.2, 0.15)


def test_alltime_matrix_and_pairs(histpage):
    _, rel, at = histpage
    t = at["affs"]["orgdb-4.9"]["rules"]["maintainers-section"]
    net = rel["names"]["maintainers-section"].index("net")
    firm = lambda f: "other" if f == OTHER else rel["firm_ids"][f]  # noqa: E731
    j = t["mats"]["i"].index(net)
    cats = [firm(f) for f in t["mats"]["f"][j]]
    # 6 firms for a subsystem (by tokens removed or lost), then the non-firm, then the other firms
    assert cats == ["acme", "globex", "initech", "hooli", "umbrella", "wayne", "independent", "other"]
    m, n = t["mats"]["m"][j], len(cats)
    cell = lambda r, o: m[cats.index(r) * n + cats.index(o)]  # noqa: E731
    assert (cell("acme", "acme"), cell("globex", "acme"), cell("acme", "globex"), cell("independent", "globex")) == (150, 50, 120, 80)
    assert cell("other", "acme") == 6 + 5 and sum(m) == 150 + 50 + 120 + 80 + sum(range(5, 11))  # no remover left out
    k = t["mats"]["i"].index(-1)
    assert [firm(f) for f in t["mats"]["f"][k]][-1] == "independent"  # the kernel keeps 10 firms: no other group
    pairs = [(firm(r["r"]), firm(r["o"]), r["n"]) for r in _rows(t["pairs"]) if r["i"] == net]
    assert pairs[:2] == [("acme", "globex", 120), ("globex", "acme", 50)]
    assert all(r != o and "independent" not in (r, o) for r, o, _ in pairs) and len(pairs) == 8


def test_alltime_detail_only_for_the_default_affiliation(histpage):
    _, _, at = histpage
    p = at["affs"]["orgdb-4.9-parent"]
    assert p["detail"] is False
    t = p["rules"]["maintainers-list"]
    assert t["mats"]["i"] == [-1] and set(t["pairs"]["i"]) == {-1}
    assert len(t["subs"]["i"]) == 3


def test_alltime_holders_are_anonymous(histpage):
    html, rel, at = histpage
    h = at["affs"]["orgdb-4.9"]["holders"]
    firms = _rows(h["firm_top"])
    assert [rel["firm_ids"][r["firm"]] for r in firms] == ["acme", "globex", "independent"]
    assert firms[1]["leaver"] is True and firms[1]["last_year"] == 2024
    persons = _rows(h["person_top"])
    assert [(r["rank"], r["added"], r["firm"]) for r in persons] == [(1, 700, None), (2, 300, None)]
    assert [r["rank"] for r in _rows(h["person_leavers"])] == [1]
    assert (h["person_count"], h["person_leaver_count"], h["firm_count"], h["firm_leaver_count"]) == (2, 1, 3, 1)
    text = json.dumps(at)
    assert not any(p in text for p in PERSONS) and not any(p in html for p in PERSONS)


def test_no_alltime_gives_no_block(tmp_path):
    make_run(tmp_path / "runs")
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    html = out.read_text()
    assert decode(html)["releases"][0]["alltime"] is None and 'class="kota-alltime"' not in html


def test_matrix_groups_the_other_firms():
    pairs = {("a", "b"): 5, ("c", "a"): 2, ("d", "a"): 1, ("unknown", "a"): 4, ("a", "pre-git-import"): 3}
    fid = {"a": 0, "b": 1, "c": 2, "d": 3, "unknown": 4, "pre-git-import": 5}.get
    cats, m = matrix(pairs, {"a": True, "b": True, "c": True, "d": True, "unknown": False, "pre-git-import": False}, 2, fid)
    assert cats == [0, 1, 5, 4, OTHER]
    n = len(cats)
    assert m[0 * n + 1] == 5 and m[4 * n + 0] == 3 and m[3 * n + 0] == 4 and m[0 * n + 2] == 3 and sum(m) == 15


def test_sanitize_svg_keeps_shapes_and_text_only():
    out = sanitize_svg(SVG)
    for bad in ("script", "alert", "onload", "onclick", "evil", "href", "example.org", "foreignObject", "image",
                "url(", "style", 'id="'):
        assert bad not in out, bad
    assert out.startswith('<svg xmlns="http://www.w3.org/2000/svg"') and 'viewBox="0.00 0.00 200.00 100.00"' in out
    assert '<polygon fill="none" stroke="red" points="0,0 10,0 10,10" />' in out
    assert "<title>$KORG/net/net-next</title>" in out and "<ellipse" in out  # the link keeps its children
    assert '<rect width="5" height="5" />' in out
    assert sanitize_svg("<html><body/></html>") is None and sanitize_svg("not xml") is None
    assert sanitize_svg('<!DOCTYPE x [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>') is None


def test_readme_facts():
    f = readme_facts(README, "vt")
    assert (f["commit"], f["window"]) == ("78325ccd38c97e5bc6f812406c29e059c6f3b226", "v0.9..vt")
    assert f["commands"].startswith("git log") and "gitdm" in f["tools"]


def test_gitdm_image_is_in_the_patchflow_block(histpage):
    html, rel, _ = histpage
    assert rel["patchflow"]["gitdm"] is True
    g = block(html, "kota-patchflow", "vt")["patchflow"]["gitdm"]
    assert g["source"] == "patchflow/gitdm/patchflow-vt-gitdm.svg" and g["readme"] == "patchflow/gitdm/README.md"
    assert g["viewbox"] == [0.0, 0.0, 200.0, 100.0] and g["red"] == 1 and g["window"] == "v0.9..vt"
    assert "<script" not in g["svg"] and "onclick" not in g["svg"]
    assert "<script>alert" not in html


def test_gitdm_view_without_the_image(tmp_path):
    assert gitdm_view(tmp_path) is None

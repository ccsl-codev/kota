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


def test_exact_sums_and_ranks_of_the_alltime_rows(tmp_path):
    from fractions import Fraction

    from kota.metrics.position import ranks
    from kota.site.alltime import RANKED, exact_row, exact_sums
    p = tmp_path / "contribution.parquet"
    # (subsystem, holder, layer, added, alive); "independent" is not a firm
    data = [("a", "acme", "firm", 6, 2), ("a", "globex", "firm", 2, 2), ("a", "independent", "firm", 9, 9),
            ("a", PERSONS[0], "person", 6, 2), ("a", PERSONS[1], "person", 2, 0),
            ("b", "acme", "firm", 3, 3), ("b", "globex", "firm", 3, 3), ("b", PERSONS[0], "person", 4, 4)]
    _write(p, [{**K, "affiliation": "orgdb-4.9", "subsystem_rule": "r", "subsystem": s, "layer": l, "holder": h,
                "is_firm": h in FIRMS if l == "firm" else None, "added": a, "alive": v, "deleted": a - v,
                "deleted_share": 0.0, "added_share": 0.0, "alive_share": 0.0} for s, h, l, a, v in data])
    with duckdb.connect() as con:
        sums = exact_sums(con, f"'{p}'")
    assert sums[("r", "a", "firm", "a")] == (2, 8, 40, 1 * 2 + 2 * 6)
    assert sums[("r", "a", "person", "s")] == (1, 2, 4, 2)
    assert ("r", "a", "firm", "x") not in sums
    v = {"a_p_holders": 2, "a_p_tf": 2, "a_p_pony": 1, "a_f_holders": 2, "a_f_tf": 1, "a_f_ef": 1,
         "s_p_holders": 0, "s_p_tf": 0, "s_f_holders": 2, "s_f_tf": 1, "s_f_ef": 1.0}
    ex = exact_row(v, sums, "r", "a")
    assert set(ex) == set(RANKED)
    assert ex["a_f_hhi"] == Fraction(40, 64) and ex["a_f_eff"] == Fraction(64, 40)
    assert ex["a_f_gini"] == Fraction(2 * 14, 2 * 8) - Fraction(3, 2)
    assert ex["a_f_ratio"] == ex["a_f_log2"] == Fraction(2, 1)
    # no person holder in the surviving view: no value; a float count has no value either
    assert ex["s_p_tf"] is None and ex["s_p_hhi"] is None and ex["s_f_ratio"] is None and ex["s_f_ef"] is None
    b = exact_row({"a_p_holders": 1, "a_p_tf": 0, "a_f_holders": 2, "a_f_tf": 2}, sums, "r", "b")
    assert b["a_f_hhi"] == Fraction(1, 2) and b["a_f_ratio"] == 0 and b["a_f_log2"] is None
    assert ranks([ex["a_f_hhi"], b["a_f_hhi"]]) == [1, 2]


def test_alltime_rows_have_exact_ranks(histpage):
    _, rel, at = histpage
    t = at["affs"]["orgdb-4.9"]["rules"]["maintainers-list"]["subs"]
    from kota.site.alltime import RANKED
    for c in RANKED:
        assert len(t["rk_" + c]) == len(t["i"])
    rows = {r["i"]: r for r in _rows(t)}
    net = rel["names"]["maintainers-list"].index("net")
    assert rows[net]["rk_a_p_hhi"] == 1 and rows[net]["rk_s_f_tf"] == 1 and rows[net]["rk_a_f_ratio"] == 1
    assert all(rows[i]["rk_" + c] is None for i in (-1, -2) for c in RANKED)


def test_fate_shares_have_exact_ranks(tmp_path):
    from fractions import Fraction

    from kota.site.alltime import fate_share
    assert fate_share(1, 3) == Fraction(1, 3) and fate_share(0, 5) == 0
    assert fate_share(1, 0) is None and fate_share(None, 3) is None and fate_share(0.5, 1) is None
    run = make_run(tmp_path / "runs")
    make_alltime(run)
    a = {**K, "affiliation": "orgdb-4.9"}
    # net: 333 / 1000 and sound: 1 / 3 alive are the same rounded decimal (0.333), not the same value
    parts = {"(all)": (1000, 500, 100, 200, 150, 50), "net": (1000, 333, 100, 300, 167, 100), "sound": (3, 1, 1, 1, 0, 0)}
    _write(run / "history-views" / "alltime" / "orgdb-4.9" / "fate.parquet", [
        {**a, "subsystem_rule": rule, "subsystem": sub, "layer": layer, "group": g, "holders": 2, "units": u,
         "alive": al, "same_firm": sf, "other_firm": of, "unaffiliated": ua, "no_remover": nr,
         "alive_share": round(al / u, 3), "same_firm_share": round(sf / u, 3), "other_firm_share": round(of / u, 3),
         "unaffiliated_share": round(ua / u, 3), "no_remover_share": round(nr / u, 3)}
        for rule in RULES for sub, (u, al, sf, of, ua, nr) in parts.items()
        for layer in ("person", "firm") for g in ("leaver", "active")])
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    rel = decode(out.read_text())["releases"][0]
    at = block(out.read_text(), "kota-alltime", "vt")["alltime"]
    t = at["affs"]["orgdb-4.9"]["rules"]["maintainers-list"]["fate"]["person|leaver"]
    rows = {r["i"]: r for r in _rows(t)}
    names = rel["names"]["maintainers-list"]
    net, sound = rows[names.index("net")], rows[names.index("sound")]
    assert net["alive"] == sound["alive"] == 0.333
    assert (sound["rk_alive"], net["rk_alive"]) == (1, 2)
    assert (sound["rk_same"], net["rk_same"]) == (1, 2) and (net["rk_other"], sound["rk_other"]) == (2, 1)
    assert (net["rk_unaff"], sound["rk_unaff"]) == (1, 2) and (net["rk_none"], sound["rk_none"]) == (1, 2)
    assert all(rows[-1]["rk_" + k] is None for k in ("alive", "same", "other", "unaff", "none"))


def _owners(pairs):
    return json.dumps([{"holder": h, "patches": v} for h, v in pairs])


def test_flow_exact_values_from_the_owner_list():
    from fractions import Fraction

    from kota.site.build import flow_exact
    p = flow_exact({"layer": "person", "holder_patches": 8, "owner_shares": _owners([(PERSONS[0], 6), (PERSONS[1], 2)])})
    assert p == {"top_share": Fraction(6, 8), "hhi": Fraction(40, 64), "effective_holders": Fraction(64, 40)}
    # the firm layer leaves out the non-firms, as the stored measures do
    f = flow_exact({"layer": "firm", "holder_patches": 6, "owner_shares": _owners([("acme", 5), ("independent", 3), ("globex", 1)])})
    assert f == {"top_share": Fraction(5, 6), "hhi": Fraction(26, 36), "effective_holders": Fraction(36, 26)}
    # a list of 50 owners that holds every patch is exact; a list of 50 that stops before is not
    full = [(f"{k:016x}", 2) for k in range(50)]
    assert flow_exact({"layer": "person", "holder_patches": 100, "owner_shares": _owners(full)})["hhi"] == Fraction(200, 10000)
    stopped = flow_exact({"layer": "person", "holder_patches": 101, "owner_shares": _owners(full)})
    assert stopped == {"top_share": Fraction(2, 101), "hhi": None, "effective_holders": None}
    for invalid in ({"layer": "person", "holder_patches": 8.0, "owner_shares": _owners([(PERSONS[0], 8)])},
                {"layer": "person", "holder_patches": 0, "owner_shares": "[]"},
                {"layer": "person", "holder_patches": 3, "owner_shares": "not json"},
                {"layer": "person", "holder_patches": 3, "owner_shares": _owners([(PERSONS[0], 3.0)])}):
        assert flow_exact(invalid)["top_share"] is None and flow_exact(invalid)["hhi"] is None


def test_patch_flow_rows_have_exact_ranks_and_no_owner_ids(tmp_path):
    run = make_run(tmp_path / "runs")
    make_flow(run)
    base = {"release": "vt", "identity": "cregit-unify", "affiliation": "orgdb-4.9", "subsystem_rule": "maintainers-section",
            "hop": "applied", "patches": 10, "trees": 2, "top_tree": "net", "top_tree_share": 0.5, "tree_shares": "[]",
            "top_holder": None, "truck_factor": 1, "elephant_factor": 1}
    many = [(f"{k:016x}", 2) for k in range(50)]
    # (subsystem, layer, holder_patches, owners, stored top share, stored hhi)
    data = [("(all)", "person", 9, [(PERSONS[0], 9)], 1.0, 1.0),
            ("net", "person", 8, [(PERSONS[0], 6), (PERSONS[1], 2)], 0.75, 0.625),
            ("sound", "person", 3, [(PERSONS[0], 2), (PERSONS[1], 1)], 0.667, 0.556),
            ("tiny", "person", 101, many, 0.0198, 0.0198),
            ("net", "firm", 6, [("acme", 5), ("independent", 3), ("globex", 1)], 0.833, 0.722),
            ("sound", "firm", 3, [("acme", 3)], 1.0, 1.0)]
    _write(run / "patchflow" / "authority.parquet", [
        {**base, "subsystem": s, "layer": l, "holders": len(o), "holder_patches": hp, "top_share": ts, "hhi": h,
         "effective_holders": 1 / h, "owner_shares": _owners(o)} for s, l, hp, o, ts, h in data])
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    html = out.read_text()
    flow = block(html, "kota-patchflow", "vt")["patchflow"]
    t = flow["tables"]["authority"]
    assert "owner_shares" not in t and "owner_shares" in flow["dropped"]["authority"]
    assert not any(p in json.dumps(flow) for p in PERSONS[:2] + [h for h, _ in many])
    rows = {(r["subsystem"], r["layer"]): r for r in _rows(t)}
    rk = lambda s, l: tuple(rows[(s, l)]["rk_" + c] for c in ("top_share", "hhi", "effective_holders"))  # noqa: E731
    assert rk("(all)", "person") == (None, None, None)
    assert rk("net", "person") == (1, 1, 2) and rk("sound", "person") == (2, 2, 1)
    # the list stops at 50 owners: a top share, but no HHI and no effective holders
    assert rk("tiny", "person") == (3, None, None)
    assert rk("net", "firm") == (2, 2, 1) and rk("sound", "firm") == (1, 1, 2)


def test_survival_ratio_is_exact_and_none_without_contributed_units():
    from fractions import Fraction

    from kota.site.alltime import survival_ratio
    assert survival_ratio(450, 700) == Fraction(9, 14)
    assert survival_ratio(0, 40) == 0 and survival_ratio(0, 40) is not None
    assert survival_ratio(5, 5) == 1
    # 0 contributed units: no ratio (none), not 0 and not infinite
    assert survival_ratio(0, 0) is None and survival_ratio(3, 0) is None
    # a count that is not an integer gives no ratio: no float decides it
    assert survival_ratio(1.0, 2) is None and survival_ratio(1, 2.0) is None and survival_ratio(True, 2) is None
    assert survival_ratio(None, 2) is None


def test_survival_rows_per_holder_on_both_layers(histpage):
    _, rel, at = histpage
    from fractions import Fraction

    from kota.site.alltime import SURVIVAL_HOLDERS, survival_ratio
    assert at["survival_holders"] == SURVIVAL_HOLDERS == 10
    firm = lambda f: rel["firm_ids"][f]  # noqa: E731
    for rule in RULES:
        t = at["affs"]["orgdb-4.9"]["rules"][rule]["surv"]
        net = rel["names"][rule].index("net")
        assert t["i"] == sorted(t["i"]) and set(t["i"]) == {-2, -1, net}
        row = {i: (p, f) for i, p, f in zip(t["i"], t["p"], t["f"])}
        p, f = row[-1]
        # persons: (added, alive) pairs, largest added first; firms: (firm, added, alive), pseudo holders too
        assert p == [700, 450, 300, 70]
        assert [(firm(f[k]), f[k + 1], f[k + 2]) for k in range(0, len(f), 3)] == [
            ("acme", 600, 400), ("globex", 300, 100), ("independent", 100, 20)]
        assert row[net] == ([500, 350], [rel["firm_ids"].index("acme"), 500, 350])
        assert [survival_ratio(p[k + 1], p[k]) for k in range(0, 4, 2)] == [Fraction(450, 700), Fraction(70, 300)]
        # a holder with no surviving token has the ratio 0, not none
        d, _ = row[-2]
        assert d == [40, 0] and survival_ratio(d[1], d[0]) == 0


def test_survival_rows_of_other_affiliations_have_the_kernel_row_only(histpage):
    html, _, at = histpage
    t = at["affs"]["orgdb-4.9-parent"]["rules"]["maintainers-list"]["surv"]
    assert t["i"] == [-1] and t["p"] == [[700, 450, 300, 70]]
    text = json.dumps(at)
    assert not any(p in text for p in PERSONS) and not any(p in html for p in PERSONS)


def test_survival_rows_keep_the_largest_holders(tmp_path):
    from kota.site.alltime import survival_rows
    p = tmp_path / "contribution.parquet"
    # 12 persons in "a": added 12 ... 1; persons 10 and 11 tie on added (3) and differ on alive
    data = [("a", PERSONS[k], "person", 12 - k if k < 10 else 3, (12 - k) // 2 if k < 10 else k - 9) for k in range(12)]
    data += [("a", "acme", "firm", 7, 7), ("a", "globex", "firm", 7, 1), ("a", "hooli", "firm", 0, 0),
             ("(all)", "acme", "firm", 9, 3), ("x", "acme", "firm", 4, 4)]
    _write(p, [{**K, "affiliation": "orgdb-4.9", "subsystem_rule": r, "subsystem": s, "layer": l, "holder": h,
                "is_firm": h in FIRMS if l == "firm" else None, "added": a, "alive": v, "deleted": a - v,
                "deleted_share": 0.0, "added_share": 0.0, "alive_share": 0.0}
               for r in ("r", "other") for s, h, l, a, v in data])
    fids = {"acme": 0, "globex": 1, "hooli": 2}
    with duckdb.connect() as con:
        out = survival_rows(con, f"'{p}'", {"r": {"a": 0}}, fids.get, kernel_only=False, n=10)
        kern = survival_rows(con, f"'{p}'", {"r": {"a": 0}}, fids.get, kernel_only=True, n=10)
    # only the rules of the page; subsystem "x" is not a name of the rule
    assert set(out) == {"r"} and out["r"]["i"] == [-1, 0]
    p0, f0 = out["r"]["p"][1], out["r"]["f"][1]
    pairs = [(p0[k], p0[k + 1]) for k in range(0, len(p0), 2)]
    assert len(pairs) == 10 and [a for a, _ in pairs] == [12, 11, 10, 9, 8, 7, 6, 5, 4, 3]
    # three persons with 3 tokens added: the one with more tokens alive comes first, so the pseudonym key
    # does not decide which values are in the list
    assert pairs == [(12, 6), (11, 5), (10, 5), (9, 4), (8, 4), (7, 3), (6, 3), (5, 2), (4, 2), (3, 2)]
    # a holder with 0 tokens added has no row
    assert f0 == [0, 7, 7, 1, 7, 1] and 2 not in f0[::3]
    assert kern["r"] == {"i": [-1], "p": [[]], "f": [[0, 9, 3]]}


def test_subsystem_page_shows_the_survival_ratio_per_holder(histpage):
    from pathlib import Path

    from kota.site import content
    js = (Path(site.__file__).parent / "histview.js").read_text()
    app = (Path(site.__file__).parent / "app.js").read_text()
    html, _, _ = histpage
    # the Subsystem page section, both layers, and the ratio column on the History page tables
    assert "el('h3', { id: 'sec-survival', text: 'Survival ratio per holder' })" in js
    assert "atSurvival(rel, x, s, r.i)" in js
    assert "const fr = rows(t.f[j], 3, true), pr = rows(t.p[j], 2, false);" in js
    assert js.count("label: 'survival ratio (alive / added)'") == 2
    assert "['sec-survival', 'Survival ratio']" in app
    # none for 0 contributed units; the decimal is for display only
    assert "added > 0 ? alive / added : null" in js and "x === null ? 'none'" in js
    assert "rounded for display only" in js and "A holder with 0 tokens added has no ratio (none), not 0 and not an infinite value." in js
    assert "The survival ratio of one holder has no position" in js and "KOTA sets no limit on the survival ratio." in js
    assert "A holder with 0 tokens added has no ratio (none)." in content.MEANINGS["survival"]
    assert content.MEANING_NAMES["survival"] == "survival ratio"
    assert "survival ratio" in html.lower()


def test_survival_display_shows_0_and_1_only_for_the_exact_values():
    import re
    import shutil
    import subprocess
    from pathlib import Path
    js = (Path(site.__file__).parent / "histview.js").read_text()
    app = (Path(site.__file__).parent / "app.js").read_text()
    # integer comparisons decide the two ends; the decimal is for display only
    assert ": alive > 0 && 1000 * alive < added ? '< 0.001'" in js
    assert ": alive < added && 1000 * alive > 999 * added ? '> 0.999'" in js
    assert "so 1.000 shows only for the exact value 1 and 0.000 only for the exact value 0." in js
    cases = [(0, 40), (1, 40), (1, 1000), (1, 1001), (1, 2001), (999, 1000), (1000, 1001), (1999, 2000),
             (2000, 2001), (5, 5), (450, 700), (0, 0), (3, 0), (3873387, 4286771), (123456788, 123456789)]
    want = ["0.000", "0.025", "0.001", "< 0.001", "< 0.001", "0.999", "> 0.999", "> 0.999",
            "> 0.999", "1.000", "0.643", "none", "none", "0.904", "> 0.999"]
    node = shutil.which("node")
    if node is None:
        return
    src = "\n".join([
        re.search(r"^  const isNum = .*$", app, re.M).group(0),
        re.search(r"^  const fNum = .*$", app, re.M).group(0),
        re.search(r"^  const isInt = .*$", app, re.M).group(0),
        js[js.index("  const survival = "):js.index("  const SURV_ROUND = ")],
        f"console.log(JSON.stringify({json.dumps(cases)}.map(([a, b]) => fSurv(a, b))));"])
    out = subprocess.run([node, "-e", src], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == want

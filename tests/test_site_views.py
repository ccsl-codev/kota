"""The explorer bundle of the newer views: the expert-rule sweep and its selector, the patch-flow
diagram data, the release statistics and the numbers of the Method page."""

from __future__ import annotations

import io
import json
import re

import duckdb
import pytest
from test_site import PERSONS, _write, block, decode, make_run

from kota.site import build as site
from kota.site.flowview import MAINLINE, flow_view, level_stats, tree_graph
from kota.site.rules import QUANTILES, quantile, rule_stats
from kota.stages import release_stats as rs

KEY = "cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"
DEFAULT = "share 0.05"


# ---------- expert-rule sweep ----------

def unpack(rel: dict, packed: dict) -> dict:
    """The app's unpackSweep: per key, p_tf and f_tf of every expert rule."""
    out = {}
    for key, pk in packed.items():
        idx = rel["expert_sweep"].get(key)
        if not idx:
            continue
        t = rel["subsystems"].get(key, {})
        keep, v = pk["keep"], pk["v"]
        m = len(keep)
        n = len(v) // (2 * m) if m else 0
        p_tf = [t.get("p_tf") for _ in idx["experts"]]
        f_tf = [t.get("f_tf") for _ in idx["experts"]]
        for j, e in enumerate(keep):
            p_tf[e] = [v[2 * (i * m + j)] for i in range(n)]
            f_tf[e] = [v[2 * (i * m + j) + 1] for i in range(n)]
        out[key] = {**idx, "p_tf": p_tf, "f_tf": f_tf}
    return out


def select_tf(rel: dict, sweep: dict, key: str, exp: str) -> tuple[list, list]:
    """The app's expert selector (rowsOf): the default rule reads the subsystem table, any other
    rule the sweep row of that rule."""
    t = rel["subsystems"][key]
    sw = sweep.get(key)
    default = f"{rel['meta']['default_expert']['rule']} {rel['meta']['default_expert']['tau']:g}"
    if not sw or exp == default or exp not in sw["experts"]:
        return t["p_tf"], t["f_tf"]
    e = sw["experts"].index(exp)
    return sw["p_tf"][e], sw["f_tf"][e]


@pytest.fixture
def lazy(tmp_path):
    make_run(tmp_path / "runs")
    out = tmp_path / "x.html"
    info = site.build(["vt"], out, [tmp_path / "runs"], mirror=None, lazy_sweep=True)
    html = out.read_text()
    return html, decode(html)["releases"][0], info


def test_sweep_index_order_and_labels(lazy):
    _, rel, _ = lazy
    sw = rel["expert_sweep"][KEY]
    assert rel["sweep_lazy"] is True
    assert set(sw) == {"experts", "rule", "tau"}
    assert sw["experts"] == ["share 0.05", "share 0.5", "doa-avelino-2016"]
    assert sw["rule"] == ["share", "share", "doa-avelino-2016"] and sw["tau"] == [0.05, 0.5, None]
    assert DEFAULT in sw["experts"]


def test_lazy_sweep_block_unpacks_to_the_sweep(lazy):
    html, rel, info = lazy
    blk = block(html, "kota-sweep", "vt")
    assert blk["tag"] == "vt" and info["sweep_b64_bytes"] > 0
    full = unpack(rel, blk["packed"])
    assert set(full) == set(rel["expert_sweep"])
    names = rel["names"]["maintainers-list"]
    net = names.index("net")
    sw = full[KEY]
    # the fixture: share 0.05 and 0.5 keep the truck factor, DOA adds 1
    t = rel["subsystems"][KEY]
    assert sw["p_tf"][0] == t["p_tf"] and sw["f_tf"][0] == t["f_tf"]
    assert sw["p_tf"][1] == t["p_tf"]
    assert sw["p_tf"][2][net] == t["p_tf"][net] + 1 and sw["f_tf"][2][net] == t["f_tf"][net] + 1
    # the default rule is left out of the block when it equals the subsystem table
    assert 0 not in blk["packed"][KEY]["keep"]


def test_expert_selector_reads_the_chosen_rule(lazy):
    html, rel, _ = lazy
    full = unpack(rel, block(html, "kota-sweep", "vt")["packed"])
    net = rel["names"]["maintainers-list"].index("net")
    p0, f0 = select_tf(rel, full, KEY, DEFAULT)
    p1, f1 = select_tf(rel, full, KEY, "doa-avelino-2016")
    assert (p1[net], f1[net]) == (p0[net] + 1, f0[net] + 1)
    assert select_tf(rel, full, KEY, "no such rule") == (p0, f0)
    kernel = [r for r in rel["expert_kernel"] if r["expert_rule"] == "doa-avelino-2016" and r["affiliation"] == "orgdb-4.9"]
    assert kernel and all(r["truck_factor"] in (3, 2) for r in kernel)


def test_pack_sweep_keeps_a_changed_default():
    sweep = {"k": {"experts": [DEFAULT, "doa-avelino-2016"], "rule": ["share", "doa-avelino-2016"], "tau": [0.05, None],
                   "p_tf": [[1, 2], [3, 4]], "f_tf": [[5, 6], [7, 8]]}}
    same = site.pack_sweep(sweep, {"k": {"p_tf": [1, 2], "f_tf": [5, 6]}})
    assert same["k"] == {"keep": [1], "v": [3, 7, 4, 8]}
    other = site.pack_sweep(sweep, {"k": {"p_tf": [1, 9], "f_tf": [5, 6]}})
    assert other["k"]["keep"] == [0, 1] and other["k"]["v"] == [1, 5, 3, 7, 2, 6, 4, 8]
    rel = {"expert_sweep": {"k": {c: sweep["k"][c] for c in ("experts", "rule", "tau")}},
           "subsystems": {"k": {"p_tf": [1, 2], "f_tf": [5, 6]}}}
    back = unpack(rel, same)["k"]
    assert back["p_tf"] == sweep["k"]["p_tf"] and back["f_tf"] == sweep["k"]["f_tf"]


def test_sweep_block_has_no_person_id(lazy):
    html, _, _ = lazy
    text = json.dumps(block(html, "kota-sweep", "vt"))
    assert not any(p in text for p in PERSONS)


# ---------- patch flow ----------

TREES = [  # tree, parent, level, patches, direct, signed, unsigned, owner firm (orgdb-4.9)
    ("mainline", None, 0, 9, 2, 0, 0, "lf"),
    ("$KORG/net/net-next:net-next", "mainline", 1, 5, 3, 1, 0, "acme"),
    ("$KORG/wifi/wifi:wifi-next", "$KORG/net/net-next:net-next", 2, 2, 2, 0, 1, "globex"),
    ("example.org/snd:for-linus", "mainline", 1, 1, 1, 0, 1, "initech"),
    ("example.org/snd:for-linus", "$KORG/net/net-next:net-next", 2, 1, 1, 0, 1, "initech"),
]
COMMITS = {  # commit -> (applied tree, paths)
    "c1": ("mainline", ["net/a.c"]), "c2": ("mainline", ["sound/c.c"]),
    "c3": ("$KORG/net/net-next:net-next", ["net/a.c", "net/b.c"]),
    "c4": ("$KORG/net/net-next:net-next", ["net/b.c"]), "c5": ("$KORG/net/net-next:net-next", ["gone/x.c"]),
    "c6": ("$KORG/wifi/wifi:wifi-next", ["net/a.c"]), "c7": ("$KORG/wifi/wifi:wifi-next", ["net/b.c"]),
    "c8": ("example.org/snd:for-linus", ["sound/c.c"]), "c9": ("example.org/snd:for-linus", ["sound/c.c"]),
}


def make_flow(run):
    pf = run / "patchflow"
    rows = []
    for aff in ("orgdb-4.9", "orgdb-4.9-parent"):
        for t, p, lv, n, d, sm, um, own in TREES:
            rows.append({"release": "vt", "identity": "cregit-unify", "affiliation": aff, "tree_id": t,
                         "parent_tree_id": p, "level": lv, "merges": sm + um, "patches": n, "patches_direct": d,
                         "signed_merges": sm, "unsigned_merges": um, "tree_signed": sm > 0 or t == "mainline",
                         "first_merge_time": 1_700_000_000, "last_merge_time": 1_700_100_000,
                         "puller": PERSONS[0], "puller_firm": "lf", "owner": PERSONS[1],
                         "owner_firm": own if aff == "orgdb-4.9" else "parentco",
                         "same_firm_patches": 1, "same_firm_base": n, "same_firm_share": 1 / n,
                         "author_firms": 2, "author_top_firm": "acme", "author_top_firm_share": 0.5,
                         "author_firm_shares": json.dumps([{"firm": "acme", "patches": n - 1}, {"firm": "independent", "patches": 1}]),
                         "files": 3, "sections": 2})
    _write(pf / "trees.parquet", rows)
    tp = []
    for c, (tree, _) in COMMITS.items():
        tp.append({"release": "vt", "identity": "cregit-unify", "tree_id": tree, "parent_tree_id": None, "level": 0,
                   "merge": None, "commit": c, "direct": True, "author": PERSONS[2], "author_time": 1})
        if tree != MAINLINE:
            tp.append({"release": "vt", "identity": "cregit-unify", "tree_id": MAINLINE, "parent_tree_id": None, "level": 0,
                       "merge": None, "commit": c, "direct": False, "author": PERSONS[2], "author_time": 1})
    _write(pf / "tree_patches.parquet", tp)
    files = [{"release": "vt", "attribution": "cregit-tokens", "identity": "cregit-unify", "affiliation": "orgdb-4.9",
              "subsystem_rule": rule, "path": path, "subsystems": [sub], "units": 100}
             for rule in ("maintainers-list", "maintainers-section")
             for path, sub in (("net/a.c", "net"), ("net/b.c", "net"), ("sound/c.c", "sound"))]
    with duckdb.connect() as con:
        con.execute("CREATE TABLE f AS SELECT * FROM (SELECT unnest(?::VARCHAR[]) AS release, unnest(?::VARCHAR[]) AS attribution, "
                    "unnest(?::VARCHAR[]) AS identity, unnest(?::VARCHAR[]) AS affiliation, unnest(?::VARCHAR[]) AS subsystem_rule, "
                    "unnest(?::VARCHAR[]) AS path, unnest(?::VARCHAR[][]) AS subsystems, unnest(?::BIGINT[]) AS units)",
                    [[r[c] for r in files] for c in ("release", "attribution", "identity", "affiliation", "subsystem_rule",
                                                     "path", "subsystems", "units")])
        con.execute(f"COPY f TO '{run / 'tables' / 'files.parquet'}' (FORMAT parquet)")
    _write(run / "patchflow-tree" / "patches.parquet",
           [{"release": r, "commit": c, "commit_time": 1, "applied_tree": t, "top_tree": t, "path": p}
            for r in ("vt", "older") for c, (t, ps) in COMMITS.items() for p in ps])


@pytest.fixture
def flowpage(tmp_path):
    run = make_run(tmp_path / "runs")
    make_flow(run)
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    html = out.read_text()
    return html, decode(html)["releases"][0], block(html, "kota-patchflow", "vt")["patchflow"]


def test_tree_graph_orders_nodes_and_picks_primary_parents():
    rows = [{"tree_id": t, "parent_tree_id": p, "level": lv, "patches": n, "patches_direct": d, "signed_merges": sm,
             "unsigned_merges": um, "tree_signed": sm > 0 or t == MAINLINE} for t, p, lv, n, d, sm, um, _ in TREES]
    order, edges = tree_graph(rows)
    ids = [n["id"] for n in order]
    assert ids == ["mainline", "$KORG/net/net-next:net-next", "example.org/snd:for-linus", "$KORG/wifi/wifi:wifi-next"]
    par = {n["id"]: n["parent"] for n in order}
    assert par["mainline"] == -1 and par["$KORG/net/net-next:net-next"] == 0
    assert par["$KORG/wifi/wifi:wifi-next"] == 1
    # pulled by the mainline and by net-next: the primary parent is one level up (the mainline)
    assert par["example.org/snd:for-linus"] == 0
    snd = order[2]
    assert (snd["patches"], snd["direct"], snd["unsigned_merges"], snd["level"]) == (2, 2, 2, 1)
    assert sorted((e["source"], e["target"], e["primary"]) for e in edges) == sorted([
        ("$KORG/net/net-next:net-next", "mainline", True), ("$KORG/wifi/wifi:wifi-next", "$KORG/net/net-next:net-next", True),
        ("example.org/snd:for-linus", "mainline", True), ("example.org/snd:for-linus", "$KORG/net/net-next:net-next", False)])
    lv = level_stats(order)
    assert [(x["level"], x["trees"], x["signed_trees"]) for x in lv] == [(0, 1, 1), (1, 2, 1), (2, 1, 0)]


def test_tree_graph_survives_a_pull_cycle():
    rows = [{"tree_id": "a", "parent_tree_id": "mainline", "level": 1, "patches": 3},
            {"tree_id": "a", "parent_tree_id": "b", "level": 2, "patches": 1},
            {"tree_id": "b", "parent_tree_id": "a", "level": 2, "patches": 2}]
    order, _ = tree_graph(rows)
    par = {n["id"]: order[n["parent"]]["id"] if n["parent"] >= 0 else None for n in order}
    assert par == {"mainline": None, "a": "mainline", "b": "a"}


def test_patchflow_block_is_lazy_and_holds_the_view(flowpage):
    html, rel, pf = flowpage
    assert rel["patchflow"]["lazy"] is True and rel["patchflow"]["view"] is True and rel["patchflow"]["trees"] == 4
    assert rel["patchflow"]["rules"] == ["maintainers-list", "maintainers-section"]
    v = pf["view"]
    nd = v["nodes"]
    assert nd["id"][0] == MAINLINE and len(nd["id"]) == 4
    assert nd["parent"] == [-1, 0, 0, 1]
    assert nd["signed"] == [1, 1, 0, 0] and nd["first"][1] == "2023-11-14"
    assert v["edges"]["primary"].count(0) == 1 and len(v["edges"]["s"]) == 4
    assert [x["trees"] for x in v["levels"]] == [1, 2, 1]


def test_patchflow_firms_per_affiliation(flowpage):
    _, _, pf = flowpage
    v = pf["view"]
    a, p = v["aff"]["orgdb-4.9"], v["aff"]["orgdb-4.9-parent"]
    firm = lambda f: v["firms"][f]  # noqa: E731
    net = v["nodes"]["id"].index("$KORG/net/net-next:net-next")
    assert firm(a["owner"][net]) == "acme" and firm(p["owner"][net]) == "parentco"
    assert firm(a["puller"][net]) == "lf" and a["same"][net] == pytest.approx(1 / 5, abs=1e-4)
    assert [(firm(a["authors"][net][j]), a["authors"][net][j + 1]) for j in (0, 2)] == [("acme", 4), ("independent", 1)]
    snd = v["nodes"]["id"].index("example.org/snd:for-linus")
    # two rows (two pullers): the shares add up
    assert a["same"][snd] == pytest.approx(1.0) and a["author_firms"][snd] == 2
    assert [(firm(a["authors"][snd][j]), a["authors"][snd][j + 1]) for j in (0, 2)] == [("independent", 2), ("acme", 0)]


def test_patchflow_subsystem_shares(flowpage):
    _, rel, pf = flowpage
    v = pf["view"]
    ids = v["nodes"]["id"]
    for rule in ("maintainers-list", "maintainers-section"):
        sub = v["subs"][rule]
        names = rel["names"][rule]
        got = {names[i]: (n, {ids[sub["t"][j][q]]: sub["t"][j][q + 1] for q in range(0, len(sub["t"][j]), 2)})
               for j, (i, n) in enumerate(zip(sub["i"], sub["n"]))}
        # c1, c3, c4, c6, c7 touch net files; c3 touches two of them and counts once; c5 has no known file
        assert got["net"] == (5, {MAINLINE: 1, "$KORG/net/net-next:net-next": 2, "$KORG/wifi/wifi:wifi-next": 2})
        assert got["sound"] == (3, {MAINLINE: 1, "example.org/snd:for-linus": 2})
        assert "tiny" not in got and sub["mapped"] == 8
    assert pf["view"]["subs_patches"] == 9


def test_patchflow_has_no_person_id(flowpage):
    html, _, pf = flowpage
    text = json.dumps(pf)
    assert not any(p in text for p in PERSONS)
    assert not any(p in html for p in PERSONS)


def test_flow_view_without_the_trees_table(tmp_path):
    with duckdb.connect() as con:
        assert flow_view(con, tmp_path, "vt", {}, None) is None


def test_no_patchflow_gives_no_block(built_plain):
    html, rel = built_plain
    assert rel["patchflow"] is None and 'class="kota-patchflow"' not in html


@pytest.fixture
def built_plain(tmp_path):
    make_run(tmp_path / "runs")
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    html = out.read_text()
    return html, decode(html)["releases"][0]


# ---------- release statistics ----------

LOG = (
    "\x1eAlice\0alice@acme.test\0net: fix a\n\nSigned-off-by: Alice <alice@acme.test>\n"
    "Signed-off-by: Max <max@lf.test>\nReviewed-by: Rita <rita@globex.test>\nReviewed-by: Rita <rita@globex.test>\n\x1f\n"
    "\n3\t1\tnet/a.c\n-\t-\tfw.bin\n"
    "\x1eBob\0bob@gmail.test\0sound: add b\n\nTested-by: Tess\nReported-by: Rita <rita@globex.test>\n"
    "Signed-off-by: Bob <bob@gmail.test>\nSigned-off-by: Max <max@lf.test>\n\x1f\n"
    "\n10\t0\tsound/b.c\n2\t2\tsound/c.c\n"
)


class _Ident:
    name = "fake"

    def person(self, name, email):
        return f"{abs(hash((name or '').lower())) % 16**16:016x}"


class _Aff:
    def __init__(self, name, parent=False):
        self.name, self.parent = name, parent

    def organization(self, email, when=None):
        d = email.split("@")[1].split(".")[0]
        return {"gmail": "free-provider"}.get(d, "parentco" if self.parent else d)


def test_release_stats_parse_and_counts():
    cs = list(rs.parse_log(io.StringIO(LOG)))
    assert [(c[0], c[3], c[4]) for c in cs] == [("Alice", 3, 1), ("Bob", 12, 2)]
    st = rs.release_stats(cs, _Ident(), [_Aff("orgdb-4.9"), _Aff("orgdb-4.9-parent", parent=True)])
    assert (st["changesets"], st["added"], st["removed"], st["changed"]) == (2, 15, 3, 18)
    a = st["affiliations"]["orgdb-4.9"]
    top = {m: {f: n for f, n, _ in a["top"][m]} for m in a["top"]}
    assert top["changesets"] == {"acme": 1, "free-provider": 1}
    assert top["changed"] == {"acme": 4, "free-provider": 14}
    assert top["signoff"] == {"lf": 2}  # the authors' own sign-offs are not counted
    assert top["reviewed"] == {"globex": 1}  # one person counts once per commit
    assert top["tested"] == {"unknown": 1} and top["reported"] == {"globex": 1}
    assert a["employers"] == 1 and a["no_employer_share"] == 0.5
    assert a["pseudo_changesets"]["free-provider"] == 1
    assert st["affiliations"]["orgdb-4.9-parent"]["top"]["changesets"][0][0] in ("parentco", "free-provider")
    assert st["persons"]["changesets"] == 2 and st["developers"]["changesets"] == [1, 1]
    assert st["developers"]["changed"] == [14, 4]
    assert not re.search(r"[0-9a-f]{16}", json.dumps(st))


def test_release_stats_in_the_bundle(tmp_path):
    run = make_run(tmp_path / "runs")
    st = rs.release_stats(rs.parse_log(io.StringIO(LOG)), _Ident(), [_Aff("orgdb-4.9")])
    (run / "release-stats").mkdir()
    (run / "release-stats" / "stats.json").write_text(json.dumps({"from": "v0", "to": "vt", "wall_s": 1.0, **st}))
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    got = decode(out.read_text())["releases"][0]["release_stats"]
    assert got["changesets"] == 2 and "wall_s" not in got and got["source"].endswith("release-stats/stats.json")
    assert got["labels"].get("acme") == "Acme"
    bad = dict(st, developers={"changesets": [PERSONS[3]]})
    (run / "release-stats" / "stats.json").write_text(json.dumps(bad))
    with pytest.raises(site.BuildError):
        site.build(["vt"], tmp_path / "y.html", [tmp_path / "runs"], mirror=None)


# ---------- Method: rule statistics ----------

def test_quantile_matches_the_app():
    assert quantile([4, 1, 3, 2], 0.25) == 1.75 and quantile([4, 1, 3, 2], 0.5) == 2.5
    assert quantile([7], 0.9) == 7 and quantile([], 0.5) is None and quantile([1, None, 3], 1.0) == 3


def test_rule_stats_of_a_table():
    subs = {"k": {"units": [10, None, 30, 20, 40], "files": [1, 9, 3, 2, 4]}}
    st = rule_stats(subs, {"k": {"units": 100, "files": 8}})["k"]
    assert st["subsystems"] == 4 and st["sum_files"] == 10 and st["q"] == list(QUANTILES)
    assert st["units"] == [10, 17.5, 25, 32.5, 37, 40] and st["files"] == [1, 1.75, 2.5, 3.25, 3.7, 4]
    assert (st["kernel_units"], st["kernel_files"]) == (100, 8)


def test_rule_stats_and_example_in_the_bundle(built_plain):
    _, rel = built_plain
    st = rel["rule_stats"][KEY]
    units = [u for u in rel["subsystems"][KEY]["units"] if u is not None]
    assert st["subsystems"] == len(units) == 3
    assert st["units"][0] == min(units) and st["units"][-1] == max(units)
    assert st["units"][2] == pytest.approx(quantile(units, 0.5), rel=1e-3)
    ex = rel["rule_example"]
    assert ex["path"] == "net/a.c" and ex["attribution"] == "cregit-tokens"
    assert ex["subsystems"] == {"maintainers-list": ["netdev@x"], "maintainers-section": ["NET CORE"]}
    assert ex["ancestors"] == [["(root)", 300], ["net", 200]]

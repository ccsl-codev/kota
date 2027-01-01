"""The explorer builder: bundle schema, no person ids, page size."""

from __future__ import annotations

import base64
import gzip
import json
import math
import re
from pathlib import Path

import duckdb
import pytest

from kota.site import build as site
from kota.site import content
from kota.stages import sections as maint

KEYS = {"release": "vt", "attribution": "cregit-tokens", "identity": "cregit-unify", "tie_break": "units"}
PERSONS = [f"{i:016x}" for i in range(0xA11CE00000000000, 0xA11CE00000000000 + 40)]
FIRMS = ["acme", "globex", "initech"]
REAL_RUN = Path.home() / "Projects" / "kota-work" / "runs" / "v7.3"
MAINTAINERS = """List of maintainers

NET CORE
M:\tNora Netter <nora@acme.test>
R:\tHex Name <0123456789abcdef@globex.test>
L:\tnetdev@x
S:\tMaintained
W:\thttps://net.example.test/
T:\tgit git://git.example.test/net.git
F:\tnet/a.c

NET DRIVERS
M:\tDan Driver <dan@acme.test>
L:\tnetdev@x
S:\tOdd Fixes
F:\tnet/b.c
"""


class _Aff:
    def organization(self, email, when=None):
        return email.split("@")[1].split(".")[0] if email else "unknown"


REAL_PAGE = Path.home() / "Projects" / "kota-work" / "site" / "kota-explorer-v7.3.html"


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(rows[0])
    with duckdb.connect() as con:
        con.execute("CREATE TABLE t AS SELECT * FROM (SELECT " + ", ".join(
            f"unnest(?::{_type(rows, c)}[]) AS \"{c}\"" for c in cols) + ")", [[r[c] for r in rows] for c in cols])
        con.execute(f"COPY t TO '{path}' (FORMAT parquet)")


def _type(rows, c):
    v = next((r[c] for r in rows if r[c] is not None), "")
    return {bool: "BOOLEAN", int: "BIGINT", float: "DOUBLE"}.get(type(v), "VARCHAR")


def _holders(sub: str, n_persons: int, scale: int):
    persons = [(p, scale * (n_persons - i)) for i, p in enumerate(PERSONS[:n_persons])]
    total = sum(u for _, u in persons)
    firms = {"acme": total // 2, "globex": total // 4, "initech": total // 8}
    firms["independent"] = total - sum(firms.values())
    kept = sum(v for k, v in firms.items() if k in FIRMS)
    return persons, firms, total, kept


def make_run(root: Path, *, leak_name: str | None = None, orgs: bool = True) -> Path:
    run = root / "vt"
    subs = {"(all)": (40, 1000), "net": (30, 900), "sound": (12, 50), leak_name or "tiny": (3, 10)}
    metrics, holders, files = [], [], []
    for aff in ("orgdb-4.9", "orgdb-4.9-parent"):
        for rule in ("maintainers-list", "maintainers-section"):
            for sub, (n, scale) in subs.items():
                persons, firms, total, kept = _holders(sub, n, scale)
                base = {**KEYS, "affiliation": aff, "subsystem_rule": rule, "subsystem": sub,
                        "expert_rule": "share", "tau": 0.05, "files": 10, "units_all": total}
                metrics.append({**base, "layer": "person", "units_kept": total, "holders_kept": n,
                                "coverage": 1.0, "truck_factor": 2, "elephant_factor": 3, "hhi": 0.1,
                                "gini": 0.5, "effective_holders": 10.0, "major_owners": 3})
                metrics.append({**base, "layer": "firm", "units_kept": kept, "holders_kept": 3,
                                "coverage": kept / total, "truck_factor": 4 if sub == "net" else 1,
                                "elephant_factor": 1, "hhi": 0.4, "gini": 0.3,
                                "effective_holders": 2.5, "major_owners": 1})
                hk = {k: base[k] for k in ("release", "attribution", "identity", "tie_break", "subsystem_rule", "subsystem")}
                for p, u in persons:
                    holders.append({**hk, "affiliation": aff, "layer": "person", "holder": p, "units": u,
                                    "share": u / total, "share_firm": None})
                for f, u in firms.items():
                    holders.append({**hk, "affiliation": aff, "layer": "firm", "holder": f, "units": u,
                                    "share": u / total, "share_firm": u / kept if f in FIRMS else None})
    _write(run / "tables" / "metrics.parquet", metrics)
    _write(run / "tables" / "holders.parquet", holders)
    for path, lst, sec in (("net/a.c", "netdev@x", "NET CORE"), ("net/b.c", "netdev@x", "NET DRIVERS"),
                           ("sound/c.c", "alsa@x", "SOUND")):
        for rule, s in (("maintainers-list", lst), ("maintainers-section", sec)):
            files.append({**{k: KEYS[k] for k in ("release", "attribution", "identity")}, "affiliation": "orgdb-4.9",
                          "subsystem_rule": rule, "path": path, "subsystems": s, "units": 100})
    _write(run / "tables" / "files_flat.parquet", files)
    with duckdb.connect() as con:
        con.execute(f"COPY (SELECT * EXCLUDE (subsystems), [subsystems] AS subsystems FROM "
                    f"'{run / 'tables' / 'files_flat.parquet'}') TO '{run / 'tables' / 'files.parquet'}' (FORMAT parquet)")
    (run / "tables" / "files_flat.parquet").unlink()
    maint.write(maint.build(MAINTAINERS, ["net/a.c", "net/b.c", "sound/c.c"], release="vt", affiliation=_Aff(),
                        parent=_Aff(), matched=maint.matched_counts(run / "tables" / "files.parquet")),
              run / "tables" / "sections.parquet")
    sweep = []
    for m in metrics:
        for er, tau in (("share", 0.05), ("share", 0.5), ("doa-avelino-2016", None)):
            sweep.append({**m, "expert_rule": er, "tau": tau,
                          "truck_factor": m["truck_factor"] + (1 if er != "share" else 0)})
    _write(run / "sweep" / "metrics.parquet", sweep)
    _write(run / "tables" / "tree-cregit-tokens.cregit-unify.orgdb-4.9.parquet", [
        {**{k: KEYS[k] for k in ("release", "attribution", "identity")}, "affiliation": "orgdb-4.9", "node": n,
         "depth": d, "parent": p, "units": u, "person_holders": 5, "firm_holders": 2, "person_pf": 2, "firm_pf": 1,
         "firm_pf_class": "Hoarded", "person_pf_class": "Transitioning", "firm_coverage": 0.7, "top_firm": "acme",
         "top_firm_share": 0.6}
        for n, d, p, u in (("/", 0, None, 100), ("net", 1, "/", 70), ("sound", 1, "/", 30), ("net/core", 2, "net", 40))])
    if orgs:
        k4 = {**{k: KEYS[k] for k in ("release", "attribution", "identity")}, "affiliation": "orgdb-4.9"}
        d = run / "orgs" / "orgdb-4.9"
        _write(d / "org_summary.parquet", [{**k4, "org_id": f, "name": f.title(), "kind": "company", "is_firm": True,
                                            "tokens": 10 * i, "share": 0.1, "share_firm": 0.2, "persons": 3, "files": 4,
                                            "rank": i, "rank_firm": i, "doa_files": 1, "in_firm_tf": True,
                                            "firm_tf_order": i} for i, f in enumerate(FIRMS, 1)])
        _write(d / "org_subsystems.parquet", [{**k4, "org_id": "acme", "subsystem_rule": "maintainers-list",
                                               "subsystem": "net", "is_firm": True, "tokens": 5, "share": 0.1,
                                               "share_firm": 0.2, "rank": 1, "rank_firm": 1, "persons": 2}])
        _write(d / "org_activity.parquet", [{**k4, "org_id": "acme", "month": "2020-01-01", "commits": 3, "files": 2,
                                             "persons": 1}])
        _write(d / "org_recent.parquet", [{**k4, "org_id": "acme", "dimension": "top-dir-2", "area": "net/core",
                                           "commits": 3, "files": 2}])
    return run


def decode(html: str) -> dict:
    b64 = re.search(r'id="kota-bundle">([^<]+)<', html).group(1)
    return json.loads(gzip.decompress(base64.b64decode(b64)))


def block(html: str, cls: str, tag: str) -> dict:
    """The decoded lazy block of class ``cls`` (kota-sweep, kota-patchflow) of ``tag``."""
    b64 = re.search(rf'class="{cls}" data-tag="{re.escape(tag)}">([^<]+)<', html).group(1)
    return json.loads(gzip.decompress(base64.b64decode(b64)))


@pytest.fixture
def built(tmp_path):
    make_run(tmp_path / "runs")
    out = tmp_path / "site" / "x.html"
    info = site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    return out, info


def test_bundle_schema(built):
    out, info = built
    b = decode(out.read_text())
    assert b["schema"] == site.SCHEMA
    assert {"built", "builder", "releases", "text"} <= set(b)
    rel = b["releases"][0]
    assert rel["tag"] == "vt"
    for key in ("meta", "combos", "rules", "names", "subsystems", "kernel", "overlap", "person_curves",
                "firm_ids", "firm_labels", "firm_units", "expert_sweep", "expert_kernel", "tree",
                "community_map", "orgs", "sections", "patchflow", "history_views"):
        assert key in rel
    assert rel["meta"]["sources"]["label"] == "published tables"
    assert rel["meta"]["default_expert"] == {"rule": "share", "tau": 0.05}
    names = rel["names"]["maintainers-list"]
    assert "(all)" not in names and names == sorted(names)
    t = rel["subsystems"]["cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"]
    assert {len(v) for v in t.values()} == {len(names)}
    i = names.index("net")
    assert (t["p_tf"][i], t["f_tf"][i]) == (2, 4)
    assert math.isclose(t["f_cr1"][i], 4 / 7, rel_tol=1e-2)
    k = rel["kernel"]["cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"]
    assert k["p_tf"] == 2 and k["units"] > t["units"][i]
    f = rel["firm_units"]["cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"][i]
    assert [rel["firm_ids"][j] for j in f[0::2]] == ["acme", "globex", "initech"]
    assert f[1::2] == sorted(f[1::2], reverse=True) and sum(f[1::2]) == t["f_units"][i]
    sw = rel["expert_sweep"]["cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"]
    assert sw["experts"] == ["share 0.05", "share 0.5", "doa-avelino-2016"]
    assert sw["p_tf"][2][i] == 3 and len(sw["p_tf"][2]) == len(names)
    assert rel["community_map"]["netdev@x"][0][0] in {"NET CORE", "NET DRIVERS"}
    assert rel["orgs"]["tables"]["cregit-tokens|cregit-unify|orgdb-4.9"]["org_summary"]["name"][0] == "Acme"
    assert [x["n"] for x in b["text"]["limitations"]] == list(range(1, 15))


def test_sections_carry_public_maintainer_names(built):
    out, _ = built
    html = out.read_text()
    rel = decode(html)["releases"][0]
    t = rel["sections"]["table"]
    assert rel["meta"]["sources"]["sections"].endswith("vt/tables/sections.parquet")
    assert rel["sections"]["people"] == ["name", "email", "organization", "organization_parent"]
    i = t["title"].index("NET CORE")
    assert t["line"][i] == 3 and t["source_url"][i].endswith("MAINTAINERS?h=vt#n3")
    assert t["maintainers"][i] == [["Nora Netter", "nora@acme.test", "acme", "acme"]]
    assert t["entries"][i][0] == ["M", "Nora Netter <nora@acme.test>"]
    assert t["subsystem_lists"][i] == ["netdev@x"] and t["matched_files"][i] == 1
    assert "maintPanel" in html and 'name="robots"' not in html


def test_page_states_the_holder_rule(built):
    assert "A holder has at least 1 unit. Holders with 0 units are not counted." in built[0].read_text()


def test_noindex_adds_the_robots_meta(tmp_path):
    make_run(tmp_path / "runs")
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None, noindex=True)
    head = out.read_text().split("</head>")[0]
    assert head.count('<meta name="robots" content="noindex, nofollow">') == 1
    assert "@@HEAD@@" not in out.read_text()


def test_noindex_flag_of_the_cli(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(site, "build", lambda *a, **kw: seen.update(kw) or {"out": "x"})
    monkeypatch.setattr(site, "wait_for_memory", lambda _: None)
    assert site.main(["--release", "vt", "--out", str(tmp_path / "x.html"), "--noindex"]) == 0
    assert seen["noindex"] is True
    assert site.main(["--release", "vt", "--out", str(tmp_path / "x.html")]) == 0
    assert seen["noindex"] is False


def test_curves_are_log_spaced(built):
    out, _ = built
    rel = decode(out.read_text())["releases"][0]
    curves = rel["person_curves"]["cregit-tokens|cregit-unify|maintainers-list"]
    c = curves["all"]
    assert c["k"][:10] == list(range(1, 11)) and c["k"][-1] == c["n"] == 40
    assert c["s"] == sorted(c["s"]) and c["s"][-1] == 10000
    names = rel["names"]["maintainers-list"]
    assert str(names.index("tiny")) not in curves and str(names.index("net")) in curves


def test_no_person_ids(built):
    out, info = built
    html = out.read_text()
    raw = json.dumps(decode(html))
    assert info["person_ids_checked"] == len(PERSONS)
    for p in PERSONS:
        assert p not in raw and p not in html


def test_leak_fails_the_build(tmp_path):
    make_run(tmp_path / "runs", leak_name=PERSONS[0])
    with pytest.raises(site.BuildError, match="person ids"):
        site.build(["vt"], tmp_path / "x.html", [tmp_path / "runs"], mirror=None)
    assert not (tmp_path / "x.html").exists()


def test_page_is_self_contained_and_small(built):
    out, info = built
    html = out.read_text()
    assert info["bytes"] == len(html.encode()) < site.MAX_BYTES
    assert "<script src" not in html and "<link" not in html
    for lib in ("vega-embed", "vega-lite", "BSD"):
        assert lib in html
    assert "DecompressionStream" in html


def test_no_orgs_gives_a_placeholder(tmp_path):
    make_run(tmp_path / "runs", orgs=False)
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    assert decode(out.read_text())["releases"][0]["orgs"] is None


def test_history_bundle_and_patchflow(tmp_path):
    run = make_run(tmp_path / "runs")
    d = run / "history-views" / "ages" / "orgdb-4.9"
    base = {**KEYS, "affiliation": "orgdb-4.9", "expert_rule": "share", "tau": 0.05, "subsystem_rule": "maintainers-list"}
    _write(d / "cregit-tokens.parquet", [
        {**base, "age_slice": s, "slice_order": o, "slice_start": None, "slice_end": None, "subsystem": sub, "layer": layer,
         "units_all": 10, "subsystem_share": 0.5, "truck_factor": 1, "pony_factor": 1, "coverage": 0.5,
         "top_firm": "acme" if layer == "firm" else None, "top_firm_share": 0.9, "holders_kept": 2}
        for s, o in (("(all)", 0), ("last 1 year", 1)) for sub in ("(all)", "net") for layer in ("person", "firm")])
    pf = run / "patchflow"
    _write(pf / "trees.parquet", [{"release": "vt", "tree_id": "mainline", "puller": PERSONS[0], "patches": 5},
                                  {"release": "vt", "tree_id": "net", "puller": PERSONS[1], "patches": 3}])
    (pf / "patchflow-vt.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" onload="x()"><script>alert(1)</script>'
                                         '<a href="https://example.test/"><text>t</text></a></svg>')
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    html = out.read_text()
    blocks = re.findall(r'class="kota-history" data-tag="vt">([^<]+)<', html)
    assert len(blocks) == 1
    h = json.loads(gzip.decompress(base64.b64decode(blocks[0])))
    ages = h["ages"]["cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"]
    rel = decode(html)["releases"][0]
    assert set(ages["i"]) == {-1, rel["names"]["maintainers-list"].index("net")}
    assert [rel["firm_ids"][j] for j in ages["tf"]] == ["acme"] * 4 and sorted(ages["sl"]) == [0, 0, 1, 1]
    assert rel["patchflow"]["lazy"] is True and "tables" not in rel["patchflow"]
    flow = block(html, "kota-patchflow", "vt")["patchflow"]
    assert flow["tables"]["trees"]["tree_id"] == ["mainline", "net"]
    assert "puller" not in flow["tables"]["trees"] and flow["dropped"]["trees"] == ["puller"]
    assert "<script" not in flow["svg"] and "onload" not in flow["svg"] and "https://example.test" not in flow["svg"]


def test_compare_releases_in_one_page(tmp_path, monkeypatch):
    make_run(tmp_path / "runs")
    seen = {}
    monkeypatch.setattr(site, "build", lambda tags, out, roots, **kw: seen.update(tags=tags) or {"out": str(out)})
    assert site.main(["--release", "vt", "--compare", "v0", "--out", str(tmp_path / "x.html"), "--min-mem-gb", "0"]) == 0
    assert seen["tags"] == ["vt", "v0"]


def test_limitations_parse():
    md = ("## Metrics\n\n9. **Truck factor ties.** The loop must break ties. Source: [x](./y.md).\n"
          "   It uses units.\n10. **Expert fallback.** When no holder reaches 5%.\n")
    items = content.parse_limitations(md)
    assert [(i["n"], i["group"], i["title"]) for i in items] == [
        (9, "Metrics", "Truck factor ties."), (10, "Metrics", "Expert fallback.")]
    assert "](" not in items[0]["text"]


@pytest.mark.skipif(not (REAL_PAGE.is_file() and (REAL_RUN / "tables" / "holders.parquet").is_file()),
                    reason="no real v7.3 page or tables")
def test_real_page_has_no_person_ids_and_fits():
    html = REAL_PAGE.read_text()
    assert len(html.encode()) < site.MAX_BYTES
    with duckdb.connect() as con:
        con.execute("SET memory_limit='1.5GB'")
        ids = {r[0] for r in con.execute(
            f"SELECT DISTINCT holder FROM '{REAL_RUN / 'tables' / 'holders.parquet'}' WHERE layer = 'person'").fetchall()}
    assert len(ids) > 1000
    raw = json.dumps(decode(html))
    assert not site.leaked_ids(raw, ids) and not site.leaked_ids(html, ids)


def test_unit_filter_rows_and_type_mix(tmp_path):
    run = make_run(tmp_path / "runs")
    t, x = run / "tables", run / "tables" / "extra"
    x.mkdir(parents=True)
    with duckdb.connect() as con:
        con.execute(f"COPY (SELECT * REPLACE (CASE WHEN subsystem_rule = 'maintainers-section' THEN "
                    f"[split_part(path, '/', 1)] ELSE subsystems END AS subsystems) FROM '{t / 'files.parquet'}') "
                    f"TO '{t / 'files2.parquet'}' (FORMAT parquet)")
        (t / "files2.parquet").replace(t / "files.parquet")
        for name in ("metrics", "holders", "files"):
            con.execute(f"COPY (SELECT *, 'code' AS unit_filter FROM '{t / (name + '.parquet')}' "
                        f"WHERE subsystem_rule = 'maintainers-section' AND (subsystem IS NULL OR subsystem <> 'sound')) "
                        f"TO '{x / (name + '.parquet')}' (FORMAT parquet)") if name != "files" else \
                con.execute(f"COPY (SELECT *, 'code' AS unit_filter FROM '{t / 'files.parquet'}' "
                            f"WHERE subsystem_rule = 'maintainers-section' AND path <> 'sound/c.c') "
                            f"TO '{x / 'files.parquet'}' (FORMAT parquet)")
        con.execute(f"COPY (SELECT 'vt' AS release, unnest(['net/a.c', 'net/b.c', 'sound/c.c']) AS path, "
                    f"unnest(['code', 'header', 'code']) AS filetype) TO '{t / 'filetypes.parquet'}' (FORMAT parquet)")
    out = tmp_path / "site" / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    rel = decode(out.read_text())["releases"][0]
    assert rel["unit_filters"] == ["code"]
    key = "cregit-tokens|cregit-unify|orgdb-4.9|maintainers-section"
    names = rel["names"]["maintainers-section"]
    assert key + "#code" in rel["subsystems"] and key + "#code" in rel["kernel"]
    code_units = dict(zip(names, rel["subsystems"][key + "#code"]["units"]))
    all_units = dict(zip(names, rel["subsystems"][key]["units"]))
    assert code_units["net"] == all_units["net"] and code_units["sound"] is None and all_units["sound"] is not None
    assert key + "#code" in rel["firm_units"]
    assert rel["overlap"]["maintainers-section"]["files"] == 3  # the code rows are not counted twice
    mix = rel["type_mix"]["maintainers-section"]
    types = rel["filetypes"]
    got = {names[i]: [(types[m[j]], m[j + 1]) for j in range(0, len(m), 2)] for i, m in enumerate(mix) if m}
    assert got == {"net": [("code", 100), ("header", 100)], "sound": [("code", 100)]}


def _app_measures() -> list[str]:
    js = (Path(site.__file__).parent / "app.js").read_text()
    body = re.search(r"const MEAS = \{(.*?)\n  \};", js, re.S).group(1)
    return re.findall(r"(\w+): \['", body)


def test_every_measure_has_a_meaning_text():
    meas = _app_measures()
    assert set(meas) == {"hhi", "eff", "gini", "cr1", "cr4", "cr10", "tf", "pf"}
    for m in meas:
        assert content.MEANINGS["ef" if m == "pf" else m]
    js = (Path(site.__file__).parent / "app.js").read_text()
    rows = re.findall(r"^    \['(\w+)', '", js[js.index("const MEASURE_ROWS"):js.index("function measureTable")], re.M)
    assert set(rows) <= set(content.MEANINGS)
    assert "doi:10.2307/1926955" in content.MEANINGS["eff"]


def test_meaning_texts_hold_no_judgement_word():
    from kota import labels
    texts = [*content.MEANINGS.values(), content.POSITION, content.EQUAL_HOLDERS, content.HOLDER_RULE]
    assert labels.untraced(" ".join(texts)) == {}
    for word in ("good", "bad", "worse", "better", "fragile", "alarming", "threshold"):
        assert not re.search(rf"\b{word}\b", " ".join(texts), re.I)


def _exact_hhi(units: list[int]):
    from fractions import Fraction
    t = sum(units)
    return Fraction(sum(u * u for u in units), t * t)


def test_bundle_ranks_every_measure_exactly(built):
    out, _ = built
    b = decode(out.read_text())
    rel = b["releases"][0]
    names = rel["names"]["maintainers-list"]
    t = rel["subsystems"]["cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"]
    for c in site.RANK_COLS:
        assert len(t["rk_" + c]) == len(names)
        assert all(isinstance(x, int) and 1 <= x <= len(names) for x in t["rk_" + c])
    assert names == ["net", "sound", "tiny"]
    assert t["rk_p_hhi"] == [3, 2, 1] and t["rk_p_eff"] == [1, 2, 3]
    assert t["rk_p_gini"] == [1, 2, 3]
    assert t["rk_p_tf"] == [1, 1, 1] and t["rk_f_tf"] == [1, 2, 2]
    assert t["rk_p_cr10"] == [3, 2, 1]
    firm = {}
    for sub, (n, scale) in {"net": (30, 900), "sound": (12, 50), "tiny": (3, 10)}.items():
        _, firms, _, _ = _holders(sub, n, scale)
        firm[sub] = _exact_hhi([firms[f] for f in FIRMS])
    order = sorted(firm.values(), reverse=True)
    assert t["rk_f_hhi"] == [1 + order.index(firm[s]) for s in names]
    assert t["rk_f_eff"] == [len(names) - r + 1 for r in t["rk_f_hhi"]]
    assert "rk_p_hhi" not in rel["kernel"]["cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"]


def test_a_layer_with_no_holder_has_no_rank():
    row = {"p_holders": 0, "p_tf": 0, "pony": 0, "p_major": 0}
    assert site.exact_measures(row, "p", {"x_n": 0, "x_total": 0, "x_sum_sq": 0, "x_weighted": 0,
                                          "x_top1": 0, "x_top4": 0, "x_top10": 0}) == {}
    row = {"f_holders": 2, "f_tf": 1, "f_ef": 1, "f_major": True}
    got = site.exact_measures(row, "f", None)
    assert got == {"f_tf": 1, "f_ef": 1}


def test_page_shows_position_equal_holders_and_meaning(built):
    out, _ = built
    html = out.read_text()
    b = decode(html)
    assert b["text"]["meanings"] == content.MEANINGS
    assert b["text"]["position"] == content.POSITION
    assert b["text"]["equal_holders"] == content.EQUAL_HOLDERS
    assert b["text"]["holder_rule"] == content.HOLDER_RULE
    assert "Holders with 0 units are dropped" in content.HOLDER_RULE
    v = html[html.index("V.measures = (root)"):html.index("// ---- heat tree ----")]
    for part in ("What this value means", "meaningList(", "posOf(x, pk)", "posOf(x, fk)", "equalHolders(x.p_eff",
                 "equalHolders(x.f_eff", "positionNote()"):
        assert part in v
    s = html[html.index("V.subsystem = (root)"):html.index("V.measures = (root)")]
    for part in ("measureTable(r)", "Equal-holders unit", "equalHolders(r.p_eff", "equalHolders(r.f_eff",
                 "positionNote()", "What these values mean", "meaningList("):
        assert part in s
    m = html[html.index("function measureTable"):html.index("function typeMixBlock")]
    assert "position, persons" in m and "position, firms" in m and "fPos(posAny(r, c))" in m


def test_built_page_passes_the_label_scan(built):
    from kota import labels
    assert labels.main([str(built[0])]) == 0


def test_bundle_ranks_the_firm_coverage_exactly(built):
    from fractions import Fraction
    rel = decode(built[0].read_text())["releases"][0]
    t = rel["subsystems"]["cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"]
    cov = [Fraction(u, a) for u, a in zip(t["f_units"], t["units"])]
    order = sorted(cov, reverse=True)
    assert t["rk_coverage"] == [1 + order.index(c) for c in cov]
    row = {"f_holders": 2, "f_tf": 1, "f_ef": 1, "f_units": 3, "x_f_units_all": 4}
    assert site.exact_measures(row, "f", None)["coverage"] == Fraction(3, 4)
    assert "coverage" not in site.exact_measures({**row, "x_f_units_all": 0}, "f", None)
    assert "coverage" not in site.exact_measures({**row, "f_units": 3.0}, "f", None)


def _page_code() -> str:
    return site.app_script()


def _view(code: str, start: str, end: str) -> str:
    return code[code.index(start):code.index(end)]


def test_every_meaning_id_of_the_page_has_a_text_and_a_name():
    code = _page_code()
    lists = re.findall(r"(?:meaningList|meaningBlock)\(\[([^\]]*)\]", code)
    lists += re.findall(r"const (?:MAIN|AT)_MEANINGS = \[([^\]]*)\]", code)
    ids = {i for body in lists for i in re.findall(r"'(\w+)'", body)}
    assert {"coverage", "ratio", "log2_ratio", "reversed", "top1_commits", "trailer_ef", "self_review",
            "pf_folder", "top_tree_share", "top10_share", "alltime"} <= ids
    assert ids <= set(content.MEANINGS)
    assert set(content.MEANINGS) == set(content.MEANING_NAMES)
    # each measure name of the subsystem page table and of the History tables has its meaning id
    assert {"tf", "ef", "major", "hhi", "eff", "gini", "cr1", "cr4", "cr10", "coverage", "ratio", "log2_ratio",
            "reversed", "units", "holders"} <= set(re.findall(r"'(\w+)'", re.search(
                r"const MAIN_MEANINGS = \[([^\]]*)\]", code).group(1)))
    assert "firm coverage" in content.MEANING_NAMES.values()


def test_new_texts_hold_no_judgement_word_and_no_limit_word():
    from kota import labels
    texts = [*content.MEANINGS.values(), *content.MEANING_NAMES.values(), content.KERNEL_POSITION,
             content.SELECTION_POSITION, content.DECIMAL_ONLY, content.FOLDER_POSITION, content.POSITION]
    assert labels.untraced(" ".join(texts)) == {}
    for word in ("good", "bad", "worse", "better", "fragile", "alarming", "threshold", "band", "cut", "healthy",
                 "risky", "oligopoly", "dominant", "concentrated"):
        assert not re.search(rf"\b{word}\b", " ".join(texts), re.I), word


def test_bundle_carries_the_position_texts(built):
    b = decode(built[0].read_text())
    for k, v in (("meaning_names", content.MEANING_NAMES), ("kernel_position", content.KERNEL_POSITION),
                 ("selection_position", content.SELECTION_POSITION), ("decimal_only", content.DECIMAL_ONLY),
                 ("folder_position", content.FOLDER_POSITION)):
        assert b["text"][k] == v


def test_overview_shows_positions_equal_holders_and_meanings():
    v = _view(_page_code(), "V.overview = (root)", "function sortRows")
    for c in ("p_tf", "f_tf", "ratio", "log2_ratio", "pony", "f_ef", "coverage", "f_hhi", "f_cr1"):
        assert f"pc('{c}'" in v, c
    assert "withPos(equalHolders(r.f_eff, 'firms'), posAny(r, 'f_eff'))" in v and "meaningBlock([" in v
    tiles = _view(_page_code(), "function selectionTiles", "V.overview = (root)")
    assert "equalHolders(a.neff, 'firms')" in tiles and "kernelEqual(k)" in tiles
    assert "B.text.selection_position" in tiles and "kernelNote()" in tiles


def test_measures_view_lists_every_included_subsystem():
    v = _view(_page_code(), "V.measures = (root)", "// ---- heat tree ----")
    assert "POS_SHOW" not in v and "slice(0, 50)" not in v
    assert "sorted.slice(0, tableLimit)" in v and "Show 200 more" in v and "kernelNote()" in v


def test_expert_page_shows_positions_equal_holders_and_meanings():
    v = _view(_page_code(), "V.expert = (root)", "// ---- method ----")
    assert "setPositions(all, 'x'" in v and "setPositions(all, 'y'" in v and "isInt(o.x)" in v
    assert "withPos(fInt(o.x), o.pos_x)" in v and "withPos(fInt(o.y), o.pos_y)" in v
    assert "equalHolders(o.r[effKey], who)" in v and "kernelNote()" in v and "kernelEqual(kernelRow(), KWF)" in v
    assert "meaningBlock(['tf'" in v and "Show 200 more" in v


def test_subsystem_sections_show_positions_and_meanings():
    code = _page_code()
    m = _view(code, "function measureTable", "function typeMixBlock")
    assert "pos('coverage')" in m and "pos('ratio')" in m and "pos('log2_ratio')" in m
    h = _view(code, "function historySection", "// ---- subsystem page: patch flow ----")
    for view in ("ages", "activity", "trailers", "self_review"):
        assert f"histRowsPos(h, '{view}'" in h, view
    assert "frac(x.cu, x.ca)" in h and "frac(x.tc, x.kc)" in h and "frac(x.same, x.pairs)" in h
    assert h.count("meaningBlock([") == 3 and "meaningList(['self_review'])" in h
    assert "equalHolders(x.pe, 'persons')" in h and "B.text.decimal_only" in h
    f = _view(code, "function flowSection", "// ---- subsystem page: releases compared ----")
    assert "flowPositions(x.t)" in f and "equalHolders(o.effective_holders" in f and "meaningBlock([" in f
    c = _view(code, "function compareSection", "// ---- measures across the selection ----")
    assert "withPos(fmt(p.row[k]), posAny(p.row, k, p.list))" in c and "'p_eff', 'equal-holders unit, persons'" in c
    assert "treeNotes()" in _view(code, "V.subsystem = (root)", "V.measures = (root)")
    assert "treeNotes()" in _view(code, "V['heat-tree'] = (root)", "// ---- organizations ----")
    t = _view(code, "function treeIndex", "const pfColour")
    assert "setPositions(list, 'person_pf'" in t and "n.firm_holders > 0" in t


def test_history_and_patch_flow_pages_show_the_notes():
    code = _page_code()
    h = _view(code, "function historyPage", "// ---- Subsystem page section ----")
    assert "atMeasureTable(s, x.t), atEqual(s, 'kernel-wide'), kernelNote()" in h and "meaningBlock(AT_MEANINGS)" in h
    s = _view(code, "function atSubsTable", "// ---- method text")
    for c in ("a_p_tf", "s_p_tf", "a_f_tf", "s_f_tf", "a_p_pony", "a_f_ef", "a_f_hhi", "a_f_log2"):
        assert f"pc('{c}'" in s, c
    assert "rows.slice(0, 50)" not in s and "Show 200 more" in s
    assert "ratio (firm-TF / person-TF)" not in code and "The ratio is firm-TF / person-TF" not in code
    sub = code[code.index("function subsystemHistory"):]
    assert "atTiles(s, sd, x.t), atMeasureTable(s, x.t)" in sub and "meaningList(['alltime', 'tokens', 'self_deletion', 'fate'])" in sub
    tiles = _view(code, "function atSharePos", "function atMatrix")
    assert "frac(a.deleted[j], a.added[j])" in tiles and "frac(a.same_firm[j], a.firm_code[j])" in tiles
    st = _view(code, "V.subsystem = (root)", "typeMixBlock(r));")
    for c in ("p_tf", "f_tf", "ratio", "log2_ratio", "pony", "f_ef", "coverage"):
        assert f"posAny(r, '{c}')" in st, c
    p = _view(code, "function releaseStats", "function patchflowPage")
    assert "kernelNote()" in p and "meaningList(['top10_share'])" in p


def test_history_views_carry_the_integer_inputs(tmp_path):
    run = make_run(tmp_path / "runs")
    d = run / "history-views"
    base = {**KEYS, "affiliation": "orgdb-4.9", "expert_rule": "share", "tau": 0.05, "subsystem_rule": "maintainers-list"}
    _write(d / "ages" / "orgdb-4.9" / "cregit-tokens.parquet", [
        {**base, "age_slice": "last 1 year", "slice_order": 1, "slice_start": None, "slice_end": None, "subsystem": sub,
         "layer": layer, "units_all": 10, "units_kept": 7 if layer == "firm" else 10, "subsystem_share": 0.5,
         "truck_factor": 1, "pony_factor": 1, "coverage": 0.7, "top_firm": "acme" if layer == "firm" else None,
         "top_firm_share": 0.9, "holders_kept": 2, "effective_holders": 1.6 if layer == "firm" else 2.0}
        for sub in ("(all)", "net") for layer in ("person", "firm")])
    act = {"release": "vt", "identity": "cregit-unify", "affiliation": "orgdb-4.9", "granularity": "year",
           "subsystem_rule": "maintainers-list", "subsystem": "net"}
    _write(d / "activity" / "orgdb-4.9" / "yearly.parquet", [
        {**act, "period_start": "2025-01-01", "layer": layer, "commits": 9, "commits_kept": 8 if layer == "firm" else 9,
         "active_holders": 3, "top1_share": 0.625} for layer in ("person", "firm")])
    _write(d / "activity" / "orgdb-4.9" / "top_yearly.parquet", [
        {**act, "period_start": "2025-01-01", "layer": "firm", "rank": 1, "commits": 5, "share": 0.625, "firm": "acme"}])
    for f in ("yearly", "top_yearly"):
        p = d / "activity" / "orgdb-4.9" / f"{f}.parquet"
        with duckdb.connect() as con:
            con.execute(f"COPY (SELECT * REPLACE (period_start::DATE AS period_start) FROM '{p}') TO '{p}.t' (FORMAT parquet)")
        Path(f"{p}.t").replace(p)
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    h = block(out.read_text(), "kota-history", "vt")
    ages = h["ages"]["cregit-tokens|cregit-unify|orgdb-4.9|maintainers-list"]
    assert ages["cu"] == [7, 7] and ages["ca"] == [10, 10] and ages["fe"] == [1.6, 1.6] and ages["pe"] == [2.0, 2.0]
    a = h["activity"]["cregit-unify|orgdb-4.9|maintainers-list"]
    assert a["tc"] == [5] and a["kc"] == [8] and a["f1"] == [0.625]


def test_page_ranks_the_fate_shares_and_the_patch_flow_concentration():
    code = _page_code()
    fate = _view(code, "function fatePos", "function atHolders")
    assert "exactPositions(tab['rk_' + k].map((v) => (isNum(v) ? -v : null)))" in fate
    assert "withPos(fPct(x[k]), fatePos(x._tab, i, k))" in fate
    sub = code[code.index("function subsystemHistory"):]
    assert "fate of leavers' code have no position" not in sub
    f = _view(code, "function flowSection", "// ---- subsystem page: releases compared ----")
    assert "!c.startsWith('rk_')" in f and "pos[c] ? withPos(flowCell(o[c]), pos[c][o._j])" in f
    assert "the list stops at 50 owners has no position" in f
    assert "x.startsWith('rk_')" in f and "isNum(t[rc][j]) ? -t[rc][j] : null" in f
    assert "patches: (t, j) => t.patches[j], trees: (t, j) => t.trees[j]" in f
    h = _view(code, "function historySection", "// ---- subsystem page: patch flow ----")
    assert "{ u: (x) => x.u, ph: (x) => x.ph, fh: (x) => x.fh," in h
    assert "{ c: (x) => x.c, pa: (x) => x.pa, fa: (x) => x.fa," in h
    assert "{ n: (x) => x.n, ph: (x) => x.ph, fh: (x) => x.fh," in h
    assert h.count("and the equal-holders values have no position") == 2


def test_history_attributions_show_with_the_concept_they_measure(tmp_path):
    from kota.runner import BLAME_PREFIX, TOKENS
    from kota.sources.token_history import HISTORY_ATTRIBUTIONS

    run = make_run(tmp_path / "runs")
    with duckdb.connect() as con:
        for t in ("metrics", "holders", "files"):
            p = run / "tables" / f"{t}.parquet"
            parts = " UNION ALL ".join(
                f"SELECT * REPLACE ('{a}' AS attribution) FROM '{p}'" for a in ("cregit-tokens", *HISTORY_ATTRIBUTIONS))
            con.execute(f"COPY ({parts}) TO '{p}.new' (FORMAT parquet)")
            Path(f"{p}.new").replace(p)
    out = tmp_path / "site" / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    b = decode(out.read_text())
    rel = b["releases"][0]
    assert {c["attribution"] for c in rel["combos"]} == {"cregit-tokens", *HISTORY_ATTRIBUTIONS}
    for a in HISTORY_ATTRIBUTIONS:
        assert f"{a}|cregit-unify|orgdb-4.9|maintainers-list" in rel["subsystems"]
        text = b["text"]["adapters"][a]
        assert text.startswith("contribution concentration (activity; date window: the whole history up to the tag)")
        assert "also in the extra subsystem rules and the code unit filter" in text
        assert "The expert-rule sweep (the τ values and the DOA rule), the age slices and the heat tree do not apply" in text
    for a in (TOKENS, BLAME_PREFIX + "c100", BLAME_PREFIX + "plain"):
        assert b["text"]["adapters"][a].startswith("authorship concentration (surviving code at the tag)")
    js = (Path(site.__file__).parent / "app.js").read_text()
    for a in HISTORY_ATTRIBUTIONS:
        assert f"'{a}':" in js
    assert "no date window" not in out.read_text() and "no date window" not in js
    assert "measure it (date window: the whole history up to the tag)." in js
    assert "so those views have no rows for them." in js


def _history_run_with_windows(tmp_path, windows):
    """make_run with every row on history-commits, and in tables/extra the maintainers-section rows
    again for each (unit filter, date window, units factor) of ``windows``; sound has no unit there."""
    run = make_run(tmp_path / "runs")
    t, x = run / "tables", run / "tables" / "extra"
    x.mkdir(parents=True)
    with duckdb.connect() as con:
        for name in ("metrics", "holders", "files"):
            p = t / f"{name}.parquet"
            con.execute(f"COPY (SELECT * REPLACE ('history-commits' AS attribution) FROM '{p}') TO '{p}.new' (FORMAT parquet)")
            Path(f"{p}.new").replace(p)
        for name in ("metrics", "holders", "files") if windows else ():
            src = t / f"{name}.parquet"
            keep = "path <> 'sound/c.c'" if name == "files" else "(subsystem IS NULL OR subsystem <> 'sound')"
            parts = " UNION ALL ".join(
                f"SELECT *, '{uf}' AS unit_filter, '{w}' AS date_window FROM '{src}' "
                f"WHERE subsystem_rule = 'maintainers-section' AND {keep}" for uf, w in windows)
            con.execute(f"COPY ({parts}) TO '{x / (name + '.parquet')}' (FORMAT parquet)")
    return run


def test_date_window_rows_go_under_their_own_keys(tmp_path):
    w = "2020-01-01..2022-01-01T12:00:00"
    _history_run_with_windows(tmp_path / "a", [("all", w), ("all", "..2020-01-01")])
    _history_run_with_windows(tmp_path / "b", [])
    out_a, out_b = tmp_path / "a.html", tmp_path / "b.html"
    site.build(["vt"], out_a, [tmp_path / "a" / "runs"], mirror=None)
    site.build(["vt"], out_b, [tmp_path / "b" / "runs"], mirror=None)
    rel, whole = decode(out_a.read_text())["releases"][0], decode(out_b.read_text())["releases"][0]
    assert rel["date_windows"] == [
        {"name": "..2020-01-01", "start": None, "end": "2020-01-01T00:00:00"},
        {"name": w, "start": "2020-01-01T00:00:00", "end": "2022-01-01T12:00:00"}]
    assert rel["meta"]["sources"]["date_windows"] == ["..2020-01-01", w]
    assert whole["date_windows"] == []
    key = "history-commits|cregit-unify|orgdb-4.9|maintainers-section"
    names = rel["names"]["maintainers-section"]
    for name in (w, "..2020-01-01"):
        assert key + "@" + name in rel["subsystems"] and key + "@" + name in rel["kernel"]
        assert key + "@" + name not in rel["firm_units"]
        win = dict(zip(names, rel["subsystems"][key + "@" + name]["units"]))
        assert win["sound"] is None and win["net"] is not None
    assert {k.split("@")[0] for k in rel["subsystems"] if "@" in k} == {
        "history-commits|cregit-unify|orgdb-4.9|maintainers-section",
        "history-commits|cregit-unify|orgdb-4.9-parent|maintainers-section"}
    for part in ("subsystems", "kernel", "firm_units", "overlap", "type_mix"):
        a = {k: v for k, v in (rel[part] or {}).items() if "@" not in k}
        assert a == (whole[part] or {}), part
    assert dict(zip(names, rel["subsystems"][key]["units"]))["sound"] is not None


def test_date_window_with_a_unit_filter(tmp_path):
    w = "2020-01-01.."
    _history_run_with_windows(tmp_path, [("code", "all"), ("code", w)])
    out = tmp_path / "x.html"
    site.build(["vt"], out, [tmp_path / "runs"], mirror=None)
    rel = decode(out.read_text())["releases"][0]
    key = "history-commits|cregit-unify|orgdb-4.9|maintainers-section"
    assert rel["unit_filters"] == ["code"]
    assert key + "#code" in rel["subsystems"] and key + "#code@" + w in rel["subsystems"]
    assert key + "@" + w not in rel["subsystems"]
    assert [x["name"] for x in rel["date_windows"]] == [w]


def test_page_shows_the_date_window_and_lets_the_reader_change_it():
    js = (Path(site.__file__).parent / "app.js").read_text()
    assert "dw: 'all'" in js
    assert "baseKey(rule) + ftPart(rel, rule) + (dwOn(rel, rule) ? '@' + S.dw : '')" in js
    assert "selectCtl('Date window', 'dw', opts" in js
    assert "HISTORY_ATTRS.includes(S.attr) ? pick(S.dw, ['all'].concat((R().date_windows || []).map((w) => w.name))) : 'all'" in js
    assert "Date window: none. ${S.attr} counts the surviving code at the tag (authorship concentration), one snapshot" in js
    assert "'Date window: the whole history up to the tag (every unit, also the units with no valid author time).'" in js
    assert "out.push(dwSentence());" in js
    assert "ftOn(rel) || dwOn(rel) ? null" in js

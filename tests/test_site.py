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

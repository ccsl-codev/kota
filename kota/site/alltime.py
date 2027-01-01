"""The all-time block of the explorer: the tables of ``history-views/alltime/`` (one release).

Source: ``kota.stages.history_measures`` (``<run>/history-views/alltime/<affiliation>/`` and its
``stats.json``). Per affiliation and subsystem rule, one row per subsystem (an index into the
names of the rule; -1 is the kernel, -2 the code of deleted paths):

* ``subs``: tokens ever added, alive and deleted, and the KOTA measures of the all-time tokens
  (``a_*``) next to those of the alive tokens (``s_*``), person layer (``p``) and firm layer (``f``).
* ``selfdel``: the tokens removed, those of firm code, removed by the same firm, removed by the same
  person (a count only) and removed with no remover.
* ``fate``: per layer and group (``leaver`` or ``active``): the holders, their tokens and the shares
  alive, removed by the same firm, by another firm, by a non-firm and with no remover.
* ``mats``: who removes whose code: the ``MATRIX_FIRMS`` (kernel: ``KERNEL_MATRIX_FIRMS``) firms
  that removed or lost the most tokens, then each non-firm, then ``OTHER`` (the other firms). The
  matrix is row-major, remover x original.
* ``pairs``: the largest cross-firm pairs (remover and original are different firms).

``mats`` and ``pairs`` have a row per subsystem for the affiliations of ``DETAIL_AFFS`` only; the
other affiliations have the kernel row only (page size). Shares keep 3 significant digits.

``subs`` also has ``rk_<column>`` for each column of ``RANKED``: the rank of the subsystem among
all subsystems of the rule with an all-time row (``kota.metrics.position``, rank 1 = highest
value, ties share a rank). The kernel row and the deleted paths have no rank. The ranks compare
exact values: the integer counts as they are, HHI, effective holders and Gini from the integer
token sums of ``contribution`` (``exact_sums``), and the ratio as a fraction of the two integer
truck factors. A layer with no holder has no rank.

Each ``fate`` table also has ``rk_<share>`` for the shares of ``FATE_COUNTS``: the rank of the
subsystem among all subsystems of the rule with a row of the same layer and group, from the integer
token counts of ``fate`` (count / ``units``). The kernel row and the deleted paths have no rank.

``surv``: the survival ratio per holder. For the ``SURVIVAL_HOLDERS`` holders of each layer with
the most tokens added (ties: more tokens alive first), the two integer counts of ``contribution``:
``added`` (the token lineages that the holder contributed) and ``alive`` (those of them alive at the
tag). The survival ratio is alive / added (``survival_ratio``, an exact ``Fraction``); the page stores
the two integers, so the ratio has no rounding. ``p`` holds ``added, alive`` pairs (persons, as
ranks only), ``f`` holds ``firm, added, alive`` triples, one list per row of ``i``. A holder with 0
tokens added is not a holder of contribution concentration and has no row. Like ``mats``, the
affiliations of ``DETAIL_AFFS`` have a row per subsystem, the others the kernel row only (page size).

``holders`` (kernel-wide, the same under each rule) holds the largest firms by name and the largest
persons as anonymous ranks only, with no id. Firms are indices into the release's firm list.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

from kota.adapters.base import NON_FIRMS
from kota.metrics.position import exact_values, ranks

KERNEL = "(all)"
DELETED_PATH = "(deleted path)"
NO_REMOVER = "(no remover)"
OTHER = -1
MATRIX_FIRMS = 6
KERNEL_MATRIX_FIRMS = 10
PAIRS = 8
KERNEL_PAIRS = 25
TOP_HOLDERS = 20
HOLDER_RULE = "maintainers-section"
DETAIL_AFFS = ("orgdb-4.9",)
SURVIVAL_HOLDERS = 10
METRIC_COLS = {
    "person": [("tf", "truck_factor"), ("pony", "pony_factor"), ("hhi", "hhi"), ("eff", "effective_holders"),
               ("gini", "gini"), ("holders", "holders"), ("units", "units")],
    "firm": [("tf", "truck_factor"), ("ef", "elephant_factor"), ("hhi", "hhi"), ("eff", "effective_holders"),
             ("gini", "gini"), ("holders", "holders"), ("ratio", "tf_ratio"), ("log2", "log2_ratio")],
}
RANKED = [f"{w}_{c}" for w in ("a", "s") for c in
          ("p_tf", "p_pony", "p_hhi", "p_eff", "p_gini", "p_holders",
           "f_tf", "f_ef", "f_hhi", "f_eff", "f_gini", "f_holders", "f_ratio", "f_log2")]
FATE_COLS = [("h", "holders"), ("u", "units"), ("alive", "alive_share"), ("same", "same_firm_share"),
             ("other", "other_firm_share"), ("unaff", "unaffiliated_share"), ("none", "no_remover_share")]
FATE_COUNTS = [("alive", "alive"), ("same", "same_firm"), ("other", "other_firm"), ("unaff", "unaffiliated"),
               ("none", "no_remover")]


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _num(v, digits: int = 4):
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return float(f"{v:.{digits}g}")
    return v


def _index(names: dict[str, int], sub: str) -> int | None:
    if sub == KERNEL:
        return -1
    if sub == DELETED_PATH:
        return -2
    return names.get(sub)


def _push(t: dict, values: dict) -> None:
    for c in t:
        t[c].append(_num(values.get(c), 3))


def _table(cols: list[str]) -> dict:
    return {c: [] for c in cols}


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def exact_sums(con, contribution: str) -> dict:
    """Per ``(rule, subsystem, layer, view)`` (view ``a`` all-time, ``s`` surviving): the number of
    holders with at least 1 token, their tokens, the sum of the squared tokens and the sum of
    ``i * tokens`` with the holders in ascending order of tokens (``i`` from 1). The firm layer
    leaves out the non-firms, as the firm measures do."""
    out = {}
    for rule, sub, layer, w, n, total, sq, weighted in con.execute(f"""
            WITH c AS (SELECT subsystem_rule AS r, subsystem AS s, layer AS l, holder AS h,
                              CAST(added AS HUGEINT) AS a, CAST(alive AS HUGEINT) AS v
                       FROM read_parquet({contribution}) WHERE layer = 'person' OR is_firm),
            u AS (SELECT r, s, l, 'a' AS w, h, a AS u FROM c WHERE a > 0
                  UNION ALL SELECT r, s, l, 's', h, v FROM c WHERE v > 0),
            o AS (SELECT *, row_number() OVER (PARTITION BY r, s, l, w ORDER BY u, h) AS i FROM u)
            SELECT r, s, l, w, count(*), sum(u), sum(u * u), sum(i * u) FROM o GROUP BY ALL""").fetchall():
        out[(rule, sub, layer, w)] = (int(n), int(total), int(sq), int(weighted))
    return out


def exact_row(v: dict, sums: dict, rule: str, sub: str) -> dict:
    """The exact value of each column of ``RANKED`` for one all-time row ``v`` (None: no value)."""
    out: dict = {c: None for c in RANKED}
    for w in ("a", "s"):
        for layer, l, ints in (("person", "p", ("tf", "pony", "holders")), ("firm", "f", ("tf", "ef", "holders"))):
            if not _int(v.get(f"{w}_{l}_holders")) or v[f"{w}_{l}_holders"] <= 0:
                continue
            for c in ints:
                if _int(v.get(f"{w}_{l}_{c}")):
                    out[f"{w}_{l}_{c}"] = v[f"{w}_{l}_{c}"]
            x = sums.get((rule, sub, layer, w))
            ex = exact_values(*x, {}) if x else None
            for c in ("hhi", "eff", "gini"):
                out[f"{w}_{l}_{c}"] = ex[c] if ex else None
        p, f = out[f"{w}_p_tf"], out[f"{w}_f_tf"]
        if p is not None and f is not None and f > 0:
            out[f"{w}_f_ratio"] = Fraction(p, f)
            out[f"{w}_f_log2"] = Fraction(p, f) if p > 0 else None
    return out


def fate_share(part, units) -> Fraction | None:
    """A fate share as the fraction of two integer token counts (None: no integer count or no units)."""
    if not (_int(part) and _int(units)) or units <= 0:
        return None
    return Fraction(part, units)


def survival_ratio(alive, added) -> Fraction | None:
    """The survival ratio of one holder: surviving units / contributed units, as an exact fraction.

    None (no ratio) when the holder contributed no unit, or when a count is not an integer."""
    if not (_int(alive) and _int(added)) or added <= 0:
        return None
    return Fraction(alive, added)


def survival_rows(con, contribution: str, index: dict[str, dict[str, int]], fid, kernel_only: bool,
                  n: int = SURVIVAL_HOLDERS) -> dict[str, dict]:
    """Per rule, the ``surv`` table: the ``n`` holders of each layer with the most tokens added."""
    where = f"AND subsystem = {_lit(KERNEL)}" if kernel_only else ""
    out: dict[str, dict] = {}
    rows: dict = {}
    for rule, sub, layer, h, a, v in con.execute(f"""
            SELECT subsystem_rule, subsystem, layer, holder, added, alive FROM (
                SELECT *, row_number() OVER (PARTITION BY subsystem_rule, subsystem, layer
                                             ORDER BY added DESC, alive DESC, holder) AS k
                FROM read_parquet({contribution}) WHERE added > 0 {where})
            WHERE k <= {int(n)} ORDER BY subsystem_rule, subsystem, layer, k""").fetchall():
        i = _index(index[rule], sub) if rule in index else None
        if i is None:
            continue
        r = rows.setdefault((rule, i), {"p": [], "f": []})
        if layer == "person":
            r["p"] += [int(a), int(v)]
        elif layer == "firm":
            r["f"] += [fid(h), int(a), int(v)]
    for (rule, i), r in sorted(rows.items()):
        t = out.setdefault(rule, {"i": [], "p": [], "f": []})
        t["i"].append(i)
        t["p"].append(r["p"])
        t["f"].append(r["f"])
    return out


def matrix(pairs: dict[tuple[str, str], int], is_firm: dict[str, bool], n_firms: int,
           fid) -> tuple[list[int], list[int]]:
    """The categories (firm indices, ``OTHER`` last) and the row-major matrix remover x original.

    The ``n_firms`` firms with the most tokens removed or lost come first, then each non-firm
    that is in a pair, then ``OTHER`` when a firm is left out."""
    vol: dict[str, int] = defaultdict(int)
    for (r, o), n in pairs.items():
        vol[r] += n
        vol[o] += n
    firms = sorted((f for f in vol if is_firm.get(f, f not in NON_FIRMS)), key=lambda f: (-vol[f], f))
    top = firms[:n_firms]
    rest = [f for f in sorted(vol) if not is_firm.get(f, f not in NON_FIRMS)]
    cats = top + rest
    pos = {f: k for k, f in enumerate(cats)}
    other = len(cats) if len(firms) > n_firms else None
    size = len(cats) + (other is not None)
    m = [0] * (size * size)
    for (r, o), n in pairs.items():
        a = pos.get(r, other)
        b = pos.get(o, other)
        m[a * size + b] += int(n)
    return [fid(f) for f in cats] + ([OTHER] if other is not None else []), m


def alltime_view(con, run: Path, names: dict[str, list[str]], fid,
                 detail_affs: tuple[str, ...] = DETAIL_AFFS) -> tuple[dict | None, list[str]]:
    """The all-time block of ``run`` (None without ``history-views/alltime/``) and its sources.

    ``fid`` maps a firm id to its index in the release's firm list."""
    root = run / "history-views" / "alltime"
    if not root.is_dir():
        return None, []
    index = {rule: {n: i for i, n in enumerate(ns)} for rule, ns in names.items()}
    stats_p = root / "stats.json"
    stats = json.loads(stats_p.read_text()) if stats_p.is_file() else {}
    out: dict = {"meta": {k: stats.get(k) for k in ("tag_time", "leaver_cutoff", "leaver_months", "tokens", "paths",
                                                     "path_sources")},
                 "survival_holders": SURVIVAL_HOLDERS, "affs": {}}
    srcs: list[str] = []
    for aff_dir in sorted(p for p in root.iterdir() if p.is_dir() and (p / "contribution.parquet").is_file()):
        aff = aff_dir.name
        srcs.append(str(aff_dir.relative_to(run)))
        P = {t: _lit(aff_dir / f"{t}.parquet") for t in
             ("contribution", "metrics", "deletions", "self_deletion", "fate", "fate_holders")}
        meta = con.execute(f"SELECT any_value(attribution), any_value(credit), any_value(identity), any_value(expert_rule), "
                           f"any_value(tau) FROM read_parquet({P['metrics']})").fetchall()[0]
        rules: dict = {}

        def rule_of(rule: str) -> dict | None:
            if rule not in index:
                return None
            if rule not in rules:
                rules[rule] = {
                    "subs": _table(["i", "added", "alive", "deleted"]
                                   + [f"{w}_{l[0]}_{c}" for l in ("person", "firm") for w in ("a", "s")
                                      for c, _ in METRIC_COLS[l]]),
                    "selfdel": _table(["i", "removed", "firm_code", "same_firm", "same_firm_share", "same_person",
                                       "no_remover"]),
                    "fate": {f"{l}|{g}": _table(["i"] + [c for c, _ in FATE_COLS])
                             for l in ("person", "firm") for g in ("leaver", "active")},
                    "mats": {"i": [], "f": [], "m": []},
                    "pairs": _table(["i", "r", "o", "n", "s"]),
                }
            return rules[rule]

        tot = {(r, s): (a, al, d) for r, s, a, al, d in con.execute(f"""
            SELECT subsystem_rule, subsystem, sum(added), sum(alive), sum(deleted)
            FROM read_parquet({P['contribution']}) WHERE layer = 'person' GROUP BY ALL""").fetchall()}
        mcols = [f"{w}_{c}" for w in ("alltime", "surviving") for c in
                 sorted({c for l in METRIC_COLS.values() for _, c in l})]
        mrows: dict = defaultdict(dict)
        for row in con.execute(f"SELECT subsystem_rule, subsystem, layer, {', '.join(mcols)} "
                               f"FROM read_parquet({P['metrics']})").fetchall():
            mrows[(row[0], row[1])][row[2]] = dict(zip(mcols, row[3:]))
        sums = exact_sums(con, P["contribution"])
        exact: dict = defaultdict(lambda: {c: [] for c in RANKED})
        for (rule, sub) in sorted(set(tot) | set(mrows)):
            t = rule_of(rule)
            i = _index(index[rule], sub) if t is not None else None
            if i is None:
                continue
            a, al, d = tot.get((rule, sub), (None, None, None))
            v = {"i": i, "added": a, "alive": al, "deleted": d}
            for layer, cols in METRIC_COLS.items():
                m = mrows[(rule, sub)].get(layer, {})
                for w, pre in (("a", "alltime"), ("s", "surviving")):
                    for c, src in cols:
                        v[f"{w}_{layer[0]}_{c}"] = m.get(f"{pre}_{src}")
            _push(t["subs"], v)
            ex = exact_row(v, sums, rule, sub) if i >= 0 else {c: None for c in RANKED}
            for c in RANKED:
                exact[rule][c].append(ex[c])
        for rule, ex in exact.items():
            for c in RANKED:
                rules[rule]["subs"]["rk_" + c] = ranks(ex[c])
        for rule, sub, *vals in con.execute(f"""
                SELECT subsystem_rule, subsystem, removed, removed_firm_code, same_firm, same_firm_share,
                       same_person, no_remover FROM read_parquet({P['self_deletion']}) ORDER BY 1, 2""").fetchall():
            t = rule_of(rule)
            i = _index(index[rule], sub) if t is not None else None
            if i is not None:
                _push(t["selfdel"], dict(zip(t["selfdel"], [i, *vals])))
        fate_exact: dict = defaultdict(lambda: {k: [] for k, _ in FATE_COUNTS})
        nf = len(FATE_COLS)
        for rule, sub, layer, grp, *vals in con.execute(f"""
                SELECT subsystem_rule, subsystem, layer, "group", {', '.join(c for _, c in FATE_COLS)},
                       {', '.join(c for _, c in FATE_COUNTS)}
                FROM read_parquet({P['fate']}) ORDER BY 1, 2""").fetchall():
            t = rule_of(rule)
            i = _index(index[rule], sub) if t is not None else None
            key = f"{layer}|{grp}"
            if i is not None and key in t["fate"]:
                _push(t["fate"][key], dict(zip(t["fate"][key], [i, *vals[:nf]])))
                ex = fate_exact[(rule, key)]
                for (k, _), n in zip(FATE_COUNTS, vals[nf:]):
                    ex[k].append(fate_share(n, vals[1]) if i >= 0 else None)
        for (rule, key), ex in fate_exact.items():
            for k, _ in FATE_COUNTS:
                rules[rule]["fate"][key]["rk_" + k] = ranks(ex[k])
        pairs: dict = defaultdict(dict)
        is_firm: dict[str, bool] = {}
        shares: dict = {}
        for rule, sub, r, o, rf, of, n, s in con.execute(f"""
                SELECT subsystem_rule, subsystem, remover, original, remover_is_firm, original_is_firm, removed,
                       share_of_original FROM read_parquet({P['deletions']})
                WHERE remover <> {_lit(NO_REMOVER)} AND removed > 0""").fetchall():
            if rule not in index:
                continue
            pairs[(rule, sub)][(r, o)] = n
            is_firm[r] = bool(rf)
            is_firm[o] = bool(of)
            shares[(rule, sub, r, o)] = s
        for (rule, sub), pr in sorted(pairs.items()):
            t = rule_of(rule)
            i = _index(index[rule], sub)
            if t is None or i is None or (i != -1 and aff not in detail_affs):
                continue
            cats, m = matrix(pr, is_firm, KERNEL_MATRIX_FIRMS if i == -1 else MATRIX_FIRMS, fid)
            t["mats"]["i"].append(i)
            t["mats"]["f"].append(cats)
            t["mats"]["m"].append(m)
            cross = sorted(((n, r, o) for (r, o), n in pr.items() if r != o and is_firm[r] and is_firm[o]),
                           key=lambda x: (-x[0], x[1], x[2]))[:KERNEL_PAIRS if i == -1 else PAIRS]
            for n, r, o in cross:
                _push(t["pairs"], {"i": i, "r": fid(r), "o": fid(o), "n": n, "s": shares[(rule, sub, r, o)]})
        surv = survival_rows(con, P["contribution"], index, fid, aff not in detail_affs)
        for rule in surv:
            if rule_of(rule) is not None:
                rules[rule]["surv"] = surv[rule]
        out["affs"][aff] = {"detail": aff in detail_affs, "attribution": meta[0], "credit": meta[1], "identity": meta[2], "expert_rule": meta[3],
                            "tau": meta[4], "rules": rules, "holders": holders(con, P, fid)}
    return (out if out["affs"] else None), srcs


def holders(con, P: dict, fid) -> dict:
    """The largest firms (by name) and persons (anonymous ranks) by tokens added, kernel-wide,
    with their fate; the leavers with the most tokens added, on each layer."""
    out: dict = {}
    for layer in ("firm", "person"):
        base = f"""
            SELECT c.holder, c.is_firm, c.added, c.alive, c.deleted, c.deleted_share, f.leaver, f.last_commit,
                   f.same_firm, f.other_firm, f.unaffiliated, f.no_remover, f.removed_same_person
            FROM read_parquet({P['contribution']}) c
            LEFT JOIN read_parquet({P['fate_holders']}) f ON f.layer = c.layer AND f.holder = c.holder
            WHERE c.layer = {_lit(layer)} AND c.subsystem = {_lit(KERNEL)} AND c.subsystem_rule = {_lit(HOLDER_RULE)}"""
        for name, where in (("top", "TRUE"), ("leavers", "leaver")):
            rows = con.execute(f"SELECT * FROM ({base}) WHERE {where} ORDER BY added DESC, holder LIMIT {TOP_HOLDERS}").fetchall()
            t = _table(["rank", "firm", "is_firm", "added", "alive", "deleted", "deleted_share", "leaver", "last_year",
                        "same_firm", "other_firm", "unaffiliated", "no_remover", "same_person"])
            for k, (h, isf, a, al, d, ds, lv, lc, sf, of, un, nr, sp) in enumerate(rows, 1):
                _push(t, {"rank": k, "firm": fid(h) if layer == "firm" else None, "is_firm": isf, "added": a,
                          "alive": al, "deleted": d, "deleted_share": ds, "leaver": lv,
                          "last_year": lc.year if lc is not None else None, "same_firm": sf, "other_firm": of,
                          "unaffiliated": un, "no_remover": nr, "same_person": sp})
            out[f"{layer}_{name}"] = t
        n, lv = con.execute(f"SELECT count(*), count(*) FILTER (leaver) FROM read_parquet({P['fate_holders']}) "
                            f"WHERE layer = {_lit(layer)}").fetchall()[0]
        out[f"{layer}_count"] = n
        out[f"{layer}_leaver_count"] = lv
    return out

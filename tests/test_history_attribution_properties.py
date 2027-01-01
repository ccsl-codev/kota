"""Property tests of the two history attribution values (``kota.sources.token_history``).

``history-commits``: the units are the set of (path, commit) pairs of a direct oracle (a commit
that added a token of the path, or removed a token that is not alive at the tag), each with count
1; the result does not depend on the order of the history rows or on the chunks.
``history-token-lineages``: the measure stage on its units gives the all-time measures of
``kota.stages.history_measures`` for every subsystem and layer, and the units add up to the
lineages.
"""

from __future__ import annotations

import random

import duckdb
from hypothesis import given, settings
from hypothesis import strategies as st

from kota.sources import token_history as th
from kota.stages import history_measures as hm
from kota.stages.measure import measure

SETTINGS = settings(max_examples=25, deadline=None, derandomize=True, database=None)
TAG = hm.datetime(2026, 10, 18, tzinfo=hm.UTC)
PATHS = ["a/x.c", "a/y.c", "a/b/z.c", "c/w.c", "d/gone.c"]
SHAS = [f"s{i}" for i in range(6)]
AUTHORS = {s: (f"P{i % 4}", f"p{i % 4}@f{i % 3}.test") for i, s in enumerate(SHAS)}
SUBS = {"a/x.c": ["A"], "a/y.c": ["A", "B"], "a/b/z.c": ["B"], "c/w.c": ["C"]}

token = st.tuples(st.sampled_from(PATHS), st.sampled_from(SHAS), st.one_of(st.none(), st.sampled_from(SHAS)),
                  st.booleans(), st.booleans())
histories = st.lists(token, min_size=1, max_size=30)
seeds = st.integers(0, 2**32 - 1)


class Identity:
    name = "test-identity"

    def person(self, author_name, author_email):
        return author_name.lower()


class Affiliation:
    name = "test-affiliation"

    def organization(self, author_email, when=None):
        return author_email.split("@")[1].split(".")[0]


class FileMap:
    name = "file-map"

    def subsystems(self, path):
        return SUBS.get(path, [])


def _rows(tokens):
    out = []
    for i, (path, born, died, alive, mainline) in enumerate(tokens):
        out.append((path, i, "name|t", born, None if alive else died, i if alive else None,
                    born if mainline else None, None if alive else 10, path, i, born))
    return out


def _write(tmp, tokens, seed=None):
    rows = _rows(tokens)
    if seed is not None:
        random.Random(seed).shuffle(rows)
    history, commits = tmp / "history.parquet", tmp / "commits.parquet"
    with duckdb.connect() as con:
        con.execute("CREATE TABLE h (file_path VARCHAR, token_id BIGINT, token VARCHAR, born_sha VARCHAR, "
                    "died_sha VARCHAR, tip_index BIGINT, mainline_in_sha VARCHAR, mainline_out_ts BIGINT, "
                    "origin_path VARCHAR, origin_token_id BIGINT, origin_born_sha VARCHAR)")
        if rows:
            con.executemany("INSERT INTO h VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        con.execute(f"COPY h TO '{history}' (FORMAT parquet)")
        con.execute("CREATE TABLE c (sha VARCHAR, original_sha VARCHAR, author_name VARCHAR, "
                    "author_email VARCHAR, author_time TIMESTAMP)")
        con.executemany("INSERT INTO c VALUES (?, ?, ?, ?, '2020-01-01')",
                        [(s, "o" + s, *AUTHORS[s]) for s in SHAS])
        con.execute(f"COPY c TO '{commits}' (FORMAT parquet)")
    return history, commits


def _read(path):
    with duckdb.connect() as con:
        cur = con.execute(f"SELECT * FROM read_parquet('{path}')")
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def _oracle(tokens):
    kept = [t for t in tokens if t[4]]
    pairs = {(p, "o" + b) for p, b, _, _, _ in kept}
    pairs |= {(p, "o" + d) for p, _, d, alive, _ in kept if d is not None and not alive}
    at_tag = {p: any(a for q, _, _, a, _ in kept if q == p) for p, _, _, _, _ in kept}
    return pairs, at_tag


@SETTINGS
@given(histories, seeds)
def test_commit_units_are_the_file_changes_of_the_oracle(tmp_path_factory, tokens, seed):
    tmp = tmp_path_factory.mktemp("c")
    history, commits = _write(tmp, tokens)
    rows = _read(th.write_commit_units(history, commits, tmp / "u.parquet", memory_limit="256MB"))
    pairs, at_tag = _oracle(tokens)
    assert sorted((r["path"], r["commit"]) for r in rows) == sorted(pairs)
    assert all(r["count"] == 1 and r["at_tag"] == at_tag[r["path"]] for r in rows)
    assert all((r["author_name"], r["author_email"]) == AUTHORS[r["commit"][1:]] for r in rows)
    shuffled = _write(tmp_path_factory.mktemp("s"), tokens, seed)
    again = _read(th.write_commit_units(*shuffled, tmp / "v.parquet", memory_limit="256MB", chunks=3))
    assert sorted(map(str, again)) == sorted(map(str, rows))


@SETTINGS
@given(histories)
def test_lineage_units_measure_as_the_alltime_view(tmp_path_factory, tokens):
    if not any(t[4] for t in tokens):
        return
    tmp = tmp_path_factory.mktemp("l")
    history, commits = _write(tmp, tokens)
    lineages = hm.write_lineages(history, tmp / "hm" / "lineages", chunks=1, memory_limit="256MB", threads=1)
    hm.history_measures(lineages, commits, release="v-test", subsystems=[FileMap()], identity=Identity(),
                        affiliations=[Affiliation()], tag_time=TAG, out_root=tmp / "hm",
                        memory_limit="256MB", threads=1)
    units = th.write_lineage_units(lineages, commits, tmp / "u.parquet", memory_limit="256MB")
    rows = _read(units)
    assert sum(r["count"] for r in rows) == sum(1 for t in tokens if t[4])
    existing = sorted({r["path"] for r in rows if r["at_tag"]})
    paths = measure(units, release="v-test", attribution=th.LINEAGE_ATTRIBUTION,
                    subsystems=[hm.HistoryPathAdapter(FileMap(), existing)], identity=Identity(),
                    affiliation=Affiliation(), out_dir=tmp / "m", memory_limit="256MB")
    got = {(r["subsystem"], r["layer"]): r for r in _read(paths["metrics"])}
    want = {(r["subsystem"], r["layer"]): r for r in _read(tmp / "hm" / Affiliation.name / "metrics.parquet")}
    assert set(got) == set(want)
    for k, w in want.items():
        for m in (*hm.METRICS, "pony_factor", "tf_ratio", "log2_ratio"):
            assert got[k][m] == w[f"alltime_{m}"], (k, m)

import logging
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pytest

from kota.adapters.attribution import (
    PRESETS,
    BlameError,
    GitBlameLines,
    fold,
    list_files,
    pilone_keeps,
    preset,
)
from kota.stages.blame import RefusedRepo, main, run_blame, write_commit_graph

OLD_A = ("Dev A", "old-a@example.test")
DEV_A = ("Dev A", "a@example.test")
DEV_B = ("Dev B", "b@example.test")
DEV_C = ("Dev C", "c@example.test")


def block(tag: str) -> list[str]:
    return [f"int block_{tag}_{i} = compute_a_long_function_name_{i}(argument_alpha, argument_beta);"
            for i in range(8)]


def git(repo: Path, *args: str, author=DEV_A, when: int = 1_000_000_000) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1],
        "GIT_COMMITTER_NAME": author[0], "GIT_COMMITTER_EMAIL": author[1],
        "GIT_AUTHOR_DATE": f"@{when} +0000", "GIT_COMMITTER_DATE": f"@{when} +0000",
    }
    return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


def write(repo: Path, path: str, lines: list[str]) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n")


@pytest.fixture(scope="module")
def repos(tmp_path_factory):
    work = tmp_path_factory.mktemp("blame") / "work"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    write(work, "a.c", ["head", *block("m"), *block("c"), "tail"])
    write(work, ".mailmap", ["Dev A <a@example.test> <old-a@example.test>"])
    write(work, ".gitignore", ["*.o"])
    write(work, "Makefile", ["all:"])
    write(work, "notes.svg.txt", ["side effect of the unanchored regex"])
    (work / "docs").mkdir()
    (work / "docs" / "logo.png").write_bytes(b"\x89PNG\n")
    os.symlink("a.c", work / "link.c")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "first", author=OLD_A, when=1_000_000_000)
    first = git(work, "rev-parse", "HEAD")
    write(work, "a.c", ["head", *block("c"), "tail"])
    write(work, "b.c", block("m"))
    git(work, "add", "-A")
    git(work, "commit", "-qm", "move", author=DEV_B, when=1_100_000_000)
    move = git(work, "rev-parse", "HEAD")
    write(work, "a.c", ["head two", *block("c"), "tail"])
    write(work, "c.c", block("c"))
    git(work, "add", "-A")
    git(work, "commit", "-qm", "copy", author=DEV_C, when=1_200_000_000)
    copy = git(work, "rev-parse", "HEAD")
    git(work, "tag", "v1.0")
    git(work, "rm", "-q", ".mailmap")
    git(work, "commit", "-qm", "drop the mailmap", author=DEV_C, when=1_300_000_000)
    bare = work.parent / "repo.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(bare)], check=True)
    return {"work": work, "bare": bare, "first": first, "move": move, "copy": copy}


def holders(units):
    return [(u.author_name, u.author_email, u.count) for u in units]


def test_fold_joins_only_consecutive_lines_of_one_commit():
    a, b = "a" * 40, "b" * 40

    def record(commit, n):
        return [f"{commit} {n} {n} 1\n".encode(), b"author Dev A\n", b"author-mail <a@example.test>\n",
                b"author-time 1000000000\n", b"author-tz +0000\n", b"filename f.c\n", b"\tline\n"]

    porcelain = record(a, 1) + record(a, 2) + record(b, 3) + record(a, 4)
    units = list(fold("f.c", porcelain))
    assert [(u.commit, u.count) for u in units] == [(a, 2), (b, 1), (a, 1)]
    assert units[0].author_email == "a@example.test"
    assert units[0].author_time == datetime(2001, 9, 9, 1, 46, 40, tzinfo=timezone.utc)
    assert {u.path for u in units} == {"f.c"}


def test_presets_and_names():
    c100, plain = PRESETS["c100"], PRESETS["plain"]
    assert c100.name == "git-blame-lines-c100"
    assert (c100.options, c100.mailmap, c100.file_filter, c100.time_limit) == (("-C100",), False, "all", 3600)
    assert plain.name == "git-blame-lines-plain"
    assert (plain.options, plain.mailmap, plain.file_filter) == ((), True, "pilone-2026")
    assert preset("c100", time_limit=10).time_limit == 10
    assert c100.settings()["adapter"] == "git-blame-lines-c100"
    assert c100.settings()["options"] == ["-C100"]


@pytest.mark.parametrize("path, kept", [
    ("drivers/gpu/drm/a.c", True),
    ("Makefile", True),
    (".gitignore", False),
    ("tools/x/.gitattributes", False),
    ("Documentation/logo.gif", False),
    ("Documentation/x.svg", False),
    ("notes.svg.txt", False),
    ("a.jpeg", False),
    ("a.jpg", False),
    ("a.JPG", True),
    ("tools/.github/ci.yml", False),
    ("scripts/gitdiff.py", True),
])
def test_pilone_filter(path, kept):
    assert pilone_keeps(path) is kept


def test_file_sets(repos):
    everything = [".gitignore", ".mailmap", "Makefile", "a.c", "b.c", "c.c", "docs/logo.png", "notes.svg.txt"]
    assert list_files(repos["bare"], "v1.0") == everything
    assert PRESETS["c100"].files(repos["bare"], "v1.0") == everything
    assert PRESETS["plain"].files(repos["bare"], "v1.0") == [".mailmap", "Makefile", "a.c", "b.c", "c.c"]


@pytest.mark.parametrize("where", ["bare", "work"])
def test_c100_credits_moved_and_copied_code_to_its_source(repos, where):
    c100 = PRESETS["c100"]
    moved, fallback = c100.blame(repos[where], "v1.0", "b.c")
    assert fallback is None
    assert holders(moved) == [(*OLD_A, 8)]
    assert moved[0].commit == repos["first"]
    copied, _ = c100.blame(repos[where], "v1.0", "c.c")
    assert holders(copied) == [(*OLD_A, 8)]


@pytest.mark.parametrize("where", ["bare", "work"])
def test_plain_credits_the_mover_and_applies_the_mailmap(repos, where):
    plain = PRESETS["plain"]
    moved, _ = plain.blame(repos[where], "v1.0", "b.c")
    assert holders(moved) == [(*DEV_B, 8)]
    assert moved[0].commit == repos["move"]
    copied, _ = plain.blame(repos[where], "v1.0", "c.c")
    assert holders(copied) == [(*DEV_C, 8)]
    a, _ = plain.blame(repos[where], "v1.0", "a.c")
    assert holders(a) == [(*DEV_C, 1), (*DEV_A, 9)]


def test_mailmap_is_a_setting(repos):
    raw, _ = preset("plain", mailmap=False).blame(repos["bare"], "v1.0", "a.c")
    assert holders(raw) == [(*DEV_C, 1), (*OLD_A, 9)]
    mapped, _ = preset("c100", mailmap=True).blame(repos["bare"], "v1.0", "b.c")
    assert holders(mapped) == [(*DEV_A, 8)]


@pytest.mark.parametrize("where", ["bare", "work"])
def test_mailmap_comes_from_the_blamed_revision_not_head(repos, where):
    assert not (repos["work"] / ".mailmap").exists()
    old, _ = PRESETS["plain"].blame(repos[where], repos["first"], "a.c")
    assert holders(old) == [(*DEV_A, 18)]
    head, _ = PRESETS["plain"].blame(repos[where], "HEAD", "b.c")
    assert holders(head) == [(*DEV_B, 8)]


def test_time_limit_falls_back_to_plain_blame(repos, caplog):
    hurried = preset("c100", time_limit=1e-6)
    units, fallback = hurried.blame(repos["bare"], "v1.0", "b.c")
    assert fallback.startswith("after ") and fallback.endswith(" s of -C100")
    assert holders(units) == [(*DEV_B, 8)]
    with caplog.at_level(logging.WARNING, logger="kota.blame"):
        list(hurried.units(repos["bare"], "v1.0"))
    assert any(m.startswith("PLAIN-BLAME b.c after ") for m in caplog.messages)


def test_plain_preset_has_no_time_limit(repos):
    units, fallback = preset("plain", time_limit=1e-6).blame(repos["bare"], "v1.0", "b.c")
    assert fallback is None
    assert holders(units) == [(*DEV_B, 8)]


def test_a_failing_blame_is_an_error(repos):
    with pytest.raises(BlameError):
        PRESETS["c100"].blame(repos["bare"], "v1.0", "missing.c")


def test_units_cover_every_line_of_every_file(repos):
    units = list(PRESETS["plain"].units(repos["bare"], "v1.0"))
    lines = {}
    for u in units:
        lines[u.path] = lines.get(u.path, 0) + u.count
    assert lines == {".mailmap": 1, "Makefile": 1, "a.c": 10, "b.c": 8, "c.c": 8}


def read_lines(out: Path):
    with duckdb.connect() as db:
        return db.execute(
            "SELECT adapter, rev, path, \"commit\", author_name, author_email, author_time, \"count\" "
            "FROM read_parquet(?) ORDER BY path, author_time",
            [str(out / "lines-*.parquet")],
        ).fetchall()


def test_stage_writes_parquet_parts_in_parallel(repos, tmp_path, caplog):
    out = tmp_path / "out"
    with caplog.at_level(logging.WARNING, logger="kota.blame"):
        result = run_blame(PRESETS["c100"], repos["bare"], "v1.0", out, jobs=2, part_rows=2)
    assert result.files == 8
    assert result.fallbacks == []
    assert result.lines == 1 + 1 + 1 + 10 + 8 + 8 + 1 + 1
    assert len(result.parts) > 1
    assert not (out / ".lines-spool.csv").exists()
    rows = read_lines(out)
    assert len(rows) == result.rows
    assert sum(r[-1] for r in rows) == result.lines
    assert {r[0] for r in rows} == {"git-blame-lines-c100"}
    assert {r[1] for r in rows} == {"v1.0"}
    b = [r for r in rows if r[2] == "b.c"]
    assert [(r[3], r[4], r[5], r[7]) for r in b] == [(repos["first"], *OLD_A, 8)]
    assert b[0][6] == datetime(2001, 9, 9, 1, 46, 40, tzinfo=timezone.utc)
    assert sorted(p for p, _, _ in result.file_stats) == PRESETS["c100"].files(repos["bare"], "v1.0")


def test_stage_logs_and_records_fallbacks(repos, tmp_path, caplog):
    out = tmp_path / "out"
    with caplog.at_level(logging.WARNING, logger="kota.blame"):
        result = run_blame(preset("c100", time_limit=1e-6), repos["bare"], "v1.0", out,
                           jobs=2, paths=["b.c", "c.c"])
    assert sorted(p for p, _ in result.fallbacks) == ["b.c", "c.c"]
    assert sum(m.startswith("PLAIN-BLAME ") for m in caplog.messages) == 2
    assert [(r[2], r[4], r[5], r[7]) for r in read_lines(out)] == [("b.c", *DEV_B, 8), ("c.c", *DEV_C, 8)]


def test_stage_with_no_files_writes_an_empty_part(repos, tmp_path):
    result = run_blame(PRESETS["plain"], repos["bare"], "v1.0", tmp_path / "out", paths=[])
    assert result.rows == 0
    assert read_lines(tmp_path / "out") == []


def clone(repos, where: Path) -> Path:
    target = where / "linux.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(repos["bare"]), str(target)], check=True)
    return target


def test_commit_graph_only_under_the_kota_work_root(repos, tmp_path):
    root = tmp_path / "kota-work"
    root.mkdir()
    inside = clone(repos, root)
    graph = write_commit_graph(inside, root=root)
    assert graph.is_file()
    units, _ = PRESETS["c100"].blame(inside, "v1.0", "b.c")
    assert holders(units) == [(*OLD_A, 8)]
    outside = clone(repos, tmp_path)
    with pytest.raises(RefusedRepo):
        write_commit_graph(outside, root=root)
    assert not (outside / "objects" / "info" / "commit-graph").exists()


def test_stage_refuses_a_commit_graph_outside_kota_work(repos, tmp_path, capsys):
    outside = clone(repos, tmp_path)
    with pytest.raises(RefusedRepo):
        run_blame(PRESETS["c100"], outside, "v1.0", tmp_path / "out", commit_graph=True)
    assert main([str(outside), "v1.0", str(tmp_path / "out2"), "--write-commit-graph"]) == 2
    assert "refusing" in capsys.readouterr().err
    assert not (outside / "objects" / "info" / "commit-graph").exists()


def test_stage_cli_blames_any_repo_path(repos, tmp_path, capsys):
    assert main([str(repos["work"]), "v1.0", str(tmp_path / "out"), "--preset", "plain", "--jobs", "2"]) == 0
    assert capsys.readouterr().out.startswith("5 files, 28 lines")


def test_commit_graph_refused_while_another_repo_uses_it_as_an_alternate(repos, tmp_path):
    root = tmp_path / "kota-work"
    root.mkdir()
    mirror = clone(repos, root)
    pin = root / "pins" / "v1.0.git"
    subprocess.run(["git", "clone", "-q", "--bare", "--shared", str(mirror), str(pin)], check=True)
    work = root / "checkout"
    subprocess.run(["git", "clone", "-q", "--shared", str(mirror), str(work)], check=True)
    alternates = work / ".git" / "objects" / "info" / "alternates"
    alternates.write_text("# shared\n" + os.path.relpath(mirror / "objects", alternates.parent.parent) + "\n")
    with pytest.raises(RefusedRepo) as refused:
        write_commit_graph(mirror, root=root)
    message = str(refused.value)
    assert "alternate" in message and str(pin.resolve()) in message
    assert str((work / ".git").resolve()) in message
    assert not (mirror / "objects" / "info" / "commit-graph").exists()
    assert write_commit_graph(pin, root=root).is_file()


def test_memory_guard_stops_new_files_and_lowers_jobs(repos, tmp_path, caplog):
    readings = iter([2000.0, 2000.0, 100.0, 3000.0])
    calls = []

    def fake() -> float:
        calls.append(1)
        return next(readings, 100.0)

    with caplog.at_level(logging.WARNING, logger="kota.blame"):
        result = run_blame(PRESETS["c100"], repos["bare"], "v1.0", tmp_path / "out", jobs=3,
                           max_private_mb=1536, sampler=fake, guard_sample_s=0)
    assert result.memory_stops == [(2000.0, 2), (3000.0, 1)]
    guard = [m for m in caplog.messages if m.startswith("MEMORY-GUARD ")]
    assert guard == ["MEMORY-GUARD private 2000 MiB > 1536 MiB: no new file until it falls; jobs now 2",
                     "MEMORY-GUARD private 3000 MiB > 1536 MiB: no new file until it falls; jobs now 1"]
    assert sorted(p for p, _, _ in result.file_stats) == PRESETS["c100"].files(repos["bare"], "v1.0")
    assert result.lines == 1 + 1 + 1 + 10 + 8 + 8 + 1 + 1
    assert calls


def test_memory_guard_never_drops_below_one_job(repos, tmp_path):
    result = run_blame(PRESETS["plain"], repos["bare"], "v1.0", tmp_path / "out", jobs=1,
                       max_private_mb=1, sampler=lambda: 5000.0, guard_sample_s=0)
    assert result.files == 5 and len(result.file_stats) == 5
    assert result.memory_stops == []


def test_stage_cli_writes_a_cost_row(repos, tmp_path):
    from kota.cost import read_cost

    out = tmp_path / "run" / "units"
    assert main([str(repos["work"]), "v1.0", str(out), "--preset", "plain", "--max-private-mb", "4096"]) == 0
    (row,) = read_cost(tmp_path / "run" / "cost")
    assert (row["release"], row["step"]) == ("v1.0", "lines.plain")
    assert row["private_mb"] > 0 and row["disk_mb"] > 0
    assert '"max_private_mb": 4096' in row["settings"]
    assert main([str(repos["work"]), "v1.0", str(tmp_path / "o2"), "--preset", "plain",
                 "--cost-dir", str(tmp_path / "c2")]) == 0
    assert len(read_cost(tmp_path / "c2")) == 1


def test_plain_keeps_a_path_with_spaces_and_a_line_with_no_final_newline(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    board = work / "boards" / "Dell Inc.,XPS 13 9300.yaml"
    board.parent.mkdir()
    board.write_text("a: 1\nb: 2\n")
    (work / "action-ebpf").write_bytes(b"one line, no newline")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "two files")
    lines = {}
    for u in PRESETS["plain"].units(work, "HEAD"):
        lines[u.path] = lines.get(u.path, 0) + u.count
    assert lines == {"boards/Dell Inc.,XPS 13 9300.yaml": 2, "action-ebpf": 1}

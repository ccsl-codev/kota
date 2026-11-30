import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from kota.stages import tokens as t


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def mirror(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", "-b", "main", cwd=src)
    for i, tag in enumerate(["v7.2", "v7.3-rc1", "v7.3", "v7.4-rc1"]):
        (src / "a.c").write_text(f"int x = {i};\n")
        git("add", "a.c", cwd=src)
        git("-c", "user.name=A", "-c", "user.email=a@example.org", "commit", "-q", "-m", tag, cwd=src)
        git("tag", tag, cwd=src)
    git("tag", "-a", "-m", "annotated", "v7.5", cwd=src)
    m = tmp_path / "linux.git"
    git("clone", "-q", "--mirror", str(src), str(m))
    return m


@pytest.fixture
def ctp_repo(tmp_path):
    repo = tmp_path / "ctp"
    (repo / "data").mkdir(parents=True)
    (repo / "ctp.py").write_text("print('ctp')\n")
    (repo / "pipeline.cfg").write_text("[paths]\ncregit_dir = ../cregit\noutput_dir = ../out\n")
    (repo / "validate_schema.py").write_text(
        'X = 1\nMETA_FIELDS: tuple[str, ...] = (\n    "clone_url", "owner", "repo",\n'
        '    "source", "manifest_category", "file_mask", "stars",\n)\n')
    (repo / "data" / "affiliation.merged.csv").write_text("domain,company\n")
    (repo / "data" / "firm_canonical.csv").write_text("firm_raw,firm\n")
    git("init", "-q", cwd=repo)
    git("add", ".", cwd=repo)
    git("-c", "user.name=A", "-c", "user.email=a@example.org", "commit", "-q", "-m", "c", cwd=repo)
    return repo


@pytest.fixture
def cregit(tmp_path):
    d = tmp_path / "cregit"
    d.mkdir()
    git("init", "-q", cwd=d)
    git("-c", "user.name=A", "-c", "user.email=a@example.org", "commit", "-q",
        "--allow-empty", "-m", "c", cwd=d)
    return d


def make_blobmap(path, command, mask):
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        con.execute("CREATE TABLE commit_map (orig_commit TEXT, new_commit TEXT)")
        con.executemany("INSERT INTO meta VALUES (?, ?)", [("command", command), ("mask", mask)])
        con.execute("INSERT INTO commit_map VALUES ('a', 'b')")


@pytest.fixture
def seed(tmp_path, cregit):
    s = tmp_path / "seed"
    s.mkdir()
    g = s / f"{t.NAME}-cregit.git"
    git("init", "-q", "--bare", str(g))
    (g / "objects" / "marker").write_text("seed object\n")
    make_blobmap(s / f"{t.NAME}-blobmap.db", str(cregit.resolve() / t.TOKENIZER), t.MASK)
    return s


def run_prepare(tmp_path, mirror, ctp_repo, cregit, **kw):
    kw.setdefault("reflink", "auto")
    return t.prepare("v7.3", mirror=mirror, work_root=tmp_path / "work", ctp_repo=ctp_repo,
                     cregit_dir=cregit, cstart=Path("/bin/cstart"), **kw)


@pytest.mark.parametrize("tag,ok", [
    ("v7.3", True), ("v3.0", True), ("v10.1", True), ("v2.6.12", True), ("v2.6.39", True),
    ("v7.3-rc1", False), ("v2.6.11-tree", False), ("v2.6", False), ("v7.3.1", False),
    ("7.3", False), ("v1.0", False),
])
def test_release_tags(tag, ok):
    assert t.is_release_tag(tag) is ok


def test_size_and_peak():
    assert t.size_gb("6GB") == 6.0
    assert t.size_gb("512MB") == pytest.approx(0.512)
    assert round(t.size_gb("1GiB"), 3) == 1.074
    with pytest.raises(t.TokenStageError):
        t.size_gb("80%")
    assert t.TokenSettings(memory_limit="6GB", blame_jobs=4).expected_peak_gb() == 9.4
    assert t.TokenSettings(memory_limit="2GB", blame_jobs=8).expected_peak_gb() == 11.2


def test_resolve_commit_peels_annotated_tags(mirror):
    assert t.resolve_commit(mirror, "v7.5") == git("--git-dir", str(mirror), "rev-parse", "v7.5^{commit}")
    with pytest.raises(t.TokenStageError):
        t.resolve_commit(mirror, "v9.9")


def test_pin_has_one_branch_and_no_objects(tmp_path, mirror):
    commit = t.resolve_commit(mirror, "v7.3")
    pin = t.make_pin(mirror, tmp_path / "pins" / "v7.3.git", commit)
    assert git("--git-dir", str(pin), "for-each-ref", "--format=%(refname)") == t.PIN_BRANCH
    assert git("--git-dir", str(pin), "symbolic-ref", "HEAD") == t.PIN_BRANCH
    assert git("--git-dir", str(pin), "rev-parse", "HEAD") == commit
    assert git("--git-dir", str(pin), "count-objects") == "0 objects, 0 kilobytes"
    clone = tmp_path / "clone"
    git("clone", "-q", str(pin), str(clone))
    assert (clone / "a.c").read_text() == "int x = 2;\n"
    assert t.make_pin(mirror, pin, commit) == pin
    with pytest.raises(t.TokenStageError):
        t.make_pin(mirror, pin, t.resolve_commit(mirror, "v7.2"))


def test_prepare_cold_run(tmp_path, mirror, ctp_repo, cregit):
    plan = run_prepare(tmp_path, mirror, ctp_repo, cregit)
    run_dir = Path(plan.run_dir)
    assert run_dir == (tmp_path / "work").resolve() / "runs" / "v7.3" / "tokens"
    assert plan.commit == t.resolve_commit(mirror, "v7.3") and plan.from_step == 1
    ctp_dir = Path(plan.ctp_dir)
    assert (ctp_dir / "ctp.py").exists()
    assert plan.ctp_commit == git("-C", str(ctp_repo), "rev-parse", "HEAD")
    cfg = (ctp_dir / "pipeline.cfg").read_text()
    assert f"cregit_dir = {cregit.resolve()}" in cfg and f"output_dir = {run_dir / 'out'}" in cfg
    assert "../out" in (ctp_repo / "pipeline.cfg").read_text()
    row = (run_dir / "manifest.tsv").read_text().splitlines()[1].split("\t")
    assert row == [t.NAME, plan.pin, "kota-release", t.MASK, "L"]
    side = json.loads((run_dir / "sidecar.json").read_text())[t.NAME]
    assert list(side) == ["clone_url", "owner", "repo", "source", "manifest_category",
                          "file_mask", "stars"]
    assert side["clone_url"] == t.UPSTREAM_URL and side["stars"] == ""
    cmd = plan.command
    assert cmd[:4] == ["env", f"CTP_DIR={ctp_dir}", f"CTP_MANIFEST={run_dir / 'manifest.tsv'}",
                       "/bin/cstart"]
    assert "--from-step" not in cmd and "--allow-empty-provenance" not in cmd
    assert "--gc" not in cmd
    assert cmd[cmd.index("--memory-limit") + 1] == "6GB"
    assert cmd[cmd.index("--jobs") + 1] == "1" and cmd[cmd.index("--retries") + 1] == "0"
    assert cmd[cmd.index("--firm-map") + 1] == str(ctp_dir / "data" / "affiliation.merged.csv")
    assert (run_dir / "launch.sh").read_text().endswith(f"exec {plan.shell()}\n")
    saved = json.loads((run_dir / "kota-tokens.json").read_text())
    assert saved["commit"] == plan.commit and saved["command"] == cmd
    assert saved["cregit_commit"] == git("-C", str(cregit), "rev-parse", "HEAD")
    assert (run_dir / "resources.tsv").readlink() == Path("ctp/resources.tsv")
    assert not Path(plan.work_dir).exists()


def test_prepare_refuses_rc_tags(tmp_path, mirror, ctp_repo, cregit):
    with pytest.raises(t.TokenStageError, match="not a vX.Y"):
        t.prepare("v7.3-rc1", mirror=mirror, work_root=tmp_path / "w", ctp_repo=ctp_repo,
                  cregit_dir=cregit)


def test_prepare_with_seed_copies_and_never_writes_the_seed(tmp_path, mirror, ctp_repo, cregit, seed):
    before = {p: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
              for p in seed.rglob("*") if p.is_file()}
    plan = run_prepare(tmp_path, mirror, ctp_repo, cregit, seed=seed,
                       settings=t.TokenSettings(memory_limit="2GB", firm_map=False))
    work = Path(plan.work_dir)
    assert plan.from_step == 2 and plan.seed == str(seed.resolve())
    assert plan.settings["seed_blobmap"]["commit_map_rows"] == 1
    orig = work / f"{t.NAME}-original.git"
    assert git("--git-dir", str(orig), "rev-parse", "HEAD") == plan.commit
    dst = work / f"{t.NAME}-cregit.git"
    assert git("--git-dir", str(dst), "symbolic-ref", "HEAD") == t.PIN_BRANCH
    copied = dst / "objects" / "marker"
    assert copied.read_text() == "seed object\n"
    assert copied.stat().st_ino != (seed / f"{t.NAME}-cregit.git" / "objects" / "marker").stat().st_ino
    db = work / f"{t.NAME}-blobmap.db"
    with sqlite3.connect(db) as con:
        con.execute("INSERT INTO commit_map VALUES ('c', 'd')")
    copied.write_text("changed\n")
    after = {p: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
             for p in seed.rglob("*") if p.is_file()}
    assert after == before
    cmd = plan.command
    assert cmd[cmd.index("--from-step") + 1] == "2" and "--allow-empty-provenance" in cmd
    assert cmd[cmd.index("--gc") + 1] == "none"
    assert "--firm-map" not in cmd
    again = run_prepare(tmp_path, mirror, ctp_repo, cregit, seed=seed)
    assert again.from_step == 2 and "seed_blobmap" not in again.settings


def test_seed_with_other_mask_is_refused(tmp_path, mirror, ctp_repo, cregit, seed):
    db = seed / f"{t.NAME}-blobmap.db"
    with sqlite3.connect(db) as con:
        con.execute("UPDATE meta SET value = ? WHERE key = 'mask'", (r"\.[ch]$",))
    with pytest.raises(t.TokenStageError, match="mask"):
        run_prepare(tmp_path, mirror, ctp_repo, cregit, seed=seed)
    out = tmp_path / "work" / "runs" / "v7.3" / "tokens" / "out"
    assert sorted(p.name for p in out.iterdir()) == []


def test_reflink_modes(tmp_path):
    src = tmp_path / "a"
    src.write_text("x")
    with pytest.raises(t.TokenStageError, match="always or auto"):
        t.reflink_copy(src, tmp_path / "b", "never")
    t.reflink_copy(src, tmp_path / "c", "auto")
    assert (tmp_path / "c").read_text() == "x"
    with pytest.raises(t.TokenStageError, match="failed"):
        t.reflink_copy(tmp_path / "missing", tmp_path / "d", "auto")


def test_seed_with_other_cregit_is_refused(tmp_path, mirror, ctp_repo, cregit, seed):
    other = tmp_path / "cregit-other"
    git("clone", "-q", str(cregit), str(other))
    with pytest.raises(t.TokenStageError, match="command"):
        run_prepare(tmp_path, mirror, ctp_repo, other, seed=seed)


def put_tokenizer(cregit_dir, text):
    path = cregit_dir / t.TOKENIZER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_seed_command_is_rebased_when_the_script_is_the_same(tmp_path, mirror, ctp_repo, cregit, seed):
    other = tmp_path / "cregit-other"
    git("clone", "-q", str(cregit), str(other))
    put_tokenizer(cregit, "#!/usr/bin/perl\n")
    put_tokenizer(other, "#!/usr/bin/perl\n")
    plan = run_prepare(tmp_path, mirror, ctp_repo, other, seed=seed)
    info = plan.settings["seed_blobmap"]
    want = str(other.resolve() / t.TOKENIZER)
    assert info["command"] == want
    assert info["command_rebased_from"] == str(cregit.resolve() / t.TOKENIZER)
    copy = Path(plan.work_dir) / f"{t.NAME}-blobmap.db"
    with sqlite3.connect(copy) as con:
        assert con.execute("SELECT value FROM meta WHERE key='command'").fetchone()[0] == want
    with sqlite3.connect(seed / f"{t.NAME}-blobmap.db") as con:
        assert con.execute("SELECT value FROM meta WHERE key='command'").fetchone()[0] != want


def test_seed_command_with_other_script_is_refused(tmp_path, mirror, ctp_repo, cregit, seed):
    other = tmp_path / "cregit-other"
    git("clone", "-q", str(cregit), str(other))
    put_tokenizer(cregit, "old\n")
    put_tokenizer(other, "new\n")
    with pytest.raises(t.TokenStageError, match="differs"):
        run_prepare(tmp_path, mirror, ctp_repo, other, seed=seed)


def test_read_meta_fields_missing(tmp_path):
    p = tmp_path / "v.py"
    p.write_text("A = 1\n")
    with pytest.raises(t.TokenStageError):
        t.read_meta_fields(p)


def test_sidecar_rejects_unknown_field(tmp_path):
    with pytest.raises(t.TokenStageError):
        t.write_sidecar(tmp_path / "s.json", "n", ("clone_url",), {"tag": "v7.3"})


LOG = """
═══
  Step 2 — tokenize [pipeline] (src→dst)
═══
blobExec done: commitsProcessed=10
  ✓ completed in 30s

═══
  Step 3 — git log DB (original repo)
═══
  ✓ completed in 15s
"""


def write_ledgers(ctp_dir, log):
    ctp_dir.mkdir(parents=True)
    (ctp_dir / "metrics.tsv").write_text(
        "iso_start\tproject\tclass\tphase\tduration_s\trc\tlog\n"
        f"2026-01-01T00:00:00+00:00\t{t.NAME}\tL\tpipeline\t9\t1\t/nonexistent\n"
        f"2026-01-02T00:00:00+00:00\t{t.NAME}\tL\tpipeline\t50\t0\t{log}\n"
        f"2026-01-02T00:01:00+00:00\t{t.NAME}\tL\tvalidate\t2\t0\t{log}\n")
    head = "iso\tproject\tclass\tphase\telapsed_s\ttree_rss_mb\ttree_procs\tcpu_pct\tmem_used_mb\tdisk_free_gb\tload1\n"
    rows = [(0, 9999, 100, 500), (0, 10, 0, 500), (15, 100, 50, 499), (30, 300, 25, 497),
            (45, 200, 100, 498)]
    (ctp_dir / "resources.tsv").write_text(head + "".join(
        f"x\t{t.NAME}\tL\tpipeline\t{e}\t{r}\t3\t{c}\t1\t{d}\t1\n" for e, r, c, d in rows))


def test_step_times(tmp_path):
    log = tmp_path / "p.log"
    log.write_text(LOG)
    assert t.step_times(log) == [(2, "tokenize [pipeline] (src→dst)", 30),
                                 (3, "git log DB (original repo)", 15)]


def test_read_cost(tmp_path):
    log = tmp_path / "p.log"
    log.write_text(LOG)
    run_dir = tmp_path / "run"
    write_ledgers(run_dir / "ctp", log)
    rows = t.read_cost(run_dir, "v7.3", ncpu=4)
    assert [r["step"] for r in rows] == ["tokens", "tokens.02-tokenize-pipeline-src-dst",
                                         "tokens.03-git-log-db-original-repo"]
    whole, tok, logdb = rows
    assert whole["wall_s"] == 50 and whole["peak_rss_mb"] == 300
    assert whole["cpu_s"] == pytest.approx(0.5 * 4 * 15 + 0.25 * 4 * 15 + 1.0 * 4 * 15)
    assert whole["disk_mb"] == 3 * 1024
    assert json.loads(whole["settings"])["rc"] == 0
    assert tok["wall_s"] == 30 and tok["peak_rss_mb"] == 100
    assert logdb["wall_s"] == 15 and logdb["peak_rss_mb"] == 300
    assert t.read_cost(tmp_path / "none", "v7.3") == []


def test_cli_prepare_and_cost(tmp_path, mirror, ctp_repo, cregit, capsys):
    rc = t.main(["prepare", "--tag", "v7.3", "--mirror", str(mirror), "--work-root",
                 str(tmp_path / "w"), "--ctp-repo", str(ctp_repo), "--cregit-dir", str(cregit),
                 "--memory-limit", "3GB", "--blame-jobs", "2"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["from_step"] == 1 and out["expected_peak_gb"] == 5.2
    assert "--memory-limit 3GB" in out["command"]
    assert t.main(["prepare", "--tag", "v7.2", "--mirror", str(mirror), "--work-root",
                   str(tmp_path / "w"), "--ctp-repo", str(ctp_repo), "--cregit-dir", str(cregit),
                   "--gc", "plain"]) == 0
    assert "--gc plain" in json.loads(capsys.readouterr().out)["command"]
    assert t.main(["prepare", "--tag", "v7.3-rc1", "--mirror", str(mirror)]) == 1
    assert "not a vX.Y" in capsys.readouterr().err
    assert t.main(["cost", "--run-dir", str(tmp_path / "none"), "--release", "v7.3"]) == 0

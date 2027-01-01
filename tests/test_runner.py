import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest

from kota import cli, releases, runner
from kota.stages import tokens as t

FIXTURES = Path(__file__).parent / "fixtures"
KEY = b"runner-test-key"
SURVIVING = ["cregit-tokens", "git-blame-lines-c100", "git-blame-lines-plain"]
AUTHORS = [("Ann Example", "ann@example-corp.test"), ("Bo Sample", "bo@example-uni.test")]
FILES = {
    "drivers/net/a.c": "int a;\nint b;\n",
    "kernel/sched/b.c": "int c;\n",
    "fs/ext9/c.c": "int d;\nint e;\nint f;\n",
}


def git(*args, cwd=None, env=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


@pytest.fixture
def mirror(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    git("init", "-q", "-b", "main", cwd=src)
    shutil.copy(FIXTURES / "maintainers" / "MAINTAINERS", src / "MAINTAINERS")
    for i, (path, text) in enumerate(FILES.items()):
        (src / path).parent.mkdir(parents=True, exist_ok=True)
        (src / path).write_text(text)
        name, email = AUTHORS[i % 2]
        env = {**os.environ, "GIT_AUTHOR_DATE": f"2026-0{i + 1}-01T00:00:00Z",
               "GIT_COMMITTER_DATE": f"2026-0{i + 1}-01T00:00:00Z"}
        git("add", ".", cwd=src)
        git("-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-m", path,
            cwd=src, env=env)
        if i == 1:
            git("tag", "v7.2", cwd=src)
    git("-c", "user.name=R", "-c", "user.email=r@example.test", "tag", "-a", "-m", "r", "v7.3", cwd=src)
    git("tag", "v7.4-rc1", cwd=src)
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
        'META_FIELDS: tuple[str, ...] = (\n    "clone_url", "owner", "repo",\n'
        '    "source", "manifest_category", "file_mask",\n)\n')
    (repo / "data" / "affiliation.merged.csv").write_text("domain,company\n")
    (repo / "data" / "firm_canonical.csv").write_text("firm_raw,firm\n")
    git("init", "-q", cwd=repo)
    git("add", ".", cwd=repo)
    git("-c", "user.name=A", "-c", "user.email=a@example.test", "commit", "-q", "-m", "c", cwd=repo)
    return repo


@pytest.fixture
def cregit(tmp_path):
    d = tmp_path / "cregit"
    d.mkdir()
    git("init", "-q", cwd=d)
    git("-c", "user.name=A", "-c", "user.email=a@example.test", "commit", "-q", "--allow-empty",
        "-m", "c", cwd=d)
    return d


@pytest.fixture
def orgdb_cache(tmp_path):
    cache = tmp_path / "orgdb"
    cache.mkdir()
    for table in ("organizations", "organization_domains"):
        duckdb.sql(f"COPY (SELECT * FROM read_csv('{FIXTURES / 'orgdb' / table}.csv', all_varchar=true)) "
                   f"TO '{cache / table}.parquet' (FORMAT parquet)")
    return cache


class FakeSystem(runner.System):
    def __init__(self):
        self.procs: list[tuple[int, list[str]]] = []
        self.mem = 100.0
        self.launched = []
        self.spawned = []

    def processes(self):
        return list(self.procs)

    def mem_available_gb(self):
        return self.mem

    def launch_tokens(self, plan):
        self.launched.append(plan.tag)

    def spawn(self, argv, log, cwd):
        self.spawned.append(argv[-1])
        runner.blame_job(Path(argv[-1]))
        return 999_999_001


@pytest.fixture
def env(tmp_path, mirror, ctp_repo, cregit, orgdb_cache):
    config = runner.load_config()
    config["attributions"] = SURVIVING
    config["orgdb_cache"] = str(orgdb_cache)
    config["memory_limit"] = "256MB"
    config["tokens"].update(seed=None, reflink="auto", memory_limit="1GB", blame_jobs=1)
    config["blame"].update(jobs=1, memory_limit="256MB")
    system = FakeSystem()
    work = tmp_path / "work"

    def make(tag="v7.3", cfg=None, runner_class=runner.Runner):
        return runner_class(tag, cfg or config, work_root=work, mirror=mirror, ctp_repo=ctp_repo,
                            cregit_dir=cregit, cstart=Path("/bin/cstart"), paper_work=None,
                            system=system, secret=KEY)

    return {"make": make, "system": system, "work": work, "config": config, "mirror": mirror}


def run_dir(env, tag="v7.3"):
    return env["work"] / "runs" / tag


def finish_tokens(env, tag="v7.3", rc=0):
    """What a finished ctp run leaves: ledger rows after started-at, and the dataset."""
    rd = run_dir(env, tag) / "tokens"
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    rows = [f"{later}\t{t.NAME}\tL\tpipeline\t50\t{rc}\t/nonexistent\n"]
    if rc == 0:
        rows.append(f"{later}\t{t.NAME}\tL\tvalidate\t2\t0\t/nonexistent\n")
    (rd / "ctp").mkdir(parents=True, exist_ok=True)
    (rd / "ctp" / "metrics.tsv").write_text(
        "iso_start\tproject\tclass\tphase\tduration_s\trc\tlog\n" + "".join(rows))
    if rc:
        return
    work = rd / "out" / t.NAME
    work.mkdir(parents=True, exist_ok=True)
    tokens = []
    for i, path in enumerate(FILES):
        name, email = AUTHORS[i % 2]
        for k in range(3 + i):
            tokens.append((path, f"c{i}", name, email, f"2026-0{i + 1}-01 00:00:00", k % 3 == 0,
                           name, email, None, None))
    with duckdb.connect() as con:
        con.execute("CREATE TABLE d (file_path VARCHAR, original_commit_sha VARCHAR, author_name VARCHAR, "
                    "author_email VARCHAR, author_date VARCHAR, is_structural INTEGER, "
                    "committer_name VARCHAR, committer_email VARCHAR, personid VARCHAR, firm VARCHAR)")
        con.executemany("INSERT INTO d VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [(*r[:5], int(r[5]), *r[6:]) for r in tokens])
        con.execute(f"COPY d TO '{work / (t.NAME + '-dataset.parquet')}' (FORMAT parquet)")


def snapshot(root: Path) -> dict[str, int]:
    return {str(p.relative_to(root)): p.stat().st_mtime_ns for p in root.rglob("*")
            if p.is_file() and "index." not in p.name}


def index_row(env, tag="v7.3"):
    return {r["tag"]: r for r in runner.read_index(env["work"])}[tag]


def read(path):
    with duckdb.connect() as con:
        cur = con.execute("SELECT * FROM read_parquet(?)", [str(path)])
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]


def drive_to_complete(env, tag="v7.3"):
    assert env["make"](tag).run().status == "started"
    finish_tokens(env, tag)
    while (res := env["make"](tag).run()).status == "started":
        pass
    return res


def test_one_release_end_to_end(env):
    sysm, make = env["system"], env["make"]
    res = make().run()
    assert (res.status, res.step) == ("started", "tokens")
    assert sysm.launched == ["v7.3"]
    assert (run_dir(env) / "tokens" / "started-at").is_file()
    commit = git("--git-dir", str(env["mirror"]), "rev-parse", "v7.3^{commit}")
    row = index_row(env)
    assert (row["status"], row["step"], row["hash"]) == ("started", "tokens", commit)

    sysm.procs = [(4242, ["python3", "./ctp.py", "run", "--manifest",
                          str(run_dir(env) / "tokens" / "manifest.tsv"), "--jobs", "1"])]
    res = make().run()
    assert (res.status, res.detail) == ("running", "pid 4242")
    assert sysm.launched == ["v7.3"]

    sysm.procs = []
    finish_tokens(env)
    res = make().run()
    assert (res.status, res.step) == ("started", "blame.c100")
    assert (run_dir(env) / "units" / "cregit-tokens.parquet").is_file()
    res = make().run()
    assert (res.status, res.step) == ("started", "blame.plain")
    res = make().run()
    assert (res.status, res.step) == ("complete", "publish")
    assert len(sysm.spawned) == 2 and sysm.launched == ["v7.3"]
    row = index_row(env)
    assert row["status"] == "complete" and row["finished"] is not None

    tables = run_dir(env) / "tables"
    assert {p.name for p in tables.glob("*.parquet")} == {"holders.parquet", "metrics.parquet",
                                                          "files.parquet", "run.parquet", "cost.parquet",
                                                          "sections.parquet"}
    metrics = read(tables / "metrics.parquet")
    assert {m["attribution"] for m in metrics} == {"cregit-tokens", "git-blame-lines-c100",
                                                   "git-blame-lines-plain"}
    assert {m["subsystem_rule"] for m in metrics} == set(env["config"]["subsystem_rules"])
    assert {m["affiliation"] for m in metrics} == {"orgdb-4.9", "orgdb-4.9-parent"}
    assert {m["identity"] for m in metrics} == {"cregit-unify"}
    [run] = read(tables / "run.parquet")
    assert (run["tag"], run["hash"]) == ("v7.3", commit)
    assert run["kota_commit"] and run["kota_commit"] != "unknown"
    names = {a["name"] for a in json.loads(run["adapters"])}
    assert names >= {"cregit-tokens", "git-blame-lines-c100", "git-blame-lines-plain", "maintainers-section",
                     "maintainers-list", "cregit-unify", "orgdb-4.9-parent"}
    inputs = json.loads(run["inputs"])
    assert inputs["tokens"] and inputs["publish"] and len(inputs) == len(make().steps())
    steps = {c["step"] for c in read(tables / "cost.parquet")}
    assert {"tokens", "units.cregit-tokens", "lines.c100", "lines.plain",
            "measure.git-blame-lines-plain.cregit-unify.orgdb-4.9"} <= steps


def test_blame_units_have_a_timestamp(env):
    drive_to_complete(env)
    with duckdb.connect() as con:
        types = dict(con.execute("SELECT column_name, column_type FROM (DESCRIBE SELECT * FROM "
                                 "read_parquet(?))", [str(run_dir(env) / "units" / "git-blame-lines-c100.parquet")]).fetchall())
        lines = con.execute("SELECT sum(count) FROM read_parquet(?)",
                            [str(run_dir(env) / "units" / "git-blame-lines-c100.parquet")]).fetchone()[0]
    assert types["author_time"] == "TIMESTAMP"
    assert lines == sum(text.count("\n") for text in FILES.values()) + (FIXTURES / "maintainers" / "MAINTAINERS").read_text().count("\n")


def test_no_names_or_emails_in_published_tables(env):
    drive_to_complete(env)
    blob = "".join(json.dumps(read(p), default=str) for p in (run_dir(env) / "tables").glob("*.parquet"))
    for name, email in AUTHORS:
        assert name not in blob and email not in blob and name.split()[0] not in blob


def test_publish_writes_the_maintainers_sections(env):
    drive_to_complete(env)
    rows = {r["title"]: r for r in read(run_dir(env) / "tables" / "sections.parquet")}
    a = rows["ALPHA DRIVER"]
    lines = (FIXTURES / "maintainers" / "MAINTAINERS").read_text().splitlines()
    assert lines[a["line"] - 1] == "ALPHA DRIVER" and a["source_url"].endswith(f"?h=v7.3#n{a['line']}")
    assert a["maintainers"] == [{"name": "Example Maintainer", "email": "maintainer@example.org",
                                 "organization": "independent", "organization_parent": "independent"}]
    assert (rows["THE REST"]["matched_files"], rows["FILESYSTEMS"]["matched_files"]) == (2, 1)
    assert rows["FILESYSTEMS"]["matched_tokens"] > 0 and rows["FILESYSTEMS"]["matched_lines"] == 3


def test_a_complete_release_runs_nothing_again(env):
    drive_to_complete(env)
    before = snapshot(run_dir(env))
    res = env["make"]().run()
    assert (res.status, res.step) == ("complete", "publish")
    assert snapshot(run_dir(env)) == before
    assert env["system"].launched == ["v7.3"] and len(env["system"].spawned) == 2


def test_a_changed_setting_reruns_only_what_depends_on_it(env):
    drive_to_complete(env)
    before = snapshot(run_dir(env))
    cfg = json.loads(json.dumps(env["config"]))
    cfg["tie_break"] = "id"
    assert env["make"](cfg=cfg).run().status == "complete"
    after = snapshot(run_dir(env))
    changed = {k for k in after if before.get(k) != after[k]}
    assert any(k.startswith("measure/") for k in changed)
    assert "tables/metrics.parquet" in changed
    assert not any(k.startswith(("units/", "blame/", "tokens/")) for k in changed)
    assert not any(k.startswith("steps/units") or k in ("steps/tokens.json",) for k in changed)
    assert {m["tie_break"] for m in read(run_dir(env) / "tables" / "metrics.parquet")} == {"id"}


def test_a_changed_output_is_made_again(env):
    drive_to_complete(env)
    holders = run_dir(env) / "tables" / "holders.parquet"
    good = holders.read_bytes()
    holders.write_bytes(b"not parquet")
    before = snapshot(run_dir(env))
    assert env["make"]().run().status == "complete"
    assert holders.read_bytes() != b"not parquet" and len(holders.read_bytes()) == len(good)
    changed = {k for k, v in snapshot(run_dir(env)).items() if before.get(k) != v}
    assert not any(k.startswith(("measure/", "units/")) for k in changed)


def test_dry_run_writes_nothing(env):
    res = env["make"]().dry_run()
    assert not env["work"].exists()
    assert res.plan[0][:2] == ("tokens", "todo")
    assert (res.step, res.detail) == ("tokens", "would start")
    assert [s for s, _, _ in res.plan] == [s.name for s in env["make"]().steps()]
    env["make"]().run()
    finish_tokens(env)
    before = snapshot(env["work"])
    res = env["make"]().dry_run()
    assert res.plan[0][1] == "finish" and res.step == "units.cregit-tokens"
    assert snapshot(env["work"]) == before


def test_low_memory_waits_and_starts_nothing(env):
    env["system"].mem = 0.5
    res = env["make"]().run()
    assert res.status == "waiting" and "MemAvailable 0.5 GB" in res.detail
    assert env["system"].launched == [] and index_row(env)["status"] == "waiting"
    assert not (run_dir(env) / "tokens").exists()


def test_another_token_run_blocks_a_long_step(env):
    env["system"].procs = [(77, ["python3", "./ctp.py", "run", "--manifest", "/elsewhere/manifest.tsv"])]
    res = env["make"]().run()
    assert res.status == "waiting" and "pid 77" in res.detail
    assert env["system"].launched == []


def test_failed_tokens_mark_the_release_and_do_not_block_the_next(env):
    tags = [releases.Release("v7.3", "x"), releases.Release("v7.2", "y")]
    sysm = env["system"]
    code, msg = runner.start_next(env["work"], tags, env["make"], sysm)
    assert code == 0 and msg.startswith("v7.3: started at tokens")
    finish_tokens(env, rc=1)
    code, msg = runner.start_next(env["work"], tags, env["make"], sysm)
    assert code == 1 and "pipeline rc 1" in msg
    assert index_row(env)["status"] == "failed"
    assert sysm.launched == ["v7.3"]
    code, msg = runner.start_next(env["work"], tags, env["make"], sysm)
    assert code == 0 and msg.startswith("v7.2: started at tokens")
    assert sysm.launched == ["v7.3", "v7.2"]
    assert [r.tag for r, _ in runner.queue(env["work"], tags)] == ["v7.3", "v7.2"]


def test_explicit_run_retries_a_failed_token_run(env):
    env["make"]().run()
    finish_tokens(env, rc=1)
    res = env["make"]().run()
    assert res.status == "started" and res.detail == "from step 1"
    assert env["system"].launched == ["v7.3", "v7.3"]


def test_start_next_waits_for_an_active_job(env):
    tags = [releases.Release("v7.3", "x")]
    env["system"].procs = [(4242, ["python3", "ctp.py", "run", "--manifest", "/m/manifest.tsv"])]
    code, msg = runner.start_next(env["work"], tags, env["make"], env["system"])
    assert code == 3 and "tokens" in msg and "pid 4242" in msg
    assert env["system"].launched == [] and not env["work"].exists()


def test_start_next_with_low_memory(env):
    env["system"].mem = 1.0
    code, msg = runner.start_next(env["work"], [releases.Release("v7.3", "x")], env["make"], env["system"])
    assert code == 3 and "below the tokens estimate" in msg


def test_start_next_skips_complete_releases(env):
    drive_to_complete(env)
    tags = [releases.Release("v7.3", "x"), releases.Release("v7.2", "y")]
    assert [r.tag for r, _ in runner.queue(env["work"], tags)] == ["v7.2"]
    code, msg = runner.start_next(env["work"], tags[:1], env["make"], env["system"])
    assert code == 0 and msg.startswith("nothing to run")


def test_a_failing_short_step_fails_the_release(env):
    env["make"]().run()
    finish_tokens(env)
    (run_dir(env) / "tokens" / "out" / t.NAME / f"{t.NAME}-dataset.parquet").write_bytes(b"garbage")
    res = env["make"]().run()
    assert (res.status, res.step) == ("failed", "units.cregit-tokens")
    row = index_row(env)
    assert row["status"] == "failed" and row["detail"]
    assert (run_dir(env) / "steps" / "units.cregit-tokens.failed.json").is_file()


def test_a_lost_blame_job_is_failed(env):
    env["make"]().run()
    finish_tokens(env)
    env["system"].spawn = lambda argv, log, cwd: 999_999_002
    res = env["make"]().run()
    assert (res.status, res.step) == ("started", "blame.c100")
    res = env["make"]().run(retry=False)
    assert (res.status, res.step) == ("failed", "blame.c100")
    assert res.detail == "job ended with no result"


def test_a_live_blame_job_is_running(env):
    env["make"]().run()
    finish_tokens(env)
    env["system"].spawn = lambda argv, log, cwd: 31337
    env["make"]().run()
    env["system"].procs = [(31337, ["python", "-m", "kota.runner", "blame-job", "job.json"])]
    res = env["make"]().run()
    assert (res.status, res.step, res.detail) == ("running", "blame.c100", "pid 31337")
    [job] = runner.active_jobs(env["work"], env["system"])
    assert (job["kind"], job["tag"], job["preset"]) == ("blame", "v7.3", "c100")


def test_a_tag_not_in_the_mirror_fails(env):
    res = env["make"]("v9.9").run()
    assert res.status == "failed" and "not a tag" in res.detail


def test_active_jobs_reads_ctp_command_lines(tmp_path):
    work = tmp_path / "work"
    sysm = FakeSystem()
    sysm.procs = [
        (1, ["python3", "./ctp.py", "run", "--manifest", str(work / "runs" / "v7.3" / "tokens" / "manifest.tsv")]),
        (2, ["/bin/zsh", "-c", "pgrep -f 'ctp.py run' && echo"]),
        (3, ["python3", "/x/ctp.py", "status"]),
        (4, ["python3", "ctp.py", "run"]),
    ]
    jobs = runner.active_jobs(work, sysm)
    assert [(j["pid"], j["tag"]) for j in jobs] == [(1, "v7.3"), (4, None)]
    assert runner.describe(jobs[0]) == "tokens v7.3 pid 1"
    work.mkdir()
    (tmp_path / "link").symlink_to(work)
    assert runner.active_jobs(tmp_path / "link", sysm)[0]["tag"] == "v7.3"


def test_load_config_json_and_toml(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps({"tie_break": "id", "blame": {"jobs": 2}}))
    cfg = runner.load_config(tmp_path / "c.json")
    assert cfg["tie_break"] == "id" and cfg["blame"]["jobs"] == 2
    assert cfg["blame"]["presets"] == {"c100": {}, "plain": {}}
    (tmp_path / "c.toml").write_text('attributions = ["git-blame-lines-c100"]\n[blame.presets.c100]\n'
                                     'time_limit = 60\n')
    cfg = runner.load_config(tmp_path / "c.toml")
    assert cfg["attributions"] == ["git-blame-lines-c100"]
    assert cfg["blame"]["presets"] == {"c100": {"time_limit": 60}}
    assert runner.DEFAULT_CONFIG["blame"]["presets"] == {"c100": {}, "plain": {}}


@pytest.mark.parametrize("over", [
    {"attributions": ["git-blame-lines-x"]}, {"attributions": ["tokens"]},
    {"subsystem_rules": ["nope"]}, {"identities": ["mailmap"]}, {"affiliations": ["x"]},
    {"tie_break": "coin"},
])
def test_load_config_rejects_unknown_names(tmp_path, over):
    (tmp_path / "c.json").write_text(json.dumps(over))
    with pytest.raises(runner.RunnerError):
        runner.load_config(tmp_path / "c.json")


def test_default_config():
    cfg = runner.load_config()
    assert cfg["subsystem_rules"] == ["maintainers-list", "maintainers-section"]
    assert not {"top-dir-2", "pilone-meirelles-2026"} & set(cfg["subsystem_rules"])
    assert cfg["identities"] == ["cregit-unify"]
    assert cfg["affiliations"] == ["orgdb-4.9", "orgdb-4.9-parent"]
    assert cfg["tie_break"] == "units"


def test_blame_only_config_skips_tokens(env):
    cfg = json.loads(json.dumps(env["config"]))
    cfg["attributions"] = ["git-blame-lines-plain"]
    cfg["affiliations"] = ["orgdb-4.9"]
    assert [s.name for s in env["make"](cfg=cfg).steps()] == [
        "blame.plain", "units.git-blame-lines-plain",
        "measure.git-blame-lines-plain.cregit-unify.orgdb-4.9", "publish"]
    assert env["make"](cfg=cfg).run().status == "started"
    assert env["make"](cfg=cfg).run().status == "complete"
    assert env["system"].launched == []


def test_seed_auto_takes_the_nearest_newer_finished_run(env):
    cfg = json.loads(json.dumps(env["config"]))
    cfg["tokens"]["seed"] = "auto"
    for tag in ("v7.4", "v7.9", "v7.1"):
        (env["work"] / "runs" / tag / "steps").mkdir(parents=True)
        (env["work"] / "runs" / tag / "steps" / "tokens.json").write_text("{}")
        (env["work"] / "runs" / tag / "tokens" / "out" / t.NAME).mkdir(parents=True)
    assert env["make"](cfg=cfg)._seed() == env["work"] / "runs" / "v7.4" / "tokens" / "out" / t.NAME
    assert env["make"]("v8.0", cfg)._seed() == env["work"] / "runs" / "v7.9" / "tokens" / "out" / t.NAME


def test_cli_status_queue_and_dry_run(env, capsys):
    work, mirror = env["work"], env["mirror"]
    assert cli.main(["status", "--work-root", str(work)]) == 0
    assert capsys.readouterr().out.strip() == "no runs"
    assert cli.main(["queue", "--work-root", str(work), "--source", str(mirror)]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "2 releases, 0 complete, 2 to run"
    assert [line.split()[0] for line in out.splitlines()[2:]] == ["v7.3", "v7.2"]
    assert cli.main(["run", "--tag", "v7.3", "--dry-run", "--work-root", str(work),
                     "--mirror", str(mirror)]) == 0
    out = capsys.readouterr().out
    assert "tokens" in out and "publish" in out and not work.exists()
    env["make"]().run()
    assert cli.main(["status", "--work-root", str(work)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].split() == list(runner.INDEX_COLUMNS)
    assert out[1].split()[:4] == ["v7.3", out[1].split()[1], "tokens", "started"]
    assert cli.main(["queue", "--work-root", str(work), "--source", str(mirror)]) == 0
    assert "started" in capsys.readouterr().out


def test_cli_rejects_a_bad_config(tmp_path, capsys):
    (tmp_path / "c.json").write_text(json.dumps({"tie_break": "coin"}))
    assert cli.main(["run", "--tag", "v7.3", "--config", str(tmp_path / "c.json"),
                     "--work-root", str(tmp_path)]) == 1
    assert "tie_break" in capsys.readouterr().err


def pilone_config(env, **over):
    cfg = json.loads(json.dumps(env["config"]))
    cfg.update(attributions=["git-blame-lines-c100", "git-blame-lines-plain"],
               identities=["cregit-unify", "pilone-alias-2026"], affiliations=["orgdb-4.9"],
               subsystem_rules=["maintainers-list", "maintainers-section", "top-dir-2", "pilone-meirelles-2026"])
    cfg.update(over)
    return cfg


def test_pilone_alias_pairs_only_with_plain_units_and_their_rule(env, caplog):
    import logging

    cfg = pilone_config(env)
    with caplog.at_level(logging.WARNING, logger="kota.runner"):
        names = [s.name for s in env["make"](cfg=cfg).steps()]
        assert "measure.git-blame-lines-plain.pilone-alias-2026.orgdb-4.9" in names
        assert "measure.git-blame-lines-c100.pilone-alias-2026.orgdb-4.9" not in names
        assert "measure.git-blame-lines-c100.cregit-unify.orgdb-4.9" in names
        assert any(m.startswith("SKIP measure.git-blame-lines-c100.pilone-alias-2026: it needs "
                                "git-blame-lines-plain units") for m in caplog.messages)
        while (res := env["make"](cfg=cfg).run()).status == "started":
            pass
    assert res.status == "complete"
    assert any(m.startswith("SKIP subsystem rules maintainers-list, maintainers-section, top-dir-2 "
                            "for pilone-alias-2026") for m in caplog.messages)
    out = run_dir(env) / "measure" / "git-blame-lines-plain" / "pilone-alias-2026" / "orgdb-4.9"
    rows = [r for p in sorted(out.glob("*.parquet")) for r in read(p)]
    assert rows and {r["identity"] for r in rows if "identity" in r} == {"pilone-alias-2026"}
    assert {r["subsystem_rule"] for r in rows if "subsystem_rule" in r} == {"pilone-meirelles-2026"}
    other = run_dir(env) / "measure" / "git-blame-lines-plain" / "cregit-unify" / "orgdb-4.9"
    rules = {r["subsystem_rule"] for p in other.glob("*.parquet") for r in read(p) if "subsystem_rule" in r}
    assert "maintainers-list" in rules
    assert env["system"].launched == []


def test_pilone_alias_without_their_rule_is_skipped(env, caplog):
    import logging

    cfg = pilone_config(env, subsystem_rules=["top-dir-2"])
    with caplog.at_level(logging.WARNING, logger="kota.runner"):
        names = [s.name for s in env["make"](cfg=cfg).steps()]
    assert not [n for n in names if "pilone-alias-2026" in n]
    assert "SKIP measure.git-blame-lines-plain.pilone-alias-2026: it needs the pilone-meirelles-2026 " \
           "subsystem rule" in caplog.messages


def test_both_pilone_identities_run_and_the_exact_one_lists_its_differences(env, caplog):
    import logging

    cfg = pilone_config(env, identities=["pilone-alias-2026", "pilone-alias-2026-exact"])
    with caplog.at_level(logging.WARNING, logger="kota.runner"):
        names = [s.name for s in env["make"](cfg=cfg).steps()]
        assert "measure.git-blame-lines-plain.pilone-alias-2026-exact.orgdb-4.9" in names
        assert "measure.git-blame-lines-c100.pilone-alias-2026-exact.orgdb-4.9" not in names
        assert any(m.startswith("SKIP measure.git-blame-lines-c100.pilone-alias-2026-exact: it needs "
                                "git-blame-lines-plain units") for m in caplog.messages)
        while (res := env["make"](cfg=cfg).run()).status == "started":
            pass
    assert res.status == "complete"
    base = run_dir(env) / "measure" / "git-blame-lines-plain"
    metrics = {}
    for ident in ("pilone-alias-2026", "pilone-alias-2026-exact"):
        rows = read(base / ident / "orgdb-4.9" / "metrics.parquet")
        assert rows and {r["identity"] for r in rows} == {ident}
        assert {r["subsystem_rule"] for r in rows} == {"pilone-meirelles-2026"}
        metrics[ident] = sorted(str(sorted((k, v) for k, v in r.items() if k != "identity")) for r in rows)
    assert metrics["pilone-alias-2026"] == metrics["pilone-alias-2026-exact"]
    diff = base / "pilone-alias-2026-exact" / "orgdb-4.9" / "alias-differences.parquet"
    assert diff.is_file() and read(diff) == []
    assert not (base / "pilone-alias-2026" / "orgdb-4.9" / "alias-differences.parquet").exists()
    marker = json.loads((run_dir(env) / "steps" / "measure.git-blame-lines-plain.pilone-alias-2026-exact.orgdb-4.9.json")
                        .read_text())
    assert "alias-differences.parquet" in json.dumps(marker)


def test_pilone_alias_is_a_known_identity_but_not_a_default(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps({"identities": ["pilone-alias-2026"]}))
    assert runner.load_config(tmp_path / "c.json")["identities"] == ["pilone-alias-2026"]
    (tmp_path / "e.json").write_text(json.dumps({"identities": ["pilone-alias-2026-exact"]}))
    assert runner.load_config(tmp_path / "e.json")["identities"] == ["pilone-alias-2026-exact"]
    assert runner.load_config()["identities"] == ["cregit-unify"]


def write_history(env, tag="v7.3", extra=()):
    """A token history, its commits table and its lineages, as the history stages leave them."""
    from kota.stages import history_measures as hm

    hist = env["work"] / "history" / tag
    (hist / "replay").mkdir(parents=True)
    rows = [("drivers/net/a.c", 1, "c1", None, 0), ("drivers/net/a.c", 2, "c1", "c2", None),
            ("drivers/net/old.c", 1, "c2", "c3", None), ("fs/ext9/c.c", 1, "c2", None, 0),
            ("fs/ext9/c.c", 2, "c3", None, 1), *extra]
    with duckdb.connect() as con:
        con.execute("CREATE TABLE h (file_path VARCHAR, token_id BIGINT, token VARCHAR, born_sha VARCHAR, "
                    "died_sha VARCHAR, tip_index BIGINT, mainline_in_sha VARCHAR, mainline_out_ts BIGINT, "
                    "origin_path VARCHAR, origin_token_id BIGINT, origin_born_sha VARCHAR)")
        for path, tid, born, died, tip in rows:
            con.execute("INSERT INTO h VALUES (?, ?, 'name|x', ?, ?, ?, ?, ?, ?, ?, ?)",
                        [path, tid, born, died, tip, born, None if tip is not None else 5, path, tid, born])
        con.execute(f"COPY h TO '{hist / 'replay' / 'history-moves.parquet'}' (FORMAT parquet)")
        con.execute("CREATE TABLE c (sha VARCHAR, original_sha VARCHAR, author_name VARCHAR, "
                    "author_email VARCHAR, author_time TIMESTAMP)")
        for i, sha in enumerate(("c1", "c2", "c3")):
            name, email = AUTHORS[i % 2]
            con.execute("INSERT INTO c VALUES (?, ?, ?, ?, ?)", [sha, "o" + sha, name, email, f"2026-0{i + 1}-01"])
        con.execute(f"COPY c TO '{hist / 'commits.parquet'}' (FORMAT parquet)")
    hm.write_lineages(hist / "replay" / "history-moves.parquet",
                      run_dir(env, tag) / "history-views" / "alltime" / "lineages", chunks=1,
                      memory_limit="256MB", threads=1)


def history_config(env):
    cfg = json.loads(json.dumps(env["config"]))
    cfg["attributions"] = ["history-token-lineages", "history-commits"]
    cfg["affiliations"] = ["orgdb-4.9"]
    return cfg


def test_history_attributions_are_defaults(tmp_path):
    assert runner.load_config()["attributions"] == [
        "cregit-tokens", "git-blame-lines-c100", "git-blame-lines-plain", "history-token-lineages",
        "history-commits"]
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"attributions": ["history-token-lineages", "history-commits"]}))
    assert runner.load_config(p)["attributions"] == ["history-token-lineages", "history-commits"]


def test_history_attributions_have_a_units_step_and_no_long_step(env):
    steps = env["make"](cfg=history_config(env)).steps()
    assert [s.name for s in steps] == [
        "units.history-token-lineages", "units.history-commits",
        "measure.history-token-lineages.cregit-unify.orgdb-4.9",
        "measure.history-commits.cregit-unify.orgdb-4.9", "publish"]
    assert not any(s.long for s in steps)


def test_history_attributions_without_the_history_fail_and_name_it(env):
    res = env["make"](cfg=history_config(env)).run()
    assert (res.status, res.step) == ("failed", "units.history-token-lineages")
    assert "history_measures" in res.detail


def test_history_attributions_end_to_end(env):
    write_history(env)
    cfg = history_config(env)
    res = env["make"](cfg=cfg).run()
    assert res.status == "complete", res
    assert env["system"].launched == []
    tables = run_dir(env) / "tables"
    units = {a: read(run_dir(env) / "units" / f"{a}.parquet") for a in cfg["attributions"]}
    assert sum(r["count"] for r in units["history-token-lineages"]) == 5
    assert sorted((r["path"], r["commit"]) for r in units["history-commits"]) == [
        ("drivers/net/a.c", "oc1"), ("drivers/net/a.c", "oc2"), ("drivers/net/old.c", "oc2"),
        ("drivers/net/old.c", "oc3"), ("fs/ext9/c.c", "oc2"), ("fs/ext9/c.c", "oc3")]
    metrics = read(tables / "metrics.parquet")
    assert {r["attribution"] for r in metrics} == set(cfg["attributions"])
    kernel = {(r["attribution"], r["layer"]): r for r in metrics
              if r["subsystem"] == "(all)" and r["subsystem_rule"] == "maintainers-section"}
    assert kernel["history-commits", "person"]["units"] == 6
    assert kernel["history-commits", "person"]["files"] == 3
    assert kernel["history-token-lineages", "person"]["units"] == 5
    files = {(r["attribution"], r["subsystem_rule"], r["path"]): r for r in read(tables / "files.parquet")}
    for attr in cfg["attributions"]:
        for rule in cfg["subsystem_rules"]:
            old, alive = files[attr, rule, "drivers/net/old.c"], files[attr, rule, "drivers/net/a.c"]
            assert old["subsystems"] == alive["subsystems"]
    adapters = {a["name"]: a for a in json.loads(read(tables / "run.parquet")[0]["adapters"])}
    assert adapters["history-commits"]["settings"]["history"].endswith("history-moves.parquet")
    assert env["make"](cfg=cfg).run().status == "complete"
    blob = "".join(json.dumps(read(p), default=str) for p in tables.glob("*.parquet"))
    for name, email in AUTHORS:
        assert name not in blob and email not in blob and name.split()[0] not in blob


GONE = ("drivers/gone/x.c", 1, "c1", "c2", None)
GONE_FS = ("fs/eta/x.c", 1, "c2", "c3", None)


def _history_run(env, monkeypatch):
    """A complete run of the two history values with a file that is deleted with its folder, and
    the stage modules pointed at it."""
    write_history(env, extra=[GONE, GONE_FS])
    cfg = history_config(env)
    assert env["make"](cfg=cfg).run().status == "complete"
    monkeypatch.setattr(runner, "load_config", lambda *a: json.loads(json.dumps(cfg)))
    monkeypatch.setattr(runner, "Runner", lambda tag, config: env["make"](tag, config))
    return cfg


def _rows_of(path, **keys):
    return {(r["attribution"], r["affiliation"], r["subsystem_rule"], r["path"]): r
            for r in read(path) if all(r[k] == v for k, v in keys.items())}


def test_extra_rule_gives_a_deleted_path_of_a_history_value_the_subsystems_of_its_folder(env, monkeypatch):
    from kota.adapters.subsystem import make_subsystem_adapter
    from kota.stages import extra_rule

    cfg = _history_run(env, monkeypatch)
    assert extra_rule.main(["v7.3", "--rule", "top-dir-2", "--min-available-gb", "0"]) == 0
    extra = _rows_of(run_dir(env) / "tables" / "extra" / "files.parquet", unit_filter="all")
    raw = make_subsystem_adapter("top-dir-2").subsystems(GONE[0])
    for attr in cfg["attributions"]:
        gone = extra[attr, "orgdb-4.9", "top-dir-2", GONE[0]]["subsystems"]
        assert gone == extra[attr, "orgdb-4.9", "top-dir-2", "drivers/net/a.c"]["subsystems"] == ["drivers/net"]
        assert gone != list(raw)
    metrics = read(run_dir(env) / "tables" / "extra" / "metrics.parquet")
    assert {r["attribution"] for r in metrics} == set(cfg["attributions"])
    assert not any(r["subsystem"] == "drivers/gone" for r in metrics)


def test_unit_filter_gives_a_deleted_path_of_a_history_value_the_subsystems_of_the_main_tables(env, monkeypatch):
    from kota.stages import unit_filter

    assert {"history-token-lineages", "history-commits"} <= set(unit_filter.ATTRIBUTIONS)
    cfg = _history_run(env, monkeypatch)
    argv = ["v7.3", "--filter", "code", "--min-available-gb", "0"]
    for attr in cfg["attributions"]:
        argv += ["--attribution", attr]
    assert unit_filter.main(argv) == 0
    main = _rows_of(run_dir(env) / "tables" / "files.parquet")
    code = _rows_of(run_dir(env) / "tables" / "extra" / "files.parquet", unit_filter="code")
    raw = {a.name: a for a in env["make"](cfg=cfg)._subsystems()}
    for attr in cfg["attributions"]:
        for rule in cfg["subsystem_rules"]:
            k = (attr, "orgdb-4.9", rule, GONE_FS[0])
            assert code[k]["subsystems"] == main[k]["subsystems"]
            assert code[k]["subsystems"] == main[attr, "orgdb-4.9", rule, "fs/ext9/c.c"]["subsystems"]
            assert code[k]["subsystems"] != sorted(raw[rule].subsystems(GONE_FS[0]))
    types = {r["path"]: r["filetype"] for r in read(run_dir(env) / "tables" / "filetypes.parquet")}
    assert types[GONE_FS[0]] == "code"


def test_date_window_counts_the_units_inside_and_keeps_the_subsystems_of_the_main_tables(env, monkeypatch):
    from kota.datewindow import date_window
    from kota.stages import date_window as stage

    cfg = _history_run(env, monkeypatch)
    units = {a: read(run_dir(env) / "units" / f"{a}.parquet") for a in cfg["attributions"]}
    times = sorted({r["author_time"] for rows in units.values() for r in rows if r["author_time"] is not None})
    assert len(times) >= 2
    text = f"{times[0].isoformat(timespec='seconds')}..{times[-1].isoformat(timespec='seconds')}"
    w = date_window(text)
    assert stage.main(["v7.3", "--window", text, "--min-available-gb", "0"]) == 0
    main = _rows_of(run_dir(env) / "tables" / "files.parquet")
    extra = run_dir(env) / "tables" / "extra"
    inside = _rows_of(extra / "files.parquet", unit_filter="all", date_window=text)
    metrics = [r for r in read(extra / "metrics.parquet") if r["date_window"] == text]
    assert {r["attribution"] for r in metrics} == set(cfg["attributions"])
    for attr in cfg["attributions"]:
        want = sum(r["count"] for r in units[attr] if w.contains(r["author_time"]))
        assert want < sum(r["count"] for r in units[attr])
        kernel = [r for r in metrics if r["attribution"] == attr and r["subsystem"] == "(all)"
                  and r["layer"] == "person" and r["affiliation"] == "orgdb-4.9"]
        assert kernel and all(r["units_all"] == want for r in kernel)
        for (a, aff, rule, path), r in inside.items():
            if a == attr:
                assert r["subsystems"] == main[a, aff, rule, path]["subsystems"]
    with pytest.raises(SystemExit):
        stage.main(["v7.3", "--window", "all"])
    with pytest.raises(SystemExit):
        stage.main(["v7.3", "--window", text, "--attribution", "cregit-tokens"])


def test_the_default_config_runs_all_five_attributions(env):
    write_history(env)
    cfg = json.loads(json.dumps(env["config"]))
    cfg["attributions"] = runner.load_config()["attributions"]
    assert env["make"](cfg=cfg).run().status == "started"
    finish_tokens(env)
    while (res := env["make"](cfg=cfg).run()).status == "started":
        pass
    assert (res.status, res.step) == ("complete", "publish"), res
    metrics = read(run_dir(env) / "tables" / "metrics.parquet")
    assert {r["attribution"] for r in metrics} == set(cfg["attributions"])

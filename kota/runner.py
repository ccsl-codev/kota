"""One release end to end: tokens, units, blame, measure, publish, and the index of runs.

Each step writes a marker, ``runs/<tag>/steps/<step>.json``, with the checksum of its inputs
and the digests of its outputs. A step whose marker matches its current inputs and whose
outputs are unchanged is skipped. The long steps (tokens, blame) start a detached process and
return; the next call picks up where the release is. A failed release is marked in the index
and never blocks the next one.

Layout under ``runs/<tag>/``: ``tokens/`` (the ctp run), ``blame/<preset>/`` (line parts),
``units/<attribution>.parquet``, ``measure/<attribution>/<identity>/<affiliation>/``,
``cost/``, ``steps/`` and the published ``tables/``.

The history attributions (``history-token-lineages``, ``history-commits``; see
``kota.sources.token_history``) have no long step: their units step reads the token history
of ``history/<tag>/`` (``replay/history-moves.parquet``, ``commits.parquet``) and the lineages
of ``runs/<tag>/history-views/alltime/lineages/`` (``python -m kota.stages.history_measures``).
They are in the default config, so a default run needs the history stages first; without their
output the units step stops with an error that names the missing input. Each measure of their
units, also the extra rules and unit filters of ``kota.stages.extra_rule`` and
``kota.stages.unit_filter``, maps a path that does not exist at the tag to the subsystems of its
nearest folder (``Runner.history_subsystems``, ``history_measures.HistoryPathAdapter``).

The identities ``pilone-alias-2026`` and ``pilone-alias-2026-exact`` are measured only on
``git-blame-lines-plain`` units, whose blame identities they are built from, and only with the
``pilone-meirelles-2026`` rule; other pairings are skipped and logged as ``SKIP ...``. The
measure of ``pilone-alias-2026-exact`` also writes ``alias-differences.parquet``: the compared
pairs where a float limit test of ``pilone-alias-2026`` gives another result.
"""

from __future__ import annotations

import argparse
import dataclasses
import fcntl
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from kota import __version__, cost, releases
from kota.sources.token_history import COMMIT_ATTRIBUTION, HISTORY_ATTRIBUTIONS, LINEAGE_ATTRIBUTION
from kota.stages import sections, tokens as tok

WORK_ROOT = tok.WORK_ROOT
KOTA_REPO = Path(__file__).resolve().parents[1]
TOKENS = "cregit-tokens"
BLAME_PREFIX = "git-blame-lines-"
PILONE_IDENTITY = "pilone-alias-2026"
PILONE_EXACT = "pilone-alias-2026-exact"
PILONE_IDENTITIES = (PILONE_IDENTITY, PILONE_EXACT)
PILONE_ATTRIBUTION = "git-blame-lines-plain"
PILONE_RULE = "pilone-meirelles-2026"
IDENTITIES = ("cregit-unify", *PILONE_IDENTITIES)
AFFILIATIONS = ("orgdb-4.9", "orgdb-4.9-parent")
KEY_CHECK = "kota-runner/key-check"

log = logging.getLogger("kota.runner")

DEFAULT_CONFIG: dict = {
    "attributions": [TOKENS, "git-blame-lines-c100", "git-blame-lines-plain", LINEAGE_ATTRIBUTION,
                     COMMIT_ATTRIBUTION],
    "subsystem_rules": ["maintainers-list", "maintainers-section"],
    "identities": ["cregit-unify"],
    "affiliations": ["orgdb-4.9", "orgdb-4.9-parent"],
    "tie_break": "units",
    "memory_limit": "2GB",
    "orgdb_cache": None,
    "tokens": {"blame_jobs": 6, "memory_limit": "6GB", "duckdb_threads": 4, "retries": 0,
               "firm_map": True, "gc": None, "seed": "auto", "reflink": "always"},
    "blame": {"jobs": 3, "memory_limit": "1GB", "presets": {"c100": {}, "plain": {}}},
}

INDEX_COLUMNS = {"tag": "VARCHAR", "hash": "VARCHAR", "step": "VARCHAR", "status": "VARCHAR",
                 "started": "TIMESTAMP", "finished": "TIMESTAMP", "detail": "VARCHAR"}
COST_COLUMNS = {"release": "VARCHAR", "step": "VARCHAR", "settings": "VARCHAR", "wall_s": "DOUBLE",
                "cpu_s": "DOUBLE", "peak_rss_mb": "DOUBLE", "private_mb": "DOUBLE",
                "disk_mb": "DOUBLE"}
RUN_COLUMNS = {"tag": "VARCHAR", "hash": "VARCHAR", "kota_version": "VARCHAR",
               "kota_commit": "VARCHAR", "adapters": "VARCHAR", "inputs": "VARCHAR",
               "config": "VARCHAR", "published": "TIMESTAMP"}


ALIAS_DIFF_COLUMNS = {"person": "VARCHAR", "canonical": "VARCHAR", "tests": "VARCHAR",
                      "merge_float": "BOOLEAN", "merge_exact": "BOOLEAN"}


class RunnerError(RuntimeError):
    pass


def _lit(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _sha_json(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def digest(path: Path, known: dict | None = None) -> dict:
    """sha256, size and mtime of a file; ``known`` is reused when size and mtime match."""
    st = Path(path).stat()
    if known and known.get("size") == st.st_size and known.get("mtime_ns") == st.st_mtime_ns:
        return known
    return {"sha256": _sha_file(Path(path)), "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def _stat_digest(path: Path) -> dict:
    """Path, size and mtime: enough to see that a large source table of another stage changed."""
    st = Path(path).stat()
    return {"path": str(Path(path).resolve()), "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def _write_rows(path: Path, columns: dict[str, str], rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with duckdb.connect() as con:
        con.execute("CREATE TABLE t (" + ", ".join(f"{c} {t}" for c, t in columns.items()) + ")")
        if rows:
            con.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(columns))})",
                            [[r.get(c) for c in columns] for r in rows])
        con.execute(f"COPY t TO {_lit(tmp)} (FORMAT parquet)")
    os.replace(tmp, path)
    return path


def _read_rows(path: Path) -> list[dict]:
    if not Path(path).is_file():
        return []
    with duckdb.connect() as con:
        cur = con.execute("SELECT * FROM read_parquet(?)", [str(path)])
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        nested = isinstance(v, dict) and isinstance(base.get(k), dict) and k != "presets"
        out[k] = _merge(base[k], v) if nested else v
    return out


def load_config(path: str | os.PathLike | None = None) -> dict:
    """The default config, with a JSON or TOML file's keys over it."""
    config = json.loads(json.dumps(DEFAULT_CONFIG))
    if path is not None:
        path = Path(path)
        data = tomllib.loads(path.read_text()) if path.suffix == ".toml" else json.loads(path.read_text())
        config = _merge(config, data)
    validate_config(config)
    return config


def validate_config(config: dict) -> None:
    from kota.adapters.attribution import PRESETS
    from kota.adapters.subsystem import make_subsystem_adapter
    from kota.metrics.core import TIE_BREAKS

    for a in config["attributions"]:
        if a == TOKENS or a in HISTORY_ATTRIBUTIONS:
            continue
        preset = a.removeprefix(BLAME_PREFIX)
        if not a.startswith(BLAME_PREFIX) or preset not in PRESETS:
            raise RunnerError(f"unknown attribution {a!r}")
    for rule in config["subsystem_rules"]:
        try:
            make_subsystem_adapter(rule, **({"text": ""} if rule.startswith("maintainers-") else {}))
        except (KeyError, ValueError) as exc:
            raise RunnerError(f"unknown subsystem rule {rule!r}") from exc
    for key, what, known in (("identities", "identity", IDENTITIES),
                             ("affiliations", "affiliation", AFFILIATIONS)):
        for v in config[key]:
            if v not in known:
                raise RunnerError(f"unknown {what} {v!r}; known: {list(known)}")
    if config["tie_break"] not in TIE_BREAKS:
        raise RunnerError(f"tie_break must be one of {TIE_BREAKS}")
    tok.size_gb(config["memory_limit"])
    tok.size_gb(config["blame"]["memory_limit"])


class System:
    """What the runner reads from and starts on the machine; tests replace it."""

    def processes(self) -> list[tuple[int, list[str]]]:
        out = []
        for d in Path("/proc").iterdir():
            if not d.name.isdigit() or int(d.name) == os.getpid():
                continue
            try:
                argv = (d / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            out.append((int(d.name), [a.decode("utf-8", "replace") for a in argv if a]))
        return out

    def mem_available_gb(self) -> float:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024 / 1e9
        return 0.0

    def launch_tokens(self, plan: tok.TokenPlan) -> None:
        subprocess.run(["bash", str(Path(plan.run_dir) / "launch.sh")], check=True,
                       capture_output=True, text=True, timeout=120)

    def spawn(self, argv: list[str], log: Path, cwd: Path) -> int:
        env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
        with open(log, "ab") as out:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        return proc.pid

    def now(self) -> datetime:
        return _utcnow()


def ctp_manifest(argv: list[str]) -> str | None:
    """The ``--manifest`` of a ``ctp.py run`` command line, ``""`` if none, None if not ctp."""
    for i, a in enumerate(argv[:-1]):
        if Path(a).name == "ctp.py" and argv[i + 1] == "run":
            rest = argv[i + 2:]
            return rest[rest.index("--manifest") + 1] if "--manifest" in rest[:-1] else ""
    return None


def _is_blame_job(argv: list[str]) -> bool:
    return "kota.runner" in argv and "blame-job" in argv


def active_jobs(work_root: Path, system: System) -> list[dict]:
    """Running token runs (any ``ctp.py run``) and KOTA blame jobs with a live pid file."""
    procs = system.processes()
    jobs = []
    runs = Path(work_root) / "runs"
    for pid, argv in procs:
        manifest = ctp_manifest(argv)
        if manifest is None:
            continue
        tag = None
        if manifest and Path(manifest).name == "manifest.tsv":
            p = Path(manifest).resolve()
            if p.parent.name == "tokens" and p.parent.parent.parent == runs.resolve():
                tag = p.parent.parent.name
        jobs.append({"kind": "tokens", "tag": tag, "pid": pid, "manifest": manifest})
    alive = {pid for pid, argv in procs if _is_blame_job(argv)}
    for pidfile in sorted(runs.glob("*/blame/*/job.pid")):
        try:
            pid = int(pidfile.read_text().strip())
        except (OSError, ValueError):
            continue
        if pid in alive:
            jobs.append({"kind": "blame", "tag": pidfile.parents[2].name,
                         "preset": pidfile.parent.name, "pid": pid})
    return jobs


def describe(job: dict) -> str:
    what = f"{job['kind']} {job.get('preset', '')}".strip()
    return f"{what} {job['tag'] or job.get('manifest') or '(not KOTA)'} pid {job['pid']}"


# ---------------------------------------------------------------- index of runs

def index_path(work_root: Path) -> Path:
    return Path(work_root) / "runs" / "index.parquet"


def read_index(work_root: Path) -> list[dict]:
    return _read_rows(index_path(work_root))


def update_index(work_root: Path, tag: str, *, hash: str | None, step: str, status: str,
                 detail: str = "", now: datetime | None = None) -> dict:
    now = now or _utcnow()
    path = index_path(work_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = {r["tag"]: r for r in _read_rows(path)}
        old = rows.get(tag, {})
        row = {"tag": tag, "hash": hash or old.get("hash"), "step": step, "status": status,
               "started": old.get("started") or now,
               "finished": now if status in ("complete", "failed") else None, "detail": detail}
        rows[tag] = row
        order = sorted(rows.values(), key=lambda r: releases.version(r["tag"]) or (0, 0, 0),
                       reverse=True)
        _write_rows(path, INDEX_COLUMNS, order)
    return row


# ---------------------------------------------------------------- one release

@dataclass(frozen=True)
class Step:
    name: str
    kind: str
    long: bool = False
    attribution: str | None = None
    preset: str | None = None
    identity: str | None = None
    affiliation: str | None = None


@dataclass
class State:
    status: str
    detail: str = ""


@dataclass
class Result:
    tag: str
    status: str
    step: str
    detail: str = ""
    plan: list[tuple[str, str, str]] = field(default_factory=list)


class Runner:
    def __init__(self, tag: str, config: dict | None = None, *, work_root: Path = WORK_ROOT,
                 mirror: Path = tok.MIRROR, ctp_repo: Path = tok.CTP_REPO,
                 cregit_dir: Path = tok.CREGIT_DIR, cstart: Path = tok.CSTART,
                 paper_work: Path | None = tok.PAPER_WORK, kota_repo: Path = KOTA_REPO,
                 system: System | None = None, secret: bytes | None = None,
                 name: str = tok.NAME, release_only: bool = True) -> None:
        self.tag = tag
        self.config = config or load_config()
        self.work_root = Path(work_root)
        self.mirror, self.ctp_repo, self.cregit_dir = Path(mirror), Path(ctp_repo), Path(cregit_dir)
        self.cstart, self.paper_work, self.kota_repo = Path(cstart), paper_work, Path(kota_repo)
        self.system = system or System()
        self.secret = secret
        self.name = name
        self.release_only = release_only
        self.dir = self.work_root / "runs" / tag
        self._commit: str | None = None
        self._cache: dict = {}

    # -- plumbing

    @property
    def commit(self) -> str:
        if self._commit is None:
            self._commit = tok.resolve_commit(self.mirror, self.tag)
        return self._commit

    def _git(self, *args: str) -> str:
        return subprocess.run(["git", "--git-dir", str(self.mirror), *args], check=True,
                              capture_output=True, text=True, errors="replace").stdout

    def steps(self) -> list[Step]:
        cfg = self.config
        out: list[Step] = []
        for attr in cfg["attributions"]:
            if attr == TOKENS:
                out += [Step("tokens", "tokens", long=True), Step(f"units.{TOKENS}", "units", attribution=TOKENS)]
            elif attr in HISTORY_ATTRIBUTIONS:
                out.append(Step(f"units.{attr}", "units", attribution=attr))
            else:
                preset = attr.removeprefix(BLAME_PREFIX)
                out += [Step(f"blame.{preset}", "blame", long=True, attribution=attr, preset=preset),
                        Step(f"units.{attr}", "units", attribution=attr, preset=preset)]
        for attr in cfg["attributions"]:
            for ident in cfg["identities"]:
                if ident in PILONE_IDENTITIES and not self._pilone_pairs(attr, ident):
                    continue
                for aff in cfg["affiliations"]:
                    out.append(Step(f"measure.{attr}.{ident}.{aff}", "measure", attribution=attr,
                                    identity=ident, affiliation=aff))
        out.append(Step("publish", "publish"))
        return out

    def _pilone_pairs(self, attr: str, ident: str) -> bool:
        if attr != PILONE_ATTRIBUTION:
            reason = f"measure.{attr}.{ident}: it needs {PILONE_ATTRIBUTION} units"
        elif PILONE_RULE not in self.config["subsystem_rules"]:
            reason = f"measure.{attr}.{ident}: it needs the {PILONE_RULE} subsystem rule"
        else:
            return True
        logged = self._cache.setdefault("skips", set())
        if reason not in logged:
            logged.add(reason)
            log.warning("SKIP %s", reason)
        return False

    def _rules(self, identity: str | None) -> list[str]:
        if identity in PILONE_IDENTITIES:
            return [PILONE_RULE]
        return list(self.config["subsystem_rules"])

    def _marker_path(self, name: str) -> Path:
        return self.dir / "steps" / f"{name}.json"

    def _read_marker(self, name: str) -> dict | None:
        p = self._marker_path(name)
        return json.loads(p.read_text()) if p.is_file() else None

    def _outputs_ok(self, marker: dict) -> bool:
        for rel, known in marker["outputs"].items():
            p = self.dir / rel
            if not p.is_file() or digest(p, known)["sha256"] != known["sha256"]:
                return False
        return True

    def _valid_marker(self, name: str, inputs: dict | None) -> dict | None:
        m = self._read_marker(name)
        if inputs is None or not m or m["inputs_sha256"] != _sha_json(inputs):
            return None
        return m if self._outputs_ok(m) else None

    def _output_sha(self, name: str) -> str | None:
        m = self._read_marker(name)
        return m["output_sha256"] if m and self._outputs_ok(m) else None

    def _write_marker(self, name: str, inputs: dict, outputs: list[Path], **extra) -> dict:
        outs = {str(Path(p).relative_to(self.dir)): digest(p) for p in outputs}
        m = {"step": name, "inputs": inputs, "inputs_sha256": _sha_json(inputs), "outputs": outs,
             "output_sha256": _sha_json({k: v["sha256"] for k, v in outs.items()}),
             "finished": self.system.now().isoformat(), **extra}
        _write_atomic(self._marker_path(name), json.dumps(m, indent=1, sort_keys=True) + "\n")
        return m

    # -- inputs per step

    def inputs(self, step: Step) -> dict | None:
        if step.kind == "tokens":
            return {"tag": self.tag, "commit": self.commit, "name": self.name, "mask": tok.MASK}
        if step.kind == "blame":
            return {"commit": self.commit, "settings": self._blame_adapter(step.preset).settings()}
        if step.kind == "units" and step.attribution in HISTORY_ATTRIBUTIONS:
            src = self._history_sources(step.attribution)
            if not all(p.exists() for p in src.values()):
                return None
            return {"source": {k: _stat_digest(p) for k, p in src.items()}, "attribution": step.attribution}
        if step.kind == "units":
            up = "tokens" if step.attribution == TOKENS else f"blame.{step.preset}"
            sha = self._output_sha(up)
            return None if sha is None else {"source": sha, "attribution": step.attribution}
        if step.kind == "measure":
            sha = self._output_sha(f"units.{step.attribution}")
            if sha is None:
                return None
            return {"units": sha, "commit": self.commit, "release": self.tag,
                    "attribution": step.attribution, "rules": self._rules(step.identity),
                    "maintainers": self._maintainers_blob(), "identity": step.identity,
                    "affiliation": step.affiliation, "tie_break": self.config["tie_break"],
                    "key": self._key_check(), "orgdb": self._orgdb_digest(),
                    "identity_dataset": self._output_sha("tokens") if TOKENS in self.config["attributions"] else None}
        shas = {s.name: self._output_sha(s.name) for s in self.steps() if s.kind == "measure"}
        if None in shas.values():
            return None
        return {"measures": shas, "costs": sorted(p.name for p in (self.dir / "cost").glob("cost-*.parquet")),
                "tokens_ledger": self._ledger_digest()}

    def _maintainers_blob(self) -> str | None:
        try:
            return self._git("rev-parse", "--verify", f"{self.commit}:MAINTAINERS").strip()
        except subprocess.CalledProcessError:
            return None

    def _key_check(self) -> str:
        from kota.adapters.identity import _resolve, pseudonym

        return pseudonym(KEY_CHECK, _resolve(self.secret))

    def _orgdb_dir(self) -> Path:
        from kota import orgdb

        return Path(self.config.get("orgdb_cache") or orgdb.DEFAULT_CACHE)

    def _orgdb_digest(self) -> str:
        d = self._orgdb_dir()
        return _sha_json({n: _sha_file(d / n) for n in ("organizations.parquet", "organization_domains.parquet")})

    def _ledger_digest(self) -> str | None:
        p = self.dir / "tokens" / "ctp" / "metrics.tsv"
        return _sha_file(p) if p.is_file() else None

    # -- state of each step, read only

    def check(self, step: Step) -> State:
        if self._valid_marker(step.name, self.inputs(step)):
            return State("done")
        if step.kind == "tokens":
            return self._tokens_state()
        if step.kind == "blame":
            return self._blame_state(step)
        return State("todo")

    def _dataset(self) -> Path:
        return self.dir / "tokens" / "out" / self.name / f"{self.name}-dataset.parquet"

    def _tokens_state(self) -> State:
        run_dir = self.dir / "tokens"
        manifest = str((run_dir / "manifest.tsv").resolve())
        for job in active_jobs(self.work_root, self.system):
            if job["kind"] == "tokens" and job["manifest"] and str(Path(job["manifest"]).resolve()) == manifest:
                return State("running", f"pid {job['pid']}")
        if not (run_dir / "kota-tokens.json").is_file() or not (run_dir / "started-at").is_file():
            return State("todo")
        started = datetime.fromisoformat((run_dir / "started-at").read_text().strip())
        rows = [r for r in tok._rows(run_dir / "ctp" / "metrics.tsv")
                if r.get("project") == self.name and datetime.fromisoformat(r["iso_start"]) >= started]
        pipeline = [i for i, r in enumerate(rows) if r["phase"] == "pipeline"]
        if not pipeline:
            return State("failed", "no process and no pipeline row since the launch")
        last = pipeline[-1]
        if int(rows[last]["rc"]) != 0:
            return State("failed", f"pipeline rc {rows[last]['rc']}")
        validate = [r for r in rows[last + 1:] if r["phase"] == "validate"]
        if not validate or int(validate[-1]["rc"]) != 0:
            return State("failed", "validate " + (f"rc {validate[-1]['rc']}" if validate else "missing"))
        if not self._dataset().is_file():
            return State("failed", "no dataset")
        return State("finish", "finished run")

    def _blame_dir(self, preset: str) -> Path:
        return self.dir / "blame" / preset

    def _blame_state(self, step: Step) -> State:
        d = self._blame_dir(step.preset)
        job = d / "job.json"
        if not job.is_file():
            return State("todo")
        if json.loads(job.read_text())["inputs_sha256"] != _sha_json(self.inputs(step)):
            return State("todo", "stale attempt")
        for j in active_jobs(self.work_root, self.system):
            if j["kind"] == "blame" and j["tag"] == self.tag and j["preset"] == step.preset:
                return State("running", f"pid {j['pid']}")
        result = d / "result.json"
        if not result.is_file():
            return State("failed", "job ended with no result")
        res = json.loads(result.read_text())
        if res["rc"] != 0:
            return State("failed", res.get("error", f"rc {res['rc']}"))
        return State("finish", f"{res['files']} files")

    # -- actions

    def estimate_gb(self, step: Step) -> float:
        if step.kind == "tokens":
            return self._token_settings().expected_peak_gb()
        if step.kind == "blame":
            return round(tok.BLAME_GB_PER_JOB * self.config["blame"]["jobs"], 1)
        return round(tok.size_gb(self.config["memory_limit"]) + 1.0, 1)

    def finish(self, step: Step) -> None:
        if step.kind == "tokens":
            plan = json.loads((self.dir / "tokens" / "kota-tokens.json").read_text())
            self._write_marker("tokens", self.inputs(step), [self._dataset()],
                               recorded={k: plan[k] for k in ("ctp_commit", "cregit_commit", "seed", "settings")})
        else:
            d = self._blame_dir(step.preset)
            parts = sorted(d.glob("lines-*.parquet"))
            self._write_marker(step.name, self.inputs(step), parts,
                               result=json.loads((d / "result.json").read_text()))

    def execute(self, step: Step) -> State:
        return getattr(self, f"_run_{step.kind}")(step)

    def _token_settings(self) -> tok.TokenSettings:
        t = self.config["tokens"]
        return tok.TokenSettings(**{f.name: t[f.name] for f in dataclasses.fields(tok.TokenSettings) if f.name in t})

    def _seed(self) -> Path | None:
        seed = self.config["tokens"].get("seed")
        if seed != "auto":
            return Path(seed) if seed else None
        mine = releases.version(self.tag) or (0, 0, 0)
        done = []
        for marker in (self.work_root / "runs").glob("*/steps/tokens.json"):
            tag = marker.parents[1].name
            work = marker.parents[1] / "tokens" / "out" / self.name
            v = releases.version(tag)
            if tag != self.tag and v and work.is_dir():
                done.append((v, work))
        newer = sorted((v, w) for v, w in done if v > mine)
        older = sorted(((v, w) for v, w in done if v < mine), reverse=True)
        if newer or older:
            return (newer or older)[0][1]
        return Path(self.paper_work) if self.paper_work and Path(self.paper_work).is_dir() else None

    def _run_tokens(self, step: Step) -> State:
        plan = tok.prepare(self.tag, mirror=self.mirror, work_root=self.work_root,
                           ctp_repo=self.ctp_repo, cregit_dir=self.cregit_dir, seed=self._seed(),
                           settings=self._token_settings(), name=self.name, cstart=self.cstart,
                           release_only=self.release_only,
                           reflink=self.config["tokens"].get("reflink", "always"))
        (Path(plan.run_dir) / "started-at").write_text(
            self.system.now().strftime("%Y-%m-%dT%H:%M:%SZ") + "\n")
        self.system.launch_tokens(plan)
        return State("started", f"from step {plan.from_step}")

    def _blame_adapter(self, preset: str):
        from kota.adapters.attribution import preset as make

        over = {k: tuple(v) if isinstance(v, list) else v
                for k, v in self.config["blame"]["presets"].get(preset, {}).items()}
        return make(preset, **over)

    def _run_blame(self, step: Step) -> State:
        d = self._blame_dir(step.preset)
        if d.exists():
            d.rename(d.with_name(f"{d.name}.attempt-{time.time_ns()}"))
        d.mkdir(parents=True)
        cfg = self.config["blame"]
        job = {"tag": self.tag, "commit": self.commit, "repo": str(self.mirror),
               "preset": step.preset, "overrides": cfg["presets"].get(step.preset, {}),
               "jobs": cfg["jobs"], "memory_limit": cfg["memory_limit"],
               "out_dir": str(d), "cost_dir": str(self.dir / "cost"),
               "inputs_sha256": _sha_json(self.inputs(step))}
        _write_atomic(d / "job.json", json.dumps(job, indent=1) + "\n")
        pid = self.system.spawn([sys.executable, "-m", "kota.runner", "blame-job", str(d / "job.json")],
                                d / "job.log", self.kota_repo)
        _write_atomic(d / "job.pid", f"{pid}\n")
        return State("started", f"pid {pid}")

    def _units_path(self, attribution: str) -> Path:
        return self.dir / "units" / f"{attribution}.parquet"

    def _history_sources(self, attribution: str) -> dict[str, Path]:
        hist = self.work_root / "history" / self.tag
        if attribution == LINEAGE_ATTRIBUTION:
            return {"lineages": self.dir / "history-views" / "alltime" / "lineages" / "done.json",
                    "commits": hist / "commits.parquet"}
        return {"history": hist / "replay" / "history-moves.parquet", "commits": hist / "commits.parquet"}

    def _history_units(self, attribution: str, out: Path) -> None:
        from kota.sources import token_history as th
        from kota.stages.history_measures import CHUNKS

        src = self._history_sources(attribution)
        missing = [str(p) for p in src.values() if not p.exists()]
        if missing:
            raise RunnerError(f"{attribution} needs {', '.join(missing)} (kota.stages.history_measures)")
        mem = self.config["memory_limit"]
        if attribution == LINEAGE_ATTRIBUTION:
            th.write_lineage_units(src["lineages"].parent / "part-*.parquet", src["commits"], out, memory_limit=mem)
        elif attribution == COMMIT_ATTRIBUTION:
            th.write_commit_units(src["history"], src["commits"], out, memory_limit=mem, chunks=CHUNKS)

    def _run_units(self, step: Step) -> State:
        from kota.sources import ctp_dataset

        out = self._units_path(step.attribution)
        tmp = out.with_name(f".{out.name}.tmp")
        out.parent.mkdir(parents=True, exist_ok=True)
        mem = self.config["memory_limit"]
        with cost.measure(self.dir / "cost", self.tag, step.name, {"memory_limit": mem}, out_dir=out.parent):
            if step.attribution == TOKENS:
                ctp_dataset.write_units(self._dataset(), tmp, memory_limit=mem)
            elif step.attribution in HISTORY_ATTRIBUTIONS:
                self._history_units(step.attribution, tmp)
            else:
                glob = self._blame_dir(step.preset) / "lines-*.parquet"
                with duckdb.connect() as con:
                    con.execute(f"SET memory_limit={_lit(mem)}")
                    con.execute(f"""COPY (
                        SELECT path, "commit", author_name, author_email,
                               timezone('UTC', author_time) AS author_time, sum("count")::BIGINT AS "count"
                        FROM read_parquet({_lit(glob)}) GROUP BY ALL
                    ) TO {_lit(tmp)} (FORMAT parquet)""")
            os.replace(tmp, out)
        self._write_marker(step.name, self.inputs(step), [out])
        return State("done")

    def _subsystems(self) -> list:
        if "subsystems" not in self._cache:
            from kota.adapters.subsystem import make_subsystem_adapter

            text = self._git("show", f"{self.commit}:MAINTAINERS") if self._maintainers_blob() else ""
            files = self._git("ls-tree", "-r", "--name-only", self.commit).splitlines()
            self._cache["subsystems"] = [
                make_subsystem_adapter(r, text=text, files=files) if r.startswith("maintainers-")
                else make_subsystem_adapter(r) for r in self.config["subsystem_rules"]]
        return self._cache["subsystems"]

    def _subsystems_for(self, identity: str) -> list:
        rules = self._rules(identity)
        if rules != self.config["subsystem_rules"]:
            skipped = [r for r in self.config["subsystem_rules"] if r not in rules]
            log.warning("SKIP subsystem rules %s for %s: it pairs only with %s",
                        ", ".join(skipped), identity, ", ".join(rules))
        return [a for a in self._subsystems() if a.name in rules]

    def _measure_subsystems(self, step: Step) -> list:
        return self.history_subsystems(step.attribution, self._subsystems_for(step.identity))

    def history_subsystems(self, attribution: str, adapters: list) -> list:
        """The subsystem rules for a measure of the ``attribution`` units: ``adapters`` as they
        are, or for a history attribution each one wrapped in ``HistoryPathAdapter`` over the
        paths of the units that exist at the tag."""
        adapters = list(adapters)
        if attribution not in HISTORY_ATTRIBUTIONS:
            return adapters
        from kota.stages.history_measures import HistoryPathAdapter

        with duckdb.connect() as con:
            con.execute(f"SET memory_limit={_lit(self.config['memory_limit'])}")
            existing = [r[0] for r in con.execute(
                f"SELECT DISTINCT path FROM read_parquet({_lit(self._units_path(attribution))}) WHERE at_tag"
            ).fetchall()]
        return [HistoryPathAdapter(a, existing) for a in adapters]

    def _history_pairs(self) -> set[tuple[str, str]]:
        pairs: set[tuple[str, str]] = set()
        proc = subprocess.Popen(["git", "--git-dir", str(self.mirror), "log", "--no-mailmap",
                                 "--format=%an%x00%ae%x00%cn%x00%ce", self.commit],
                                stdout=subprocess.PIPE, text=True, errors="replace")
        for line in proc.stdout:
            an, ae, cn, ce = (line.rstrip("\n").split("\0") + ["", "", "", ""])[:4]
            pairs.add((an, ae))
            pairs.add((cn, ce))
        if proc.wait() != 0:
            raise RunnerError(f"git log of {self.tag} failed")
        return pairs

    def _identity(self, name: str):
        if name in PILONE_IDENTITIES:
            return self._pilone_identity(name)
        if name not in self._cache:
            from kota.adapters.identity import CregitUnify
            from kota.sources import ctp_dataset

            pairs = self._history_pairs()
            if TOKENS in self.config["attributions"] and self._dataset().is_file():
                pairs |= set(ctp_dataset.identity_pairs(self._dataset(), memory_limit=self.config["memory_limit"]))
            self._cache[name] = CregitUnify(pairs, secret=self.secret)
        return self._cache[name]

    def _pilone_identity(self, name: str):
        if name not in self._cache:
            from kota.adapters.identity import PiloneAlias2026, PiloneAlias2026Exact

            def rows():
                with duckdb.connect() as con:
                    con.execute(f"SET memory_limit={_lit(self.config['memory_limit'])}")
                    cur = con.execute(f"""SELECT path, coalesce(author_name, ''), coalesce(author_email, ''),
                                          "count" FROM read_parquet({_lit(self._units_path(PILONE_ATTRIBUTION))})""")
                    while batch := cur.fetchmany(100_000):
                        yield from batch

            make = PiloneAlias2026Exact if name == PILONE_EXACT else PiloneAlias2026
            self._cache[name] = make(rows(), secret=self.secret)
        return self._cache[name]

    def _affiliation(self, name: str):
        if name not in self._cache:
            from kota import orgdb
            from kota.adapters.affiliation import OrgDBAffiliation

            db = self._cache.setdefault("orgdb", orgdb.load(self._orgdb_dir()))
            self._cache[name] = OrgDBAffiliation(db, follow_parents=name.endswith("-parent"))
        return self._cache[name]

    def _measure_dir(self, step: Step) -> Path:
        return self.dir / "measure" / step.attribution / step.identity / step.affiliation

    def _run_measure(self, step: Step) -> State:
        from kota.stages.measure import measure

        out = self._measure_dir(step)
        settings = {"memory_limit": self.config["memory_limit"], "tie_break": self.config["tie_break"]}
        inputs = self.inputs(step)
        with cost.measure(self.dir / "cost", self.tag, step.name, settings, out_dir=out):
            paths = measure(self._units_path(step.attribution), release=self.tag,
                            attribution=step.attribution, subsystems=self._measure_subsystems(step),
                            identity=self._identity(step.identity),
                            affiliation=self._affiliation(step.affiliation), out_dir=out,
                            memory_limit=self.config["memory_limit"], tie_break=self.config["tie_break"])
        outputs = list(paths.values()) + ([out / "files.parquet"] if (out / "files.parquet").is_file() else [])
        if step.identity == PILONE_EXACT:
            outputs.append(_write_rows(out / "alias-differences.parquet", ALIAS_DIFF_COLUMNS,
                                       self._identity(PILONE_EXACT).differences))
        self._write_marker(step.name, inputs, outputs)
        return State("done")

    def kota_commit(self) -> str:
        try:
            head = subprocess.run(["git", "-C", str(self.kota_repo), "rev-parse", "HEAD"], check=True,
                                  capture_output=True, text=True).stdout.strip()
            dirty = subprocess.run(["git", "-C", str(self.kota_repo), "status", "--porcelain",
                                    "--untracked-files=no"], capture_output=True, text=True).stdout.strip()
        except (subprocess.CalledProcessError, FileNotFoundError):
            return "unknown"
        return head + ("-dirty" if dirty else "")

    def adapters(self) -> list[dict]:
        kota = f"kota {__version__}"
        out = []
        for attr in self.config["attributions"]:
            if attr == TOKENS:
                rec = (self._read_marker("tokens") or {}).get("recorded", {})
                out.append({"kind": "attribution", "name": TOKENS,
                            "version": f"ctp {rec.get('ctp_commit')} cregit {rec.get('cregit_commit')}",
                            "settings": rec.get("settings")})
            elif attr in HISTORY_ATTRIBUTIONS:
                out.append({"kind": "attribution", "name": attr, "version": kota,
                            "settings": {k: str(p) for k, p in self._history_sources(attr).items()}})
            else:
                preset = attr.removeprefix(BLAME_PREFIX)
                git = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip()
                out.append({"kind": "attribution", "name": attr, "version": f"{kota}; {git}",
                            "settings": self._blame_adapter(preset).settings()})
        out += [{"kind": "subsystem", "name": r, "version": kota} for r in self.config["subsystem_rules"]]
        out += [{"kind": "identity", "name": i, "version": kota} for i in self.config["identities"]]
        out += [{"kind": "affiliation", "name": a, "version": f"{kota}; orgdb sha256 {self._orgdb_digest()[:16]}"}
                for a in self.config["affiliations"]]
        return out

    def _run_publish(self, step: Step) -> State:
        inputs = self.inputs(step)
        tables = self.dir / "tables"
        tables.mkdir(parents=True, exist_ok=True)
        measures = [self._measure_dir(s) for s in self.steps() if s.kind == "measure"]
        outputs = []
        with duckdb.connect() as con:
            con.execute(f"SET memory_limit={_lit(self.config['memory_limit'])}")
            for table in ("holders", "metrics", "files"):
                parts = [str(m / f"{table}.parquet") for m in measures if (m / f"{table}.parquet").is_file()]
                if not parts:
                    continue
                out = tables / f"{table}.parquet"
                tmp = tables / f".{table}.parquet.tmp"
                con.execute(f"COPY (SELECT * FROM read_parquet([{', '.join(map(_lit, parts))}], "
                            f"union_by_name = true)) TO {_lit(tmp)} (FORMAT parquet)")
                os.replace(tmp, out)
                outputs.append(out)
        outputs += sections.publish(self, tables)
        rows = cost.read_cost(self.dir / "cost") if list((self.dir / "cost").glob("cost-*.parquet")) else []
        rows += tok.read_cost(self.dir / "tokens", self.tag, self.name)
        outputs.append(_write_rows(tables / "cost.parquet", COST_COLUMNS, rows))
        steps = {s.name: (self._read_marker(s.name) or {}).get("inputs_sha256")
                 for s in self.steps() if s.kind != "publish"}
        run = {"tag": self.tag, "hash": self.commit, "kota_version": __version__,
               "kota_commit": self.kota_commit(), "adapters": json.dumps(self.adapters(), sort_keys=True),
               "inputs": json.dumps({**steps, "publish": _sha_json(inputs)}, sort_keys=True),
               "config": json.dumps(self.config, sort_keys=True), "published": self.system.now()}
        outputs.append(_write_rows(tables / "run.parquet", RUN_COLUMNS, [run]))
        self._write_marker("publish", inputs, outputs)
        return State("done")

    # -- the loop

    def gate(self, step: Step) -> str | None:
        if step.long:
            jobs = active_jobs(self.work_root, self.system)
            if jobs:
                return "a long job is active: " + "; ".join(describe(j) for j in jobs)
        need, have = self.estimate_gb(step), self.system.mem_available_gb()
        if have < need:
            return f"MemAvailable {have:.1f} GB is below the {step.name} estimate {need:.1f} GB"
        return None

    def _index(self, step: str, status: str, detail: str = "") -> None:
        try:
            commit = self.commit
        except tok.TokenStageError:
            commit = None
        update_index(self.work_root, self.tag, hash=commit, step=step, status=status,
                     detail=detail, now=self.system.now())

    def _failed(self, step: Step, detail: str) -> Result:
        _write_atomic(self.dir / "steps" / f"{step.name}.failed.json",
                      json.dumps({"step": step.name, "detail": detail,
                                  "at": self.system.now().isoformat()}) + "\n")
        self._index(step.name, "failed", detail)
        return Result(self.tag, "failed", step.name, detail)

    def dry_run(self) -> Result:
        plan = []
        first: tuple[Step, State] | None = None
        for step in self.steps():
            try:
                st = self.check(step)
            except Exception as exc:
                st = State("failed", f"{type(exc).__name__}: {exc}")
            plan.append((step.name, st.status, st.detail))
            if first is None and st.status not in ("done", "finish"):
                first = (step, st)
        if first is None:
            return Result(self.tag, "complete", "publish", plan=plan)
        step, st = first
        if st.status == "running":
            return Result(self.tag, "running", step.name, st.detail, plan)
        reason = self.gate(step)
        action = f"would wait: {reason}" if reason else ("would start" if step.long else "would run")
        return Result(self.tag, st.status, step.name, action, plan)

    def run(self, retry: bool = True) -> Result:
        """Advance the release as far as it goes now. ``retry`` relaunches a failed long step."""
        try:
            self.commit
        except tok.TokenStageError as exc:
            return self._failed(Step("tokens", "tokens"), str(exc))
        for step in self.steps():
            try:
                st = self.check(step)
                if st.status == "done":
                    continue
                if st.status == "finish":
                    self.finish(step)
                    continue
                if st.status == "running":
                    self._index(step.name, "running", st.detail)
                    return Result(self.tag, "running", step.name, st.detail)
                if st.status == "failed" and not retry:
                    return self._failed(step, st.detail)
                reason = self.gate(step)
                if reason:
                    self._index(step.name, "waiting", reason)
                    return Result(self.tag, "waiting", step.name, reason)
                st = self.execute(step)
            except Exception as exc:
                return self._failed(step, f"{type(exc).__name__}: {exc}")
            if st.status == "started":
                self._index(step.name, "started", st.detail)
                return Result(self.tag, "started", step.name, st.detail)
        self._index("publish", "complete")
        return Result(self.tag, "complete", "publish")


# ---------------------------------------------------------------- queue

def queue(work_root: Path, tags: list[releases.Release]) -> list[tuple[releases.Release, dict | None]]:
    """The releases with no complete run, newest first, with their index row if any."""
    index = {r["tag"]: r for r in read_index(work_root)}
    return [(r, index.get(r.tag)) for r in tags if (index.get(r.tag) or {}).get("status") != "complete"]


def start_next(work_root: Path, tags: list[releases.Release], make_runner, system: System) -> tuple[int, str]:
    """Advance the first release that is not complete and not failed. 0 = advanced or done,
    3 = not started (a long job is active, or memory is short), 1 = the release failed."""
    todo = [(r, row) for r, row in queue(work_root, tags) if (row or {}).get("status") != "failed"]
    if not todo:
        return 0, "nothing to run: every release is complete or failed"
    rel = todo[0][0]
    jobs = active_jobs(work_root, system)
    if jobs:
        return 3, f"{rel.tag}: not started, a long job is active: " + "; ".join(describe(j) for j in jobs)
    result = make_runner(rel.tag).run(retry=False)
    code = {"failed": 1, "waiting": 3, "running": 3}.get(result.status, 0)
    return code, f"{rel.tag}: {result.status} at {result.step}" + (f" ({result.detail})" if result.detail else "")


# ---------------------------------------------------------------- detached blame job

def blame_job(job_path: Path) -> int:
    from kota.adapters.attribution import preset as make
    from kota.stages.blame import run_blame

    job = json.loads(Path(job_path).read_text())
    out = Path(job["out_dir"])
    over = {k: tuple(v) if isinstance(v, list) else v for k, v in job["overrides"].items()}
    adapter = make(job["preset"], **over)
    settings = {**adapter.settings(), "jobs": job["jobs"], "memory_limit": job["memory_limit"]}
    try:
        with cost.measure(Path(job["cost_dir"]), job["tag"], f"lines.{job['preset']}", settings, out_dir=out):
            res = run_blame(adapter, Path(job["repo"]), job["commit"], out, jobs=job["jobs"],
                            memory_limit=job["memory_limit"])
        result = {"rc": 0, "files": res.files, "lines": res.lines, "rows": res.rows,
                  "fallbacks": len(res.fallbacks)}
    except Exception as exc:
        result = {"rc": 1, "error": f"{type(exc).__name__}: {exc}"}
    result["finished"] = _utcnow().isoformat()
    _write_atomic(out / "result.json", json.dumps(result) + "\n")
    return result["rc"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kota.runner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("blame-job").add_argument("job", type=Path)
    args = ap.parse_args(argv)
    return blame_job(args.job)


if __name__ == "__main__":
    sys.exit(main())

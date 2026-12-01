"""Attribution adapter ``git-blame-lines``: one unit per line of ``git blame --line-porcelain``.

Presets:

- ``c100``: ``-C100``, as the ICSME page and the cregit fork (``formatBlame.pl``) run it. Every
  regular file. Raw identities (no ``.mailmap``), so the identity adapter decides, as for tokens.
- ``plain``: Pilone & Meirelles (``repo_mining/path_to_blame.sh``): no ``-w``, ``-M`` or ``-C``;
  their file filter (``get_blame_info.sh:11``); git's ``.mailmap`` on, as in their numbers.
  Their pipeline loses two files at v6.18 that KOTA keeps (90,605 files against their 90,603):
  ``tools/testing/selftests/devices/probe/boards/Dell Inc.,XPS 13 9300.yaml``, whose spaces
  break their unquoted shell (``path_to_blame.sh``), and
  ``tools/testing/selftests/tc-testing/action-ebpf``, one line with no final newline, which
  ``wc -l`` counts as 0, so their code skips it. KOTA lists paths with ``ls-tree -z`` and counts
  the blamed lines, so both files keep their lines.
"""

from __future__ import annotations

import dataclasses
import functools
import logging
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

from kota.adapters.base import Unit

log = logging.getLogger("kota.blame")

PILONE_EXCLUDE = re.compile(r"\.git|(\.(jpe?g|png|gif|wav|mp3|bmp|webp|ico|pdf|svg|xtb))")
REGULAR_MODES = frozenset({b"100644", b"100755"})
_HEADER = re.compile(rb"([0-9a-f]{40}|[0-9a-f]{64}) \d+ \d+")


def pilone_keeps(path: str) -> bool:
    """``find . -type f | grep -vE '<PILONE_EXCLUDE>'``: unanchored, on the ``./`` path."""
    return PILONE_EXCLUDE.search("./" + path) is None


FILTERS = {"all": lambda path: True, "pilone-2026": pilone_keeps}


class BlameError(RuntimeError):
    pass


@functools.lru_cache(maxsize=None)
def git_dir(repo: str) -> str:
    done = subprocess.run(
        ["git", "-C", repo, "rev-parse", "--absolute-git-dir"], capture_output=True, check=True
    )
    return done.stdout.decode().strip()


def list_files(repo: Path, rev: str) -> list[str]:
    """Regular files (modes 100644, 100755) at ``rev``: what ``find -type f`` sees in a checkout."""
    done = subprocess.run(
        ["git", "--git-dir", git_dir(str(repo)), "ls-tree", "-r", "-z", "--full-tree", rev],
        capture_output=True, check=True,
    )
    paths = []
    for entry in done.stdout.split(b"\0"):
        if not entry:
            continue
        meta, _, path = entry.partition(b"\t")
        if meta.split(b" ", 1)[0] in REGULAR_MODES:
            paths.append(path.decode("utf-8", "surrogateescape"))
    return sorted(paths)


def fold(path: str, porcelain: Iterable[bytes]) -> Iterator[Unit]:
    """Fold consecutive ``--line-porcelain`` lines of one commit into one Unit."""
    header: dict[bytes, bytes] = {}
    run: list = []
    for raw in porcelain:
        if raw.startswith(b"\t"):
            commit = header[b"commit"].decode()
            if run and run[0] == commit:
                run[-1] += 1
                continue
            if run:
                yield _unit(path, run)
            run = [commit, header, 1]
            continue
        line = raw.rstrip(b"\n")
        match = _HEADER.match(line)
        if match:
            header = {b"commit": match.group(1)}
        else:
            key, _, value = line.partition(b" ")
            header[key] = value
    if run:
        yield _unit(path, run)


def _unit(path: str, run: list) -> Unit:
    commit, header, count = run
    return Unit(
        path=path,
        commit=commit,
        author_name=header.get(b"author", b"").decode("utf-8", "replace"),
        author_email=header.get(b"author-mail", b"").decode("utf-8", "replace").strip("<>"),
        author_time=datetime.fromtimestamp(int(header.get(b"author-time", b"0")), tz=timezone.utc),
        count=count,
    )


@dataclass(frozen=True)
class GitBlameLines:
    preset: str = "c100"
    options: tuple[str, ...] = ("-C100",)
    mailmap: bool = False
    file_filter: str = "all"
    time_limit: float = 3600
    fallback_options: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return f"git-blame-lines-{self.preset}"

    def settings(self) -> dict:
        return {"adapter": self.name, **{k: list(v) if isinstance(v, tuple) else v
                                         for k, v in dataclasses.asdict(self).items()}}

    def files(self, repo: Path, rev: str) -> list[str]:
        keep = FILTERS[self.file_filter]
        return [path for path in list_files(repo, rev) if keep(path)]

    def blame(self, repo: Path, rev: str, path: str) -> tuple[list[Unit], str | None]:
        """Units of one file, and the fallback reason (None when ``options`` ran to the end)."""
        if tuple(self.options) == tuple(self.fallback_options):
            return self._run(repo, rev, path, self.options, 0, primary=False), None
        started = time.monotonic()
        try:
            return self._run(repo, rev, path, self.options, self.time_limit, primary=True), None
        except _TimedOut:
            reason = f"after {time.monotonic() - started:.0f} s of {' '.join(self.options)}"
        except _Exit128:
            reason = f"after git exit 128 of {' '.join(self.options)}"
        return self._run(repo, rev, path, self.fallback_options, 0, primary=False), reason

    def units(self, repo: Path, rev: str) -> Iterator[Unit]:
        for path in self.files(repo, rev):
            units, fallback = self.blame(repo, rev, path)
            if fallback:
                log.warning("PLAIN-BLAME %s %s", path, fallback)
            yield from units

    def _command(self, gitdir: str, rev: str, path: str, options: Iterable[str]) -> list[str]:
        return [
            "git", "--git-dir", gitdir, "-c", "core.bare=true", "-c", "mailmap.file=",
            "-c", f"mailmap.blob={rev + ':.mailmap' if self.mailmap else ''}",
            "blame", "--line-porcelain", *options, rev, "--", path,
        ]

    def _run(
        self, repo: Path, rev: str, path: str, options: Iterable[str], limit: float, primary: bool
    ) -> list[Unit]:
        gitdir = git_dir(str(repo))
        with tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(
                self._command(gitdir, rev, path, options), cwd=gitdir,
                stdout=subprocess.PIPE, stderr=err,
            )
            fired = threading.Event()

            def stop() -> None:
                fired.set()
                proc.kill()

            timer = threading.Timer(limit, stop) if limit else None
            if timer:
                timer.start()
            try:
                units = list(fold(path, proc.stdout))
            finally:
                if timer:
                    timer.cancel()
                proc.stdout.close()
                status = proc.wait()
            if fired.is_set():
                raise _TimedOut()
            if status == 128 and primary:
                raise _Exit128()
            if status != 0:
                err.seek(0)
                message = err.read().decode("utf-8", "replace").strip()
                raise BlameError(f"git blame of {path} at {rev} failed with status {status}: {message}")
        return units


class _TimedOut(Exception):
    pass


class _Exit128(Exception):
    pass


PRESETS = {
    "c100": GitBlameLines(),
    "plain": GitBlameLines(preset="plain", options=(), mailmap=True, file_filter="pilone-2026"),
}


def preset(name: str, **overrides) -> GitBlameLines:
    return dataclasses.replace(PRESETS[name], **overrides)

"""Release tags of the kernel: every ``vX.Y`` from v3.0 on and the 2.6 era's ``v2.6.N``.

``-rc`` tags, the peeled ``^{}`` entries (their commit is kept as the tag's commit) and any
other tag are dropped. Newest first, down to ``v2.6.12``, the first tag of the git history.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

UPSTREAM_URL = "https://github.com/torvalds/linux"
OLDEST = (2, 6, 12)
_RELEASE = re.compile(r"^v(?:(?P<major>[3-9]|[1-9]\d+)\.(?P<minor>\d+)|2\.6\.(?P<patch>\d+))$")


@dataclass(frozen=True)
class Release:
    tag: str
    commit: str


def version(tag: str) -> tuple[int, int, int] | None:
    m = _RELEASE.match(tag)
    if not m:
        return None
    if m["patch"] is not None:
        return (2, 6, int(m["patch"]))
    return (int(m["major"]), int(m["minor"]), 0)


def is_release(tag: str) -> bool:
    v = version(tag)
    return v is not None and v >= OLDEST


def parse_ls_remote(text: str) -> list[Release]:
    direct: dict[str, str] = {}
    peeled: dict[str, str] = {}
    for line in text.splitlines():
        sha, _, ref = line.strip().partition("\t")
        if not ref.startswith("refs/tags/"):
            continue
        name = ref[len("refs/tags/"):]
        if name.endswith("^{}"):
            peeled[name[:-3]] = sha
        else:
            direct[name] = sha
    tags = [t for t in direct if is_release(t)]
    tags.sort(key=version, reverse=True)
    return [Release(t, peeled.get(t, direct[t])) for t in tags]


def list_releases(source: str = UPSTREAM_URL) -> list[Release]:
    """``git ls-remote --tags`` of a URL or a local repository. Read only."""
    out = subprocess.run(["git", "ls-remote", "--tags", str(source)], check=True,
                         capture_output=True, text=True).stdout
    return parse_ls_remote(out)

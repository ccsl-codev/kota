"""The four adapter kinds. Each adapter has a ``name``; the name goes into every output row."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator, Protocol

UNKNOWN = "unknown"
INDEPENDENT = "independent"
FREE_PROVIDER = "free-provider"
PRE_GIT_IMPORT = "pre-git-import"
NON_FIRMS = frozenset({UNKNOWN, INDEPENDENT, FREE_PROVIDER, PRE_GIT_IMPORT})


@dataclass(frozen=True)
class Unit:
    """A run of attributed units (tokens or lines) in one file, last changed by one commit."""

    path: str
    commit: str
    author_name: str
    author_email: str
    author_time: datetime
    count: int


class SubsystemAdapter(Protocol):
    name: str

    def subsystems(self, path: str) -> list[str]:
        """Return every subsystem of a file path (relative to the repository root)."""
        ...


class IdentityAdapter(Protocol):
    name: str

    def person(self, author_name: str, author_email: str) -> str:
        """Return a stable person id. Never a display name."""
        ...


class AffiliationAdapter(Protocol):
    name: str

    def organization(self, author_email: str, when: datetime | None = None) -> str:
        """Return an organization id, or one of the pseudo ids in NON_FIRMS."""
        ...


class AttributionAdapter(Protocol):
    name: str

    def units(self, repo: Path, rev: str) -> Iterator[Unit]:
        """Yield the attributed units of every file of ``repo`` at ``rev``."""
        ...

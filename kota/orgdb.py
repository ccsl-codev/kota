"""The organization database v4.9 (Zenodo record 23744045, doi:10.5281/zenodo.23744045).

``fetch`` downloads the files KOTA needs into a cache folder and checks each one against
``SHA256SUMS``. ``load`` reads the two Parquet tables with DuckDB.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen

import duckdb

RECORD_URL = "https://zenodo.org/api/records/23744045"
FILES = ("organizations.parquet", "organization_domains.parquet", "README.md", "SHA256SUMS")
SHA256SUMS_SHA256 = "abb601f315e192ad20276f3d46abd25acc3ca46cd928d8ae582ef0d12b9d84bf"
DEFAULT_CACHE = Path(__file__).resolve().parents[1] / "cache" / "orgdb-4.9"
USER_AGENT = "kota/0.1 (research data fetch)"

Opener = Callable[[str], bytes]


class ChecksumError(RuntimeError):
    pass


def _http_get(url: str) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=120) as response:
        return response.read()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _parse_sums(text: str) -> dict[str, str]:
    sums = {}
    for line in text.splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            sums[name.lstrip("*")] = digest.lower()
    return sums


def _problems(cache_dir: Path, sums_sha256: str) -> list[str]:
    sums_path = cache_dir / "SHA256SUMS"
    if not sums_path.is_file() or _sha256(sums_path) != sums_sha256:
        return list(FILES)
    sums = _parse_sums(sums_path.read_text())
    return [
        name for name in FILES
        if name != "SHA256SUMS"
        and (not (cache_dir / name).is_file() or _sha256(cache_dir / name) != sums.get(name))
    ]


def _write_atomic(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)


def fetch(
    cache_dir: Path = DEFAULT_CACHE,
    opener: Opener = _http_get,
    record_url: str = RECORD_URL,
    sums_sha256: str = SHA256SUMS_SHA256,
) -> Path:
    """Download the record files into ``cache_dir``, or do nothing when they are present and valid."""
    cache_dir = Path(cache_dir)
    missing = _problems(cache_dir, sums_sha256)
    if not missing:
        return cache_dir
    cache_dir.mkdir(parents=True, exist_ok=True)
    record = json.loads(opener(record_url))
    links = {f["key"]: f["links"]["self"] for f in record["files"]}
    sums_data = opener(links["SHA256SUMS"])
    if hashlib.sha256(sums_data).hexdigest() != sums_sha256:
        raise ChecksumError("SHA256SUMS does not match the pinned checksum")
    sums = _parse_sums(sums_data.decode())
    for name in missing:
        if name == "SHA256SUMS":
            continue
        data = opener(links[name])
        if hashlib.sha256(data).hexdigest() != sums.get(name):
            raise ChecksumError(f"{name} does not match SHA256SUMS")
        _write_atomic(cache_dir / name, data)
    _write_atomic(cache_dir / "SHA256SUMS", sums_data)
    return cache_dir


@dataclass(frozen=True)
class OrgDB:
    domains: dict[str, str]
    parents: dict[str, str]


def load(cache_dir: Path = DEFAULT_CACHE) -> OrgDB:
    cache_dir = Path(cache_dir)
    con = duckdb.connect()
    domains = con.execute(
        "SELECT domain, organization_id FROM read_parquet(?)",
        [str(cache_dir / "organization_domains.parquet")],
    ).fetchall()
    parents = con.execute(
        "SELECT organization_id, parent_company_id FROM read_parquet(?) "
        "WHERE parent_company_id IS NOT NULL",
        [str(cache_dir / "organizations.parquet")],
    ).fetchall()
    con.close()
    return OrgDB(domains=dict(domains), parents=dict(parents))

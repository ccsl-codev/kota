import hashlib
import json
from pathlib import Path

import duckdb
import pytest

from kota import orgdb
from kota.adapters.affiliation import OrgDBAffiliation
from kota.adapters.base import FREE_PROVIDER, INDEPENDENT, UNKNOWN

FIXTURES = Path(__file__).parent / "fixtures" / "orgdb"


@pytest.fixture
def cache(tmp_path):
    for table in ("organizations", "organization_domains"):
        duckdb.sql(
            f"COPY (SELECT * FROM read_csv('{FIXTURES / table}.csv', all_varchar=true)) "
            f"TO '{tmp_path / table}.parquet' (FORMAT parquet)"
        )
    return tmp_path


@pytest.fixture
def flat(cache):
    return OrgDBAffiliation(orgdb.load(cache))


@pytest.fixture
def top(cache):
    return OrgDBAffiliation(orgdb.load(cache), follow_parents=True)


def test_names(flat, top):
    assert flat.name == "orgdb-4.9"
    assert top.name == "orgdb-4.9-parent"


@pytest.mark.parametrize(
    "email, expected",
    [
        ("dev@example-corp.test", "example-corp"),
        ("  dev@EXAMPLE-CORP.TEST ", "example-corp"),
        ("dev@eu.example-corp.test", "example-corp"),
        ("dev@build1.eu.example-corp.test", "example-corp"),
        ("dev@lab.example-uni.test", "example-uni-lab"),
        ("dev@host.lab.example-uni.test", "example-uni-lab"),
        ("dev@student.example-uni.test", "example-uni"),
        ("dev@alumni.example-uni.test", FREE_PROVIDER),
        ("dev@freemail.test", FREE_PROVIDER),
        ("dev@notexample-corp.test", INDEPENDENT),
        ("dev@unlisted.test", INDEPENDENT),
        ("dev@localhost", UNKNOWN),
        ("dev@", UNKNOWN),
        ("no-at-sign", UNKNOWN),
        ("", UNKNOWN),
        ("dev@0b1c2d3e-0000-4000-8000-00000000000a", UNKNOWN),
        ("dev@0b1c2d3e-0000-4000-8000-00000000000a.svn.test", UNKNOWN),
    ],
)
def test_domain_rules(flat, email, expected):
    assert flat.organization(email) == expected


def test_when_is_ignored(flat):
    from datetime import datetime

    assert flat.organization("dev@example-corp.test", datetime(2001, 1, 1)) == "example-corp"


@pytest.mark.parametrize(
    "email, expected",
    [
        ("dev@example-labs.test", "example-holding"),
        ("dev@example-corp.test", "example-holding"),
        ("dev@lab.example-uni.test", "example-uni"),
        ("dev@freemail.test", FREE_PROVIDER),
        ("dev@unlisted.test", INDEPENDENT),
        ("dev@localhost", UNKNOWN),
        ("dev@cycle-a.test", "cycle-b"),
    ],
)
def test_parent_rules(top, email, expected):
    assert top.organization(email) == expected


def _fake_record(files: dict[str, bytes]):
    sums = "".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in files.items()).encode()
    files = {**files, "SHA256SUMS": sums}
    urls = {f"https://record.test/{n}": d for n, d in files.items()}
    record = {"files": [{"key": n, "links": {"self": f"https://record.test/{n}"}} for n in files]}
    calls = []

    def opener(url):
        calls.append(url)
        return json.dumps(record).encode() if url == "https://record.test/api" else urls[url]

    return opener, calls, hashlib.sha256(sums).hexdigest()


FAKE_FILES = {
    "organizations.parquet": b"orgs",
    "organization_domains.parquet": b"domains",
    "README.md": b"readme",
}


def test_fetch_downloads_verifies_and_skips(tmp_path):
    opener, calls, sums_sha = _fake_record(FAKE_FILES)
    out = orgdb.fetch(tmp_path / "c", opener, "https://record.test/api", sums_sha)
    assert {p.name for p in out.iterdir()} == set(orgdb.FILES)
    assert (out / "README.md").read_bytes() == b"readme"
    calls.clear()
    orgdb.fetch(tmp_path / "c", opener, "https://record.test/api", sums_sha)
    assert calls == []


def test_fetch_redownloads_a_corrupt_file(tmp_path):
    opener, calls, sums_sha = _fake_record(FAKE_FILES)
    orgdb.fetch(tmp_path, opener, "https://record.test/api", sums_sha)
    (tmp_path / "README.md").write_bytes(b"changed")
    calls.clear()
    orgdb.fetch(tmp_path, opener, "https://record.test/api", sums_sha)
    assert (tmp_path / "README.md").read_bytes() == b"readme"
    assert "https://record.test/organizations.parquet" not in calls


def test_fetch_rejects_a_bad_download(tmp_path):
    opener, _, sums_sha = _fake_record(FAKE_FILES)

    def corrupt(url):
        data = opener(url)
        return b"tampered" if url.endswith("README.md") else data

    with pytest.raises(orgdb.ChecksumError):
        orgdb.fetch(tmp_path, corrupt, "https://record.test/api", sums_sha)
    assert not (tmp_path / "README.md").exists()


def test_fetch_rejects_unpinned_sums(tmp_path):
    opener, _, _ = _fake_record(FAKE_FILES)
    with pytest.raises(orgdb.ChecksumError):
        orgdb.fetch(tmp_path, opener, "https://record.test/api", "0" * 64)


@pytest.mark.skipif(
    not (orgdb.DEFAULT_CACHE / "SHA256SUMS").is_file(), reason="real orgdb cache not present"
)
def test_real_cache_counts():
    orgdb.fetch(opener=lambda url: pytest.fail("the valid cache must not be downloaded again"))
    con = duckdb.connect()
    c = orgdb.DEFAULT_CACHE
    orgs = con.execute("SELECT count(*) FROM read_parquet(?)", [str(c / "organizations.parquet")]).fetchone()[0]
    domains, free = con.execute(
        "SELECT count(*), count(*) FILTER (organization_id = 'free-provider') FROM read_parquet(?)",
        [str(c / "organization_domains.parquet")],
    ).fetchone()
    parents = len(orgdb.load(c).parents)
    print(f"organizations={orgs} domains={domains} free_provider_domains={free} with_parent={parents}")
    assert orgs > 0 and domains > 0

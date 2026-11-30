import subprocess

import pytest

from kota import releases

LS_REMOTE = "\n".join([
    "a1\trefs/tags/v2.6.11",
    "a2\trefs/tags/v2.6.11-tree",
    "a3\trefs/tags/v2.6.12",
    "a3c\trefs/tags/v2.6.12^{}",
    "a4\trefs/tags/v2.6.12-rc2",
    "a5\trefs/tags/v2.6.39",
    "a5c\trefs/tags/v2.6.39^{}",
    "a6\trefs/tags/v2.6.39.4",
    "b1\trefs/tags/v3.0",
    "b1c\trefs/tags/v3.0^{}",
    "b2\trefs/tags/v3.10",
    "b3\trefs/tags/v3.9",
    "c1\trefs/tags/v7.3-rc1",
    "c2\trefs/tags/v7.3",
    "c2c\trefs/tags/v7.3^{}",
    "c3\trefs/tags/v10.0",
    "d1\trefs/tags/next-20261130",
    "d2\trefs/heads/master",
    "d3\trefs/tags/v7.3.1",
    "d4\trefs/tags/v2.6",
    "",
])


def test_parse_keeps_releases_newest_first():
    tags = releases.parse_ls_remote(LS_REMOTE)
    assert [r.tag for r in tags] == ["v10.0", "v7.3", "v3.10", "v3.9", "v3.0", "v2.6.39", "v2.6.12"]


def test_parse_takes_the_peeled_commit_of_annotated_tags():
    tags = {r.tag: r.commit for r in releases.parse_ls_remote(LS_REMOTE)}
    assert tags["v7.3"] == "c2c" and tags["v2.6.12"] == "a3c" and tags["v3.10"] == "b2"


@pytest.mark.parametrize("tag,ok", [
    ("v2.6.12", True), ("v2.6.11", False), ("v2.6.39", True), ("v3.0", True), ("v10.1", True),
    ("v7.3-rc1", False), ("v7.3.1", False), ("v2.6", False), ("v1.0", False), ("7.3", False),
])
def test_is_release(tag, ok):
    assert releases.is_release(tag) is ok


def test_version_orders_the_2_6_era_below_v3():
    assert releases.version("v2.6.39") < releases.version("v3.0") < releases.version("v3.10")


def test_list_releases_from_a_local_repo(tmp_path):
    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("-c", "user.name=A", "-c", "user.email=a@example.test", "commit", "-q", "--allow-empty", "-m", "c")
    for tag in ("v7.2", "v7.3-rc1"):
        git("tag", tag)
    git("-c", "user.name=A", "-c", "user.email=a@example.test", "tag", "-a", "-m", "r", "v7.3")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, check=True,
                          capture_output=True, text=True).stdout.strip()
    assert releases.list_releases(str(tmp_path)) == [releases.Release("v7.3", head),
                                                     releases.Release("v7.2", head)]

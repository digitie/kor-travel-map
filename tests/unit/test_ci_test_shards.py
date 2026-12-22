"""``scripts/ci_test_shards.py`` — 조각이 돌지 않을 파일을 pytest에 넘기는 규칙."""

from __future__ import annotations

import shlex

import pytest

from scripts.ci_test_shards import ignored_files, pytest_addopts

pytestmark = pytest.mark.unit


def test_shards_ignore_exactly_the_files_of_the_other_shards() -> None:
    files = ["t/b.py", "t/b.py", "t/a.py", "t/c.py"]
    first = ignored_files(files, ["t/b.py"])
    second = ignored_files(files, ["t/a.py", "t/c.py"])
    assert first == ["t/a.py", "t/c.py"]
    assert second == ["t/b.py"]
    assert not set(first) & set(second)
    assert set(first) | set(second) == set(files)


@pytest.mark.parametrize("mine", [[], ["t/z.py"]])
def test_an_empty_or_unknown_shard_is_refused(mine: list[str]) -> None:
    with pytest.raises(ValueError, match="조각"):
        ignored_files(["t/a.py"], mine)


def test_addopts_survive_the_shell_style_split_pytest_uses() -> None:
    value = pytest_addopts(["t/a b.py", "t/c.py"])
    assert "\n" not in value
    assert shlex.split(value) == ["-p", "shard_tests", "--ignore=t/a b.py", "--ignore=t/c.py"]

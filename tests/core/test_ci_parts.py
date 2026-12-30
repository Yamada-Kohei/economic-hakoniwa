"""CI が試験を組に分けて回すとき、どのファイルもちょうど 1 つの組に入ること（tools/ci/）。"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tomllib

from tests.conftest import REPO

spec = importlib.util.spec_from_file_location("test_part", REPO / "tools" / "ci" / "test_part.py")
parts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parts)


def all_files() -> list[str]:
    """道具とは別に数えた、tests/ の下の試験のファイル。"""
    found = (p for p in (REPO / "tests").rglob("*.py") if re.fullmatch(r"test_.*|.*_test", p.stem))
    return sorted(p.relative_to(REPO).as_posix() for p in found)


def test_pytest_still_looks_for_the_same_files() -> None:
    # 道具もこの試験も、pytest が tests/ の下の、ふつうの名前のファイルを試験とみなす事が前提
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    options = tomllib.loads(text)["tool"]["pytest"]["ini_options"]
    assert options["testpaths"] == ["tests"] and "python_files" not in options


def test_every_test_file_runs_in_exactly_one_part() -> None:
    files = all_files()
    assert len(files) > 300
    for count in (1, 2, 3, 6):
        groups = parts.split(parts.test_files(), count)
        assert sorted(f for group in groups for f in group) == files
        weights = [sum(parts.SLOW.get(f, parts.OTHERS) for f in group) for group in groups]
        assert max(weights) - min(weights) <= max(parts.SLOW.values())  # 長さもそろう


def test_the_workflow_runs_every_part() -> None:
    text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    listed = re.search(r"for part in ((?:\d+/\d+ ?)+); do", text).group(1).split()
    count = int(listed[0].split("/")[1])
    assert listed == [f"{n}/{count}" for n in range(1, count + 1)]


def test_the_tool_prints_one_part() -> None:
    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-X", "utf8", "tools/ci/test_part.py", *args],
            cwd=REPO,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    # 画面の側だけを変えた時の分け方（ci.yml の SCOPE）。どの組も空にならない
    printed = [run(f"{n}/6", "tests/server", "tests/core/test_dates.py") for n in range(1, 7)]
    assert all(p.returncode == 0 and p.stdout.split() for p in printed)
    names = [line for p in printed for line in p.stdout.split()]
    server = [f for f in all_files() if f.startswith("tests/server/")]
    assert sorted(names) == sorted([*server, "tests/core/test_dates.py"])
    empty = ["2/2", "tests/core/test_dates.py"]  # 1 つしかないファイルを 2 組に分けた 2 つ目
    for wrong in (["7/6"], ["0/6"], ["2"], ["1/6", "tests/nothing_here"], empty):
        failed = run(*wrong)
        assert failed.returncode != 0 and not failed.stdout


def test_a_slow_file_that_went_away_is_ignored() -> None:
    files = [f for f in parts.test_files() if f != "tests/core/test_gate.py"]
    assert sorted(f for group in parts.split(files, 3) for f in group) == files

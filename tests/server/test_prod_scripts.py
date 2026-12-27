"""公開サーバーの台本（tools/deploy/prod/bin/hakoniwa-run-turn）: ターンの失敗を知らせる回数。

2026-12-26 に、直るまで 1 分ごとに失敗を知らせ続けて送り先の 1 日の上限（250 通）を使い切り、
直した版が入った知らせも、ほかの知らせも届かなくなった。初めの 1 回と、その後は 6 時間に 1 回だけ
知らせ、直ったら 1 回知らせる。
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import sys
import time
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.utils import timezone

from server.world.models import World

BIN = Path(__file__).resolve().parents[2] / "tools/deploy/prod/bin"
FAILED = "Traceback (most recent call last):\n  File ...\nIndexError: list index out of range"
ADVANCED = "ターン 355 に進めました（26.04 秒）"
NOT_YET = "次の更新は 2026-12-26 11:50:02+00:00 です"
RUNNING = "更新中です（2026-12-26 07:50:02+00:00 から）"


class Machine:
    """台本を動かす場所。manage.py と curl を偽物にして、送った知らせ（題, 本文）を読む。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.sent_log = root / "sent"
        self.sent_log.touch()
        (root / "app").mkdir()
        self._script("venv/bin/python", f'cat "{root}/out"; exit "$(cat "{root}/rc")"')
        self._script("fake/curl", f'printf "%s\\0" "$@" >>"{self.sent_log}"')
        self.stamp = root / "run/turn-failed"
        self.stamp.parent.mkdir()

    def _script(self, name: str, body: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def run_turn(self, out: str, rc: int = 0) -> subprocess.CompletedProcess[str]:
        (self.root / "out").write_text(out + "\n", encoding="utf-8")
        (self.root / "rc").write_text(str(rc), encoding="utf-8")
        env = {
            **os.environ,
            "PATH": f"{self.root}/fake:{os.environ['PATH']}",
            "HAKONIWA_LIB": str(BIN),
            "HAKONIWA_ROOT": str(self.root),
            "HAKONIWA_LOCK": str(self.root / "run/turn.lock"),
            "NTFY_URL": "http://127.0.0.1:9/test",
        }
        done = subprocess.run(
            ["bash", str(BIN / "hakoniwa-run-turn")],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        assert done.returncode == (1 if rc else 0), done.stderr
        return done

    def sent(self) -> list[tuple[str, str]]:
        text = self.sent_log.read_text(encoding="utf-8")
        titles = re.findall(r"Title: =\?UTF-8\?B\?(.*?)\?=", text)
        bodies = re.findall(r"\0-d\0(.*?)\0", text, re.S)
        decoded = [base64.b64decode(t).decode("utf-8") for t in titles]
        return list(zip(decoded, bodies, strict=True))


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    if sys.platform == "win32" or shutil.which("flock") is None:
        pytest.skip("台本は Linux の bash と flock で動く")
    return Machine(tmp_path)


def test_the_same_turn_failure_is_told_once_in_six_hours(machine: Machine):
    for _ in range(3):
        done = machine.run_turn(FAILED, rc=1)
        assert FAILED in done.stdout  # 全文は毎回 journal に残す
    ((title, body),) = machine.sent()
    assert title == "ターン更新に失敗"
    assert body.startswith("IndexError: list index out of range")  # スマホで読める短さにする
    assert "Traceback" not in body
    old = time.time() - 361 * 60
    os.utime(machine.stamp, (old, old))
    machine.run_turn(FAILED, rc=1)
    machine.run_turn(FAILED, rc=1)
    assert [t for t, _ in machine.sent()] == ["ターン更新に失敗"] * 2


@pytest.mark.parametrize("out", [ADVANCED, NOT_YET])
def test_the_recovery_is_told_once_and_the_next_failure_at_once(machine: Machine, out: str):
    machine.run_turn(FAILED, rc=1)
    machine.run_turn(out)
    machine.run_turn(out)
    assert machine.sent()[1:] == [("ターンの更新が直りました", out)]
    machine.run_turn(FAILED, rc=1)  # 直った後の新しい失敗は、6 時間を待たずに知らせる
    assert [t for t, _ in machine.sent()][2:] == ["ターン更新に失敗"]


def test_a_leftover_running_mark_is_not_a_recovery(machine: Machine):
    """更新の途中で落ちると、次の回は「更新中です」で終わる。直ったとみなすと、落ちるたびに知らせる。"""
    machine.run_turn("", rc=137)
    machine.run_turn(RUNNING)
    machine.run_turn("", rc=137)
    ((title, body),) = machine.sent()
    assert title == "ターン更新に失敗"
    assert "137" in body  # 出力がなくても、わけの手がかりを残す


@pytest.mark.parametrize("out", [ADVANCED, NOT_YET, RUNNING])
def test_nothing_is_told_without_a_failure(machine: Machine, out: str):
    machine.run_turn(out)
    assert machine.sent() == []


def _run_turn_says(*args: str) -> str:
    out = StringIO()
    call_command("run_turn", *args, stdout=out)
    return out.getvalue().strip()


def test_the_script_looks_for_the_real_words_of_run_turn(world: World):
    """台本は、直ったかを run_turn が出す文で見る。文を直して台本を直し忘れると、直った知らせが
    黙って出なくなるので、実際の文を台本の決まりに当てる。"""
    text = (BIN / "hakoniwa-run-turn").read_text(encoding="utf-8")
    (recovered,) = re.findall(r"grep -qE '([^']+)' <<<", text)
    (advanced,) = re.findall(r"grep -q '([^']+)' <<<", text)

    done = _run_turn_says("--force")
    not_yet = _run_turn_says()
    World.objects.update(paused=True)
    paused = _run_turn_says()
    World.objects.update(paused=False, updating_since=timezone.now())
    running = _run_turn_says()

    said = [done, not_yet, paused, running]
    assert len(set(said)) == 4, said  # 4 つの場面を、どれも本当に通っている
    assert [bool(re.search(recovered, s)) for s in said] == [True, True, False, False], said
    assert [bool(re.search(advanced, s)) for s in said] == [True, False, False, False], said

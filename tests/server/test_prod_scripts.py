"""公開サーバーの台本（tools/deploy/prod/bin）: ターンの失敗を知らせる回数と、つまずいた所を外して
進めたとき（GT-54）の扱い。

2026-12-26 に、直るまで 1 分ごとに失敗を知らせ続けて送り先の 1 日の上限（250 通）を使い切り、
直した版が入った知らせも、ほかの知らせも届かなくなった。初めの 1 回と、その後は 6 時間に 1 回だけ
知らせ、直ったら 1 回知らせる。つまずいた所を外して進めたとき（終わりの番号 3）は、失敗とは数えず、
毎回知らせる。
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

from server.game import get_game
from server.world.models import World

DEPLOY = Path(__file__).resolve().parents[2] / "tools/deploy"
BIN = DEPLOY / "prod/bin"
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
        said = f'echo "$@" >"{root}/asked"; cat "{root}/out"; exit "$(cat "{root}/rc")"'
        self._script("venv/bin/python", said)
        self._script("fake/curl", f'printf "%s\\0" "$@" >>"{self.sent_log}"')
        self.stamp = root / "run/turn-failed"
        self.stamp.parent.mkdir()

    def _script(self, name: str, body: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def run_turn(
        self, out: str, rc: int = 0, version: str = "aaaa"
    ) -> subprocess.CompletedProcess[str]:
        self._says(out, rc)
        done = self._run("hakoniwa-run-turn", HAKONIWA_VERSION=version)
        assert done.returncode == (0 if rc in (0, 3) else 1), done.stderr
        return done

    def check_restore(self, out: str, rc: int) -> subprocess.CompletedProcess[str]:
        """毎月の戻し試験。DB に触る命令は、何もしないで成功する偽物にする。"""
        self._says(out, rc)
        turn = f'cat "{self.root}/out"; exit "$(cat "{self.root}/rc")"'
        self._script(
            "fake/runuser", f'case "$*" in *run_turn*) {turn} ;; *) cat >/dev/null ;; esac'
        )
        dump = self.root / "hakoniwa-20261226.dump"
        dump.write_text("写し", encoding="utf-8")
        return self._run(
            "hakoniwa-restore-check", "--file", str(dump), DATABASE_URL="postgres:///x"
        )

    def _says(self, out: str, rc: int) -> None:
        (self.root / "out").write_text(out + "\n", encoding="utf-8")
        (self.root / "rc").write_text(str(rc), encoding="utf-8")

    def _run(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(BIN / script), *args],
            env={
                **os.environ,
                "PATH": f"{self.root}/fake:{os.environ['PATH']}",
                "HAKONIWA_LIB": str(BIN),
                "HAKONIWA_ROOT": str(self.root),
                "HAKONIWA_LOCK": str(self.root / "run/turn.lock"),
                "NTFY_URL": "http://127.0.0.1:9/test",
                **env,
            },
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def asked(self) -> str:
        """manage.py に渡した引数。"""
        return (self.root / "asked").read_text(encoding="utf-8").strip()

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


RELIEVED = (
    "ターン 356 に進めました（61.20 秒）\n"
    "ターン 356 を、つまずいた所を外して進めました（同じ所で 2 か月続き）。"
    "ひと月休んだ国: 島（4）。計算 2 回"
)


def test_a_turn_that_left_something_out_is_told_every_time(machine: Machine):
    """遊ぶ人にはふつうに進んだように見えるので、直すまで毎回知らせる。失敗の知らせとは別に数える。"""
    machine.run_turn(FAILED, rc=1)
    for _ in range(2):
        done = machine.run_turn(RELIEVED, rc=3)
        assert RELIEVED in done.stdout
    first, *told = machine.sent()
    assert first[0] == "ターン更新に失敗" and len(told) == 2
    for title, body in told:
        assert title == "ターン 356 を、つまずいた所を外して進めました（同じ所で 2 か月続き）"
        assert body.startswith("ひと月休んだ国: 島（4）。計算 2 回\n")
    machine.run_turn(ADVANCED)  # もう進んでいるので、「直りました」は出さない
    assert len(machine.sent()) == 3
    machine.run_turn(FAILED, rc=1)  # 新しい失敗は、6 時間を待たずに知らせる
    assert machine.sent()[-1][0] == "ターン更新に失敗"


def test_a_stray_line_is_not_taken_for_what_was_left_out(machine: Machine):
    """標準エラーの行が前や後ろに混ざっても、題と本文は、外した所を書いた行から取る。"""
    logged = "[ERROR] ターン 356 を、つまずいた所を外して進めました。記録に書いた行"
    machine.run_turn(f"{logged}\n{RELIEVED}\nResourceWarning: 閉じていない。", rc=3)
    ((title, body),) = machine.sent()
    assert title == "ターン 356 を、つまずいた所を外して進めました（同じ所で 2 か月続き）"
    assert body.startswith("ひと月休んだ国: 島（4）。計算 2 回\n")


def test_after_giving_up_it_computes_only_once_for_an_hour(machine: Machine):
    """計算し直しても通らなければ、毎分 9 回ずつ計算しないように、1 時間は守りを切って呼ぶ。"""

    def asks(**kwargs) -> str:
        machine.run_turn("", rc=4, **kwargs)
        return machine.asked()

    full, once = "manage.py run_turn", "manage.py run_turn --no-relief"
    stamp = machine.root / "run/relief-gave-up"
    assert [asks(), asks(), asks()] == [full, once, once]
    old = time.time() - 61 * 60
    os.utime(stamp, (old, old))
    assert [asks(), asks()] == [full, once]
    assert asks(version="bbbb") == full  # 新しい版が入ったら、すぐ全部の手を試す
    assert asks(version="bbbb") == once
    for out, rc in ((RELIEVED, 3), (ADVANCED, 0)):
        machine.run_turn(out, rc=rc, version="bbbb")
        assert not stamp.exists()
        assert [asks(version="bbbb"), asks(version="bbbb")] == [full, once]
    assert [t for t, _ in machine.sent()].count("ターン更新に失敗") == 3


def test_an_ordinary_failure_does_not_turn_the_guard_off(machine: Machine):
    """DB につながらないなどの失敗では、守りを切らない。"""
    machine.run_turn(FAILED, rc=1)
    machine.run_turn(FAILED, rc=1)
    assert machine.asked() == "manage.py run_turn"


@pytest.mark.parametrize("path", ["prod/bin/hakoniwa-deploy", "autodeploy.sh"])
def test_a_trial_does_not_pass_when_something_was_left_out(path: str):
    """写しの試しは、終わりの番号が 0 のときだけ合格にする（つまずく版を本番に出さない。GT-56）。"""
    text = (DEPLOY / path).read_text(encoding="utf-8")
    calls = re.findall(r"manage\.py run_turn --force(.*)", text)
    assert calls and set(calls) == {" || exit 1"}, calls


@pytest.mark.parametrize(
    "rc, title",
    [
        (0, "写しから戻せることを確かめました"),
        (3, "写しから戻せることを確かめました"),
        (1, "写しから戻せませんでした"),
    ],
)
def test_a_backup_that_opens_and_runs_a_turn_is_good(machine: Machine, rc: int, title: str):
    """毎月の戻し試験が見るのは、写しが開けて 1 ターン回せるか。つまずいた所を外して進めても、
    「写しから戻せませんでした」とは知らせない。"""
    assert machine.check_restore(ADVANCED, rc=rc).returncode == (1 if rc == 1 else 0)
    assert [t for t, _ in machine.sent()] == [title]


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


def test_the_script_splits_the_real_line_into_title_and_body(
    machine: Machine, world: World, monkeypatch
):
    """run_turn が外した所を書く行の、初めの文を題に、残りを本文にする。"""
    sick = world.islands.order_by("id").first()
    market = get_game().registry.stages["market"]
    run = market.run_island

    def trip(island, ctx):
        if island.id == sick.id:
            raise IndexError("list index out of range")
        run(island, ctx)

    monkeypatch.setattr(market, "run_island", trip)
    out = StringIO()
    with pytest.raises(SystemExit) as e:
        call_command("run_turn", "--force", stdout=out)
    machine.run_turn(out.getvalue(), rc=e.value.code)
    ((title, body),) = machine.sent()
    assert title == "ターン 1 を、つまずいた所を外して進めました"
    assert body.startswith(f"ひと月休んだ国: {sick.name}（{sick.id}）。つまずき: 段 market、")

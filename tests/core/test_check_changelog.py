"""「更新履歴:」の行の禁止語チェック（tools/spec/check_changelog.py）を確かめる。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_changelog", REPO / "tools" / "spec" / "check_changelog.py"
)
check_changelog = importlib.util.module_from_spec(_spec)
sys.modules["check_changelog"] = check_changelog
_spec.loader.exec_module(check_changelog)


def test_player_facing_line_passes():
    message = "海運の品薄を直す\n\n更新履歴: 船の品薄が解消されやすくなりました。\n"
    assert check_changelog.problems_in_message(message) == []


def test_no_changelog_line_passes():
    message = "中の直しだけ\n\n本文に理由を書く。\n"
    assert check_changelog.problems_in_message(message) == []


def test_note_about_not_adding_is_caught():
    # 2026-11-26 の事故: 書かない理由のメモがそのまま本番に出た形
    message = "試験だけを足す\n\n更新履歴: 試験のみの追加のため足さない。\n"
    words = {word for _, word in check_changelog.problems_in_message(message)}
    assert "足さない" in words
    assert "試験" in words


def test_inner_words_are_caught():
    for word in ("足しません", "PR", "コミット", "テスト"):
        message = f"直し\n\n更新履歴: {word} の都合で直しました。\n"
        words = {w for _, w in check_changelog.problems_in_message(message)}
        assert word in words, word


def test_forbidden_word_outside_changelog_line_is_ignored():
    # 禁止語の対象は「更新履歴:」の行だけ。本文の説明は落とさない。
    message = "試験を足す\n\nこの PR では試験だけを足す。コミットの文の説明。\n"
    assert check_changelog.problems_in_message(message) == []


def test_fullwidth_colon_line_is_checked():
    message = "直し\n\n更新履歴：テストの都合で直しました。\n"
    assert check_changelog.problems_in_message(message)


def test_buying_more_for_the_reserve_is_a_player_facing_word():
    """「買い足さない」は遊ぶ人に向けた言葉（国の倉庫の備蓄の説明）なので通す。「足さない」だけは落とす。"""
    ok = "直し\n\n更新履歴: 家計が買えない間は、国の倉庫が備蓄を買い足さないようにしました。\n"
    assert check_changelog.problems_in_message(ok) == []
    note = "直し\n\n更新履歴: 買い足さない形にしたが、説明は足さない。\n"
    assert {word for _, word in check_changelog.problems_in_message(note)} == {"足さない"}


def test_a_line_longer_than_the_notice_holds_is_caught():
    """本番のお知らせは 200 字で切って写すので、それより長い文は落とす（2026-12-07 に、205 字の文が
    途中で切れる形で写るところだった）。切れて写った形が top.yaml の update_fixes にあれば通す。"""
    ok = "直し\n\n更新履歴: " + "あ" * 200 + "\n"
    assert check_changelog.problems_in_message(ok) == []
    long = "直し\n\n更新履歴: " + "あ" * 199 + "いう\n"
    [(line, why)] = check_changelog.problems_in_message(long)
    assert "201 字" in why and line.startswith("更新履歴:")
    fixes = "update_fixes:\n  - text: " + "あ" * 199 + "い\n    to: 短くした文\n"
    assert check_changelog.problems_in_message(long, fixes) == []


def test_a_line_that_says_nothing_is_caught():
    """「更新履歴: なし（〜）」と書くと、「なし（〜）」というお知らせが本番に出る（2026-12-30、
    #1006 の行）。書かないときは行そのものを書かない。もう入った行は、top.yaml の update_fixes に
    同じ文があれば通す。"""
    for text in ("なし", "なし（既定は切のまま。説明の文だけ）"):
        for mark in ("更新履歴: ", "更新履歴："):
            message = f"切のまま直す\n\n{mark}{text}\n"
            assert [w for _, w in check_changelog.problems_in_message(message)] == ["なし"]
    fixes = "update_fixes:\n  - text: なし（既定は切のまま。説明の文だけ）\n    hide: true\n"
    known = "切のまま直す\n\n更新履歴: なし（既定は切のまま。説明の文だけ）\n"
    assert check_changelog.problems_in_message(known, fixes) == []
    assert check_changelog.problems_in_message("直す\n\n更新履歴: なし\n", fixes)
    # 文の中の「なし」は、遊ぶ人に向けた普通の言葉なので通す
    ok = "直し\n\n更新履歴: 持ち主なしの国の港にも、荷を下ろせるようにしました。\n"
    assert check_changelog.problems_in_message(ok) == []


def test_the_lines_that_say_nothing_are_hidden_in_top_yaml():
    """もう main に入った「なし」の行は、本番のお知らせに出ないよう top.yaml で隠してある。"""
    fixes = (REPO / "server" / "web" / "top.yaml").read_text(encoding="utf-8")
    for text in ("なし（試験だけ）", "なし（既定は切のまま。説明の文だけ）"):
        assert f"  - text: {text}\n    hide: true\n" in fixes

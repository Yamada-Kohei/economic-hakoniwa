"""コミットの「更新履歴:」の行に、遊ぶ人向けでない言葉が混ざっていないか調べる道具。

本番の「更新のお知らせ」には、コミットの「更新履歴:」の行がそのまま写ります。
そのため、書かない理由のメモ（「〜のため足さない」）や、PR・コミット・試験といった
内側の言葉がその行に入っていると、そのまま遊ぶ人に出てしまいます（2026-11-26 に実際に起きた）。
この道具は、指定した範囲のコミット（マージは除く）の「更新履歴:」の行を集め、
禁止語が入っているか、「なし」で始まるか、文が 200 字（お知らせに写す上限）を超えて
いたら、並べて終わりの値 1 を返します。

    python tools/spec/check_changelog.py origin/main..HEAD   # 範囲を渡す
    python tools/spec/check_changelog.py                      # 既定は origin/main..HEAD

決まり（CONTRIBUTING.md の「PR」）:
- 「更新履歴:」の行は、遊ぶ人に見える変更のときだけ書く。書かないときは行そのものを書かない。
- 既定は切の切り替えには書かず、入にするコミットで書く。
- 文は遊ぶ人の言葉で。PR・コミット・試験・関数の名前を入れない。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# 「更新履歴:」の行に入っていたら落とす言葉。
# 「足さない／足しません」は、書かない理由のメモがそのまま写る事故を防ぐためのもの。
FORBIDDEN = ("足さない", "足しません", "PR", "コミット", "試験", "テスト")

PREFIXES = ("更新履歴:", "更新履歴：")

# 書かないときは行そのものを書かない。「更新履歴: なし（〜）」と書くと、「なし（〜）」という
# お知らせが出る（「なし（試験だけ）」が一度出て、2026-12-30 にもう一度書いてしまった）
NOTHING = "なし"

# 「更新履歴:」の後ろの文の長さの上限。本番の「更新のお知らせ」はこの字数で切って写す
# （server/web/models.py の SiteUpdate.text）。長い文は途中で切れて出る（2026-12-07 に実際に起きた）
MAX_LENGTH = 200

# 禁止語を含むが、遊ぶ人に向けた普通の言葉（「買い足さない」は国の倉庫の備蓄の説明。11-30 W-318）
ALLOWED = ("買い足さない", "買い足しません")


def changelog_lines(message: str) -> list[str]:
    """コミットの文から「更新履歴:」の行（行全体）を取り出す。"""
    lines = []
    for raw in message.splitlines():
        line = raw.strip()
        if line.startswith(PREFIXES):
            lines.append(line)
    return lines


def problems_in_message(message: str, fixes: str = "") -> list[tuple[str, str]]:
    """（問題の行, 入っていた禁止語か長さ）の組の一覧。問題がなければ空。

    fixes は server/web/top.yaml の中身。長すぎる文でも、切れて写った形（先頭の MAX_LENGTH 字）が
    そこの update_fixes に書いてあれば（短くした文に直してあれば）通す。「なし」で始まる文も、
    その文がそのまま update_fixes に書いてあれば（隠してあれば）通す。"""
    found = []
    fixed = {row.strip().removeprefix("- text: ") for row in fixes.splitlines()}
    for line in changelog_lines(message):
        checked = line
        for ok in ALLOWED:
            checked = checked.replace(ok, "")
        for word in FORBIDDEN:
            if word in checked:
                found.append((line, word))
        text = next(line[len(p) :].strip() for p in PREFIXES if line.startswith(p))
        if text.startswith(NOTHING) and text not in fixed:
            found.append((line, NOTHING))
        if len(text) > MAX_LENGTH and text[:MAX_LENGTH] not in fixes:
            found.append((line, f"{len(text)} 字（上限 {MAX_LENGTH} 字）"))
    return found


def commit_messages(rev_range: str) -> list[tuple[str, str]]:
    """範囲のコミット（マージ除く）の（短いハッシュ, 文）の組を新しい順に返す。"""
    out = subprocess.run(
        ["git", "log", "--no-merges", "--format=%h%x00%B%x1e", rev_range],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    commits = []
    for record in out.split("\x1e"):
        record = record.strip("\n")
        if not record.strip():
            continue
        short, _, message = record.partition("\x00")
        commits.append((short.strip(), message))
    return commits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "rev_range",
        nargs="?",
        default="origin/main..HEAD",
        help="調べるコミットの範囲（既定: origin/main..HEAD）",
    )
    args = parser.parse_args(argv)

    bad = 0
    fixes_file = Path(__file__).resolve().parents[2] / "server" / "web" / "top.yaml"
    fixes = fixes_file.read_text(encoding="utf-8") if fixes_file.exists() else ""
    for short, message in commit_messages(args.rev_range):
        for line, word in problems_in_message(message, fixes):
            print(f"{short}: 「{word}」に当たります: {line}")
            bad += 1
    if bad:
        print(
            f"「更新履歴:」の行に、禁止語か「なし」か長すぎる文が {bad} 件あります。"
            "遊ぶ人の言葉に直すか、書かない場合は行そのものを消してください"
            f"（理由のメモは「更新履歴」の語を使わずに本文へ）。文は {MAX_LENGTH} 字までです"
            "（もう入ったコミットの行は、server/web/top.yaml の update_fixes で、長い文は"
            "短い文に直し、「なし」の行は隠します）。",
            file=sys.stderr,
        )
        return 1
    print("「更新履歴:」の行に、禁止語も「なし」も長すぎる文もありません。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

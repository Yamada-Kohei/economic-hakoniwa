"""game.yaml の「既定が切」の切り替えを拾い、docs/plan/default-off-switches.md と突き合わせる。

切り替えが増えると、どれをいつ測って入にするかが見えにくくなります（台帳 P1）。この道具は
game.yaml の中の `false`（真偽の値の切）を全部拾い、一覧の表 A に無いものがあれば終わりの値 1 で
知らせます。試験 tests/core/test_default_off_switches.py も同じ判定を使います。

    python tools/spec/default_off_switches.py list    # 拾った切り替えを、一覧に足せる行の形で並べる
    python tools/spec/default_off_switches.py check   # 一覧とのずれを並べる（あれば終わりの値 1）

拾う物（決まり）:
- game.yaml の中の真偽の値のうち、値が切（false・off・no）の物。`trade.offtake.enabled` のように
  入れ子の下にある物も、点でつないだ名前（`trade.offtake.enabled`）で拾う。
- 「0 で切」になる数の切り替え（表 B）は、真偽の値でないので拾えない。表 B の名前が game.yaml に
  あって値が 0 のままかだけを確かめる（値が 0 でなくなったら、入にしたので表から外す）。

一覧に足す手順（切り替えを足す PR で）:
1. game.yaml に `名前: false` を足す。
2. docs/plan/default-off-switches.md の表 A に 1 行足す（名前・何をするか・W・測りの結果）。
   「入る予定」の節に書いてあった物は、その行を表 A へ移す。
3. 既定を入にしたら、表 A の行を「入にした物」の節へ移す（名前は残す。経緯の記録になる）。
4. 採らないと決めてプログラムから消したら、表 A の行を「消した物」の節へ移す。試し直して表 A へ
   戻すときは、「消した物」の行を消す（両方にあると知らせる）。
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
GAME_YAML = REPO / "game.yaml"
REGISTRY = REPO / "docs" / "plan" / "default-off-switches.md"

BOOL_TAG = "tag:yaml.org,2002:bool"
OFF_WORDS = {"false", "off", "no", "n"}

# 一覧の節の見出し（docs/plan/default-off-switches.md の「## 」の行の頭）
SECTION_A = "## 表 A"
SECTION_B = "## 表 B"
SECTION_PENDING = "## 入る予定"
SECTION_ON = "## 入にした物"
SECTION_REMOVED = "## 消した物"


@dataclass(frozen=True)
class Switch:
    key: str  # 点でつないだ名前（例 trade.offtake.enabled）
    line: int  # game.yaml の行（1 から）


def find_default_off(text: str) -> list[Switch]:
    """game.yaml の本文から、値が切（false など）の真偽の値を、書いてある順に拾う。"""
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    found: list[Switch] = []

    def walk(node: yaml.Node, path: list[str]) -> None:
        if isinstance(node, yaml.MappingNode):
            for key_node, value_node in node.value:
                walk(value_node, [*path, str(key_node.value)])
        elif isinstance(node, yaml.SequenceNode):
            for index, item in enumerate(node.value):
                walk(item, [*path, f"[{index}]"])
        elif isinstance(node, yaml.ScalarNode):
            if node.tag == BOOL_TAG and str(node.value).lower() in OFF_WORDS:
                found.append(Switch(".".join(path).replace(".[", "["), node.start_mark.line + 1))

    if root is not None:
        walk(root, [])
    return found


def lookup(text: str, dotted: str):
    """game.yaml の本文から、点でつないだ名前の値を引く。無ければ KeyError。"""
    value = yaml.safe_load(text)
    for part in dotted.split("."):
        value = value[part]
    return value


def section(text: str, heading: str) -> str:
    """一覧の本文から、見出し（`## 表 A` で始まる行）の節の中身を返す。節が無ければ空。"""
    match = re.search(rf"^{re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return match.group(1) if match else ""


def registry_keys(text: str, heading: str) -> list[str]:
    """節の表の、1 列目の `名前` を上から順に返す。"""
    return re.findall(r"^\| `([A-Za-z0-9_.\[\]]+)`", section(text, heading), re.M)


def problems(game_text: str, registry_text: str) -> list[str]:
    """game.yaml と一覧のずれ。無ければ空。"""
    found = {s.key: s for s in find_default_off(game_text)}
    table_a = registry_keys(registry_text, SECTION_A)
    table_b = registry_keys(registry_text, SECTION_B)
    pending = registry_keys(registry_text, SECTION_PENDING)
    switched_on = registry_keys(registry_text, SECTION_ON)
    removed = registry_keys(registry_text, SECTION_REMOVED)
    out: list[str] = []

    for key, switch in found.items():
        if key in table_a:
            continue
        if key in pending:
            out.append(
                f"`{key}`（game.yaml {switch.line} 行）が入りました。"
                "一覧の「入る予定」の行を表 A へ移してください"
            )
        else:
            out.append(
                f"`{key}`（game.yaml {switch.line} 行）は既定が切ですが、一覧の表 A にありません。"
                "名前・何をするか・W・測りの結果を 1 行足してください"
            )
    for key in table_a:
        if key not in found:
            out.append(
                f"表 A の `{key}` は、game.yaml で既定が切ではなくなりました（入にした・消した）。"
                "「入にした物」か「消した物」の節へ移してください"
            )
    for heading, keys in (
        (SECTION_A, table_a),
        (SECTION_B, table_b),
        (SECTION_PENDING, pending),
        (SECTION_ON, switched_on),
        (SECTION_REMOVED, removed),
    ):
        duplicated = sorted({k for k in keys if keys.count(k) > 1})
        if duplicated:
            out.append(f"{heading.removeprefix('## ')} に同じ名前が 2 行あります: {duplicated}")
    for key in table_a:
        if key in switched_on or key in pending:
            out.append(
                f"`{key}` が表 A と「入にした物」「入る予定」の両方にあります。1 か所にしてください"
            )
    for heading, keys in ((SECTION_A, table_a), (SECTION_B, table_b)):
        for key in keys:
            if key in removed:
                table = heading.removeprefix("## ")
                out.append(
                    f"`{key}` が{table}と「消した物」の両方にあります。"
                    "試し直して戻したなら、「消した物」の行を消してください"
                )
    for key in table_b:
        try:
            value = lookup(game_text, key)
        except (KeyError, TypeError):
            out.append(
                f"表 B の `{key}` が game.yaml にありません。"
                "消したなら「消した物」の節へ移してください"
            )
            continue
        if value != 0 or isinstance(value, bool):
            out.append(
                f"表 B の `{key}` は game.yaml で {value!r} です（0 で切の物の表）。"
                "入にしたなら「入にした物」の節へ移してください"
            )
    return out


def render_rows(game_text: str, registry_text: str) -> list[str]:
    """表 A に無い切り替えを、足せる行の形（名前だけ埋めたもの）で返す。"""
    known = set(registry_keys(registry_text, SECTION_A))
    return [
        f"| `{s.key}` | （何をするか） | （W） | （測りの結果。無ければ「不明」） |"
        for s in find_default_off(game_text)
        if s.key not in known
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["list", "check"])
    parser.add_argument("--game-yaml", type=Path, default=GAME_YAML)
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    args = parser.parse_args(argv)
    game_text = args.game_yaml.read_text(encoding="utf-8")
    registry_text = args.registry.read_text(encoding="utf-8")

    if args.command == "list":
        print("game.yaml で既定が切の切り替え（行）:")
        for s in find_default_off(game_text):
            print(f"  {s.key}（{s.line} 行）")
        rows = render_rows(game_text, registry_text)
        if rows:
            print("\n一覧の表 A に無い物（足す行の形）:")
            print("\n".join(rows))
        return 0

    found = problems(game_text, registry_text)
    if found:
        print("既定が切の切り替えの一覧（docs/plan/default-off-switches.md）とずれています:")
        for line in found:
            print(f"- {line}")
        return 1
    print(f"そろっています（表 A {len(registry_keys(registry_text, SECTION_A))} 件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())

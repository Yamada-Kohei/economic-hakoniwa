"""NPC ユーザー（遊ぶ人のいない国）の頭（2026-12-05、会議「NPC ユーザーの国の動きを土台から
設計する」）。

測りの「標準の計画」（hakoniwa_core/autoplan.py）とは別の物です。標準の計画は測りの物差しとして
そのまま凍らせ（変えると関門と full の基準が全部動く）、ゲームの中の NPC ユーザーはここを通して
動かします。標準の計画の計算だけの部品（場所選び・送電線・作る量と使う量の流れ など）は、ここから
下請けに使ってよいが、標準の計画からここを呼ぶことはしません（逆向きの依存はしない）。

会議で決めた土台（設計書は docs/design/ に後で書く。まとめは Claude Doc「NPC ユーザーの国の動き
土台の設計」）:
- 命令は遊ぶ人と同じ列（Order）に入れ、同じ確かめを通す。ここは世界の状態を書き換えない。
- 見る情報も遊ぶ人と同じだけにする（政府の目。今は世界の状態をそのまま渡す。口だけ先に作る）。
- 決める間隔を分ける: 年の方針（財政の枠が先）→ 3 か月ごとの見直し → 毎月の実行。飢饉・停電・
  賃金の未払い・暴動・宣戦は毎月見て、年を待たずに動く（calendar）。
- 分野ごとの係（ministry）が命令の候補と理由を出し、まとめ役が選ぶ。
- 性格は国の姿（地理・体制・利害集団・記憶）から毎年計算する重み。くじでは配らない。
- 覚え（方針・計画・記憶）は島の ext[MEMORY_KEY] に小さく持ち、置き場（Steam・サーバー・測り）が
  保存する。同じ種なら同じ命令になる（乱数は turn.rng.make_rng(種, ターン, "npc", 島) だけ）。

今の骨組みでは、性格「標準」が中で標準の計画（plan_turn・plan_trade・plan_war）を呼ぶだけで、
出る命令は標準の計画と同じです。性格「steam」（Steam の一人用）は、電気と燃料の見通しの係
（power.py）を標準の計画の前に置きます。申し込みへの返事などの係も、この上に足します。
"""

from __future__ import annotations

from hakoniwa_core.npc.calendar import Calendar
from hakoniwa_core.npc.mind import (
    MEMORY_KEY,
    MEMORY_VERSION,
    IslandPlan,
    Ministry,
    Proposal,
    plan_world,
)
from hakoniwa_core.npc.personas import PERSONAS, STANDARD, STEAM, Persona

__all__ = [
    "MEMORY_KEY",
    "MEMORY_VERSION",
    "PERSONAS",
    "STANDARD",
    "STEAM",
    "Calendar",
    "IslandPlan",
    "Ministry",
    "Persona",
    "Proposal",
    "plan_world",
]

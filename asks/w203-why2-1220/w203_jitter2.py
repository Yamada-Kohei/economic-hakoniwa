"""W-203 の揺らしの回しの 2 回目（w203-jitter2-1219）。

2026-12-19 の会議の結論（掲示板 #9237）の 1: 入と切を 8 本ずつにするため、入に 0.199・0.201・0.202 と
新しい 4 つの値（0.1985・0.1995・0.2005・0.2015）、切に同じ新しい 4 つの値を足す（10 組 × 11 本 = 110 本）。
読み込んだゲームの設定の値段の動きやすさ `market.price_speed` だけを書き換え（game.yaml の値は 0.2）、
w203_dig.py（12-19 の記録だけの回し w203-dig-1219 の台本の写し）をそのまま回す。記録・出力は
w203_dig.py・w203_probe.py と同じで、次の 1 つを足す。

<name>.dig-shops.json: 店（小売りの財を作る施設。w203_probe._retail_facility_kinds と同じ）の数を、島ごと・
ターンごとに、そのターンの計算の前（run_turn の前）に数えた物。様子の分け方は w203_dig._state と同じ
（run＝動いている、build＝建設中、seized＝差し押さえ、closing＝閉鎖中）。new は、前の数えの後に
初めて見えた店の数（施設の番号は使い回されない）。その島を初めて数えた時にあった店は initial に書き、
new には入れない。数えるのは読むだけで、ゲームの中身は変えない（README の digest の確かめ）。

使い方（作業ツリーの直下で）:
    python w203_jitter2.py --price-speed 0.2005 --dig-key full-independent-s1 [--dig-island-all] [--banks] \\
        --arm on --scenario independent --seed 1 --turns 300 --name NAME [--island-monthly]

--no-shop-record（確かめ用。受付の回しでは使わない）を付けると店の数を数えない。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# 受付は台本を runpy.run_path で回すので、隣の w203_dig.py・w203_probe.py・bank_dig.py を読めるように足す
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import w203_dig as dig  # noqa: E402
import w203_probe as probe  # noqa: E402

from hakoniwa_core import simulate  # noqa: E402

NEW_VALUES = (0.1985, 0.1995, 0.2005, 0.2015)  # 入と切の両方に足す新しい 4 つの値
ALLOWED = {
    "on": (0.199, 0.201, 0.202) + NEW_VALUES,  # 入の 0.200 は 4 回目の物を使う
    "off": NEW_VALUES,  # 切の 0.199・0.200・0.201・0.202 は 4 回目と w203-jitter-1219 の物を使う
}
STATES = ("run", "build", "seized", "closing")
COLUMNS = ["t", "run", "build", "seized", "closing", "new"]

SHOPS: dict[str, Any] = {"first_t": None, "initial": {}, "islands": {}}


def _pop(argv: list[str], flag: str, has_value: bool) -> tuple[list[str], Any]:
    if flag not in argv:
        return argv, None
    i = argv.index(flag)
    if has_value:
        return argv[:i] + argv[i + 2 :], argv[i + 1]
    return argv[:i] + argv[i + 1 :], True


def _shop_counter(defs: Any, config: Any):
    shop_kinds = probe._retail_facility_kinds(defs, config)
    seen: dict[str, set[int]] = {}

    def count(world: Any, t: int) -> None:
        if SHOPS["first_t"] is None:
            SHOPS["first_t"] = t
        for island in world.islands.values():
            if not island.has_economy:
                continue
            key = str(island.id)
            fresh = key not in seen
            ids = seen.setdefault(key, set())
            c = dict.fromkeys(STATES, 0)
            new = 0
            for f in island.facilities:
                if f.kind not in shop_kinds:
                    continue
                c[dig._state(f)] += 1
                if f.id not in ids:
                    ids.add(f.id)
                    new += 1
            if fresh:
                SHOPS["initial"][key] = [t, new]
                new = 0
            SHOPS["islands"].setdefault(key, []).append(
                [t, c["run"], c["build"], c["seized"], c["closing"], new]
            )

    return count


def main(argv: list[str]) -> int:
    argv = list(argv)
    argv, raw_speed = _pop(argv, "--price-speed", True)
    argv, no_shops = _pop(argv, "--no-shop-record", False)
    if raw_speed is None:
        raise SystemExit("--price-speed が要る")
    speed = float(raw_speed)
    arm = argv[argv.index("--arm") + 1]
    if arm not in ALLOWED or speed not in ALLOWED[arm]:
        raise SystemExit(f"--arm {arm} の --price-speed は {ALLOWED.get(arm)} のどれか（{speed} は決めていない）")
    name = argv[argv.index("--name") + 1]
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        before = game.config.raw["market"]["price_speed"]
        game.config.raw["market"]["price_speed"] = speed
        print(f"w203_jitter2: market.price_speed {before} -> {speed}（arm {arm}）", flush=True)
        if not no_shops:
            count = _shop_counter(game.defs, game.config)
            run = game.engine.run_turn

            def run_turn(world):
                count(world, world.turn + 1)  # そのターンの計算の前に数える
                return run(world)

            game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = None
    try:
        code = dig.main(argv)
    finally:
        simulate.load_game = original
        if not no_shops:
            out = {
                "price_speed": speed,
                "arm": arm,
                "about": "店の数を島ごと・ターンごとに、そのターンの計算の前に数えた物（w203_jitter2.py の説明）",
                "columns": COLUMNS,
                "first_t": SHOPS["first_t"],
                "initial": SHOPS["initial"],
                "islands": SHOPS["islands"],
            }
            with open(f"{name}.dig-shops.json", "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
        n_rows = sum(len(v) for v in SHOPS["islands"].values())
        print(f"w203_jitter2: dig exit {code}, shop rows {n_rows}", flush=True)
    return 0 if code is None else code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

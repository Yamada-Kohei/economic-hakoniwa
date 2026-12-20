"""圏の値段の平均を買い手のいた加盟国だけで出す切り替え（trade.bloc_average_buyers、FX-101。W-349）の
切／入の測り。

切 = 前のまま（圏の値段の平均に全部の加盟国の島の値段を入れ、買い手のいない財にも圏の値段が残る）、
入 = 平均はこのターンの島の市場に買い手のいた加盟国だけで出し、どの加盟国にも商社のほかの買い手がなく
圏の市場にも買いの注文がない財には圏の値段をつけない（前の値段も消す）。台本が game.yaml の値を切り
替える（版と差分は同じ）。
simulate を --gate --out つきで回し、毎ターン数える（圏ごとに足す。測りの世界は圏が 1 つ）:
- 値段のある圏の財×ターン、そのうち買い手のいない財（どの加盟国の島の市場にも商社のほかの買い手が
  なく、圏の買いもない財）×ターン、圏の値段が消えた回数
- 商社が輸出に向けて持っている荷のうち、輸出先の圏で買い手のいない財の荷（トン×ターン）
- 商社の輸出の荷のうち trade.clearance_turns を超えて売れていない荷（トン×ターン）
- 圏の市場で約定した量（トン）と額（決済通貨。量×その財の圏の値段）
- 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）
買い手の数え方は台本の中で書く（直しの部品を使わない）: 島の市場の記録の demand（買いの注文と、売りに
出ていなくて注文しなかった量）から商社の買いの注文の量を引いて 0 より大きい財。

    python bloc_buyers_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name bb-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import simulate, stock
from hakoniwa_core.modules.market import GROUP_TRADER
from hakoniwa_core.trade import blocs, traders, traders_of

SWITCH = "bloc_average_buyers"


def _users(island) -> set[str]:
    return {
        r.good
        for r in island.markets
        if r.demand - r.buyers.get(GROUP_TRADER, (0, 0))[0] > 0
    }


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    out = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "blocs": 0,
        "priced_turns": 0,
        "stale_turns": 0,
        "dropped": 0,
        "no_buyer_stock": 0.0,
        "unsold_export": 0.0,
        "bloc_volume": 0.0,
        "bloc_value": 0.0,
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
    }
    gdp_history: list[float] = []
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["trade"][SWITCH] = arm == "on"
        config = game.config
        clearance = config.get("trade.clearance_turns")
        run = game.engine.run_turn

        def run_turn(world):
            before = {b["id"]: set(b["prices"]) for b in blocs.blocs(world)}
            report = run(world)
            out["turns"] += 1
            users = {i: _users(island) for i, island in world.islands.items()}
            wanted: dict[int, set[str]] = {}  # 圏 → 買い手のいる財（加盟国の商社のほかの買い手か圏の買い）
            found = blocs.blocs(world)
            out["blocs"] = max(out["blocs"], len(found))
            for b in found:
                want = {g for g, d in b["demand"].items() if d}
                for m in b["members"]:
                    want |= users.get(m, set())
                wanted[b["id"]] = want
                for g in b["prices"]:
                    out["priced_turns"] += 1
                    if g not in want:
                        out["stale_turns"] += 1
                out["dropped"] += len(before.get(b["id"], set()) - set(b["prices"]))
                for g, v in b["volume"].items():
                    out["bloc_volume"] += v / 1000
                    out["bloc_value"] += v * b["prices"].get(g, 0) / 1000
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                for f in traders_of(island, config):
                    for good, item in traders.goods_of(f).items():
                        if item.get("dir") != traders.EXPORT:
                            continue
                        held = stock.total(f.stock, good)
                        if held <= 0:
                            continue
                        bx = item.get("bx")
                        if bx is not None and good not in wanted.get(bx, set()):
                            out["no_buyer_stock"] += held / 1000
                        if item.get("age", 0) >= clearance:
                            out["unsold_export"] += held / 1000
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(t.population for t in island.tiles)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    with open(f"{name}.bloc.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, json.dumps(out, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.bloc.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""中央銀行が政府の命令があるまで政策金利を自分で動かす形（BK-69、台帳 W-323）を、読むだけで数える。計算は変えない。

    out = rate_watch.install(on)   # simulate を回す前に 1 回。on なら切り替えを入にする
    rate_watch.save(out, name)     # 終わった後に {name}.rate.json を書く

書く物:

- blocks: "体制|50 ターンの区切り" → ITEMS の順の和（島×ターン。経済のある島だけ）
- at: ターン（50 ごと）→ 島 → POINT の順の値（直近 12 ターンの和か平均、その時点の値）
- moved: 政策金利が動いたターンの数、命令で決まった島の数
"""

from __future__ import annotations

import json
from typing import Any

from hakoniwa_core import autoplan
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.turn.engine import Engine

BLOCK = 50
SWITCH = "rule_until_ordered"
ITEMS = (
    "島×ターン",
    "返す力の比 0.25 以上",
    "返す力の比 0.3 以上",
    "返す力の比 0.5 以上",
    "利払い ÷ GDP の和",
    "利払い ÷ GDP 10% 以上",
    "政策金利の和（%）",
    "政策金利 0",
    "政策金利 5% 以上",
    "物価の上がり方の和（年率）",
    "物価の上がり方 5% 以上",
    "物価の上がり方 0 未満",
    "借金 ÷ 年の GDP の和",
    "財政再建をしている",
    "預金の金利の和（%）",
    "預金 ÷ 年の GDP の和",
    "失業率の和",
    "失業率 20% 以上",
    "国債を引き受けた額 ÷ GDP の和",
    "破綻していない銀行の数",
    "貸し出し ÷ 年の GDP の和",
)
POINT = (
    "体制",
    "物価指数",
    "名目 GDP（12 か月の和）",
    "作った物（初めの値段、12 か月の和）",
    "家計の買った物（初めの値段、12 か月の和）",
    "人口",
    "借金",
    "国債の利払い（12 か月の和）",
    "返す力の比",
    "政策金利（%）",
    "失業率（12 か月の平均）",
    "預金",
    "輸出（12 か月の和）",
    "輸入（12 か月の和）",
    "国庫",
    "貸し出し",
    "為替 {相手: レート}",
    "平均賃金",
)


def install(on: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"items": ITEMS, "point": POINT, "on": on, "blocks": {}, "at": {}}
    out["moved"] = {"turns": 0, "ordered": 0}
    base: dict[int, dict[str, int]] = {}
    recent: dict[int, list[list[float]]] = {}
    run = Engine.run_turn

    def record(engine, world) -> None:
        defs, config = engine.defs, engine.config
        block = (world.turn - 1) // BLOCK * BLOCK
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            get = lambda key, stats=s: float(stats.get(key) or 0)
            regime = island.regime.get("economy")
            gdp = get("gdp")
            year = sum(island.economy.gdp_history[-12:]) or 0
            burden, interest = get("bonds.burden"), get("fiscal.out.bond_interest")
            share = interest / gdp if gdp > 0 else 0.0
            inflation, rate, jobless = get("inflation"), get("policy_rate"), get("unemployment")
            row = out["blocks"].setdefault(f"{regime}|{block}", [0.0] * len(ITEMS))
            values = (
                1,
                burden >= 0.25,
                burden >= 0.3,
                burden >= 0.5,
                min(share, 5.0),
                share >= 0.1,
                rate,
                rate <= 0,
                rate >= 5,
                inflation,
                inflation >= 0.05,
                inflation < 0,
                get("debt") / year if year > 0 else 0,
                autoplan._consolidating(island, config),
                get("deposit_rate"),
                get("money.deposits") / year if year > 0 else 0,
                jobless,
                jobless >= 0.2,
                get("bonds.underwritten") / gdp if gdp > 0 else 0,
                get("banks"),
                get("loans") / year if year > 0 else 0,
            )
            for k, v in enumerate(values):
                row[k] += float(v)
            out["moved"]["turns"] += sum(e.kind == "policy_rate_moved" for e in island.log)
            if island.id not in base:
                base[island.id] = initial_prices(defs, config, island.resources)
            first = base[island.id]
            made = sum(
                v * first.get(k[11:], 0)
                for k, v in s.items()
                if k.startswith("production.") and isinstance(v, (int, float))
            )
            bought = sum(
                r.quantity * first.get(r.good, 0)
                for r in island.trades
                if str(r.buyer).startswith("hh:")
            )
            flow = [gdp, made, bought, interest, jobless, get("trade.exports"), get("trade.imports")]
            flows = recent.setdefault(island.id, [])
            flows.append(flow)
            del flows[:-12]
            if world.turn % BLOCK:
                continue
            total = [sum(f[k] for f in flows) for k in range(len(flow))]
            fx = {k[3:]: v for k, v in s.items() if k.startswith("fx.") and k[3:].isdigit()}
            out["at"].setdefault(str(world.turn), {})[str(island.id)] = [
                regime,
                get("cpi"),
                round(total[0]),
                round(total[1]),
                round(total[2]),
                get("population"),
                round(get("debt")),
                round(total[3]),
                round(burden, 4),
                rate,
                round(total[4] / len(flows), 4),
                round(get("money.deposits")),
                round(total[5]),
                round(total[6]),
                round(get("treasury")),
                round(get("loans")),
                fx,
                get("wage.average"),
            ]

    def turned(self, world, *args, **kwargs):
        bank = self.config.raw["central_bank"]
        if SWITCH not in bank:
            raise SystemExit(f"切り替え central_bank.{SWITCH} の無い版（差分が当たっていない）")
        bank[SWITCH] = on
        result = run(self, world, *args, **kwargs)
        record(self, world)
        return result

    Engine.run_turn = turned
    return out


def save(out: dict[str, Any], name: str) -> None:
    for row in out["blocks"].values():
        row[:] = [round(v, 5) for v in row]
    with open(f"{name}.rate.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))

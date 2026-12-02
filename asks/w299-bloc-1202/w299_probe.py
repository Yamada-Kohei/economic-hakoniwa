"""W-299 外の需要の測り（今の main で。圏の板寄せを注文の単位で記録し、買い手の足りなさと売りの売れ残りを数える）。

読むだけ（ゲームの計算は変えない）。11-18 の bloc_probe（claude/project-thread-x0hn7r）と同じ記録に、
次を足した。FX-83（余った外貨の預け入れ）と FX-86（融通で借りて燃料・主食を買う）が入った後の圏で、
外の需要が今も細いかを見る。

記録（<name>.bloc.jsonl.gz。1 行 = 1 ターンの 1 つの圏の 1 つの財）:
  t, b（圏）, g（財）, ref（基準の値段）, p（約定価格）, vol（約定量）, dem・sup（板の買い・売りの合計）,
  o: [[side, 島, 体制の頭文字, 量, 指値（-1 は指値なし）, 約定量], ...]
まとめ（<name>.w299.json。小さい）: 窓（51〜150・151〜300・301 以降）ごとに
  - 板: 約定量・買い・売り・売れ残った買いの割合・売れ残りの割合・稼ぎ（値段×量）
  - 買いの指値の分布（約定価格に対して）: 指値なし・安い（0.8 未満・0.8〜0.9・0.9〜0.95・0.95〜1）
  - 需要の弾力（板の買いの厚みから、約定価格の ±5%・±10%。約定量の重み）
  - 買い手の体制ごとの量と約定率、買い手の上位 5 島の割合
  - 島×品目の売りの約定率（真ん中・4 分の 1・半分に届かない数）と、買いの約定率
  - 財ごと（稼ぎの上位 12 財）の買い・売り・売れ残り・弾力
  - 輸入の商社が狙う量に届かなかったわけ（item["why"]）の数: 市場の島／計画の島
  - 輸出の商社が売り切れなかったわけ（圏の買いが足りない = buyers）の数: 市場の島／計画の島

使い方:
    python w299_probe.py --scenario plan --seed 1 --turns 500 --name w299-plan-s1
"""

from __future__ import annotations

import argparse
import gzip
import json
import statistics
import sys
import time
from collections import Counter, defaultdict

WINDOWS = ((51, 150), (151, 300), (301, 10**9))


def _demand_at(o, p):
    """値段 p で買いたい量（指値なしは、いくらでも買う）。"""
    return sum(q for s, _i, _r, q, lim, _g in o if s == "b" and (lim < 0 or lim >= p))


class Window:
    def __init__(self) -> None:
        self.S = Counter()
        self.limit_bins = Counter()
        self.buy_reg = Counter()
        self.buyer_isl = Counter()
        self.sell_isl = defaultdict(lambda: [0, 0])
        self.buy_isl = defaultdict(lambda: [0, 0])
        self.el = {k: [0.0, 0.0] for k in ("d5", "u5", "d10", "u10")}
        self.good = defaultdict(lambda: Counter())
        self.good_el = defaultdict(lambda: {"d5": [0.0, 0.0], "u5": [0.0, 0.0]})
        self.why_im = {"m": Counter(), "p": Counter()}
        self.why_ex = {"m": Counter(), "p": Counter()}
        self.turns = 0

    def add_row(self, r: dict) -> None:
        p, o, g = r["p"], r["o"], r["g"]
        S = self.S
        S["rows"] += 1
        S["vol"] += r["vol"]
        S["dem"] += r["dem"]
        S["sup"] += r["sup"]
        S["unmet"] += max(0, r["dem"] - r["vol"])
        S["unsold"] += max(0, r["sup"] - r["vol"])
        S["value"] += p * r["vol"]
        gd = self.good[g]
        gd["dem"] += r["dem"]
        gd["sup"] += r["sup"]
        gd["vol"] += r["vol"]
        gd["value"] += p * r["vol"]
        gd["unmet"] += max(0, r["dem"] - r["vol"])
        gd["unsold"] += max(0, r["sup"] - r["vol"])
        for s, i, rg, q, lim, got in o:
            if s == "b":
                self.buy_reg[rg + ".q"] += q
                self.buy_reg[rg + ".got"] += got
                self.buyer_isl[i] += got
                k = self.buy_isl[(i, g)]
                k[0] += q
                k[1] += got
                if lim < 0 or p <= 0:
                    self.limit_bins["none"] += q
                else:
                    x = lim / p
                    key = (
                        "<0.8" if x < 0.8 else "0.8-0.9" if x < 0.9 else "0.9-0.95" if x < 0.95
                        else "0.95-1" if x < 1 else ">=1"
                    )
                    self.limit_bins[key] += q
            else:
                k = self.sell_isl[(i, g)]
                k[0] += q
                k[1] += got
        if p > 0 and r["vol"] > 0:
            d0 = _demand_at(o, p)
            if d0 > 0:
                w = r["vol"]
                for tag, f in (("d5", 0.95), ("u5", 1.05), ("d10", 0.9), ("u10", 1.1)):
                    d1 = _demand_at(o, p * f)
                    # d は値段を下げたとき増える買い、u は上げたとき減る買い（割合）
                    x = (d1 - d0) / d0 if tag.startswith("d") else (d0 - d1) / d0
                    self.el[tag][0] += x * w
                    self.el[tag][1] += w
                    if tag in ("d5", "u5"):
                        self.good_el[g][tag][0] += x * w
                        self.good_el[g][tag][1] += w

    def out(self) -> dict:
        S = self.S
        tot = max(1, S["dem"])
        res = {
            "rows": S["rows"],
            "vol": S["vol"],
            "dem": S["dem"],
            "sup": S["sup"],
            "unmet_share": round(S["unmet"] / tot, 4),
            "unsold_share": round(S["unsold"] / max(1, S["sup"]), 4),
            "value": S["value"],
            "buy_limit_bins_share": {k: round(v / max(1, sum(self.limit_bins.values())), 4)
                                     for k, v in sorted(self.limit_bins.items())},
            "elasticity_pct": {k: (round(100 * a / b, 2) if b else None) for k, (a, b) in self.el.items()},
        }
        gotsum = sum(v for k, v in self.buy_reg.items() if k.endswith(".got")) or 1
        res["buyers_by_regime"] = {
            k[0]: {"got_share": round(v / gotsum, 4),
                   "fill": round(v / max(1, self.buy_reg[k[0] + ".q"]), 4)}
            for k, v in sorted(self.buy_reg.items()) if k.endswith(".got")
        }
        top = sorted(self.buyer_isl.values(), reverse=True)
        res["buyers_top5_share"] = round(sum(top[:5]) / max(1, sum(top)), 4)
        res["buyer_islands"] = len(top)
        for name, d in (("sell_fill", self.sell_isl), ("buy_fill", self.buy_isl)):
            rates = sorted(g / q for q, g in d.values() if q > 0)
            n = len(rates)
            res[name] = ({"n": n, "median": round(rates[n // 2], 3), "q1": round(rates[n // 4], 3),
                          "below_half": sum(1 for x in rates if x < 0.5)} if n else {"n": 0})
        goods = sorted(self.good.items(), key=lambda kv: -kv[1]["value"])[:12]
        res["goods"] = {}
        for g, c in goods:
            e = self.good_el[g]
            res["goods"][g] = {
                "value": c["value"],
                "dem": c["dem"],
                "sup": c["sup"],
                "unmet_share": round(c["unmet"] / max(1, c["dem"]), 3),
                "unsold_share": round(c["unsold"] / max(1, c["sup"]), 3),
                "down5_pct": round(100 * e["d5"][0] / e["d5"][1], 1) if e["d5"][1] else None,
                "up5_pct": round(100 * e["u5"][0] / e["u5"][1], 1) if e["u5"][1] else None,
            }
        res["why_import"] = {k: dict(sorted(v.items())) for k, v in self.why_im.items()}
        res["why_export"] = {k: dict(sorted(v.items())) for k, v in self.why_ex.items()}
        res["turns"] = self.turns
        return res


def run(args: argparse.Namespace) -> int:
    from hakoniwa_core import measure
    from hakoniwa_core.economy import plan as planning
    from hakoniwa_core.game import load_game
    from hakoniwa_core.modules import trade as trade_mod
    from hakoniwa_core.state.generate import generate_world
    from hakoniwa_core.trade import traders, traders_of

    game = load_game(None)
    defs, config = game.defs, game.config
    R = trade_mod._Round
    orig_drop = R._drop_blocked
    orig_record = R._record_bloc
    last: dict = {}
    rows: list = []

    def drop_blocked(self, good, *rest, **kw):
        out = orig_drop(self, good, *rest, **kw)
        last[good] = out
        return out

    def record_bloc(self, bloc, good, price, result, volume):
        got = last.pop(good, None)
        if got is not None:
            buys, sells, bids, asks = got
            regime: dict = {}

            def reg(i):
                if i not in regime:
                    isl = self.world.islands.get(i)
                    regime[i] = isl.regime.get("economy", "?")[:1] if isl is not None else "?"
                return regime[i]

            o = []
            if len(result.bought) == len(buys):
                for order, bid, q in zip(buys, bids, result.bought):
                    o.append(["b", bid.island, reg(bid.island), order.quantity,
                              -1 if order.limit is None else order.limit, q])
            if len(result.sold) == len(sells):
                for order, ask, q in zip(sells, asks, result.sold):
                    o.append(["s", ask.island, reg(ask.island), order.quantity,
                              -1 if order.limit is None else order.limit, q])
            rows.append({"b": bloc["id"], "g": good, "ref": bloc.get("prices", {}).get(good, 0),
                         "p": price, "vol": volume, "dem": result.demand, "sup": result.supply, "o": o})
        return orig_record(self, bloc, good, price, result, volume)

    R._drop_blocked = drop_blocked
    R._record_bloc = record_bloc

    scenario = measure.SCENARIOS[args.scenario]
    world = generate_world(args.seed, scenario.islands, config, defs)
    wins = [Window() for _ in WINDOWS]
    started = time.perf_counter()
    with gzip.open(f"{args.name}.bloc.jsonl.gz", "wt", encoding="utf-8") as out:
        for _ in range(args.turns):
            rows.clear()
            last.clear()
            measure.queue_scenario_orders(world, scenario, defs, config)
            game.engine.run_turn(world)
            turn = world.turn
            k = next((i for i, (lo, hi) in enumerate(WINDOWS) if lo <= turn <= hi), None)
            for r in rows:
                out.write(json.dumps({"t": turn, **r}, ensure_ascii=False, separators=(",", ":")) + "\n")
                if k is not None:
                    wins[k].add_row(r)
            if k is not None:
                wins[k].turns += 1
                for isl in world.islands.values():
                    cls = "p" if planning.is_planned(isl, defs) else "m"
                    for f in traders_of(isl, config, turn):
                        for good, item in sorted(traders.goods_of(f).items()):
                            why = item.get("why")
                            if item.get("dir") == traders.IMPORT:
                                wins[k].why_im[cls][why or "ok"] += 1
                            elif item.get("dir") == traders.EXPORT:
                                wins[k].why_ex[cls][why or "ok"] += 1
            for isl in world.islands.values():  # simulate.py と同じ後片付け
                isl.scratch.clear()
                isl.journal.clear()
                isl.books.clear()
    seconds = time.perf_counter() - started
    summary = {
        "probe": "w299",
        "scenario": args.scenario,
        "seed": args.seed,
        "turns": args.turns,
        "seconds": round(seconds, 1),
        "windows": {f"{lo}-{hi if hi < 10**9 else 'end'}": w.out() for (lo, hi), w in zip(WINDOWS, wins)},
    }
    with open(f"{args.name}.w299.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print(f"{args.name}: {args.turns} ターン、{round(seconds, 1)} 秒")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", default="plan")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--turns", type=int, default=500)
    ap.add_argument("--name", required=True)
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())

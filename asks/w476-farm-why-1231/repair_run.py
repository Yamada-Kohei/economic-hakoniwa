"""民営の施設の直す採算を、直した後の姿で見る形（台帳 W-476。FM-108 `equipment.judge_as_repaired`）を、切と入で比べる。
計算は変えず、game.yaml の値を替えるだけ。

腕:
- off: 版の既定のまま（FM-108 は切。W-470 の MK-69 `market.search_past_bids` は、版の既定で入）
- fix: `equipment.judge_as_repaired` だけ入

数えは w444_planned_probe.py（--arm on = 今の main の既定と同じ）をそのまま使い、<名前>.json と <名前>.w444.json を
同じ形で書く。足した数えは <名前>.gone.json（"体制" は planned / mixed / market、"期間" は 50 ターンごと）:
- goods: "財|体制|期間" → [島×ターン, 実質の値段（値段 ÷ 物価の高さ）の和, 売りに出た量, 買いたい量, 約定, 家計の約定,
  家計が買いたいのに売りが無い島×ターン, 家計が買いたい島×ターン]
- gaps: 家計が買いたいのに売りが無いターンが 3 つ以上続いた所 [財, 島, 始まりのターン, 長さ]
- made: 島 → その島で作った事のある財
- entries: 民営の参入 [始めたターン, 島, 種類, 作り方, 大きさ（1000 が 1 つ分）, 何を作り始めたか（1 は 3 ターン以上売りの
  無かった家計の財、2 は 3 ターン以上売りの無かったほかの財〔原料・資材など〕、0 はそのほか）, 店か, 36 ターンのうちに
  だめになったわけ（bankrupt 倒産・closing 閉鎖・gone 工事の取りやめ・null 残っている）, そのターン, 動き出したターン（null は
  工事中のまま）]。建て増しは入れない
- kinds: "種類|体制|期間" → 民営の施設の [施設×ターン, 設備の残りの和, 稼働の和, 機械化した施設×ターン, 機械の残りの和, 働き手の和]
- closing: "種類|わけ|体制|期間" → [閉じると決めた数, そのうち島で最後の 1 つだった数]（worn = 直す採算が合わないまま傷みきった、
  idle = 動かない、loss = 赤字続き）
- ports: "漁港の数（0・1・2 以上）|体制|期間" → 島×ターン
- fixed: "体制|期間" → 段階工事をした民営の施設に機械を入れて直した [施設×月, そのうち燃料の手元が 0 の月, そのうち 0 が 6 か月
  以上続いている月, 入れた機械の量, そのうち燃料の手元が 0 の月の量]（ネオン #10412 の補助の記録）

    python repair_run.py --arm fix --scenario plan --seed 251 --turns 500 --name w476b-fix-full-plan-s251
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate
from hakoniwa_core.economy import equipment, retail
from hakoniwa_core.economy.stats import price_level
from hakoniwa_core.modules import firms

import w444_planned_probe as probe

WATCH = 36  # 建て始めてから、残っているかを見るターン数
ARMS = {
    "off": (),
    "fix": ("equipment.judge_as_repaired",),
}
SWITCHES = ARMS["fix"]
SAME = "market.search_past_bids"  # 両方の腕で入（版の既定。結果に書いて、集計で確かめる）
GRADED = ("fishing_port", "ranch", "farm", "lumber_camp")
SEIZED = "foreclosed"


def main(argv: list[str]) -> int:
    arm, argv = probe.take(argv, "--arm")
    if arm not in ARMS:
        raise SystemExit("--arm " + "|".join(ARMS) + " が要る")
    name = argv[argv.index("--name") + 1]
    out: dict[str, Any] = {"arm": arm, "switch": None, "turns": 0}
    out |= {"goods": {}, "gaps": [], "made": {}, "entries": []}
    out |= {"kinds": {}, "closing": {}, "ports": {}, "fixed": {}}
    machined: dict[int, int] = {}  # このターンに機械を入れた施設（id）→ 量
    dry: dict[tuple[int, int], int] = {}  # 燃料の手元が 0 の月が続いた数
    made: dict[int, set[str]] = {}
    gap: dict[tuple[int, str], int] = {}
    void: dict[
        tuple[int, str], int
    ] = {}  # 買いたい人がいるのに売りの無い財（家計に限らない）→ 始まり
    young: dict[int, dict[int, list[Any]]] = {}
    original, enter = simulate.load_game, firms.EntryExit._try_enter

    def missing(record: Any) -> bool:
        """家計が買いたいのに、売りが 1 つも無い月か。"""
        home = record.buyers.get("household") or [0, 0, 0, 0]
        return record.supply <= 0 < home[0] + (home[3] if len(home) > 3 else 0)

    def _try_enter(self, island, ctx, *rest, **more):
        entered = enter(self, island, ctx, *rest, **more)
        if not entered:
            return entered
        f = island.facilities[-1]
        if fac.EXPANDS in f.ext:
            return entered
        outputs = ctx.defs.facilities[f.kind]["recipes"][f.recipe]["outputs"]
        # 参入の段は市場の段の後なので、今のターンの記録も数える
        now = {r.good for r in island.markets if missing(r)}
        since = {g: gap.get((island.id, g), ctx.turn) for g in outputs if g in now}
        why = int(any(ctx.turn - t + 1 >= 3 for t in since.values()))
        if not why:
            now = {r.good for r in island.markets if r.supply <= 0 < r.demand}
            since = [void.get((island.id, g), ctx.turn) for g in outputs if g in now]
            why = 2 if any(ctx.turn - t + 1 >= 3 for t in since) else 0
        shop = int(retail.is_shop(ctx.defs, f.kind))
        row = [ctx.turn, island.id, f.kind, f.recipe, fac.part_of(f), why, shop, None, None, None]
        out["entries"].append(row)
        young.setdefault(island.id, {})[f.id] = row
        return entered

    firms.EntryExit._try_enter = _try_enter
    install = equipment.install

    def installed(defs, f, good, qty, cost):
        if good == "machinery" and qty > 0:
            machined[id(f)] = machined.get(id(f), 0) + qty
        return install(defs, f, good, qty, cost)

    equipment.install = installed

    def plants(island: Any, turn: int, config: Any, when: str) -> None:
        """民営の施設の設備と、閉じると決めた施設。"""
        rules = config.get("firms")
        ports = 0
        for f in island.facilities:
            if not f.built or not fac.on_map(f):
                continue
            ports += f.kind == "fishing_port"
            if f.owner != "private":
                continue
            kind = f.kind if f.kind in GRADED else "ほか"
            graded = fac.GRADE in f.ext
            row = out["kinds"].setdefault(f"{kind}|{when}", [0, 0.0, 0.0, 0, 0.0, 0])
            state = (
                1,
                equipment.condition(f) / 1000,
                f.operating_rate / 1000,
                int(graded),
                fac.machine_ratio(f) / 1000 if graded else 0,
                f.workers,
            )
            for i, v in enumerate(state):
                row[i] += v
            if graded:
                empty = f.economy.get(fac.FUEL_SHARE, fac.FULL) <= 0
                key = (island.id, f.id)
                dry[key] = dry.get(key, 0) + 1 if empty else 0
                put = machined.get(id(f), 0)
                if put:
                    row = out["fixed"].setdefault(when, [0, 0, 0, 0, 0])
                    long = dry[key] >= 6
                    for i, v in enumerate((1, int(empty), int(long), put, put * empty)):
                        row[i] += v
            if f.economy.get("closing") != turn:
                continue
            if f.economy.get("idle_turns", 0) >= rules["exit_idle_turns"]:
                why = "idle"
            elif f.economy.get("loss_streak", 0) >= rules["exit_loss_turns"]:
                why = "loss"
            else:
                why = "worn"
            others = any(
                g.kind == f.kind and g.built and g.id != f.id and "closing" not in g.economy
                for g in island.facilities
            )
            row = out["closing"].setdefault(f"{kind}|{why}|{when}", [0, 0])
            row[0] += 1
            row[1] += not others
        key = f"{min(ports, 2)}|{when}"
        out["ports"][key] = out["ports"].get(key, 0) + 1

    def look(island: Any, turn: int, config: Any) -> None:
        when = f"{island.regime.get('economy')}|{(turn - 1) // 50 * 50 + 1}"
        plants(island, turn, config, when)
        level = max(1e-9, price_level(island.economy, config))
        known = made.setdefault(island.id, set())
        for key, value in island.stats.items():
            if key.startswith("production.") and value:
                known.add(key[11:])
        for r in island.markets:
            home = r.buyers.get("household") or [0, 0, 0, 0]
            none = missing(r)
            row = out["goods"].setdefault(f"{r.good}|{when}", [0, 0.0, 0, 0, 0, 0, 0, 0])
            wants = int(home[0] + (home[3] if len(home) > 3 else 0) > 0)
            for i, v in enumerate(
                (1, r.price / level, r.supply, r.demand, r.volume, home[1], int(none), wants)
            ):
                row[i] += v
            key = (island.id, r.good)
            if r.supply <= 0 < r.demand:
                void.setdefault(key, turn)
            else:
                void.pop(key, None)
            if none:
                gap.setdefault(key, turn)
            elif key in gap:
                since = gap.pop(key)
                if turn - since >= 3:
                    out["gaps"].append([r.good, island.id, since, turn - since])
        rows = young.get(island.id)
        if rows:
            here = {f.id: f for f in island.facilities}
            for number, row in list(rows.items()):
                f = here.get(number)
                if f is not None and f.built and row[9] is None:
                    row[9] = turn
                if f is None:
                    fate = "gone"
                elif SEIZED in f.economy:
                    fate = "bankrupt"
                elif "closing" in f.economy:
                    fate = "closing"
                else:
                    fate = None
                if fate is not None:
                    row[7], row[8] = fate, turn
                if fate is not None or turn - row[0] >= WATCH:
                    del rows[number]

    def load_game(path=None):
        game = original(path)
        for path_ in SWITCHES:
            if game.config.get(path_) is not False:  # 名前の無い版も、ここで止まる
                raise SystemExit(f"{path_} の既定が切でない版")
            probe.set_switch(game.config.raw, path_, path_ in ARMS[arm])
        out["switch"] = [bool(game.config.get(p)) for p in SWITCHES]
        out["same"] = bool(game.config.get(SAME))
        run = game.engine.run_turn

        def run_turn(world):
            machined.clear()
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if island.has_economy:
                    look(island, world.turn, game.config)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = probe.main(["--arm", "on", *argv])
    end = out["turns"] + 1
    for (i, good), since in sorted(gap.items()):
        if end - since >= 3:
            out["gaps"].append([good, i, since, end - since])
    out["made"] = {str(i): sorted(goods) for i, goods in sorted(made.items())}
    with open(f"{name}.gone.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    ways = [row[5] for row in out["entries"]]
    fish = sum(g[3] for g in out["gaps"] if g[0] == "fish")
    worn = sum(v[0] for k, v in out["closing"].items() if k.split("|")[1] == "worn")
    print("腕", arm, "参入", len(ways), "魚の無い月", fish, "傷みきって閉じた", worn)
    return code or (0 if os.path.exists(f"{name}.gone.json") else 1)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

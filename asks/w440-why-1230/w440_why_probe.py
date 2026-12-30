"""w440-why: 民営の施設を採算の合う場所に建てる直し（FM-100・FM-93）を入にした世界で、301 ターン目から倒産が増えたわけと、船が
減ったわけを見分けるための記録（読むだけ。計算は変えない。w440-site2-1230 と同じ版・同じ種なら、同じ答えになる）。

- 腕: --arm off（今の main と同じ）・on（2 つとも入）
- fails: 民営の施設の倒産を 1 件 1 行で（計画経済でない島、121 ターン目から）。列は FIELDS の順
  - age: given（参入でなく、初めからあるか建て替わった物）・grown（参入から 48 ターンより後）・young（48 ターンの内）
  - 直近 12 ターンの、全力で動けなかったわけの組（売れ行き・原料・電力・お金・人手・技術者・設備・ほか・全力）の月の数
  - 生産性（1000 が基準）と、同じ島の同じ種類のほかの民営の施設・参入から 48 ターンの内の新しい施設の、生産性の中央の値
  - 作った物の売れた割合、作る物と原料の値段・賃金の、12〜24 ターン前との比
- alive: 同じ島の同じ種類に新しい施設がある、古い民営の施設×ターンの、生産性の比の和（倒産しなかった物の相場。60 ターンごと）
- cargo: 圏の市場で約定した荷の重さ（財ごと、20 ターンごと）
- ship: 海運業（20 ターンごと）: 島×ターン・船・動いている船・港の扱い・稼ぎ（年の GDP 比）・運賃の和と、船を全部出したときの
  1 ターン分の燃料を持っていない島×ターン（fuel_low）・仕入れの目安に足りない割合の和（fuel_gap）
- short: 燃料と石炭の足りない割合の和（20 ターンごと、計画経済でない島）

    python w440_why_probe.py --arm off|on --scenario plan --seed 62 --turns 500 --name w440why-off-full-plan-s62
"""

from __future__ import annotations

import collections
import json
import os
import statistics
import sys
import time
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stops
from hakoniwa_core.economy import SEIZED
from hakoniwa_core.modules import market as mk
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.trade import blocs, shipping_of, ships, unit_weight
from hakoniwa_core.units import QUANTITY_SCALE

SWITCHES = ("firms.site_by_return", "firms.entry_at_site")
ARMS = {"off": (False, False), "on": (True, True)}
SINCE = 121  # 倒産の記録を始めるターン
YOUNG = 48  # 参入から、このターン数までを新しい施設とみる（w440-site2-1230 と同じ）
MONTHS = 12
GROUPS = ("full", "sales", "inputs", "power", "funds", "workers", "engineers", "equipment", "rest")
FIELDS = (
    ["turn", "island", "kind", "recipe", "age", "since_entry", "productivity"]
    + ["others", "others_productivity", "new", "new_productivity", "new_in_12"]
    + [f"m_{g}" for g in GROUPS]
    + ["input", "rate", "sold_share", "price", "input_price", "wage", "ran_after"]
)


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


def set_switch(raw: dict, path: str, value: Any) -> None:
    """game.yaml の値を 1 つ替える。名前が無い・型が違えば止める（書き間違いで切のまま回さないように）。"""
    keys = path.split(".")
    d = raw
    for k in keys[:-1]:
        d = d[k]
    if keys[-1] not in d:
        raise KeyError(path)
    if not isinstance(d[keys[-1]], type(value)):
        raise TypeError(f"{path}: {d[keys[-1]]!r} → {value!r}")
    d[keys[-1]] = value


def middle(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def ratio(now: float, then: float | None) -> float | None:
    return round(now / then, 3) if then else None


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|on と --name が要る")
    began = time.time()
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "switch": dict(zip(SWITCHES, ARMS[arm], strict=True)),
        "turns": 0,
        "fields": FIELDS,
        "fails": [],
        "missed": 0,  # 倒産の知らせの数と、見つけた施設の数が合わなかった分
        "alive": {},  # "種類|60 ターンごと" → [施設×ターン, 生産性 ÷ 新しい施設の中央の値 の和, 1 より低い数]
        "cargo": {},  # "財|20 ターンごと" → 重さの和
        "ship": {},  # 20 ターンごと → {cells, ships, busy, handled, earned, rate, fuel_low, fuel_gap}
        "short": {},  # "財|20 ターンごと" → 足りない割合の和
        "seconds": 0,
    }
    memory: dict[tuple[int, int], collections.deque] = {}  # (島, 施設) → 直近のターンの様子
    prices: dict[int, collections.deque] = {}  # 島 → 直近 24 ターンの値段の表
    entered: dict[int, dict[tuple, int]] = {}  # 島 → (種類, x, y) → 民営の参入のターン
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        for name_, value in zip(SWITCHES, ARMS[arm], strict=True):
            set_switch(game.config.raw, name_, value)
        defs, config = game.defs, game.config
        run = game.engine.run_turn

        def main_good(f: Any) -> str | None:
            made = fac.recipe_of(defs, f).get("outputs", {})
            return max(made, key=lambda g: made[g]) if made else None

        def state(f: Any, good: str | None) -> tuple:
            why, what = stops.split(f.status or "")
            key = stops.rule(config, f.status or "").group if why else "full"
            sold = (f.economy.get("sales") or {}).get(good) or [0, 0]
            return (
                key if key in GROUPS else "rest",
                what if key == "inputs" else None,
                f.operating_rate,
                sold[0],
                sold[1],
                f.economy.get("wage", 0),
            )

        def spot(f: Any) -> tuple:
            return (f.kind, *fac.position(f))

        def look(island: Any, turn: int) -> None:
            born = entered.setdefault(island.id, {})
            log = [(e.kind, e.args or {}) for e in island.log]
            for kind, args in log:
                if kind in ("private_entry", "private_entry_small"):
                    born[(args.get("facility"), args.get("x"), args.get("y"))] = turn
            table = prices.setdefault(island.id, collections.deque(maxlen=2 * MONTHS))
            kinds: dict[str, list[Any]] = {}
            for f in island.facilities:
                if not f.built or f.owner != OWNER_PRIVATE:
                    continue
                kinds.setdefault(f.kind, []).append(f)
                memory.setdefault((island.id, f.id), collections.deque(maxlen=MONTHS)).append(
                    state(f, main_good(f))
                )
            worth = {
                f.id: f.economy.get("productivity", fac.FULL) for rows in kinds.values() for f in rows
            }

            def fresh(f: Any) -> bool:
                at = born.get(spot(f))
                return at is not None and turn - at <= YOUNG

            told = sum(kind == "facility_bankrupt" for kind, _ in log)
            seen = 0
            for f in island.facilities:
                seized = f.economy.get(SEIZED)
                if not isinstance(seized, dict) or seized.get("since") != turn or not told:
                    continue
                seen += 1
                if turn < SINCE:
                    continue
                past = list(memory.get((island.id, f.id), ()))
                if not past or past[-1][0] is None:
                    past.append(state(f, main_good(f)))
                months = collections.Counter(p[0] for p in past)
                lacking = collections.Counter(p[1] for p in past if p[1])
                mine = [o for o in kinds.get(f.kind, []) if o.id != f.id]
                new = [o for o in mine if fresh(o)]
                at = born.get(spot(f))
                good = main_good(f)
                old = [t for t in table][: MONTHS]
                before = lambda g: middle([t[g] for t in old if t.get(g)])  # noqa: E731
                now = island.economy.prices
                need = lacking.most_common(1)[0][0] if lacking else None
                offered = sum(p[3] for p in past)
                wages = [p[5] for p in past if p[5]]
                out["fails"].append(
                    [turn, island.id, f.kind, f.recipe]
                    + ["given" if at is None else "young" if turn - at <= YOUNG else "grown"]
                    + [None if at is None else turn - at, f.economy.get("productivity", fac.FULL)]
                    + [len(mine), middle([worth[o.id] for o in mine if o.id in worth])]
                    + [len(new), middle([worth[o.id] for o in new if o.id in worth])]
                    + [sum(turn - born[spot(o)] <= MONTHS for o in new)]
                    + [months.get(g, 0) for g in GROUPS]
                    + [need, round(sum(p[2] for p in past) / len(past))]
                    + [round(sum(p[4] for p in past) / offered, 3) if offered else None]
                    + [ratio(now.get(good, 0), before(good)) if good else None]
                    + [ratio(now.get(need, 0), before(need)) if need else None]
                    + [ratio(wages[-1], wages[0]) if wages else None, int(bool(seized.get("run")))]
                )
            out["missed"] += abs(told - seen)
            if turn >= SINCE:
                part = turn // 60 * 60
                for kind, rows in kinds.items():
                    new = [worth[f.id] for f in rows if fresh(f)]
                    if not new:
                        continue
                    line = middle(new)
                    for f in rows:
                        if fresh(f) or not line:
                            continue
                        cell = out["alive"].setdefault(f"{kind}|{part}", [0, 0.0, 0])
                        cell[0] += 1
                        cell[1] += worth[f.id] / line
                        cell[2] += worth[f.id] < line
            table.append(dict(island.economy.prices))
            here = {spot(f) for f in island.facilities if fac.located(f)}
            for gone in [k for k in born if k not in here]:
                del born[gone]
            alive = {f.id for f in island.facilities}
            for key in [k for k in memory if k[0] == island.id and k[1] not in alive]:
                del memory[key]

        def sea(world: Any) -> None:
            part = world.turn // 20 * 20
            for bloc in blocs.blocs(world):
                for good, qty in (bloc.get("volume") or {}).items():
                    if qty:
                        key = f"{good}|{part}"
                        weight = qty * unit_weight(defs, good) / QUANTITY_SCALE
                        out["cargo"][key] = out["cargo"].get(key, 0) + weight
            for island in world.islands.values():
                f = shipping_of(island, config) if island.has_economy else None
                if f is None:
                    continue
                s = island.stats
                year = 12 * float(s.get("gdp", 0) or 0)
                cell = out["ship"].setdefault(str(part), dict.fromkeys(("cells", "earned"), 0))
                fleet = ships.fleet(f) / QUANTITY_SCALE
                full = fleet * config.get("trade.fuel_turns")
                earned = (f.economy.get("ebitda") or [0])[-1]
                for key, value in (
                    ("cells", 1),
                    ("ships", s.get("ships", 0) or 0),
                    ("busy", s.get("ships.busy", 0) or 0),
                    ("handled", s.get("port.handled", 0) or 0),
                    ("earned", earned / year if year > 0 else 0),
                    ("rate", s.get("freight.ship_rate", 0) or 0),
                    ("fuel_low", int(ships._ship_turns(config, f) < fleet)),
                    ("fuel_gap", min(1, max(0, ships.fuel_short(config, f)) / full) if full else 0),
                ):
                    cell[key] = cell.get(key, 0) + value

        def run_turn(world):
            report = run(world)
            out["turns"] += 1
            for island in world.islands.values():
                if not island.has_economy or island.regime.get("economy") == "planned":
                    continue
                look(island, world.turn)
                for r in island.markets:
                    if r.good not in ("fuel", "coal"):
                        continue
                    lack = mk.unmet_demand(island, config, r)
                    if lack > 0:
                        key = f"{r.good}|{world.turn // 20 * 20}"
                        part = lack / max(1, lack + r.volume)
                        out["short"][key] = out["short"].get(key, 0) + part
            sea(world)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["seconds"] = round(time.time() - began)
    with open(f"{name}.why.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, arm, out["turns"], "ターン", out["seconds"], "秒 倒産の行", end=" ")
    print(len(out["fails"]), "合わない分", out["missed"])
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".why.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

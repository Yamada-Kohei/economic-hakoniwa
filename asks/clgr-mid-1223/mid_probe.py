"""途中から 4 つの切り替えを入にする確かめの台本（包み clgr-mid-1223）。

公開の世界は、もう何百ターンも動いた所で入になる。1 ターン目から入にした clgr-flow-1223 では見えない、入にした直後の
乱れを見る。

腕（--arm）:

- off: 4 つとも切
- mid: 切で回した世界を、500 ターンの組は 301、300 ターンの組は 151 ターン目の計算から 4 つとも入にする
  （market.clearance_line_rises、firms.ranch_fishery_lumber_grades、firms.grade_checks、climate.seasonal_flow）

段階と季節の流れは定義を読み込むときに入る。そこで、切の設定・定義・計算と、入の設定・定義・計算を両方読み込んでおき、
入にするターンの前で丸ごと入の物へ替える（サーバーを入の設定で起動し直したのと同じ。世界の側には何も足さない）。

数える物は clgr-flow-1223 の台本（shared_probe.py・line_part.py）のままで、{name}.probe.json に次の欄を足す
（読むだけで、計算は変えない）:

- start: 入にするターン（off も同じターンで切って数える）
- hits: 崩れの種類 → start から後に当たった島の数（前に当たった島も数え直す）
- after: start から後の和: 島×ターン・電気の不足・不足 5% 以上の島×ターン・飢えで亡くなった人
- track: start の 12 ターン前から最後まで、1 ターンずつの [ターン, 実質 GDP, 物価指数, 人口, 電気の不足の和, 不足 5% 以上の
  島, 島の数, 水力発電所の数, その生産性の和, 段階の工事を始めた数, 倒産, 撤退]
- prices: 同じターンの、機械・鋼鉄・燃料・魚・肉・木材の値段 ÷ 初めの値段（計画経済でない島の中央値）
- alive: "施設の種類|段階|借入|pre か post" → 施設×ターン（農場・牧場・漁港・林業場。段階と借入は前のターンの終わりの物。借入は
  なし・運転・建設・運転と建設。建設は、建てたときと段階の工事の融資）
- failed: "施設の種類|段階|借入|pre か post|きっかけ|遅れた融資" → 倒産した数。倒産は、どれかの融資の返済が 3 ターン続けて
  遅れたときに起きる。きっかけは、赤字で閉じる途中だったか（閉鎖の途中）、動かしている間か（動いている間）

    python mid_probe.py --arm off|mid --scenario plan --seed 1 --turns 500 --name clgm-mid-full-plan-s1
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import SEIZED, banks, facility_entity
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.turn import Engine

import line_part as lp
import shared_probe as sp

FLIP = {500: 301, 300: 151}
BEFORE = 12
SEEN = ("machinery", "steel", "fuel", "fish", "meat", "wood")
sp.ARMS["mid"] = ()  # 初めは切。切り替えは Flip がする


def build(on: tuple[str, ...], path: str | None) -> Game:
    """4 つのうち on の物だけを入にして、設定・定義・計算を読み込む。版の既定（入）には頼らない。"""
    config = load_config(path or default_config_path())
    for name in sp.SWITCHES:
        head, tail = name.split(".")
        if not isinstance(config.raw[head].get(tail), bool):
            raise SystemExit(f"{name} がこの版にない")
        config.raw[head][tail] = name in on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(
        config=config,
        defs=defs,
        registry=registry,
        engine=Engine(defs, config, registry),
        calendar=world_calendar(config),
    )


def remember(cls: type, seen: list) -> None:
    """simulate の中で作られる記録の係を seen に入れておく（入にしたときに定義を替えるため）。"""
    original = cls.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        seen.append(self)

    cls.__init__ = init


class Flip:
    """1 か月の計算をする係。mid の腕では、start のターンから入の定義と計算を使う。"""

    def __init__(self, game: Game, later: Game | None, after: After) -> None:
        self.game, self.later, self.after = game, later, after

    def run_turn(self, world: Any) -> Any:
        if self.later is not None and world.turn + 1 == self.after.start:
            self.game = self.later
            for part in self.after.parts:
                part.defs, part.config = self.game.defs, self.game.config
        self.after.before(world)
        report = self.game.engine.run_turn(world)
        self.after.count(world)
        return report

    def __getattr__(self, name: str) -> Any:
        return getattr(self.__dict__["game"].engine, name)


class Running:
    """simulate に渡す、動いているゲーム。設定と定義は、いま使っている物を見せる。"""

    def __init__(self, flip: Flip) -> None:
        self.engine = flip

    config = property(lambda self: self.engine.game.config)
    defs = property(lambda self: self.engine.game.defs)
    registry = property(lambda self: self.engine.game.registry)
    calendar = property(lambda self: self.engine.game.calendar)


def purposes(loans: list) -> str:
    """融資の使い道の名前（なし・運転・建設・運転と建設）。"""
    has = {x.purpose for x in loans}
    names = [name for key, name in ((banks.WORKING, "運転"), (banks.CONSTRUCTION, "建設")) if key in has]
    return "と".join(names) or "なし"


class After:
    """start で切った数え。どの腕も同じターンで切る（読むだけ）。"""

    def __init__(self, start: int) -> None:
        self.start = start
        self.limit = int(load_config(default_config_path()).get("loans.arrears_limit"))
        self.parts: list = []
        self.hit: set[tuple[int, str]] = set()
        self.state: dict[tuple, tuple[str, str]] = {}  # 場所 → (alive の鍵の種類・段階・借入, 遅れている融資)
        self.prices0: dict[int, dict] = {}
        self.out: dict[str, Any] = {"start": start, "hits": {}, "after": {}, "track": [], "prices": []}
        self.out |= {"failed": {}, "alive": {}}

    def install(self) -> None:
        me = self
        original = gate.Watch.hit

        def hit(watch, kind, turn, what="", since=None):
            original(watch, kind, turn, what, since)
            if turn >= me.start and (id(watch), kind) not in me.hit:
                me.hit.add((id(watch), kind))
                sp.add(me.out["hits"], kind, 1)

        gate.Watch.hit = hit

    def before(self, world: Any) -> None:
        self.state.clear()
        side = "post" if world.turn + 1 >= self.start else "pre"
        for island in world.islands.values():
            if not island.has_economy or lp.regime_of(island) == "planned":
                continue
            loans: dict[str, list] = {}
            for loan in island.loans:
                loans.setdefault(loan.borrower, []).append(loan)
            for f in island.facilities:
                if not (f.built and f.kind in sp.KINDS and fac.on_map(f)):
                    continue
                mine = loans.get(facility_entity(f.id), [])
                key = f"{f.kind}|{fac.grade_of(f)}|{purposes(mine)}"
                late = purposes([x for x in mine if x.arrears >= self.limit - 1])
                self.state[island.id, f.kind, *fac.position(f)] = (key, late)
                sp.add(self.out["alive"], f"{key}|{side}", 1)

    def count(self, world: Any) -> None:
        t, late = world.turn, world.turn >= self.start
        side = "post" if late else "pre"
        gdp = pop = cpi_sum = short_sum = made = 0.0
        n = dark = plants = works = failed = closed = 0
        ratios: dict[str, list[float]] = {g: [] for g in SEEN}
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            if island.id not in self.prices0:
                self.prices0[island.id] = dict(island.economy.prices)
            n += 1
            short = float(s.get("power.shortage", 0) or 0)
            short_sum += short
            dark += short >= sp.BLACKOUT
            cpi = float(s.get("cpi", 0) or 0)
            cpi_sum += cpi
            gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi if cpi else 0.0
            pop += sum(tile.population for tile in island.tiles)
            if late:
                sp.add(self.out["after"], "starved", int(s.get("population.starved", 0) or 0))
            closing = set()
            for f in island.facilities:
                if f.built and f.kind == sp.HYDRO:
                    plants += 1
                    made += f.economy.get("productivity", 0) / 1000
                if (f.economy.get(SEIZED) or {}).get("since") == t and not f.economy[SEIZED]["run"]:
                    closing.add((f.kind, *fac.position(f)))
            for e in island.log:
                args = e.args or {}
                works += e.kind == "grade_started"
                closed += e.kind == "facility_closed"
                if e.kind != "facility_bankrupt":
                    continue
                failed += 1
                place = (args.get("facility"), args.get("x"), args.get("y"))
                got = self.state.get((island.id, *place))
                if got is not None:
                    why = "閉鎖の途中" if place in closing else "動いている間"
                    sp.add(self.out["failed"], f"{got[0]}|{side}|{why}|{got[1]}", 1)
            if lp.regime_of(island) != "planned":
                for g in SEEN:
                    now, first = island.economy.prices.get(g), self.prices0[island.id].get(g)
                    if now and first:
                        ratios[g].append(now / first)
        if late:
            for key, v in (("island_turns", n), ("shortage", short_sum), ("blackout", dark)):
                sp.add(self.out["after"], key, v)
        if t >= self.start - BEFORE:
            row = [t, round(gdp), round(cpi_sum / n, 3) if n else 0, int(pop), round(short_sum, 4), dark, n]
            self.out["track"].append([*row, plants, round(made, 3), works, failed, closed])
            self.out["prices"].append([round(statistics.median(v), 4) if v else 0 for v in ratios.values()])


def main(argv: list[str]) -> int:
    turns, _ = lp.take(argv, "--turns")
    flip, argv = lp.take(argv, "--flip")
    name, _ = lp.take(argv, "--name")
    start = int(flip) if flip else FLIP.get(int(turns or 0))
    if start is None:
        raise SystemExit("--turns は 500 か 300 だけ（ほかのときは --flip が要る）")
    after = After(start)
    after.install()
    remember(gate.Recorder, after.parts)

    def make_game(arm: str, path: str | None) -> Running:
        later = build(sp.SWITCHES, path) if arm == "mid" else None
        return Running(Flip(build((), path), later, after))

    sp.make_game = make_game
    code = sp.main(argv)
    if os.path.exists(f"{name}.probe.json"):
        with open(f"{name}.probe.json", encoding="utf-8") as fh:
            out = json.load(fh)
        with open(f"{name}.probe.json", "w", encoding="utf-8") as fh:
            json.dump(out | after.out, fh, ensure_ascii=False)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""工事が仕上がるターンの作業員を、残りの工事の分だけ雇い、そのターンの賃金を払う切り替え（LB-51
`labor.pay_finishing_crew`。民営の工事が集める、動き出すときの手元の資金 FM-98 も一緒に変わる。台帳 W-427）を入にする前の
測り。計算は変えない（読むだけ）。

腕: --arm off（切。main の既定）、on（初めから入）、mid（切で回した世界を、途中のターンから入にする。--turns 500 なら 301、
300 なら 151 ターン目から。もう動いている公開の世界で入にするのと同じ形）。

数える物（どの腕も同じ。額はどれも、その島の物価指数で割って建国のころの値段にそろえた物）:
- world: 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）、飢えで亡くなった人。
  崩れは simulate の出力（<名前>.json）を読む
- track: ターンごとの数の並び（TRACK の順）。bankrupt は倒産した施設、closed は閉じた施設、entries は始まった民営の
  工事（新しい施設と建て増し）、crew は仕上がった工事が、そのターンにじかに雇っていた作業員の人数、crew_wages はその賃金の
  額（切では払われない分）、crew_paid はそのうち払った額、build_wages は工事の部門が払った賃金の全部、gdp_市場などは
  経済体制ごとの実質 GDP、jobless_市場などは経済体制ごとの失業率（島の平均）、islands_市場などはその体制の島の数、
  blocked は民営の施設が建たなかったわけの残っている島の数、blocked_loan はそのうち借り入れの審査（返済の余裕）に
  届かなかった島、blocked_owners は出す人のお金が足りなかった島
- opened: 新しく動き出した民営の施設ごとの [ターン, 手元のお金 ÷ 動き出した後の 1 ターンの支払い]（建て増しは入れない）
- mismatch: 入のとき、仕上がった工事の作業員の賃金が払われなかった工事の数（0 のはず）。切のときは、払われた工事の数
- short: ターンごとの [買い手のいた 島×財, うち売りが 0 だった数（品切れ）, 買いたい量のうち買えなかった割合の和, 純輸入の財の
  同じ 3 つ]。小売りは入れない。初めの 3 つは島で作ったことのある財だけ。純輸入の財 = 島で作ったことが無く、島の市場で
  売り買いされたことのある財（min-shipment-1227・price-level-1228 と同じ数え方）
- short_goods: 上の 2 つの分け（made・import）ごとに、財 → [買い手のいた 島×ターン, うち品切れ, 買えなかった割合の和, 入にする
  ターンから後の同じ 3 つ]
- broken: 倒産した施設の種類 → [初めから, 入にするターンから後]
- broken_age: 倒産した施設ごとの [ターン, 動き出してからのターン数, 1 なら閉じる途中（返済の遅れでなく、たたんで返しきれ
  なかった）]。opened に入っていない施設（建国のころからの施設や、国が建てた施設）は、ターン数が -1
- log_kinds: ログの種類ごとの数

    python finishing_crew_probe.py --arm off|on|mid --scenario plan --seed 1 --turns 500 --name fc-off-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import gate, ledger, simulate
from hakoniwa_core.economy import books, facility_entity, start
from hakoniwa_core.modules import failures, firms, labor
from hakoniwa_core.modules.construction import Construction
from hakoniwa_core.state import OWNER_PRIVATE

ARMS = ("off", "on", "mid")
SWITCH = "pay_finishing_crew"  # labor の下
FLIP = {500: 301, 300: 151}  # mid が入になるターン（--turns → このターンの計算から入）
REGIMES = ("market", "mixed", "planned")
ENTRIES = ("private_entry", "private_entry_small", "private_growth")
BLOCKS = {"loan_short_of_coverage": "blocked_loan", "owners_short": "blocked_owners"}
TRACK = (
    "gdp",
    "cpi",
    "population",
    "starved",
    "unemployment",
    "bankrupt",
    "closed",
    "entries",
    "blocked",
    *BLOCKS.values(),
    "built",
    "crew",
    "crew_wages",
    "crew_paid",
    "build_wages",
    "imports",
    "exports",
    "ships",
    "households",
    "debt_ratio",
    *(f"gdp_{name}" for name in REGIMES),
    *(f"jobless_{name}" for name in REGIMES),
    *(f"islands_{name}" for name in REGIMES),
)


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


class Record:
    def __init__(self, first: int) -> None:
        self.turn = 0
        self.start = first
        self.gdps: list[float] = []
        self.crews: dict[int, list[float]] = {}  # 島 → このターンの [人数, 賃金の額, 払った額]
        self.short: dict[int, list[float]] = {}
        self.opened: dict[tuple[int, int], int] = {}  # （島, 民営の新しい施設）→ 動き出したターン
        self.out: dict[str, Any] = {
            "start": first,
            "columns": list(TRACK),
            "turns": 0,
            "track": [],
            "opened": [],
            "mismatch": 0,
            "checked": 0,
            "starved": 0,
            "real_gdp": 0.0,
            "population": 0,
            "cpi_mean": 0.0,
            "short_goods": {"made": {}, "import": {}},
            "broken": {},
            "broken_age": [],
            "log_kinds": {},
        }

    def install(self) -> None:
        me = self
        pay = labor.pay_crew
        complete = Construction._complete
        paid: dict[tuple[int, int], int] = {}  # （島, 工事）→ 仕上げの前に払った賃金

        def pay_crew(island: Any, ctx: Any, site: Any) -> None:
            if not island.has_economy:
                return pay(island, ctx, site)
            before = books.sector(island, books.CONSTRUCTION).get("wages", 0)
            pay(island, ctx, site)
            after = books.sector(island, books.CONSTRUCTION).get("wages", 0)
            paid[island.id, site.id] = after - before

        def completed(island: Any, f: Any, ctx: Any) -> Any:
            # 建て増す施設がもう無い建て増しは、新しい施設としてもう 1 度ここを通る。賃金は初めの 1 度だけ数える
            if island.has_economy:
                me.finished(island, f, ctx, paid.pop((island.id, f.id), None))
            return complete(island, f, ctx)

        labor.pay_crew = pay_crew
        Construction._complete = staticmethod(completed)
        fail = failures.bankrupt

        def bankrupt(island: Any, ctx: Any, f: Any, run: Any = None) -> None:
            since = me.opened.get((island.id, f.id))
            age = me.turn - since if since is not None else -1
            me.out["broken_age"].append([me.turn, age, int(run is False)])
            fail(island, ctx, f, run)

        failures.bankrupt = firms.bankrupt = bankrupt
        watch = gate.Recorder._watch

        def watched(gatekeeper: Any, island: Any, turn: int, rec: Any, w: Any) -> None:
            watch(gatekeeper, island, turn, rec, w)
            row = me.short.setdefault(turn, [0, 0, 0.0, 0, 0, 0.0])
            for m in island.markets:
                known = m.good in w.made or m.good in w.traded
                if m.good == gatekeeper.retail or m.demand <= 0 or not known:
                    continue
                left = m.demand - m.volume if m.unmet is None else m.unmet
                missed = min(1.0, max(0.0, left / m.demand))
                side, at = ("made", 0) if m.good in w.made else ("import", 3)
                cell = me.out["short_goods"][side].setdefault(m.good, [0, 0, 0.0, 0, 0, 0.0])
                for k, n in enumerate((1, int(m.supply <= 0), missed)):
                    row[at + k] += n
                    cell[k] += n
                    cell[3 + k] += n * int(turn >= me.start)

        gate.Recorder._watch = watched

    def finished(self, island: Any, f: Any, ctx: Any, got: int | None) -> None:
        """工事 f が仕上がる直前（賃金を払う切り替えが入なら、払った後）。got は払った賃金（None なら、もう数えた）。"""
        eco = island.economy
        wages = f.workers * f.economy.get("wage", 0) if got is not None else 0
        if got is not None:
            row = self.crews.setdefault(island.id, [0, 0, 0])
            for k, n in enumerate((f.workers, wages, got)):
                row[k] += n
        if wages > 0:
            self.out["checked"] += 1
            on = ctx.config.get(f"labor.{SWITCH}")
            self.out["mismatch"] += int((got > 0) != bool(on))
        if f.owner == OWNER_PRIVATE and fac.EXPANDS not in f.ext and f.ext.get("private_entry"):
            self.opened[island.id, f.id] = self.turn
            wage = eco.average_wage
            cost = start.operating_cost(ctx.defs, ctx.config, f, dict(eco.prices), wage, 0)
            if cost > 0:
                money = ledger.money(island, facility_entity(f.id))
                self.out["opened"].append([self.turn, round(money / cost, 2)])

    def after(self, world: Any, config: Any) -> None:
        out = self.out
        row = dict.fromkeys(TRACK, 0.0)
        cpis: list[float] = []
        jobless: list[float] = []
        debts: list[float] = []
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            cpi = float(s.get("cpi", 0) or 0)
            for entry in island.log:
                add(out["log_kinds"], entry.kind, 1)
                row["bankrupt"] += int(entry.kind == "facility_bankrupt")
                row["closed"] += int(entry.kind == "facility_closed")
                row["entries"] += int(entry.kind in ENTRIES)
                if entry.kind == "facility_bankrupt":
                    kind = str(entry.args.get("facility", "?"))
                    cell = out["broken"].setdefault(kind, [0, 0])
                    cell[0] += 1
                    cell[1] += int(self.turn >= self.start)
            row["starved"] += int(s.get("population.starved", 0) or 0)
            row["population"] += sum(tile.population for tile in island.tiles)
            row["ships"] += float(s.get("ships", 0) or 0)
            row["built"] += sum(1 for f in island.facilities if f.built)
            rate = float(s.get("unemployment", 0) or 0)
            jobless.append(rate)
            name = island.regime.get("economy")
            row[f"jobless_{name}"] += rate
            row[f"islands_{name}"] += 1
            debts.append(float(s.get("debt_ratio", 0) or 0))
            block = island.economy.finance.get("entry_block")
            row["blocked"] += int(bool(block))
            if block and block["reason"] in BLOCKS:
                row[BLOCKS[block["reason"]]] += 1
            crew = self.crews.pop(island.id, (0, 0, 0))
            row["crew"] += crew[0]
            if not cpi:
                continue
            cpis.append(cpi)
            gdp = float(s.get("gdp", 0) or 0)
            household = sum(ledger.money(island, f"hh:{n}") for n in island.economy.households)
            money = {
                "gdp": gdp,
                f"gdp_{name}": gdp,
                "imports": float(s.get("trade.imports", 0) or 0),
                "exports": float(s.get("trade.exports", 0) or 0),
                "crew_wages": crew[1],
                "crew_paid": crew[2],
                "build_wages": books.sector(island, books.CONSTRUCTION).get("wages", 0),
                "households": household,
            }
            for key, value in money.items():
                row[key] += value * 100.0 / cpi
        self.crews.clear()
        row["cpi"] = sum(cpis) / len(cpis) if cpis else 0.0
        row["unemployment"] = sum(jobless) / len(jobless) if jobless else 0.0
        for name in REGIMES:
            row[f"jobless_{name}"] /= max(1, row[f"islands_{name}"])
        row["debt_ratio"] = sum(debts) / len(debts) if debts else 0.0
        self.gdps.append(row["gdp"])
        out["turns"] += 1
        out["starved"] += int(row["starved"])
        out["real_gdp"] = sum(self.gdps[-50:]) / len(self.gdps[-50:])
        out["population"] = int(row["population"])
        out["cpi_mean"] = row["cpi"]
        out["track"].append([round(row[name], 5) for name in TRACK])

    def finish(self) -> None:
        turns = range(1, self.out["turns"] + 1)
        self.out["short"] = [
            [round(x, 3) for x in self.short.get(t, [0, 0, 0.0, 0, 0, 0.0])] for t in turns
        ]
        for goods in self.out["short_goods"].values():
            for good, cell in goods.items():
                goods[good] = [round(x, 3) for x in cell]


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit(f"--arm {'|'.join(ARMS)} と --name が要る")
    flip, rest = take(rest, "--flip")
    turns, _ = take(rest, "--turns")
    first = int(flip) if flip else FLIP.get(int(turns or 0))
    if first is None:
        raise SystemExit(f"--turns {'・'.join(map(str, FLIP))} だけ（ほかのときは --flip が要る）")
    if not hasattr(start, "opening_turns"):
        raise SystemExit("切り替えの入っていない版（economy/start.py に opening_turns が無い）")
    record = Record(first)
    record.install()
    original = simulate.load_game

    def load_game(path: Any = None) -> Any:
        game = original(path)
        settings = game.config.raw["labor"]
        if settings.get(SWITCH) is not False:
            raise SystemExit(f"labor.{SWITCH} が初めから入（切の腕が切にならない）")
        settings[SWITCH] = arm == "on"
        run = game.engine.run_turn

        def run_turn(world: Any) -> Any:
            record.turn = world.turn + 1
            if arm == "mid" and record.turn == first:
                settings[SWITCH] = True
                record.out["flipped"] = record.turn
            report = run(world)
            record.after(world, game.config)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main([*rest, "--gate", "--out", f"{name}.json"])
    if record.out["turns"]:
        record.finish()
    out = {"arm": arm, "args": rest, **record.out}
    with open(f"{name}.fc.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    keys = ("real_gdp", "population", "mismatch", "checked")
    print("simulate の戻り値", code, arm, json.dumps({k: out[k] for k in keys}))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(f"{name}{x}") for x in (".json", ".fc.json")) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

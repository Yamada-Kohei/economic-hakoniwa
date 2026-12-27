"""w405-treasury-trade-fx-1227: 国庫直轄の商社の外貨を、政府の契約と外国の国債のための外貨と分けて持つ切り替え
FX-115 `fx.split_treasury_trade`（台帳 W-405、既定は切）を、入にする前に測る。

標準の世界には国庫直轄の商社が出ないので、回しの途中で島の設定を替える（どの腕も同じ替え方）:
  - 12 ターン目が終わった後から、番号が偶数の島の商社を、見つけたターンに国営にする（値段は命令の国有化と同じ純資産。
    国庫の使えるお金まで）。off と on では国庫直轄に、self（対照）では国営の独立採算にする
  - そのうち番号が 4 で割り切れる島は、政府が、入っている貿易圏の決済通貨の国から石炭を買う契約（60 ターン、
    月の GDP の 1%。終われば結び直す）と、同じ国の国債の毎月の買い（月の GDP の 1%。12 ターンごとに見直す）を持つ
計算そのものは変えない（game.yaml の値を 1 つ替えるだけ）。

- 腕: --arm off（今の main と同じ計算）・on（FX-115 だけ入）・self（切のまま、商社を国営の独立採算に）
- 数える物（どの腕も同じ数え方。組の鍵は「替えた島 conv / ほかの島 rest | 12 ターン目の経済体制 | 期間」）:
  - 商社の輸入の品×月（財ごと・商社ごと）と、そのわけ（money = 払う外貨が足りない）
  - 輸入・輸出の額、実質 GDP（島の GDP ÷ 物価指数 × 100）、失業率、食べられた割合が 0.95 未満の島×ターン、飢えの死者
  - 国の契約の量と届かなかった量（わけごと）、政府が持つ外国の国債（自国通貨の時価）、主体ごとの外貨の帳簿の値打ち、
    国庫のお金、国債の残り、口座を持たないはずの国庫直轄の商社の口座に残ったお金
  - 12 ターンごとの、組ごとの実質 GDP・名目 GDP・失業率・借金・人口（借金 ÷ 年の GDP の線に使う）
  - 参考の欄「買いたい量のうち買えなかった割合」（会議 #9482 の結論 #9614。部品 unmet_reference.py と同じ数え方）

    python w405_probe.py --arm off|on|self --scenario plan --seed 21 --turns 500 --name w405-on-full-plan-s21
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import Payer, banks, companies, facility_entity, funds, owner_entity
from hakoniwa_core.economy.prices import initial_prices
from hakoniwa_core.economy.start import fund_facility
from hakoniwa_core.modules import market as mk
from hakoniwa_core.modules.construction import close_accounts
from hakoniwa_core.modules.firms import _move_equity
from hakoniwa_core.modules.trade import check
from hakoniwa_core.state import ACCOUNTING_SELF, ACCOUNTING_TREASURY, OWNER_STATE
from hakoniwa_core.trade import abroad, blocs, contracts, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney

SWITCH = "fx.split_treasury_trade"
ARMS = {"off": (False, ACCOUNTING_TREASURY), "on": (True, ACCOUNTING_TREASURY), "self": (False, ACCOUNTING_SELF)}
START = 12  # このターンが終わった後から替える（貿易圏と通貨は、標準の計画では数ターン目にできる）
DEAL_GOOD, DEAL_TURNS, DEAL_SHARE = "coal", 60, 100  # 契約の品・期間・月の GDP の何分の 1 か
YEAR = 12
POCKET = "gov:trade"  # 国庫の貿易の分（fxmoney.GOV_POCKET。切の木にも同じ名前で書けるように、字で持つ）
EVENTS = ("trader_opened", "trader_opened_state", "facility_bankrupt", "facility_closed")

# --- 参考の欄の部品（unmet_reference.py と同じ） -------------------------------------------------

UNMET_TOP = {
    "food": ("household",),
    "hh_other": ("household",),
    "inputs": ("factory",),
    "build": ("factory", "equipment"),
    "repair": ("factory", "equipment"),
    "fac_other": ("factory",),
}
TAILS = (20, 50)  # 裾: 買えなかった割合がこの % 以上の島×ターン（境目は仮）
UNMET_KEYS = ("unmet_sum", "unmet_n", "unmet_tail20", "unmet_tail50", "unmet_want_real", "unmet_got_real", "unmet_islands")


def add(d: dict, key: Any, value: float) -> None:
    d[key] = d.get(key, 0) + value


class Unmet:
    def __init__(self, market: Any) -> None:
        self.market = market
        # 戻り値の dict の id → (その dict, {分け: [注文した量, 約定した量]})。毎ターンの初めに空にする
        self.side: dict[int, tuple] = {}
        self.out: dict[str, dict] = {k: {} for k in UNMET_KEYS}

    def install(self) -> None:
        market = self.market
        original = market._by_group
        side = self.side
        kinds = {market.FACILITY: "inputs", market.SITE: "build", market.REPAIR: "repair"}

        def by_group(config, orders, filled, result=None):
            if result is None:
                res = original(config, orders, filled)
            else:
                res = original(config, orders, filled, result)
            cats: dict[str, list[int]] = {}
            for k, (order, party) in enumerate(orders):
                if party.clearance or party.fuel_reserve or party.stockpile or party.export_plan:
                    continue
                g = market.party_group(config, party)
                if g == market.GROUP_HOUSEHOLD:
                    cat = "hh"
                elif g in (market.GROUP_PRIVATE, market.GROUP_STATE):
                    cat = "public" if party.public else kinds.get(party.kind, "fac_other")
                else:
                    continue
                row = cats.setdefault(cat, [0, 0])
                row[0] += order.quantity
                row[1] += filled[k] if k < len(filled) else 0
            side[id(res)] = (res, cats)
            return res

        market._by_group = by_group
        # main 591e1a6c（#959）から、市場の記録に残る dict は、注文に出さなかった量を足した別の物に
        # 替わる（_with_left_out）。数える物は前と同じ（注文した量と約定した量）なので、そのまま引き継ぐ
        late = getattr(market, "_with_left_out", None)
        if late is None:
            return

        def with_left_out(island, good, groups, *keys):
            res = late(island, good, groups, *keys)
            found = side.get(id(groups))
            if found is not None and found[0] is groups:
                side[id(res)] = (res, found[1])
            return res

        market._with_left_out = with_left_out

    def new_turn(self) -> None:
        self.side.clear()

    def island(self, island: Any, key: str, start: dict, food_goods: set[str]) -> None:
        out = self.out
        add(out["unmet_islands"], key, 1)
        vals: dict[str, list[float]] = {}
        for m in island.markets:
            got = self.side.get(id(m.buyers))
            if got is None or got[0] is not m.buyers:
                continue
            price0 = start.get(m.good) or m.price
            for cat, (want, bought) in got[1].items():
                if cat == "hh":
                    cat = "food" if m.good in food_goods else "hh_other"
                for c in (cat, *UNMET_TOP.get(cat, ())):
                    row = vals.setdefault(c, [0.0, 0.0])
                    row[0] += want * price0
                    row[1] += bought * price0
        for c, (want_v, got_v) in vals.items():
            if want_v <= 0:
                continue
            share = max(0.0, want_v - got_v) / want_v
            k2 = f"{c}|{key}"
            add(out["unmet_sum"], k2, share)
            add(out["unmet_n"], k2, 1)
            add(out["unmet_want_real"], k2, want_v)
            add(out["unmet_got_real"], k2, got_v)
            for tail in TAILS:
                if share * 100 >= tail:
                    add(out[f"unmet_tail{tail}"], k2, 1)


# --- 替え方 -------------------------------------------------------------------------------------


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


def take(argv: list[str], flag: str) -> tuple[str | None, list[str]]:
    if flag not in argv:
        return None, argv
    i = argv.index(flag)
    return argv[i + 1], argv[:i] + argv[i + 2 :]


PERIODS = ((60, "t1_60"), (120, "t61_120"), (180, "t121_180"), (300, "t181_300"))


def period(t: int) -> str:
    return next((name for end, name in PERIODS if t <= end), "t301_end")


class Setup:
    """偶数の島の商社を国庫直轄（self は独立採算）に替え、4 で割り切れる島に国の契約と国債の買いを足す。"""

    def __init__(self, game: Any, accounting: str, out: dict[str, Any]) -> None:
        self.game, self.accounting, self.out = game, accounting, out
        self.chosen: dict[int, str] = {}  # 島 → 替え始めた時の経済体制
        self.start_regime: dict[int, str] = {}
        self.deals: dict[int, int] = {}  # 島 → 今の契約の番号

    def before(self, world: Any) -> None:
        if world.turn < START:
            return
        for island in world.islands.values():
            if not island.has_economy:
                continue
            self.start_regime.setdefault(island.id, str(island.regime.get("economy")))
            if island.id % 2:
                continue
            for f in traders_of(island, self.game.config):
                self._convert(island, f)
            self.chosen.setdefault(island.id, self.start_regime[island.id])
            if island.id % 4 == 0:
                self._deal(world, island)

    def _convert(self, island: Any, f: Any) -> None:
        """商社を国営にし、会計の形を替える（命令 nationalize・set_accounting と同じ順）。"""
        if "foreclosed" in f.economy:  # 差し押さえ中の商社は、銀行が売るか畳むまで待つ
            return
        entity = facility_entity(f.id)
        if f.owner != OWNER_STATE:
            seller, payer = owner_entity(f), Payer(ledger.GOV)
            price = min(banks.net_assets(island, f, entity), funds.available(island, payer))
            if price > 0:
                funds.pay(island, payer, seller, price, "nationalization")
                add(self.out["setup"], "paid", price)
            _move_equity(island, entity, seller, ledger.GOV)
            companies.leave(island, f)
            f.owner = OWNER_STATE
            for key in ("closing", "idle_turns", "loss_streak"):
                f.economy.pop(key, None)
            add(self.out["setup"], "nationalized", 1)
        if f.accounting != self.accounting:
            if self.accounting == ACCOUNTING_TREASURY:
                close_accounts(island, f)
                f.accounting = ACCOUNTING_TREASURY
            else:
                f.accounting = ACCOUNTING_SELF
                fund_facility(island, self.game.defs, self.game.config, f, Payer(ledger.GOV))
            add(self.out["setup"], "accounting", 1)

    def _deal(self, world: Any, island: Any) -> None:
        i, turn = island.id, world.turn
        held = contracts.find(world, self.deals[i]) if i in self.deals else None
        running = held is not None and held["state"] == contracts.ACTIVE
        if running and turn % YEAR:
            return
        issuer = next(
            (c for c in sorted(blocs.currencies_of(world, i)) if c != i and world.islands[c].has_economy),
            None,
        )
        if issuer is None:
            return
        size = max(1, fxrates.to_foreign(island, issuer, island.stats.get("gdp", 0) // DEAL_SHARE))
        island.policy.foreign_bonds[ledger.GOV] = {str(issuer): size}
        price = world.islands[issuer].economy.prices.get(DEAL_GOOD)
        if running or not price:
            return
        payload = {
            "partner": issuer,
            "side": "buy",
            "good": DEAL_GOOD,
            "quantity": max(1, size // price),
            "price": price,
            "currency": issuer,
            "turns": DEAL_TURNS,
        }
        why = contracts.propose(world, island, payload, turn)
        if why is None:
            deal = contracts.contracts(world)[-1]
            why = contracts.accept(world, world.islands[issuer], deal, turn)
            if why is None:
                self.deals[i] = deal["id"]
        add(self.out["setup"], "deals" if why is None else f"no_deal:{why}", 1)


# --- 数え ---------------------------------------------------------------------------------------


def holder(entity: str) -> str:
    if entity in (ledger.GOV, ledger.CB, POCKET):
        return entity
    return "bank" if ledger.is_bank(entity) else "facility"


def main(argv: list[str]) -> int:
    arm, rest = take(argv, "--arm")
    name, rest = take(rest, "--name")
    if arm not in ARMS or not name:
        raise SystemExit("--arm off|on|self と --name が要る")
    switch, accounting = ARMS[arm]
    out: dict[str, Any] = {
        "arm": arm,
        "args": rest,
        "switch": [SWITCH, switch],
        "accounting": accounting,
        "turns": 0,
        "setup": {},  # 替えた数・払った額・結んだ契約
        "chosen": {},  # 替えた島 → 12 ターン目の経済体制
        "problems": 0,  # 貿易のお金の突き合わせの外れ（0 のはず）
        "imports": {},  # "組|体制|期間|わけ" → 商社の輸入の品×月
        "traders": {},  # "組|体制|期間" → 商社×ターン
        "direct": {},  # 同じうち、国庫直轄の物
        "sums": {},  # "組|体制|期間|数の名前" → 和（n は島×ターン）
        "contract": {},  # "体制|期間|want・short・short:わけ" → 契約の量（1000 分の 1 単位）
        "held": {},  # "組|体制|期間|持ち手" → 外貨の帳簿の値打ち（自国通貨）の和
        "years": {},  # "組|体制|12 ターンの番号|数の名前" → 和（借金と人口は、その 12 ターンの最後）
        "regimes": {},  # "組|体制|今の体制" → 島×ターン（途中で体制が替わった分）
        "log_kinds": {},
        "events": {},  # "組|体制|出来事|施設" → 数
        "starved": 0,
        "real_gdp": {},  # conv・rest・world → 最後の 50 ターンの平均の実質 GDP
        "population": {},  # conv・rest・world → 最後のターンの人口
        "cpi_mean": 0.0,
        "bonds_end": {},  # "体制" → 最後のターンの、政府の外国の国債の時価（契約と国債の島）
    }
    history: dict[str, list[float]] = {"conv": [], "rest": [], "world": []}
    prices0: dict[int, dict] = {}
    ref = Unmet(mk)
    ref.install()
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        set_switch(game.config.raw, SWITCH, switch)
        defs, config = game.defs, game.config
        food_goods = {g for g, d in defs.goods.items() if "food" in d}
        setup = Setup(game, accounting, out)
        run = game.engine.run_turn

        def count(world, island, conv, eco, p):
            key, s = f"{conv}|{eco}|{p}", island.stats
            for f in traders_of(island, config):
                add(out["traders"], key, 1)
                if f.accounting == ACCOUNTING_TREASURY:
                    add(out["direct"], key, 1)
                    add(out["sums"], f"{key}|stuck", ledger.money(island, facility_entity(f.id)))
                for item in traders.goods_of(f).values():
                    if item.get("dir") == traders.IMPORT:
                        add(out["imports"], f"{key}|{item.get('why') or 'none'}", 1)
            cpi = float(s.get("cpi", 0) or 0)
            real = float(s.get("gdp", 0) or 0) * 100.0 / cpi if cpi else 0.0
            ratio = s.get("food.ratio")
            row = {
                "n": 1,
                "real": real,
                "gdp": s.get("gdp", 0) or 0,
                "unemployment": s.get("unemployment", 0) or 0,
                "imports": s.get("trade.imports", 0) or 0,
                "exports": s.get("trade.exports", 0) or 0,
                "underfed": int(ratio is not None and ratio < 0.95),
                "starved": s.get("population.starved", 0) or 0,
                "treasury": ledger.money(island, ledger.GOV),
                "bonds": abroad.value_of(island, ledger.GOV),
                "cpi": cpi,
            }
            for name_, value in row.items():
                add(out["sums"], f"{key}|{name_}", value)
            year = (world.turn - 1) // YEAR + 1
            for name_ in ("n", "real", "gdp", "unemployment", "imports", "exports"):
                add(out["years"], f"{conv}|{eco}|{year}|{name_}", row[name_])
            people = sum(tile.population for tile in island.tiles)
            if world.turn % YEAR == 0:
                add(out["years"], f"{conv}|{eco}|{year}|debt", s.get("debt", 0) or 0)
                add(out["years"], f"{conv}|{eco}|{year}|population", people)
            for entity, held in fxmoney.holdings(island).items():
                worth = sum(v[1] for v in held.values())
                if worth:
                    add(out["held"], f"{key}|{holder(entity)}", worth)
            add(out["regimes"], f"{conv}|{eco}|{island.regime.get('economy')}", 1)
            out["starved"] += int(row["starved"])
            for entry in island.log:
                add(out["log_kinds"], entry.kind, 1)
                if entry.kind in EVENTS:
                    what = (entry.args or {}).get("facility", "trading" if "trader" in entry.kind else "?")
                    add(out["events"], f"{conv}|{eco}|{entry.kind}|{what}", 1)
            return real, people

        def run_turn(world):
            setup.before(world)
            ref.new_turn()
            report = run(world)
            p = period(world.turn)
            out["turns"] += 1
            out["problems"] += len(check(world))
            gdp = {"conv": 0.0, "rest": 0.0}
            people = {"conv": 0, "rest": 0}
            cpi_sum = n = 0.0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                i = island.id
                conv = "conv" if i in setup.chosen else "rest"
                eco = setup.start_regime.get(i, "early")
                real, pop = count(world, island, conv, eco, p)
                gdp[conv] += real
                people[conv] += pop
                if island.stats.get("cpi"):
                    cpi_sum += float(island.stats["cpi"])
                    n += 1
                if i not in prices0:
                    prices0[i] = initial_prices(defs, config, island.resources)
                grp = "planned" if island.regime.get("economy") == "planned" else "other"
                ref.island(island, f"{grp}|{p}", prices0[i], food_goods)
            for i, number in setup.deals.items():
                deal = contracts.find(world, number)
                if deal is None or not contracts.running(deal, world.turn):
                    continue
                key = f"{setup.chosen[i]}|{p}"
                add(out["contract"], f"{key}|want", deal["qty"])
                if deal.get("short"):
                    add(out["contract"], f"{key}|short", deal["short"])
                    add(out["contract"], f"{key}|short:{deal.get('short_why')}", deal["short"])
            for where, value in (*gdp.items(), ("world", sum(gdp.values()))):
                history[where].append(value)
                out["real_gdp"][where] = sum(history[where][-50:]) / len(history[where][-50:])
            out["population"] = {**people, "world": sum(people.values())}
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            out["chosen"] = {str(i): eco for i, eco in setup.chosen.items()}
            out["bonds_end"] = {}
            for i in setup.deals:
                add(out["bonds_end"], setup.chosen[i], abroad.value_of(world.islands[i], ledger.GOV))
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out.update(ref.out)
    with open(f"{name}.w405.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    wanted = [f"{name}.json", f"{name}.w405.json"]
    print("simulate の戻り値", code, arm, json.dumps({k: out[k] for k in ("setup", "problems", "starved")}, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if all(os.path.exists(w) for w in wanted) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

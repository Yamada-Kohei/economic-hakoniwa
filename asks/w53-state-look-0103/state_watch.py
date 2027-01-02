"""国営企業の上場と国の持ち株（台帳 W-53 の段 2a）を、読むだけで数える。計算は変えない。

    out = state_watch.install(on)   # simulate を回す前に 1 回。on なら切り替えを入にする
    state_watch.save(out, name)     # 終わった後に {name}.state.json を書く

書く物:

- blocks: "体制|50 ターンの区切り" → ITEMS の順の和（島×ターン。経済のある島だけ）
- logs: "体制|50 ターンの区切り" → ログの種類ごとの件数（LOGS）と、命令ごとの「済んだ・断られた」
- firms: "島/番号" → 国営の株式会社になった会社の記録（ROW の順。なったターンから 36 か月までは 1 ターンずつ、
  その後は 12 か月ごと）
- bad: 名簿が合わない・国の持ち分と印が食い違う、の件数
"""

from __future__ import annotations

import json
from functools import partial
from typing import Any

from hakoniwa_core import autoplan, ledger
from hakoniwa_core.economy import books, shares, stocks
from hakoniwa_core.economy import companies as co
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.turn.engine import Engine

BLOCK = 50
ITEMS = (
    "島×ターン",
    "財政再建をしている",
    "返す力の比 0.3 以上",
    "取引所がある",
    "取引所が動いている",
    "取引所の利益の和",
    "国営の上場企業の数",
    "ほかの上場企業の数",
    "国の株を売った代金 ÷ GDP の和",
    "国の増資 ÷ GDP の和",
    "国に入る配当 ÷ GDP の和",
    "国の収入（国債ぬき）÷ GDP の和",
    "利払い ÷ GDP の和",
    "借金 ÷ 年の GDP の和",
    "家計の買った物 ÷ GDP の和",
    "失業率の和",
    "破綻していない銀行の数",
)
LOGS = (
    "state_firm_listed",
    "state_stake_reached",
    "state_firm_supported",
    "state_control_lost",
    "state_control_gained",
    "stock_listed",
    "stock_offered",
    "stock_offered_part",
    "stock_delisted",
    "exchange_opened",
    "exchange_opened_state",
    "facility_started",
    "facility_bankrupt",
    "facility_closed",
    "private_entry",
    "private_entry_small",
    "firm_bankrupt",
    "bank_failed_capital",
    "bank_failed_liquidity",
)
ORDERS = ("open_stock_exchange", "list_state_firm", "set_state_stake")
ROW = (
    "ターン",
    "印（国営）",
    "上場している",
    "1 株の値段",
    "国の株",
    "出した株",
    "建った施設の数",
    "会社の 12 か月の利益",
    "業種",
)


def _number(stats: dict[str, Any], key: str) -> float:
    return float(stats.get(key) or 0)


def _share(gdp: float, value: float) -> float:
    return value / gdp if gdp > 0 else 0.0


def install(on: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"items": ITEMS, "row": ROW, "on": on, "blocks": {}, "logs": {}}
    out["firms"], out["bad"] = {}, {}
    run = Engine.run_turn

    def note(kind: str) -> None:
        out["bad"][kind] = out["bad"].get(kind, 0) + 1

    def record(engine, world) -> None:
        defs, config = engine.defs, engine.config
        block = (world.turn - 1) // BLOCK * BLOCK
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            get = partial(_number, s)
            key = f"{island.regime.get('economy')}|{block}"
            gdp = get("gdp")
            per = partial(_share, gdp)
            year = sum(island.economy.gdp_history[-12:]) or 0
            venue = stocks.exchange(island, config)
            gains = {b.facility: b.items.get(books.PROFIT, 0) for b in island.books}
            listed = stocks.listed(island)
            firms = island.economy.firms
            run_by_state = {n for n in listed if firms[str(n)].get(co.STATE_RUN)}
            incomes = sum(
                v
                for k, v in s.items()
                if k.startswith("fiscal.in.") and not k[10:].startswith(("bond", "cb_"))
            )
            values = (
                1,
                autoplan._consolidating(island, config),
                get("bonds.burden") >= 0.3,
                venue is not None,
                stocks.exchange_open(island, defs, config, world.turn),
                gains.get(venue.id, 0) if venue is not None else 0,
                len(run_by_state),
                len(listed) - len(run_by_state),
                per(get("stocks.state_sales")),
                per(get("stocks.state_capital")),
                per(get("fiscal.in.dividend")),
                per(incomes),
                per(get("fiscal.out.bond_interest")),
                get("debt") / year if year > 0 else 0,
                per(get("gdp.spend.households")),
                get("unemployment"),
                get("banks"),
            )
            row = out["blocks"].setdefault(key, [0.0] * len(ITEMS))
            for k, v in enumerate(values):
                row[k] += float(v)
            logs = out["logs"].setdefault(key, {})
            for entry in island.log:
                name = entry.kind
                if name in ("order_done", "order_failed"):
                    if entry.args.get("order") not in ORDERS:
                        continue
                    name = f"{name[6:]}:{entry.args['order']}:{entry.args.get('reason', '')}"
                elif name not in LOGS:
                    continue
                logs[name] = logs.get(name, 0) + 1
            for _ in shares.problems(island):
                note("名簿が合わない")
            for number, rec in firms.items():
                if rec[co.OWNER] != OWNER_PRIVATE:
                    continue
                held, issued = shares.held(rec, ledger.GOV), shares.issued(rec)
                state = bool(rec.get(co.STATE_RUN))
                if state != (held * 2 > issued > 0) and (state or on):
                    note("過半と印が食い違う")
                name = f"{island.id}/{number}"
                if not state and name not in out["firms"]:
                    continue
                rows = out["firms"].setdefault(name, [])
                if rows and world.turn - rows[0][0] > 36 and (world.turn - rows[0][0]) % 12:
                    continue
                members = co.members(island, int(number))
                rows.append(
                    [
                        world.turn,
                        int(state),
                        int(shares.is_listed(rec)),
                        rec.get(stocks.PRICE),
                        held,
                        issued,
                        sum(1 for f in members if f.built),
                        sum(rec.get(stocks.EARNINGS, [])[-12:]),
                        co.sector_of(defs, members[0].kind) if members else None,
                    ]
                )

    def turned(self, world, *args, **kwargs):
        market = self.config.raw["stocks"]
        if "state_firms" not in market:
            raise SystemExit("切り替え stocks.state_firms の無い版（差分が当たっていない）")
        market["state_firms"]["enabled"] = on
        result = run(self, world, *args, **kwargs)
        record(self, world)
        return result

    Engine.run_turn = turned
    return out


def save(out: dict[str, Any], name: str) -> None:
    for row in out["blocks"].values():
        row[:] = [round(v, 5) for v in row]
    with open(f"{name}.state.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))

"""倒産した会社の歯止めを入にすると品切れの月が増えるわけを見る、記録だけの回し（2026-12-27）。

switches-short-1227 と同じ台本（switches_short.py）・同じ版・同じ世界を回し、記録だけを足す
（計算は変えない。.json と .sh.json は switches-short-1227 の同じ腕・同じ世界と同じになる）。
腕（--arm）:
- off: 3 つとも切（switches_short.py と同じ）
- rl: 管財人の歯止めと資金計画だけ入（switches_short.py と同じ）
- u12: rl の、賃金を払えない月を数えて清算に移すまで（firms.receiver_limits.unpaid_turns）を、
  3 か月から、ふつうの撤退の決まり（firms.exit_loss_turns・exit_idle_turns）と同じ 12 か月にする
- lim: 歯止めと期限（BK-56・FM-78）だけ入（資金計画と賃金を払えない管財の清算 BK-57・FM-79・
  FM-80 は切）

足して書く物: {name}.why.json

- life: "島|施設" → {k 種類, o 初めの持ち主（p 民営・s 国営）, b 初めて見たターン, up 建ったターン,
  r [[ターン, 作り方], …]（替わるたび）, e [[ターン, 出来事, …], …], on {年: 動いた月の数},
  rn {年: 管財人が動かすことになっていた月の数}, ro {年: そのうち動いた月の数}}
  出来事: seize（倒産。3 つ目は管財人が動かすか、4 つ目はその時の止まったわけ）・conv（清算に
  移った。3 つ目はわけ、4 つ目は次の支払いに足りない額、5 つ目は期限で数える元金、6 つ目は銀行が
  貸せる額、7 つ目は枠の残り、8 つ目は今の値段で変動費の利益が出ているか）・sold（買い手がついた。
  3 つ目は動いていたか）・state（国へ移った）・owner（持ち主が替わった）・end（無くなった。3 つ目は
  わけ）
  清算のわけ: short（期限で、次の支払いに足りない）・debt（期限で、払えるが元金が残る）・
  interest（期限で、未収の利子だけ残る）・wage（賃金か税の未払いが続いた）
- gone: 品切れ（switches_short.py の gone と同じ数え方）の [ターン, 島, 財, [[施設, 動いたか, 様子,
  止まったわけ], …]]。様子: "" ふつう・c 閉じる途中・r 管財人が動かすことになっている・
  w 清算の途中・x 閉鎖の途中で倒産した・b 工事中
- flow: 1 ターンごとの数（名前は flow_columns。島の和）
- macro: 12 ターンごとの、島ごとの数（名前は macro_columns）
- block: "年|わけ|施設" → 民営の工場が建たなかったわけの島×ターンの数
- values: 回した時の設定の値
- refused: "年|わけ|施設|未払いがあるか" → 管財人の施設の、来月の支払いに預金が足りなかった月の数。
  わけ: loss（今の値段で変動費の利益が出ない）・frame（枠を超える）・bank（銀行に貸せる額がない）・
  lent（全額を借りられた）

    python receiver_why.py --arm rl --scenario plan --seed 61 --turns 300 --islands 24 \\
        --name rw-rl-plan-s61
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import switches_short as short_run
from hakoniwa_core import gate, ledger
from hakoniwa_core.economy import SEIZED, banks, facility_entity, household, receivership

FLOWS = (
    "firms.entered",
    "firms.resold",
    "firms.closed",
    "firms.bankrupt",
    "firms.demolished",
    "firms.abandoned",
    "firms.receiver_converted",
    "firms.receiver_unpaid",
    "receivership.unfunded",
    "receivership.relapsed",
    "receivership.written_down",
)
MACRO = (
    "turn",
    "island",
    "worth",  # 銀行の自己資本
    "room",  # 規制の内で銀行が新しく貸せる額
    "loans",  # 銀行の融資
    "receiver_loans",  # うち管財人の運転資金
    "households",  # 家計の預金
    "government",  # 政府の預金
    "wage",
    "private",  # 民営の施設（建った物）
    "state",
    "sites",  # 民営の工事
    "receivers",  # 管財人が動かすことになっている施設
    "winding",  # 清算の途中と、閉鎖の途中で倒産した施設
)


def year_of(turn: int) -> int:
    return (turn - 1) // 12


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    arm = argv[argv.index("--arm") + 1]
    values: dict[str, int] = {}
    if arm in ARMS:
        short_run.ARMS[arm], values = ARMS[arm]
    load = short_run.load_config

    def loaded(path):
        config = load(path)
        for key, value in values.items():
            short_run.set_value(config.raw, key, value)
        got["values"] = {key: config.get(key) for key in VALUES}
        return config

    got: dict[str, Any] = {}
    short_run.load_config = loaded
    life: dict[str, dict[str, Any]] = {}
    gone: list[list] = []
    flow: list[list[int]] = []
    macro: list[list] = []
    block: dict[str, int] = {}
    alive: dict[int, set[int]] = {}
    logs: dict[tuple[int, int, int], str] = {}  # (島, x, y) → この月に無くなったわけ
    watch, record, convert = gate.Recorder._watch, gate.Recorder.record, receivership.convert
    fund_plan = receivership._fund_plan
    refused: dict[str, int] = {}

    def converted(island, ctx, f) -> None:
        seized = f.economy[SEIZED]
        term = ctx.config.get("firms.receiver_limits.loan_turns")
        need = receivership.plan(island, ctx, f)
        lack = need - ledger.money(island, facility_entity(f.id))
        debt = receivership.limited_owed(island, f)
        if ctx.turn - int(seized[receivership.LIMITS_FROM]) < term:
            why = "wage"
        else:
            why = "short" if lack > 0 else ("debt" if debt > 0 else "interest")
        room = receivership.capacity(island, ctx, f)
        frame = receivership.cover(island, ctx.config, f, ctx.turn) - debt
        ok = int(receivership.viable(island, ctx, f))
        e = life.setdefault(f"{island.id}|{f.id}", {"e": []})
        e["e"].append([ctx.turn, "conv", why, lack, debt, room, frame, ok])
        convert(island, ctx, f)

    def funded(island, ctx, f, short: int) -> int:
        """資金計画の全額を借りられなかった月を、わけごとに数える。"""
        if short > 0:
            debt = receivership.limited_owed(island, f)
            if not receivership.viable(island, ctx, f):
                why = "loss"  # 今の値段で、変動費の利益が出ない
            elif short > receivership.cover(island, ctx.config, f, ctx.turn) - debt:
                why = "frame"  # 枠（預金と在庫と売り値の和）を超える
            elif short > receivership.capacity(island, ctx, f):
                why = "bank"  # 銀行に貸せる額がない
            else:
                why = "lent"
            late = int(receivership.arrears_due(island, f) > 0)
            key = f"{year_of(ctx.turn)}|{why}|{f.kind}|{late}"
            refused[key] = refused.get(key, 0) + 1
        return fund_plan(island, ctx, f, short)

    def watched(self, island, turn, rec, w) -> None:
        for m in island.markets:
            if m.good == self.retail or m.demand <= 0 or m.supply > 0 or m.good not in w.made:
                continue
            rows = []
            for f in island.facilities:
                recipe = self.defs.facilities[f.kind]["recipes"].get(f.recipe, {})
                if m.good not in recipe.get("outputs", {}):
                    continue
                z = f.economy.get(SEIZED)
                if isinstance(z, dict):
                    e = life.get(f"{island.id}|{f.id}", {})
                    how = "r" if z.get("run") else ("x" if e.get("x") else "w")
                elif not f.built:
                    how = "b"
                else:
                    how = "c" if "closing" in f.economy else ""
                rows.append([f.id, int(f.operating_rate > 0), how, str(f.status)])
            gone.append([turn, island.id, m.good, rows])
        watch(self, island, turn, rec, w)

    def recorded(self, world) -> None:
        turn = world.turn
        year = year_of(turn)
        sums = [turn] + [0] * len(FLOWS)
        for island in world.islands.values():
            if not island.has_economy:
                continue
            for k, key in enumerate(FLOWS):
                sums[k + 1] += int(island.stats.get(key, 0) or 0)
            stop = island.economy.finance.get("entry_block")
            if stop:
                key = f"{year}|{stop['reason']}|{stop['facility']}"
                block[key] = block.get(key, 0) + 1
            logs.clear()
            for entry in island.log:
                if entry.kind in REMOVED and "x" in entry.args:
                    logs[island.id, entry.args["x"], entry.args["y"]] = REMOVED[entry.kind]
            see(self, island, turn, year)
        flow.append(sums)
        record(self, world)
        if turn % 12 == 0:
            for island in world.islands.values():
                if island.has_economy:
                    macro.append(money(self, island, turn))

    def see(self, island, turn: int, year: int) -> None:
        now = set()
        for f in island.facilities:
            now.add(f.id)
            key = f"{island.id}|{f.id}"
            e = life.setdefault(key, {"e": []})
            if "k" not in e:
                e |= {"k": f.kind, "o": f.owner[0], "b": turn, "up": None, "r": []}
                e |= {"on": {}, "rn": {}, "ro": {}, "z": None, "own": f.owner[0]}
            e["xy"] = [f.x, f.y]
            if f.built and e["up"] is None:
                e["up"] = turn
            if not e["r"] or e["r"][-1][1] != f.recipe:
                e["r"].append([turn, f.recipe])
            runs = f.operating_rate > 0
            if runs:
                e["on"][year] = e["on"].get(year, 0) + 1
            z = f.economy.get(SEIZED)
            held = isinstance(z, dict)
            if held:
                if e["z"] is None:
                    e["z"] = turn
                    e["x"] = not z.get("run") and not any(
                        x[0] == turn and x[1] == "conv" for x in e["e"]
                    )
                    row = [turn, "seize", int(not e["x"]), str(f.status)]
                    at = len(e["e"]) - (bool(e["e"]) and e["e"][-1][0] == turn)
                    e["e"].insert(at, row)
                if z.get("run"):
                    e["rn"][year] = e["rn"].get(year, 0) + 1
                    e["ro"][year] = e["ro"].get(year, 0) + int(runs)
            elif e["z"] is not None:
                how = "sold" if f.owner[0] == "p" else "state"
                e["e"].append([turn, how, int(runs)])
                e["z"], e["x"] = None, False
            if f.owner[0] != e["own"]:
                if e["e"][-1:] != [[turn, "state", int(runs)]]:
                    e["e"].append([turn, "owner", f.owner[0]])
                e["own"] = f.owner[0]
        for fid in alive.get(island.id, set()) - now:
            e = life[f"{island.id}|{fid}"]
            why = logs.get((island.id, *e["xy"]), "other")
            e["e"].append([turn, "end", why])
        alive[island.id] = now

    def money(self, island, turn: int) -> list:
        config = self.config
        worth = room = loans = receiver = 0
        for bank in banks.bank_list(island):
            worth += banks.net_worth(island, config, bank, turn)
            loans += banks.loans_of(island, bank)
            if not banks.lending_stopped(island, bank, turn):
                room += banks.capital_room(island, config, bank, turn)
        private = state = sites = running = winding = 0
        for f in island.facilities:
            private += f.built and f.owner[0] == "p"
            state += f.built and f.owner[0] == "s"
            sites += not f.built and f.owner[0] == "p"
            z = f.economy.get(SEIZED)
            if isinstance(z, dict):
                running += bool(z.get("run"))
                winding += not z.get("run")
                receiver += receivership.owed(island, f)
        homes = sum(ledger.money(island, household(layer)) for layer in LAYERS)
        row = [turn, island.id, worth, room, loans, receiver, homes]
        row += [ledger.money(island, ledger.GOV), island.economy.average_wage]
        return row + [private, state, sites, running, winding]

    gate.Recorder._watch, gate.Recorder.record = watched, recorded
    receivership.convert, receivership._fund_plan = converted, funded
    code = short_run.main(argv)
    for e in life.values():
        for key in ("z", "x", "own", "xy"):
            e.pop(key, None)
    out = {"life": life, "gone": gone, "flow_columns": ["turn", *FLOWS], "flow": flow}
    out |= {"macro_columns": MACRO, "macro": macro, "block": block}
    out |= {"refused": refused, "values": got["values"]}
    with open(f"{name}.why.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    print("品切れ", len(gone), "施設", len(life))
    return code if os.path.exists(f"{name}.why.json") else 1


ARMS = {  # switches_short.py の腕に足す物: 入にする切り替えと、替える値
    "u12": ((short_run.LIMITS, short_run.BUDGET), {"firms.receiver_limits.unpaid_turns": 12}),
    "lim": ((short_run.LIMITS,), {}),
}
VALUES = (  # 回した時の値として書き残す物
    "firms.receiver_limits.loan_turns",
    "firms.receiver_limits.unpaid_turns",
    "firms.exit_loss_turns",
    "firms.exit_idle_turns",
    "firms.sale_turns",
    "firms.ebitda_turns",
)
LAYERS = ("general", "owners", "engineers", "jobless")  # 家計の層
REMOVED = {
    "facility_closed": "closed",  # 閉鎖に入って売れず、借入を返してたたんだ
    "foreclosure_demolished": "demolished",  # 差し押さえの後に取り壊した
    "private_site_abandoned": "abandoned",  # 進まない工事をやめた
    "facility_demolished": "ordered",  # 国の命令で取り壊した
    "riot_destroyed": "riot",  # 暴動で壊れた
}


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

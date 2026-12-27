"""倒産した会社の歯止めを直す形を選ぶための、記録だけの回し（2026-12-27）。

receiver-why-1227 と同じ版・同じ世界・同じ記録で、腕だけを足す。receiver-why-1227 の台本
（receiver_why.py）と計算が違うのは、期限（FM-78。差し押さえから firms.receiver_limits.loan_turns
= 24 か月）に着いた施設の扱いだけ。どの腕も、賃金か税を払えない月が続いて清算に移すまで
（unpaid_turns）は 12 か月（receiver-why-1227 の u12 と同じ）。

腕（--arm）:
- roll: 期限に着いた時に、今の値段で変動費の利益が出ていて、足りない分が枠と銀行の貸せる額に
  収まれば、清算に移さずに借り換える（12 か月先に、もう一度見る）。どれかに当たらなければ、
  今のとおり清算に移す
- free: 期限では清算に移さない（貸す時の審査・枠・銀行の余力と、賃金を払えない月の 12 か月は、
  そのまま毎月見る）
- same: 確かめ用。どちらもしない（receiver-why-1227 の u12 と同じ計算になる）
作り方に産出のない施設（海運業・商社・港など。審査に通らず、管財人が前から貸さない）は、どの腕も
今のとおり期限で清算に移す。

書く物は receiver-why-1227 と同じ 3 つ（{name}.json・{name}.sh.json・{name}.why.json）。why.json に
足した物:
- life の出来事 [ターン, "roll", 足りない額, 期限で数える元金, 銀行が貸せる額, 枠の残り]: 借り換えた
- flow の firms.receiver_rolled: そのターンに借り換えた数
清算のわけの名前は同じ（期限は short・debt・interest、賃金か税の未払いは wage）。

    python receiver_roll.py --arm roll --scenario plan --seed 61 --turns 300 --islands 24 \\
        --name rw-roll-plan-s61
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
    "firms.receiver_rolled",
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


EXTEND = 12  # 借り換えた後、もう一度見るまでの月
ROLLED = "rolled"  # 借り換えた月（差し押さえの記録に足す）


def fund_limited(arm: str, life: dict, mark: dict):
    """receivership._fund_limited の、期限に着いた時だけを替えた物（ほかは元の文のまま）。"""
    rs = receivership

    def fits(island, ctx, f, short: int) -> bool:
        frame = rs.cover(island, ctx.config, f, ctx.turn) - rs.limited_owed(island, f)
        need = max(0, short)
        return rs.viable(island, ctx, f) and need <= min(max(0, frame), rs.capacity(island, ctx, f))

    def run(island, ctx, f) -> int:
        seized = f.economy.get(SEIZED)
        if not isinstance(seized, dict):
            return 0
        if rs.in_receivership(f) and rs.LIMITS_FROM not in seized:
            seized[rs.LIMITS_FROM] = ctx.turn
            if rs.seized_before(seized):
                seized[rs.BEFORE] = rs.legal_owed(island, f)
        if not f.built:
            return 0
        stats = island.stats
        swept = rs.settle(island, f, rs.spare(island, ctx, f), late=False)
        if swept > 0:
            stats["receivership.swept"] = stats.get("receivership.swept", 0) + swept
        if rs.BEFORE in seized:
            seized[rs.BEFORE] = min(int(seized[rs.BEFORE]), rs.legal_owed(island, f))
        rs.write_down(island, ctx, f)
        if not rs.in_receivership(f):
            return 0
        entity = facility_entity(f.id)
        short = rs.plan(island, ctx, f) - ledger.money(island, entity)
        term = ctx.config.get("firms.receiver_limits.loan_turns")
        since, span = int(seized[rs.LIMITS_FROM]), term
        if ROLLED in seized:
            since, span = int(seized[ROLLED]), EXTEND
        over = ctx.turn - since >= span
        if over and not (arm == "free" and rs.budgeted(ctx, f)):
            unpaid = bool(seized.get(rs.UNPAID)) and not rs.seized_before(seized)
            owes = short > 0 or rs.limited_owed(island, f) > 0 or unpaid
            if not owes:
                return max(0, short)
            if arm != "roll" or not rs.budgeted(ctx, f) or not fits(island, ctx, f, short):
                mark["term"] = True
                rs.convert(island, ctx, f)
                mark.pop("term")
                return max(0, short)
            debt = rs.limited_owed(island, f)
            frame = rs.cover(island, ctx.config, f, ctx.turn) - debt
            row = [ctx.turn, "roll", short, debt, rs.capacity(island, ctx, f), frame]
            life.setdefault(f"{island.id}|{f.id}", {"e": []})["e"].append(row)
            seized[ROLLED] = ctx.turn
            stats["firms.receiver_rolled"] = stats.get("firms.receiver_rolled", 0) + 1
        if rs.budgeted(ctx, f):
            return rs._fund_plan(island, ctx, f, short)
        if short <= 0:
            return 0
        if not rs.viable(island, ctx, f):
            return short
        room = max(0, rs.cover(island, ctx.config, f, ctx.turn) - rs.limited_owed(island, f))
        piece = min(short, room)
        return short - piece + rs.lend(island, ctx, f, piece)

    return run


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
    mark: dict[str, bool] = {}  # いま期限で清算に移している

    def converted(island, ctx, f) -> None:
        need = receivership.plan(island, ctx, f)
        lack = need - ledger.money(island, facility_entity(f.id))
        debt = receivership.limited_owed(island, f)
        if "term" not in mark:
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
    receivership._fund_limited = fund_limited(arm, life, mark)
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


TWELVE = ((short_run.LIMITS, short_run.BUDGET), {"firms.receiver_limits.unpaid_turns": 12})
ARMS = dict.fromkeys(("roll", "free", "same"), TWELVE)  # switches_short.py の腕に足す物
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

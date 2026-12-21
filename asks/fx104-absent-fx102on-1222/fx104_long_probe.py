"""FX-104（fx.swap_repay_other）の、留守の印を付けた長い試しの 2 回目（fx104-absent-fx102on-1222）。

FX-102（fx.import_due_bid）が既定で入になった main での切と入の比べ直し。1 回目（fx104-absent-long-1221、
FX-102 は切）で入の方が多く見えた「枠いっぱいの借り手」が、いつも出る形かも見る。台本は 1 回目と同じで、
枠いっぱいの借り手を全部の通貨の借り手でも数え、12 ターンごとの記録にも残す所だけを足した。

場面の世界（標準の計画）を simulate で回し、ターンの前に台本が世界を変える（切と入で同じ）:
- ターン --bloc-at（60）を終えた後: 世界の貿易圏の決済通貨の島を除いて人口のいちばん多い島の通貨で
  2 つ目の圏を作り、どの島も入れる（公開世界のように決済通貨が 2 つある世界。標準の計画は世界の貿易圏
  しか扱わないので、台本が作る）
- ターン --absent-at（100）を終えた後: 融通の借り手がいちばん多い決済通貨（同じなら通貨の番号の小さい
  ほう）の発行国に、休止中の印（ext["inactive"]、PL-56）を付け、その島の命令を出さない（持ち主が
  いない形）
- --variant return だけ、ターン --return-at（220）を終えた後: 印を消して、命令を戻す（持ち主が戻る形）
FX-92（返せない借りの再編、既定は入）は毎年そのまま動く。切と入の違いは fx.swap_repay_other だけ。

毎ターン数える物（<name>.fx104.json）:
- 国際収支の経常と金融の食い違い（島×ターン）と、世界の確かめ（modules.trade.check）の問題
- 留守の間の、Z の借り手と全部の通貨の借り手のうち、枠いっぱい（quota_room が 0 以下）の島×ターン
- 留守の通貨 Z: 借りの残り（Z の額）、ほかの外貨で返した額（Z の額。発行国へ・ほかの貸し手へ）、
  発行国が作って貸した額と ISSUED_OUT（印を消した後も、残っていれば数える）、FX-92 の帳消しと
  FX-82 の免除（Z の額）、借り手のうち枠いっぱいの島×ターン
- FX-104 が置いた初めのレートと、次のターンの為替の段の後のレートの比
- 最後の 50 ターンの平均の実質 GDP、最後のターンの人口と物価指数（島の平均）

    python fx104_long_probe.py --arm off|on --variant stay|return --scenario plan --seed 1 \
        --turns 300 --name fx104m-on-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import measure, simulate
from hakoniwa_core.trade import KEY as KEY_TRADE
from hakoniwa_core.trade import blocs, island_state, swap
from hakoniwa_core.trade import fx as fxrates

LAST = 50  # 実質 GDP を平均する最後のターン数


def _take(argv: list[str], flag: str, default: str | None = None) -> str | None:
    if flag in argv:
        return argv[argv.index(flag) + 1]
    return default


def _strip(argv: list[str], flags: tuple[str, ...]) -> list[str]:
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in flags:
            skip = True
            continue
        rest.append(a)
    return rest


def _owed_in(world, currency: int) -> int:
    return sum(
        swap.debt_in(island, currency) for i, island in world.islands.items() if i != currency
    )


def _table_sum(world, key: str, currency: int) -> int:
    return sum(
        sum(island_state(island).get(key, {}).get(str(currency), {}).values())
        for island in world.islands.values()
    )


def _repaid_split(world, currency: int) -> tuple[int, int]:
    """ほかの外貨で返した額（Z の額）の累計を、発行国へ・ほかの貸し手へに分ける。"""
    to_issuer = to_others = 0
    for island in world.islands.values():
        rows = island_state(island).get(swap.REPAID_OTHER_OWED, {}).get(str(currency), {})
        for lender, amount in rows.items():
            if int(lender) == currency:
                to_issuer += amount
            else:
                to_others += amount
    return to_issuer, to_others


def main(argv: list[str]) -> int:
    arm = _take(argv, "--arm")
    variant = _take(argv, "--variant", "stay")
    name = _take(argv, "--name")
    bloc_at = int(_take(argv, "--bloc-at", "60"))
    absent_at = int(_take(argv, "--absent-at", "100"))
    return_at = int(_take(argv, "--return-at", "220"))
    turns = int(_take(argv, "--turns", "300"))
    if arm not in ("off", "on") or variant not in ("stay", "return") or not name:
        print("--arm off|on --variant stay|return --name が要ります")
        return 2
    rest = _strip(argv, ("--arm", "--variant", "--name", "--bloc-at", "--absent-at", "--return-at"))
    out = {
        "arm": arm,
        "variant": variant,
        "args": rest,
        "bloc_at": bloc_at,
        "absent_at": absent_at,
        "return_at": return_at if variant == "return" else None,
        "turns": 0,
        "digest_at_mark": None,  # 印を付ける直前の世界の指紋（入と切で同じはず）
        "digest_at_return": None,  # 印を消す直前（stay は同じターン）の指紋（同じ腕の stay と return で同じはず）
        "second_bloc_currency": None,
        "absent_currency": None,
        "absent_borrowers": 0,  # 印を付けたときの Z の借り手の数
        "owed_z_at_mark": 0,  # 印を付けたときの Z の借りの残り
        "owed_z_at_return": None,  # 印を消す直前（return だけ）
        "owed_z_end": 0,
        "repaid_other_absent": [
            0,
            0,
        ],  # 留守のあいだにほかの外貨で返した Z の額（発行国へ・ほかへ）
        "repaid_other_after_return": [0, 0],  # 印を消した後の増え（0 のはず）
        "issued_at_mark": 0,
        "issued_end": 0,
        "issued_out_raw_max": 0,
        "issued_out_raw_end": 0,  # 印を消した後に残っている数え（return では 0 のはず）
        "relieved_z_absent": 0,  # 留守のあいだの FX-92 の帳消し（Z の額、貸し手の損）
        "waived_z_absent": 0,  # 留守のあいだの FX-82 の免除（Z の額）
        "quota_full_borrower_turns": 0,  # 留守のあいだ、Z の借り手で枠いっぱいの島×ターン
        "borrower_turns": 0,
        "quota_full_any_turns": 0,  # 留守のあいだ、どれかの通貨の借り手で枠いっぱいの島×ターン
        "any_borrower_turns": 0,
        "bop_mismatch": 0,
        "bop_first": [],
        "check_problem_turns": 0,
        "check_first": [],
        "first_rates": 0,  # FX-104 が置いた初めのレートの数
        "first_rate_ratio_min": None,  # 次のターンの為替の段の後のレート ÷ 置いたレート
        "first_rate_ratio_max": None,
        "first_rate_jumps": 0,  # 比が 0.5〜2 の外
        "real_gdp_last": 0.0,
        "population": 0,
        "price_index": 0.0,
        "series": [],  # 12 ターンごと（Z を決めた後）
    }
    box = {"t": 0, "z": None, "absent": False, "pending": [], "gdp_sum": 0.0, "gdp_n": 0}

    original_queue = measure.queue_scenario_orders

    def queue(world, scenario, defs, config):
        t = world.turn
        if t == bloc_at and out["second_bloc_currency"] is None:
            first = blocs.blocs(world)[0]["currency"] if blocs.blocs(world) else None
            pops = sorted(
                (
                    (-sum(tile.population for tile in island.tiles), i)
                    for i, island in world.islands.items()
                    if island.has_economy and i != first
                ),
            )
            if pops:
                y = pops[0][1]
                blocs.create(world, world.islands[y], "第二の圏", True, world.turn)
                bloc = blocs.blocs(world)[-1]
                for i in sorted(world.islands):
                    island = world.islands[i]
                    if i != y and island.has_economy:
                        blocs.join(world, island, bloc)
                out["second_bloc_currency"] = y
        if t == absent_at and box["z"] is None:
            out["digest_at_mark"] = simulate.world_digest(world)  # 入と切で同じはず
            cands = []
            for b in blocs.blocs(world):
                z = b["currency"]
                issuer = world.islands.get(z)
                if issuer is None or not issuer.has_economy:
                    continue
                n = sum(
                    1
                    for i, island in world.islands.items()
                    if i != z and swap.debt_in(island, z) > 0
                )
                cands.append((-n, z))
            if cands:
                cands.sort()
                z = cands[0][1]
                box["z"] = z
                box["absent"] = True
                world.islands[z].ext["inactive"] = True
                out["absent_currency"] = z
                out["absent_borrowers"] = -cands[0][0]
                out["owed_z_at_mark"] = _owed_in(world, z)
                out["issued_at_mark"] = swap.issued(world.islands[z])
                box["repaid0"] = _repaid_split(world, z)
                box["relieved0"] = _table_sum(world, swap.RELIEVED_LENT, z)
                box["waived0"] = _table_sum(world, swap.WAIVED, z)
        if t == return_at:
            out["digest_at_return"] = simulate.world_digest(world)  # 同じ腕の stay と同じはず
        if variant == "return" and t == return_at and box["absent"]:
            z = box["z"]
            out["owed_z_at_return"] = _owed_in(world, z)
            world.islands[z].ext.pop("inactive", None)
            box["absent"] = False
            box["repaid_r"] = _repaid_split(world, z)
            box["relieved_r"] = _table_sum(world, swap.RELIEVED_LENT, z)
            box["waived_r"] = _table_sum(world, swap.WAIVED, z)
        original_queue(world, scenario, defs, config)
        if box["absent"]:
            world.islands[box["z"]].orders.clear()  # 留守の国は命令を出さない

    original_place = swap.OtherCurrencies.place_first_rates

    def place_first_rates(self):
        for (lender_id, paid_in), rate_now in sorted(self.first_rates.items()):
            lender = self.world.islands[lender_id]
            if not fxrates.has_rate(lender, paid_in):
                box["pending"].append((box["t"], lender_id, paid_in, rate_now))
                out["first_rates"] += 1
        return original_place(self)

    def load_game(path=None):
        game = original_load(path)
        game.config.raw["fx"]["swap_repay_other"] = arm == "on"
        run = game.engine.run_turn

        def run_turn(world):
            box["t"] = world.turn + 1
            report = run(world)
            _count(world, game.config)
            return report

        game.engine.run_turn = run_turn
        return game

    def _count(world, config):
        from hakoniwa_core.modules.trade import check

        t = world.turn
        out["turns"] = t
        for i, island in sorted(world.islands.items()):
            s = island.stats
            if "bop.current" in s and s["bop.current"] != s.get("bop.financial"):
                out["bop_mismatch"] += 1
                if len(out["bop_first"]) < 5:
                    out["bop_first"].append([t, i, s["bop.current"], s.get("bop.financial")])
        problems = check(world)
        if problems:
            out["check_problem_turns"] += 1
            if len(out["check_first"]) < 5:
                out["check_first"].append([t, problems[:3]])
        # FX-104 が置いた初めのレート: 置いたターンの次のターンの終わりに比べる
        keep = []
        for placed_at, lender_id, paid_in, rate_then in box["pending"]:
            if t <= placed_at:
                keep.append((placed_at, lender_id, paid_in, rate_then))
                continue
            lender = world.islands.get(lender_id)
            if lender is None or not fxrates.has_rate(lender, paid_in) or rate_then <= 0:
                continue
            ratio = fxrates.rate(lender, paid_in) / rate_then
            lo, hi = out["first_rate_ratio_min"], out["first_rate_ratio_max"]
            out["first_rate_ratio_min"] = ratio if lo is None else min(lo, ratio)
            out["first_rate_ratio_max"] = ratio if hi is None else max(hi, ratio)
            if ratio < 0.5 or ratio > 2.0:
                out["first_rate_jumps"] += 1
        box["pending"] = keep
        gdp = 0.0
        pop = 0
        cpis = []
        for _, island in sorted(world.islands.items()):
            if not island.has_economy:
                continue
            s = island.stats
            cpi = float(s.get("cpi", 0) or 0)
            if cpi:
                gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                cpis.append(cpi)
            pop += sum(tile.population for tile in island.tiles)
        if t > turns - LAST:
            box["gdp_sum"] += gdp
            box["gdp_n"] += 1
        out["population"] = pop
        out["price_index"] = sum(cpis) / len(cpis) if cpis else 0.0
        z = box["z"]
        if z is None:
            return
        issuer = world.islands.get(z)
        owed_z = _owed_in(world, z)
        out["owed_z_end"] = owed_z
        raw = int(issuer.ext.get(KEY_TRADE, {}).get(swap.ISSUED_OUT, 0)) if issuer else 0
        out["issued_out_raw_max"] = max(out["issued_out_raw_max"], raw)
        out["issued_out_raw_end"] = raw
        out["issued_end"] = swap.issued(issuer) if issuer else 0
        repaid = _repaid_split(world, z)
        if box["absent"]:
            r0 = box["repaid0"]
            out["repaid_other_absent"] = [repaid[0] - r0[0], repaid[1] - r0[1]]
            out["relieved_z_absent"] = _table_sum(world, swap.RELIEVED_LENT, z) - box["relieved0"]
            out["waived_z_absent"] = _table_sum(world, swap.WAIVED, z) - box["waived0"]
            for i, island in sorted(world.islands.items()):
                if not island.has_economy or not swap.owed(island):
                    continue
                room = swap.quota_room(island, config)
                full = room is not None and room <= 0
                out["any_borrower_turns"] += 1
                out["quota_full_any_turns"] += full
                if i == z or swap.debt_in(island, z) <= 0:
                    continue
                out["borrower_turns"] += 1
                out["quota_full_borrower_turns"] += full
        elif "repaid_r" in box:
            rr = box["repaid_r"]
            out["repaid_other_after_return"] = [repaid[0] - rr[0], repaid[1] - rr[1]]
        if t % 12 == 0 or t == turns:
            out["series"].append(
                {
                    "turn": t,
                    "absent": box["absent"],
                    "owed_z": owed_z,
                    "repaid_other": list(repaid),
                    "issued": out["issued_end"],
                    "issued_out_raw": raw,
                    "relieved_z": _table_sum(world, swap.RELIEVED_LENT, z),
                    "waived_z": _table_sum(world, swap.WAIVED, z),
                    "debt_all": sum(swap.debt_value(i) for i in world.islands.values()),
                    "real_gdp": gdp,
                    "population": pop,
                    # ここまでの島×ターン（留守の間）: Z の借り手の枠いっぱい・数、全部の借り手の枠いっぱい・数
                    "quota": [
                        out["quota_full_borrower_turns"],
                        out["borrower_turns"],
                        out["quota_full_any_turns"],
                        out["any_borrower_turns"],
                    ],
                }
            )

    original_load = simulate.load_game
    simulate.load_game = load_game
    measure.queue_scenario_orders = queue
    swap.OtherCurrencies.place_first_rates = place_first_rates
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["real_gdp_last"] = box["gdp_sum"] / box["gdp_n"] if box["gdp_n"] else 0.0
    with open(f"{name}.fx104.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code)
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.fx104.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

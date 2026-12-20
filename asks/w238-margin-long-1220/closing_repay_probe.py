"""閉める施設の借入を企業が返す切り替え（firms.closing_repay、FM-89。W-80）の切／入の測り。

切 = 前のまま（閉鎖を終える施設は、借入を施設の預金だけで返し、返しきれなければ倒産＝動かさない差し押さえ。
企業に倒産の印がつき、firms.track_record_turns の間は融資の実績がないとみる）、入 = 返しきれないとき、属する
企業の余り（企業の預金から未払いの税を引いた分）で借入・未払いの賃金と税の全部を払えるなら、企業が施設へ
入れて返し、施設は倒産せずに閉じる（足りなければ何もしない。兄弟の施設のお金は使わない）。台本が game.yaml
の値を切り替える（版は同じ）。
simulate を --gate --out つきで回し、毎ターン数える:
- 施設の倒産（閉鎖の途中・返済の遅れ。民営の企業の施設か）と、そのとき企業の余りで払えた件
- 閉鎖を終える場面（売れないまま firms.sale_turns たった・次の返済が払えない）と、企業の余りで払える場面、
  そのうち倒産した・閉じた件。払える場面から 12 ターンの内に同じ企業の別の施設が倒産した場面
- 入で企業が返した件と額（額は島ごとの通貨の合計で、比べの目安だけ）
- 閉鎖を終えてマスを空けた施設、差し押さえの終わりで取りはぐれた賃金・企業への債権に回った担保割れ・
  企業が返した担保割れ・清算で消えた担保割れ（額はどれも目安）、倒産の印のついた企業
- 最後の 50 ターンの平均の実質 GDP、最後のターンの人口・物価指数（島の平均）
- 台帳 C12 の W-238 の残りの確かめ（FM-89 とは別。読むだけ）: 資本家階級が株を担保に借りていた島×ターン、
  追い証（Banking._margin_call）が出た島×ターンと額、そのうち追い証が資本家階級の預金以上だった島×ターン、
  借入の残高 ÷（担保の値打ち × firms.pledge_ratio）のいちばん大きい値

    python closing_repay_probe.py --arm off|on --scenario plan --seed 1 --turns 500 --name cr-on-full-plan-s1
"""

from __future__ import annotations

import json
import os
import sys

from hakoniwa_core import ledger, simulate
from hakoniwa_core.economy import OWNERS, SEIZED, arrears, banks, facility_entity, household, stocks
from hakoniwa_core.economy import companies as co
from hakoniwa_core.modules import banking as banking_mod
from hakoniwa_core.modules import companies as companies_mod
from hakoniwa_core.modules import failures
from hakoniwa_core.modules import firms as firms_mod

WINDOW = 12  # 払える場面から同じ企業の別の施設の倒産を見るターン数


def claims_of(seized) -> dict:
    claims = (seized or {}).get("claims") or {} if isinstance(seized, dict) else {}
    return {
        "wages": sum((claims.get(arrears.WAGES) or {}).values()),
        "loans": sum((claims.get(arrears.LOANS) or {}).values()),
    }


def main(argv: list[str]) -> int:
    arm = argv[argv.index("--arm") + 1]
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--arm", "--name"):
            skip = True
            continue
        rest.append(a)
    out = {
        "arm": arm,
        "args": rest,
        "turns": 0,
        "bankrupt_closing": 0,  # 閉鎖の途中の施設の倒産
        "bankrupt_arrears": 0,  # 返済の遅れの施設の倒産（閉鎖の途中でない）
        "bankrupt_firm": 0,  # うち民営の企業の施設（企業に倒産の印がつく）
        "solvent_closing": 0,  # 閉鎖の途中の倒産のうち、そのとき企業の余りで払えた件
        "solvent_arrears": 0,  # 返済の遅れの倒産のうち、そのとき企業の余りで払えた件
        "finish": 0,  # 閉鎖を終える場面（民営の企業の施設で、施設の預金で返しきれない）
        "eligible": 0,  # うち企業の余りで払える場面
        "eligible_bankrupt": 0,  # 払える場面のうち倒産した
        "eligible_closed": 0,  # 払える場面のうち閉じた（マスを空けた）
        "eligible_sibling": 0,  # 払える場面から WINDOW ターンの内に同じ企業の別の施設が倒産した場面
        "repaid": 0,  # 入で企業が返した件
        "repaid_amount": 0,  # その額（島ごとの通貨の合計。目安）
        "closed": 0,  # 閉鎖を終えてマスを空けた施設（firms.closed）
        "lost_wages": 0,  # 差し押さえの終わりで取りはぐれた賃金（目安）
        "deficiency_carried": 0,  # 企業への債権に回った担保割れ（目安）
        "deficiency_paid": 0,  # 企業が返した担保割れ（目安）
        "deficiency_vanished": 0,  # 企業の清算で消えた担保割れ（目安）
        "firm_marks": 0,  # 倒産の印のついた企業×ターン
        "pledge_turns": 0,  # W-238: 資本家階級が株を担保に借りていた島×ターン
        "margin_calls": 0,  # W-238: 追い証が出た島×ターン
        "margin_sum": 0,  # W-238: 追い証の額（島ごとの通貨の合計。目安）
        "margin_all": 0,  # W-238: 追い証が資本家階級の預金以上だった島×ターン
        "cover_use_max": 0.0,  # W-238: 借入の残高 ÷（担保の値打ち × firms.pledge_ratio）のいちばん大きい値
        "real_gdp": 0.0,
        "population": 0,
        "cpi_mean": 0.0,
        "events": [],  # 払える場面・倒産・返した・追い証の記録（はじめの 300 件）
    }
    gdp_history: list[float] = []
    state = {"turn": 0, "finishing": None, "fell": False}
    watch: dict[tuple[int, int], list[list]] = {}  # (島, 企業) → [[払える場面のターン, 施設, 数えたか]]
    marks: set[tuple[int, int, int]] = set()

    def note(event, **args):
        if len(out["events"]) < 300:
            out["events"].append({"event": event, "turn": state["turn"], **args})

    def need_of(island, f) -> int:
        entity = facility_entity(f.id)
        return (
            banks.debt_of(island, entity)
            + arrears.total(island, entity)
            + arrears.total(island, entity, arrears.TAX_ARREARS)
            - ledger.money(island, entity)
        )

    original_bankrupt = failures.bankrupt

    def bankrupt(island, ctx, f, run=None):
        closing = "closing" in f.economy
        number = co.private_firm_of(island, f)
        need = need_of(island, f)
        spare = co.spare(island, number) if number is not None else None
        solvent = number is not None and need > 0 and spare >= need
        out["bankrupt_closing" if closing else "bankrupt_arrears"] += 1
        if solvent:
            out["solvent_closing" if closing else "solvent_arrears"] += 1
        if number is not None:
            out["bankrupt_firm"] += 1
            marks.add((island.id, number, state["turn"]))
            for w in watch.get((island.id, number), []):
                if not w[2] and w[1] != f.id and state["turn"] - w[0] <= WINDOW:
                    w[2] = True
                    out["eligible_sibling"] += 1
        if state["finishing"] == f.id:
            state["fell"] = True
        note("bankrupt", island=island.id, kind=f.kind, closing=closing, firm=number,
             need=need, spare=spare, solvent=solvent)
        return original_bankrupt(island, ctx, f, run)

    failures.bankrupt = bankrupt
    firms_mod.bankrupt = bankrupt
    original_finish = firms_mod.EntryExit._finish_closing

    def finish_closing(island, ctx, f):
        number = co.private_firm_of(island, f)
        entity = facility_entity(f.id)
        waited = ctx.turn - f.economy["closing"]
        servable = ledger.money(island, entity) >= banks.debt_service(island, entity, ctx.turn)
        acting = not (waited < ctx.config.get("firms.sale_turns") and servable)
        need = need_of(island, f)
        eligible = False
        if acting and number is not None and need > 0:
            out["finish"] += 1
            eligible = co.spare(island, number) >= need
            if eligible:
                out["eligible"] += 1
                watch.setdefault((island.id, number), []).append([state["turn"], f.id, False])
        state["finishing"], state["fell"] = f.id, False
        original_finish(island, ctx, f)
        if eligible:
            if state["fell"]:
                out["eligible_bankrupt"] += 1
            elif island.facility(f.id) is None:
                out["eligible_closed"] += 1
            note("eligible", island=island.id, kind=f.kind, firm=number, need=need,
                 fell=state["fell"], closed=island.facility(f.id) is None)
        state["finishing"] = None

    firms_mod.EntryExit._finish_closing = staticmethod(finish_closing)
    original_repay = getattr(firms_mod, "firm_repays_closing", None)
    if original_repay is not None:

        def repay(island, f):
            before = island.stats.get("firms.closing_repaid", 0)
            original_repay(island, f)
            moved = island.stats.get("firms.closing_repaid", 0) - before
            if moved > 0:
                out["repaid"] += 1
                out["repaid_amount"] += moved
                note("repaid", island=island.id, kind=f.kind, amount=moved)

        firms_mod.firm_repays_closing = repay
    original_close = failures.close_foreclosure

    def close_foreclosure(island, f, pool=None, kind="foreclosure_recovery"):
        seized = f.economy.get(SEIZED)
        owner = seized.get("owner") if isinstance(seized, dict) else None
        firm = co.number_of(owner) if owner and co.is_firm(owner) else None

        def owed():
            rec = co.record(island, firm) if firm is not None else None
            return sum((rec or {}).get(co.DEFICIENCY, {}).values())

        before = owed()
        result = original_close(island, f, pool, kind)
        left = claims_of(result)
        out["lost_wages"] += left["wages"]
        out["deficiency_carried"] += max(0, owed() - before)
        return result

    failures.close_foreclosure = close_foreclosure
    firms_mod.close_foreclosure = close_foreclosure
    original_pay = co.pay_deficiency

    def pay_deficiency(island, number, limit):
        paid = original_pay(island, number, limit)
        out["deficiency_paid"] += paid or 0
        return paid

    co.pay_deficiency = pay_deficiency
    original_dissolve = companies_mod.dissolve

    def dissolve(island, ctx):
        before = {
            k: (sum(r.get(co.DEFICIENCY, {}).values()), ledger.money(island, co.entity(int(k))))
            for k, r in island.economy.firms.items()
        }
        result = original_dissolve(island, ctx)
        for k, (owed, money) in before.items():
            if k not in island.economy.firms and owed > 0:
                out["deficiency_vanished"] += max(0, owed - max(0, money))
        return result

    companies_mod.dissolve = dissolve
    original_margin = banking_mod.Banking._margin_call

    def margin_call(island, ctx):
        value = original_margin(island, ctx)
        borrower = household(OWNERS)
        held = sum(
            banks.outstanding(island, x)
            for x in banks.loans_by_borrower(island, borrower)
            if x.purpose == banks.PLEDGE
        )
        if held > 0:
            out["pledge_turns"] += 1
            cover = co.owners_collateral(island, stocks.enabled(ctx.config)) * ctx.config.get(
                "firms.pledge_ratio"
            )
            if cover > 0:
                out["cover_use_max"] = max(out["cover_use_max"], held / cover)
            if value > 0:
                money = ledger.money(island, borrower)
                out["margin_calls"] += 1
                out["margin_sum"] += value
                if value >= money:
                    out["margin_all"] += 1
                note("margin_call", island=island.id, amount=value, held=held, deposit=money)
        return value

    banking_mod.Banking._margin_call = staticmethod(margin_call)
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        game.config.raw["firms"]["closing_repay"]["enabled"] = arm == "on"
        run = game.engine.run_turn

        def run_turn(world):
            state["turn"] = world.turn + 1
            report = run(world)
            out["turns"] += 1
            gdp = pop = cpi_sum = 0.0
            n = 0
            for island in world.islands.values():
                if not island.has_economy:
                    continue
                s = island.stats
                out["closed"] += int(s.get("firms.closed", 0) or 0)
                cpi = float(s.get("cpi", 0) or 0)
                if cpi:
                    gdp += float(s.get("gdp", 0) or 0) * 100.0 / cpi
                    cpi_sum += cpi
                    n += 1
                pop += sum(t.population for t in island.tiles)
            gdp_history.append(gdp)
            out["real_gdp"] = sum(gdp_history[-50:]) / len(gdp_history[-50:])
            out["population"] = int(pop)
            out["cpi_mean"] = cpi_sum / n if n else 0.0
            for key in [k for k, ws in watch.items() if all(state["turn"] - w[0] > WINDOW for w in ws)]:
                del watch[key]
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    out["firm_marks"] = len(marks)
    with open(f"{name}.closing.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    summary = {k: v for k, v in out.items() if k != "events"}
    print("simulate の戻り値", code, json.dumps(summary, ensure_ascii=False))
    # 受付は 0 以外を落ちとみて出力を取らないので、両方の出力ができていれば 0 で終わる
    return 0 if os.path.exists(f"{name}.json") and os.path.exists(f"{name}.closing.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

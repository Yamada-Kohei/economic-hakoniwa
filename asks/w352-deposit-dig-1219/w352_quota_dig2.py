"""W-352 の長い測り（w352-import-due-1219）の「見てほしい所」2 つを、301 ターン以降まで見る記録だけの回し（2 版）。

1 版（包み w352-quota-dig-1219）に、計画経済の島の外貨が市場の島に貸されて戻らない道（FX-83 の預け。W-273 の 12-03 の
追記で見た形）を見る記録を足した: 融通の貸し手を「通貨を出した国・計画経済の島の中央銀行・市場の島の中央銀行」に分け、
島ごとに窓の中で貸した額・返された額、窓の終わりの預けの請求・中央銀行の外貨の持ち高・貸している額・FX-86 のメモ。

測りの台本 w352_measure.py（包み w352-import-due-1219 と同じ物。手を加えずに同じ包みに置く）をそのまま回し、その上に
記録だけの包みを重ねる。測りの台本の数え方・腕（fx.import_due_bid の切／入）・--gate はそのままなので、<名前>.json の
指紋と <名前>.w352.json は、測りの同じ組と同じになるはず（記録の読み出しは、状態に空の入れ物を足さない読み方にした）。

見る物:
1. small 種 2: 入で、外貨で止まった割合が 7.5% → 52.7%。手元の 99 ターンでは、入で島 1 が 89 ターンから融通の枠
   （swap.quota_room）いっぱいになり、中央銀行の受け身の売りが止まって、板が値幅の上端で決まり続けた。301 以降も同じか
2. 計画経済の島の届いた輸入が 0.958 倍（減りの大半は plan 種 4 の 611 → 484 億）。計画経済の島の輸入の注文が何で削られたか
   （外貨・FX-76 の取り置き・船・扱える重さ・割り当て）と、FX-86 の借り、国営の商社の外貨の持ち高、輸出の稼ぎ

窓（既定 25 ターン）ごと・島ごとに足して <名前>.dig.json に書く:
- imports: 島 → 窓 → 流そうとした分・注文に出せた分・削られた分のわけごと（決まった値段で重みづけ。w352_measure.py と同じ）
- fx: 「島.通貨」→ 窓 → 市場・混合の島の為替の板寄せ（回数・上端で決まった回数・レートの動きの和・商社の買い・そのうち上端の
  指値・商社が得た量・中央銀行の受け身の売り・融通で借りられる分の和・板寄せのときに融通の枠が 0 だった回数）
- isl: 島 → 窓 → ターンの終わりに融通の枠が 0 だったターン数・窓の終わりの借り（自国通貨）と枠の残り・輸出と輸入の額の和・
  計画経済の島の FX-86 の借りたい額・借りた額・借りきれなかった額・止まった回数・国営の商社の外貨の持ち高（自国通貨）
- lent: 窓 → 借り手（市場・計画）× 貸し手（発行した国・加盟国）の新しく借りた額（借り手の自国通貨）
- issued: 発行した国 → 窓 → 窓の終わりに作って貸している額

    python w352_quota_dig2.py --arm off|on --scenario plan --seed 4 --turns 500 --name w352d-on-plan-s4
"""

from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import w352_measure as base  # noqa: E402  測りの台本（包み w352-import-due-1219 と同じ物）
from hakoniwa_core import ledger, simulate  # noqa: E402
from hakoniwa_core.economy import debt as debt_mod  # noqa: E402
from hakoniwa_core.economy import export_plan  # noqa: E402
from hakoniwa_core.economy import plan as planning  # noqa: E402
from hakoniwa_core.market import auction  # noqa: E402
from hakoniwa_core.trade import KEY as TRADE_KEY  # noqa: E402
from hakoniwa_core.trade import swap as swap_mod  # noqa: E402
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, part, to_basis  # noqa: E402

SPAN = 25


# 読むだけの道具（状態に空の入れ物を足さない。swap.owed・fx.rates・money.holdings は setdefault で足すので使わない）
def _ts(island):
    return island.ext.get(TRADE_KEY, {})


def _rate(island, currency):
    if currency == island.id:
        return BASIS
    return _ts(island).get("rates", {}).get(str(currency), BASIS)


def _to_own(island, currency, amount):
    return amount * _rate(island, currency) // BASIS


def _hold(island, entity, currency):
    if currency == island.id:
        return ledger.money(island, entity)
    return _ts(island).get("fx", {}).get(entity, {}).get(str(currency), [0, 0])[0]


def _debt_value(island):
    return sum(
        _to_own(island, int(key), sum(rows.values()))
        for key, rows in _ts(island).get(swap_mod.OWED, {}).items()
    )


def _quota_room(island, config):
    gdp = debt_mod.annual_gdp(island.economy)
    if gdp <= 0:
        return None
    quota = part(gdp, to_basis(config.get("fx.swap_quota")))
    if _ts(island).get(swap_mod.RELIEF_LEFT, 0) > 0:
        quota = part(quota, to_basis(config.get("fx.swap_relief").get("guard_share", 1)))
    return max(0, quota - _debt_value(island))


def _issued(issuer):
    return sum(_ts(issuer).get(swap_mod.LENT, {}).get(str(issuer.id), {}).values())


def _num():
    return defaultdict(int)


DIG = {
    "imports": defaultdict(lambda: defaultdict(_num)),
    "fx": defaultdict(lambda: defaultdict(_num)),
    "isl": defaultdict(lambda: defaultdict(_num)),
    "lent": defaultdict(_num),
    "issued": defaultdict(dict),
}
TURN = {"t": 0}
STATE = {"weights": None}


def _w() -> int:
    return (TURN["t"] - 1) // SPAN


def _install(game) -> None:
    """測りの台本が包んだ後の game に、記録だけの包みを重ねる。"""
    from hakoniwa_core.economy import entity_of
    from hakoniwa_core.modules import trade as trade_mod
    from hakoniwa_core.trade import fx as fx_mod
    from hakoniwa_core.trade import traders, traders_of

    config = game.config

    # 融通の新しい借り（借り手の自国通貨）
    lend = swap_mod._lend

    def lend_dig(world, lender, borrower, currency, amount):
        b = world.islands[borrower]
        kind = "plan" if traders.is_planned(b) else "market"
        if lender == currency:
            src = "issuer"
        else:
            src = "plancb" if traders.is_planned(world.islands[lender]) else "marketcb"
        row = DIG["lent"][_w()]
        row[f"{kind}.{src}"] += _to_own(b, currency, amount)
        row[f"{kind}.{src}.n"] += 1
        lender_island = world.islands[lender]
        DIG["isl"][lender][_w()]["lent_out"] += _to_own(lender_island, currency, amount)
        DIG["isl"][borrower][_w()]["borrowed"] += _to_own(b, currency, amount)
        return lend(world, lender, borrower, currency, amount)

    swap_mod._lend = lend_dig

    # 融通の返し（貸し手の島に返された額・借り手の島が返した額。自国通貨）
    pay_back = swap_mod._pay_back

    def pay_back_dig(world, island, lender, currency, amount):
        if amount > 0:
            DIG["isl"][lender][_w()]["repaid_in"] += _to_own(world.islands[lender], currency, amount)
            DIG["isl"][island.id][_w()]["repaid_out"] += _to_own(island, currency, amount)
        return pay_back(world, island, lender, currency, amount)

    swap_mod._pay_back = pay_back_dig

    # 為替の板寄せ（市場・混合の島）
    clear = fx_mod.clear

    def clear_dig(world, island, currency, book, width):
        if traders.is_planned(island):
            return clear(world, island, currency, book, width)
        reference = _rate(island, currency)
        _, high = auction.band(reference, width)
        mine = {entity_of(config, f) for f in traders_of(island, config)}
        tq = sum(o.quantity for o, who, _ in book.buys if who in mine)
        ttop = sum(o.quantity for o, who, _ in book.buys if who in mine and (o.limit or high) >= high)
        before = {who: _hold(island, who, currency) for who in mine}
        broom = int(book.borrow_room)
        room = _quota_room(island, config)
        result = clear(world, island, currency, book, width)
        price = result[0]
        row = DIG["fx"][f"{island.id}.{currency}"][_w()]
        row["n"] += 1
        row["top"] += int(price >= high)
        row["drift_ppm"] += (price - reference) * 1_000_000 // max(1, reference)
        row["tq"] += tq
        row["ttop"] += ttop
        row["tgot"] += sum(max(0, _hold(island, w, currency) - h) for w, h in before.items())
        row["cboff"] += sum(o.quantity for o, who, _ in book.sells if who == ledger.CB)
        row["broom"] += broom
        row["atq"] += int(room is not None and room <= 0)
        return result

    fx_mod.clear = clear_dig

    # 輸入の注文（流そうとした分・出せた分・削られた分のわけ。決まった値段で重みづけ）
    rnd = trade_mod._Round
    order_fn = rnd._import_order

    def import_order_dig(self, island, f, entity, item, good, bloc, left, money_left):
        planned = traders.is_planned(island)
        want = traders.import_want(config, item, planned)
        order = order_fn(self, island, f, entity, item, good, bloc, left, money_left)
        weights = STATE["weights"]
        if weights is None:
            return order
        terms, _ = self._import_terms(island, good, bloc)
        flow = min(want, item.get("m", 0))
        if terms is None or flow <= 0:
            return order
        got = min(order.quantity if order is not None else 0, flow)
        z = weights.get(good, 0)
        row = DIG["imports"][island.id][_w()]
        row["plan" if planned else "market"] += 1
        row["flow"] += z * flow // QUANTITY_SCALE
        row["got"] += z * got // QUANTITY_SCALE
        if got < flow:
            row["cut." + str(item.get("why") or "none")] += z * (flow - got) // QUANTITY_SCALE
        return order

    rnd._import_order = import_order_dig

    # ターンの終わり（測りの台本の数えの後）
    run = game.engine.run_turn

    def run_turn_dig(world):
        if STATE["weights"] is None:
            # 測りの台本が最初のターンの前に作る決まった値段と同じ物（島々の財の値段の平均）
            sums = {}
            for island in world.islands.values():
                if island.has_economy:
                    for g, p in island.economy.prices.items():
                        if p > 0:
                            sums.setdefault(g, []).append(p)
            STATE["weights"] = {g: sum(v) // len(v) for g, v in sums.items()}
        TURN["t"] = world.turn + 1
        report = run(world)
        _turn_end(world, config, traders, traders_of, entity_of)
        return report

    game.engine.run_turn = run_turn_dig


def _turn_end(world, config, traders, traders_of, entity_of) -> None:
    from hakoniwa_core.trade import blocs

    t = TURN["t"]
    w = _w()
    end = t % SPAN == 0
    issuers = {b["currency"] for b in blocs.blocs(world)}
    for i, island in sorted(world.islands.items()):
        if not island.has_economy:
            continue
        planned = traders.is_planned(island)
        row = DIG["isl"][i][w]
        row["turns"] += 1
        row["plan_turns"] += int(planned)
        row["issuer_turns"] += int(i in issuers)
        s = island.stats
        row["exports"] += int(s.get("trade.exports", 0) or 0)
        row["imports"] += int(s.get("trade.imports", 0) or 0)
        room = _quota_room(island, config)
        row["atq"] += int(room is not None and room <= 0)
        if planned:
            for key, value in s.items():
                if key.startswith(export_plan.BORROW + "."):
                    rest = key[len(export_plan.BORROW) + 1 :]
                    head = rest.split(".")[0]
                    if head in ("want", "got", "short"):
                        row["fx86." + head] += int(value or 0)
                    elif head == "stop":
                        row["fx86." + rest] += int(value or 0)
        if end:
            row["debt_end"] = _debt_value(island)
            row["qroom_end"] = -1 if room is None else room
            cb = _ts(island).get("fx", {}).get(ledger.CB, {})
            row["cb_hold_end"] = sum(_to_own(island, int(k), a) for k, (a, _) in cb.items())
            row["cb_lent_end"] = sum(
                _to_own(island, int(k), sum(v.values()))
                for k, v in _ts(island).get(swap_mod.LENT, {}).items()
            )
            exp = island.ext.get(planning.KEY, {}).get(export_plan.KEY, {})
            row["dep_end"] = sum(
                _to_own(island, int(k), a)
                for mine in exp.get(export_plan.DEPOSIT, {}).values()
                for k, a in mine.items()
            )
            row["loan_end"] = sum(
                _to_own(island, int(k), a)
                for mine in exp.get(export_plan.LOAN, {}).values()
                for k, a in mine.items()
            )
            if planned:
                held = 0
                for f in traders_of(island, config):
                    entity = entity_of(config, f)
                    for key, (amount, _) in _ts(island).get("fx", {}).get(entity, {}).items():
                        held += _to_own(island, int(key), amount)
                row["hold_end"] = held
    if end:
        for c in sorted(issuers):
            if c in world.islands:
                DIG["issued"][str(c)][str(w)] = _issued(world.islands[c])


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    original_main = simulate.main

    def main_dig(args):
        measured_load = simulate.load_game  # 測りの台本の load_game（測りの包みを付ける）

        def load_game(path=None):
            game = measured_load(path)
            _install(game)
            return game

        simulate.load_game = load_game
        try:
            return original_main(args)
        finally:
            simulate.load_game = measured_load

    simulate.main = main_dig
    try:
        code = base.main(argv)
    finally:
        simulate.main = original_main
    out = {"span": SPAN, "args": argv, "weights": STATE["weights"]}
    for key, table in DIG.items():
        out[key] = {
            str(k): {str(w): dict(v) if isinstance(v, dict) else v for w, v in rows.items()}
            for k, rows in table.items()
        }
    with open(f"{name}.dig.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"))
    print("w352_quota_dig2: 測りの台本の戻り値", code)
    return 0 if code == 0 and os.path.exists(f"{name}.dig.json") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

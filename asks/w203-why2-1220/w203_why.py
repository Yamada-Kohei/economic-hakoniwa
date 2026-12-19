"""W-203 の小売の倒産と連鎖倒産のわけを見る記録だけの回し（w203-why-1220）。

w203-jitter2-1219 の結果（2026-12-20）で、④ 小売の倒産（倒産だけ）が「変動の外」、連鎖倒産が「新しい 4 つの値の
入の側の 25 件を 1 件ずつ見るまで保留」になった。会議の決め（#9237 の 2）と窓口の頼みに沿って、店が潰れやすく
なったわけ（売上・賃金・電気代・仕入れ・利子と返済）と、連鎖倒産の 25 件のわけを 1 件ずつ見るため、
w203_jitter2.py（w203-jitter2-1219 の台本の写し。変えていない）をそのまま回して、次の 2 つを足す。
どちらも読むだけで、ゲームの中身は変えない（README の digest の確かめ。同じ引数の w203-jitter2-1219 の本と
digest が同じになる）。

<name>.why-island.json: 市場経済と混合経済の島（計画経済の島は施設が倒産しないので外す）ごと・ターンごとに、
  店（商店 shop と百貨店 department_store を分けて）の数と帳簿の和、小売りの市場・物価・賃金・人口。
  列は ISLAND_COLUMNS。帳簿の和は、そのターンに動いていた店（様子が run）だけを足す。losing は赤字が続いて
  いる店（loss_streak が 1 以上）の数、markup_sum ÷ markup_n が店の上乗せ（retail_markup）の平均、op_sum ÷ run が
  稼働率（1000 分の 1）の平均、inventory は在庫の値打ちの和、st_* は全力で動かなかった理由（施設の status の「:」の
  前。hakoniwa_core/stops.py）ごとの数（st_full は理由なし、st_target は売れ行きに合わせて作る量を下げた、st_input は
  原料の品切れ、st_input_price は原料が高い、st_funds は原料を買うお金が無い、st_wages は賃金を払うお金が無い、
  st_power は電力不足、st_workers は働き手不足、st_equipment は設備の傷み、st_starting は工事が済んでまだ動いたことが
  ない、st_other はそれ以外）。
<name>.why-fac.json: 市場経済と混合経済の島の施設ごとに直近 WINDOW ターンの帳簿と借入の様子を持ち、
  差し押さえになったとき（全部の施設。"seized"）と、店が閉鎖に入ったとき（"closing"）に書き出した物。
  列は FAC_COLUMNS。企業の預金（firm_money）は、お金を企業でまとめて持つ民営の企業（firms_funds の段）の
  預金で、企業の無い施設は null。

様子の分け方は w203_dig._state と同じ（run＝動いている、build＝建設中、seized＝差し押さえ、closing＝閉鎖中）。
企業の番号は w203_dig と同じ companies.private_firm_of。帳簿は会計の段の island.books（economy/books.py の
項目。interest は受け取りが正、払いが負）で、ターンの計算の後、simulate が消す前に読む。

使い方（作業ツリーの直下で）: w203_jitter2.py と同じ引数。
    python w203_why.py --price-speed 0.1995 --dig-key long-plan-s18 --dig-island-all --arm on \\
        --scenario plan --seed 18 --turns 1200 --name NAME --island-monthly
--no-why-record（確かめ用。受付の回しでは使わない）を付けると、この 2 つを書かない（w203_jitter2.py と同じ）。
"""

from __future__ import annotations

import json
import sys
from collections import deque
from pathlib import Path
from typing import Any

# 受付は台本を runpy.run_path で回すので、隣の w203_jitter2.py・w203_dig.py・w203_probe.py を読めるように足す
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import w203_dig as dig  # noqa: E402
import w203_jitter2 as jitter2  # noqa: E402
import w203_probe as probe  # noqa: E402

from hakoniwa_core import ledger, simulate  # noqa: E402
from hakoniwa_core.economy import companies, facility_entity  # noqa: E402

WINDOW = 24  # 施設ごとに持つ直近のターンの数
SHOP, STORE = "shop", "department_store"
GROUP_COLUMNS = [
    "run",
    "closing",
    "seized",
    "sales",
    "purchases",
    "electricity",
    "wages",
    "freight",
    "depreciation",
    "interest",
    "tax",
    "dividend",
    "capital",
    "profit",
    "deposit",
    "debt",
    "in_arrears",
    "installment",
    "workers",
    "losing",
    "markup_sum",
    "markup_n",
    "op_sum",
    "inventory",
    *[
        f"st_{g}"
        for g in (
            "full", "target", "input", "input_price", "funds", "wages", "power", "workers", "equipment", "starting", "other"
        )
    ],
]
# 全力で動かなかった理由（施設の status、hakoniwa_core/stops.py）の「:」の前の名前で数える組
STATUS_GROUPS = ("", "target", "input", "input_price", "funds", "wages", "power", "workers", "equipment", "starting")
# 帳簿の項目（economy/books.py）。capital は capital_injection（企業などから入れたお金）
BOOK_ITEMS = {
    "sales": "sales",
    "purchases": "purchases",
    "electricity": "electricity",
    "wages": "wages",
    "freight": "freight",
    "depreciation": "depreciation",
    "interest": "interest",
    "tax": "tax",
    "dividend": "dividend",
    "capital": "capital_injection",
    "profit": "profit",
}
STATS = [
    "cpi",
    "price.retail",
    "volume.retail",
    "retail.need",
    "retail.sold",
    "retail.direct",
    "price.electricity",
    "price.consumer_goods",
    "wage.average",
    "wage.real",
    "population",
    "population.births",
    "population.deaths",
    "layer.general.income",
]
ISLAND_COLUMNS = ["t", *STATS] + [f"shop.{c}" for c in GROUP_COLUMNS] + [f"store.{c}" for c in GROUP_COLUMNS]
FAC_COLUMNS = [
    "t",
    "state",
    "firm",
    "sales",
    "purchases",
    "electricity",
    "wages",
    "freight",
    "depreciation",
    "interest",
    "tax",
    "dividend",
    "capital",
    "profit",
    "deposit",
    "debt",
    "arrears_max",
    "installment",
    "loans",
    "workers",
    "markup",
    "loss_streak",
    "firm_money",
    "op",
    "status",
    "inventory",
    "target",
]

assert FAC_COLUMNS[3 : 3 + len(BOOK_ITEMS)] == list(BOOK_ITEMS)  # 行の帳簿の並びと列の名前をそろえる

ISLANDS: dict[str, Any] = {"regimes": {}, "rows": {}}
EVENTS: list[dict[str, Any]] = []


def _num(v: Any) -> Any:
    return dig._num(v)


def _recorder(defs: Any, config: Any):
    shop_kinds = probe._retail_facility_kinds(defs, config)
    windows: dict[tuple[int, int], deque] = {}
    last: dict[tuple[int, int], str] = {}

    def record(world: Any, t: int) -> None:
        for island in world.islands.values():
            if not island.has_economy:
                continue
            regime = island.regime.get("economy", "")
            if regime == "planned":
                continue
            iid = island.id
            ISLANDS["regimes"][str(iid)] = regime
            books = {b.facility: b for b in island.books}
            loans: dict[str, list[Any]] = {}
            for x in island.loans:
                loans.setdefault(x.borrower, []).append(x)
            groups = {SHOP: dict.fromkeys(GROUP_COLUMNS, 0), STORE: dict.fromkeys(GROUP_COLUMNS, 0)}
            firm_money: dict[int, int] = {}
            alive: set[int] = set()
            for f in island.facilities:
                st = dig._state(f)
                firm = companies.private_firm_of(island, f)
                if firm is not None and firm not in firm_money:
                    firm_money[firm] = ledger.money(island, companies.PREFIX + str(firm))
                b = books.get(f.id)
                items = b.items if b is not None else {}
                ls = loans.get(facility_entity(f.id), [])
                arrears = max((x.arrears for x in ls), default=0)
                installment = sum(x.installment for x in ls if t >= x.repay_from)
                book = [items.get(BOOK_ITEMS[c], 0) for c in BOOK_ITEMS]
                markup = f.economy.get("retail_markup")
                loss_streak = f.economy.get("loss_streak", 0)
                row = (
                    t,
                    st,
                    firm,
                    *book,
                    b.deposit if b is not None else None,
                    b.debt if b is not None else None,
                    arrears,
                    installment,
                    len(ls),
                    f.workers,
                    _num(markup),
                    loss_streak,
                    firm_money.get(firm) if firm is not None else None,
                    f.operating_rate,
                    f.status,
                    b.inventory if b is not None else None,
                    _num(f.economy.get("target")),
                )
                key = (iid, f.id)
                alive.add(f.id)
                win = windows.get(key)
                if win is None:
                    win = windows[key] = deque(maxlen=WINDOW)
                win.append(row)
                prev = last.get(key)
                last[key] = st
                if st == "seized" and prev != "seized":
                    EVENTS.append(
                        {"what": "seized", "t": t, "island": iid, "facility": f.id, "kind": f.kind,
                         "shop": f.kind in shop_kinds, "prev": prev, "rows": [list(r) for r in win]}
                    )
                elif st == "closing" and prev == "run" and f.kind in shop_kinds:
                    EVENTS.append(
                        {"what": "closing", "t": t, "island": iid, "facility": f.id, "kind": f.kind,
                         "shop": True, "prev": prev, "rows": [list(r) for r in win]}
                    )
                if f.kind in (SHOP, STORE):
                    g = groups[f.kind]
                    if st in ("run", "closing", "seized"):
                        g[st] += 1
                    if st == "run":
                        for c, v in zip(BOOK_ITEMS, book):
                            g[c] += v
                        g["deposit"] += b.deposit if b is not None else 0
                        g["debt"] += b.debt if b is not None else 0
                        g["in_arrears"] += 1 if arrears > 0 else 0
                        g["installment"] += installment
                        g["workers"] += f.workers
                        g["losing"] += 1 if (loss_streak or 0) > 0 else 0
                        if isinstance(markup, (int, float)):
                            g["markup_sum"] += markup
                            g["markup_n"] += 1
                        g["op_sum"] += f.operating_rate
                        g["inventory"] += b.inventory if b is not None else 0
                        reason = (f.status or "").split(":", 1)[0]
                        g[("st_" + (reason or "full")) if reason in STATUS_GROUPS else "st_other"] += 1
            for key in [k for k in windows if k[0] == iid and k[1] not in alive]:
                del windows[key]
                last.pop(key, None)
            s = island.stats
            ISLANDS["rows"].setdefault(str(iid), []).append(
                [t, *[_num(s.get(k)) for k in STATS]]
                + [_num(groups[SHOP][c]) for c in GROUP_COLUMNS]
                + [_num(groups[STORE][c]) for c in GROUP_COLUMNS]
            )

    return record


def main(argv: list[str]) -> int:
    argv = list(argv)
    argv, no_why = jitter2._pop(argv, "--no-why-record", False)
    name = argv[argv.index("--name") + 1]
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        if not no_why:
            record = _recorder(game.defs, game.config)
            run = game.engine.run_turn

            def run_turn(world):
                report = run(world)
                record(world, world.turn)  # ターンの計算の後、simulate が帳簿を消す前に読む
                return report

            game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = None
    try:
        code = jitter2.main(argv)
    finally:
        simulate.load_game = original
        if not no_why:
            with open(f"{name}.why-island.json", "w", encoding="utf-8") as fh:
                json.dump(
                    {"about": "w203_why.py の説明の 1", "columns": ISLAND_COLUMNS, **ISLANDS},
                    fh,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            with open(f"{name}.why-fac.json", "w", encoding="utf-8") as fh:
                json.dump(
                    {"about": "w203_why.py の説明の 2", "window": WINDOW, "columns": FAC_COLUMNS, "events": EVENTS},
                    fh,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
        rows = sum(len(v) for v in ISLANDS["rows"].values())
        print(f"w203_why: jitter2 exit {code}, island rows {rows}, events {len(EVENTS)}", flush=True)
    return 0 if code is None else code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

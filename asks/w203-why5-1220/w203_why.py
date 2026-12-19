"""W-203 の小売の倒産と連鎖倒産のわけを見る記録だけの回し（w203-why-1220・why2・why3、店の名簿を足した why4）。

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

<name>.why-shops.json（w203-why4-1220 で足した。会議 #9258 の読み方のため）: 市場経済と混合経済の島の店（商店と
  百貨店）について、次の 3 つ。区切りは BLOCK（100）ターンで、区切り b は T100b+1〜T100b+100（T1・101・201…が初め）。
  census: 区切りの初めのターン（T1・101・201…）に動いている（run）店 1 軒ずつの行。列は CENSUS_COLUMNS。born は
    その施設をこの記録で初めて見たターン（工事の始まり。記録の初めのターン first_t からある店は first_t で、建国の
    時の店を含む。それより前のできたターンは分からない）、opened は初めて動いた（run になった）ターン、firm_since は
    今の企業（companies.private_firm_of。企業の無い店は null）になったターン。帳簿の列はそのターン 1 か月分。
  blocks: 区切りの中で 1 度でも見た店（工事中・閉鎖中・差し押さえを含む）1 軒ずつ・区切りごとの行。列は SHOP_COLUMNS。
    census は区切りの初めのターンに動いていたら 1（census の行と同じ店）。before は区切りに入る前のターンの様子、
    start は区切りで初めて見たときの様子。pauses は動いている（run）店の稼働率が 0 より大きい → 0 になった回数、
    resumes はその後また 0 より大きくなった回数（休業と再開の Claude の読み。op0_turns は稼働率 0 のターン数）。
    closings・closing_t は閉鎖に入った回数と最初のターン（closing_from はその前の様子、closing_idle・closing_loss は
    そのときの動かないターン数 idle_turns と赤字のターン数 loss_streak。firms.exit_idle_turns・exit_loss_turns の
    12 に届いた方がわけ。どちらも届いていなければ設備の傷み）、reopen_t は閉鎖中から動くに戻った（居抜きで売れた）
    ターン、seizures・seized_t・seized_from は差し押さえ、resold_t は差し押さえから動くに戻ったターン、gone_t は
    島から消えたターン（たたんだ・工事をやめた・取り壊した）。sum_* は動いていたターンだけの帳簿の和。
  entry: 店の参入（firms の EntryExit._enter の店だけの回。1 島 1 ターン 1 店まで）の区切りごと・島ごとの回数
    （tries）と建った数（entered）と、建たなかったわけ（reasons。firms.pick_block が選ぶ「施設:わけ」、候補が無ければ
    none）の数。列は ENTRY_COLUMNS。読むだけで、参入の計算は変えない。

様子の分け方は w203_dig._state と同じ（run＝動いている、build＝建設中、seized＝差し押さえ、closing＝閉鎖中）。
企業の番号は w203_dig と同じ companies.private_firm_of。帳簿は会計の段の island.books（economy/books.py の
項目。interest は受け取りが正、払いが負）で、ターンの計算の後、simulate が消す前に読む。

使い方（作業ツリーの直下で）: w203_jitter2.py と同じ引数。
    python w203_why.py --price-speed 0.1995 --dig-key long-plan-s18 --dig-island-all --arm on \\
        --scenario plan --seed 18 --turns 1200 --name NAME --island-monthly
--no-why-record（確かめ用。受付の回しでは使わない）を付けると、この 3 つを書かない（w203_jitter2.py と同じ）。
"""

from __future__ import annotations

import inspect
import json
import sys
from collections import Counter, deque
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
from hakoniwa_core.modules import firms as firms_module  # noqa: E402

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

BLOCK = 100  # 店の名簿と区切りの長さ（T1・101・201…が区切りの初め）
CENSUS_COLUMNS = [
    "t",
    "island",
    "facility",
    "kind",
    "owner",
    "firm",
    "firm_since",
    "workers",
    "born",
    "opened",
    *BOOK_ITEMS,
    "deposit",
    "debt",
    "installment",
    "arrears_max",
    "op",
    "status",
    "loss_streak",
    "idle_turns",
    "markup",
]
SHOP_COLUMNS = [
    "b",
    "t0",
    "island",
    "facility",
    "kind",
    "owner",
    "born",
    "opened",
    "firm_since",
    "before",
    "start",
    "census",
    "firm_start",
    "firm_end",
    "workers_start",
    "workers_end",
    "deposit_start",
    "debt_start",
    "deposit_end",
    "debt_end",
    "turns",
    "run_turns",
    "op0_turns",
    "pauses",
    "resumes",
    "losing_turns",
    "arrears_turns",
    "closings",
    "closing_t",
    "closing_from",
    "closing_idle",
    "closing_loss",
    "reopen_t",
    "seizures",
    "seized_t",
    "seized_from",
    "resold_t",
    "gone_t",
    "end",
    *[f"sum_{c}" for c in BOOK_ITEMS],
]
ENTRY_COLUMNS = ["b", "t0", "island", "tries", "entered", "reasons"]

ISLANDS: dict[str, Any] = {"regimes": {}, "rows": {}}
EVENTS: list[dict[str, Any]] = []
SHOPS: dict[str, Any] = {"first_t": None, "census": [], "blocks": []}
ENTRY: dict[tuple[int, int], list[Any]] = {}  # (区切り, 島) → [回数, 建った数, わけの数]


def _block(t: int) -> int:
    return (t - 1) // BLOCK


def _entry(island: Any, turn: int, entered: bool, blocks: list[Any]) -> None:
    """店の参入の回を 1 つ数える（読むだけ。firms.pick_block は blocks から選ぶだけで何も変えない）。"""
    e = ENTRY.get((_block(turn), island.id))
    if e is None:
        e = ENTRY[(_block(turn), island.id)] = [0, 0, Counter()]
    e[0] += 1
    if entered:
        e[1] += 1
    elif blocks:
        _, kind, reason, _ = firms_module.pick_block(blocks)
        e[2][f"{kind}:{reason}"] += 1
    else:
        e[2]["none"] += 1


def _num(v: Any) -> Any:
    return dig._num(v)


class _Gone:
    """区切りの初めのターンに消えた店の行を作るための、施設の代わり（番号と、前に見た種類と持ち主）。"""

    def __init__(self, fid: int, s: dict[str, Any]) -> None:
        self.id = fid
        self.kind = s["kind"]
        self.owner = s["owner"]


def _recorder(defs: Any, config: Any):
    shop_kinds = probe._retail_facility_kinds(defs, config)
    windows: dict[tuple[int, int], deque] = {}
    last: dict[tuple[int, int], str] = {}
    tracked: dict[int, dict[int, dict[str, Any]]] = {}  # 島 → 店の番号 → 店の追いかけ（.why-shops.json）
    now: dict[str, Any] = {"block": None}

    def flush(s: dict[str, Any]) -> None:
        acc = s["acc"]
        if acc is not None:
            acc["opened"] = s["opened"]  # 区切りの中で開いた店も、開いたターンを書く
            SHOPS["blocks"].append([_num(acc[c]) for c in SHOP_COLUMNS])
            s["acc"] = None

    def finish() -> None:
        for shops in tracked.values():
            for s in shops.values():
                flush(s)

    def start_acc(blk: int, t: int, iid: int, f: Any, s: dict[str, Any], st: str | None, firm: Any) -> dict[str, Any]:
        acc: dict[str, Any] = dict.fromkeys(SHOP_COLUMNS)
        t0 = blk * BLOCK + 1
        acc.update(
            b=blk, t0=t0, island=iid, facility=f.id, kind=f.kind, owner=f.owner, born=s["born"],
            firm_since=s["firm_since"], before=s["last"], start=st,
            census=1 if (st == "run" and t == t0) else 0, firm_start=firm,
            turns=0, run_turns=0, op0_turns=0, pauses=0, resumes=0, losing_turns=0, arrears_turns=0,
            closings=0, seizures=0,
        )
        for c in BOOK_ITEMS:
            acc["sum_" + c] = 0
        return acc

    def record(world: Any, t: int) -> None:
        if SHOPS["first_t"] is None:
            SHOPS["first_t"] = t
        blk = _block(t)
        if now["block"] is not None and blk != now["block"]:
            finish()  # 前の区切りの行を書き出す
        now["block"] = blk
        t0 = blk * BLOCK + 1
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
            shops = tracked.setdefault(iid, {})
            shop_alive: set[int] = set()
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
                if f.kind in shop_kinds:
                    shop_alive.add(f.id)
                    s = shops.get(f.id)
                    if s is None:
                        s = shops[f.id] = {
                            "born": t, "opened": None, "firm": firm, "firm_since": t, "last": None, "op": None,
                            "paused": False, "acc": None, "kind": f.kind, "owner": f.owner,
                        }
                    elif firm != s["firm"]:
                        s["firm"] = firm
                        s["firm_since"] = t
                    s["owner"] = f.owner
                    if st == "run" and s["opened"] is None:
                        s["opened"] = t
                    deposit = b.deposit if b is not None else None
                    debt = b.debt if b is not None else None
                    acc = s["acc"]
                    if acc is None:
                        acc = s["acc"] = start_acc(blk, t, iid, f, s, st, firm)
                        acc["workers_start"] = f.workers
                        acc["deposit_start"] = deposit
                        acc["debt_start"] = debt
                    prev = s["last"]
                    acc["turns"] += 1
                    acc["end"] = st
                    acc["firm_end"] = firm
                    acc["workers_end"] = f.workers
                    acc["deposit_end"] = deposit
                    acc["debt_end"] = debt
                    if st == "run":
                        acc["run_turns"] += 1
                        for c, v in zip(BOOK_ITEMS, book):
                            acc["sum_" + c] += v
                        if f.operating_rate <= 0:
                            acc["op0_turns"] += 1
                            if prev == "run" and not s["paused"] and (s["op"] or 0) > 0:
                                acc["pauses"] += 1
                                s["paused"] = True
                        elif s["paused"]:
                            acc["resumes"] += 1
                            s["paused"] = False
                        if (loss_streak or 0) > 0:
                            acc["losing_turns"] += 1
                        if arrears > 0:
                            acc["arrears_turns"] += 1
                        if prev == "closing" and acc["reopen_t"] is None:
                            acc["reopen_t"] = t
                        if prev == "seized" and acc["resold_t"] is None:
                            acc["resold_t"] = t
                    else:
                        s["paused"] = False
                        if st == "closing" and prev not in (None, "closing"):
                            acc["closings"] += 1
                            if acc["closing_t"] is None:
                                acc["closing_t"] = t
                                acc["closing_from"] = prev
                                acc["closing_idle"] = f.economy.get("idle_turns", 0)
                                acc["closing_loss"] = loss_streak
                        elif st == "seized" and prev not in (None, "seized"):
                            acc["seizures"] += 1
                            if acc["seized_t"] is None:
                                acc["seized_t"] = t
                                acc["seized_from"] = prev
                    s["last"] = st
                    s["op"] = f.operating_rate
                    if st == "run" and t == t0:
                        SHOPS["census"].append(
                            [
                                t, iid, f.id, f.kind, f.owner, firm, s["firm_since"], f.workers, s["born"], s["opened"],
                                *book, deposit, debt, installment, arrears, f.operating_rate, f.status, loss_streak,
                                f.economy.get("idle_turns", 0), _num(markup),
                            ]
                        )
            for key in [k for k in windows if k[0] == iid and k[1] not in alive]:
                del windows[key]
                last.pop(key, None)
            for fid in [x for x in shops if x not in shop_alive]:
                s = shops.pop(fid)  # 施設の番号は使い回さない（IslandState.next_facility_id）
                acc = s["acc"]
                if acc is None:  # 区切りの初めのターンに消えた店
                    acc = s["acc"] = start_acc(blk, t, iid, _Gone(fid, s), s, None, s["firm"])
                acc["gone_t"] = t
                acc["end"] = "gone"
                flush(s)
            s = island.stats
            ISLANDS["rows"].setdefault(str(iid), []).append(
                [t, *[_num(s.get(k)) for k in STATS]]
                + [_num(groups[SHOP][c]) for c in GROUP_COLUMNS]
                + [_num(groups[STORE][c]) for c in GROUP_COLUMNS]
            )

    return record, finish


def main(argv: list[str]) -> int:
    argv = list(argv)
    argv, no_why = jitter2._pop(argv, "--no-why-record", False)
    name = argv[argv.index("--name") + 1]
    original = simulate.load_game
    original_try = firms_module.EntryExit._try_enter
    signature = inspect.signature(original_try)
    finishers: list[Any] = []

    def load_game(path=None):
        game = original(path)
        if not no_why:
            record, finish = _recorder(game.defs, game.config)
            finishers.append(finish)
            run = game.engine.run_turn

            def run_turn(world):
                report = run(world)
                record(world, world.turn)  # ターンの計算の後、simulate が帳簿を消す前に読む
                return report

            game.engine.run_turn = run_turn
        return game

    def try_enter(self, *args, **kwargs):
        entered = original_try(self, *args, **kwargs)
        bound = signature.bind(self, *args, **kwargs)
        if bound.arguments.get("shops"):  # 店だけの回（FM-69）
            _entry(bound.arguments["island"], bound.arguments["ctx"].turn, bool(entered), bound.arguments["blocks"])
        return entered

    simulate.load_game = load_game
    if not no_why:
        firms_module.EntryExit._try_enter = try_enter
    code = None
    try:
        code = jitter2.main(argv)
    finally:
        simulate.load_game = original
        firms_module.EntryExit._try_enter = original_try
        for finish in finishers:
            finish()
        if not no_why:
            with open(f"{name}.why-shops.json", "w", encoding="utf-8") as fh:
                entry = [
                    [blk, blk * BLOCK + 1, iid, e[0], e[1], dict(sorted(e[2].items()))]
                    for (blk, iid), e in sorted(ENTRY.items())
                ]
                json.dump(
                    {
                        "about": "w203_why.py の説明の 3",
                        "block": BLOCK,
                        "first_t": SHOPS["first_t"],
                        "census_columns": CENSUS_COLUMNS,
                        "census": SHOPS["census"],
                        "columns": SHOP_COLUMNS,
                        "blocks": SHOPS["blocks"],
                        "entry_columns": ENTRY_COLUMNS,
                        "entry": entry,
                    },
                    fh,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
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
        print(
            f"w203_why: jitter2 exit {code}, island rows {rows}, events {len(EVENTS)}, "
            f"census {len(SHOPS['census'])}, shop blocks {len(SHOPS['blocks'])}, entry {len(ENTRY)}",
            flush=True,
        )
    return 0 if code is None else code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

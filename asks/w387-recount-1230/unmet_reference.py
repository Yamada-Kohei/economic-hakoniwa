"""参考の欄「買いたい量のうち買えなかった割合」を測りの台本に入れる部品（読むだけで、計算は変えない）。

崩れの数え方の会議 #9482 の結論（#9614）とネオンの返事 #9623 の形。崩れの線と品切れの数え方は
今のまま。これは線の外の参考の欄で、揺れが分かってから線にするかを決める。

- 島×ターンごとに、分けごとの Σ(注文した量 − 約定した量) × 初めの値段 ÷ Σ注文した量 × 初めの値段
  を出す（初めの値段は島の初めの値段で、実質の産出と同じ）。
- 分け: 家計（家計と自給の村の買い）の食料（穀物・魚・肉・加工食品）と食料の外、
  工場（民営と国営の施設の買い）の原料・燃料（施設の注文。海運業の燃料と船もここ）と
  設備（建てる工事の資材・直す資材）、家計の全部・工場の全部・工場の設備の全部、
  学校と大学（工場に入れず別に）。火力発電所の燃料の買い足し・国の穀物の備蓄の買い足し・
  計画経済の商社の輸出の計画の分・売れ残りの値引きの売りは除く。政府の工事・国の倉庫・
  商社・海外の商人の買いも数えない。
- 計画経済／ほか・期間ごとに、割合の和と、買いたい量のあった島×ターンの数、
  割合が 20% 以上・50% 以上の島×ターンの数（裾。境目は仮）、注文した量と約定した量
  （初めの値段で足した額。買えた量）を残す。
- コデックスの足し（#9614）: 買いたい量が 0 の島×ターンは平均に入れず、その件数を残す。
  件数は「経済のある島×ターンの数（unmet_islands。grp|period ごと）−
  買いたい量のあった島×ターンの数（unmet_n）」。
- 注文と約定は、市場の段が市場の記録の buyers を作るときの注文の表から読む
  （market._by_group を包んで同じ注文を分けて足すだけで、戻り値も計算も変えない）。
  家計の注文には値段の段も入るので、値段が高くて買わなかった段も買えなかった量に入る
  （品切れだけではない）。
- w288-w238v3-combo-1221 の台本の中に書いた物と同じ数え方で、unmet_islands と、工場の全部に
  fac_other（施設の注文の種類が施設・工事・修理の外。今は無い）を入れることだけを足した。

使い方（台本の中で）:

    from unmet_reference import Unmet
    ref = Unmet(market_mod)          # load_game の前に
    ref.install()                    # market._by_group を包む
    # 毎ターン: run_turn の前に ref.new_turn()、後に経済のある島ごとに
    ref.island(island, f"{grp}|{period}", prices0[island.id], food_goods)
    # 終わりに out へ ref.out を足して書く（キーは unmet_*）

集計は unmet_summary（下）か、同じ形の tally の関数で。
"""

from __future__ import annotations

from typing import Any

# 分け → まとめ（家計の全部・工場の全部・工場の設備）
UNMET_TOP = {
    "food": ("household",),
    "hh_other": ("household",),
    "inputs": ("factory",),
    "build": ("factory", "equipment"),
    "repair": ("factory", "equipment"),
    "fac_other": ("factory",),
}
TAILS = (20, 50)  # 裾: 買えなかった割合がこの % 以上の島×ターン（境目は仮）
KEYS = (
    "unmet_sum",
    "unmet_n",
    "unmet_tail20",
    "unmet_tail50",
    "unmet_want_real",
    "unmet_got_real",
    "unmet_islands",
)


def _add(d: dict, k: str, v: float) -> None:
    d[k] = d.get(k, 0) + v


class Unmet:
    def __init__(self, market_mod: Any) -> None:
        self.market = market_mod
        # 戻り値の dict の id → (その dict, {分け: [注文した量, 約定した量]})。
        # dict を持っておくので、ターンの間に id が使い回されることはない。毎ターンの初めに空にする
        self.side: dict[int, tuple] = {}
        self.out: dict[str, dict] = {k: {} for k in KEYS}

    def install(self) -> None:
        market = self.market
        original = market._by_group
        side = self.side
        # 施設の注文の種類 → 工場の分け（ほかは fac_other）
        kinds = {market.FACILITY: "inputs", market.SITE: "build", market.REPAIR: "repair"}

        def by_group(config, orders, filled, *rest):
            # rest: MK-54（market.food_unmet_signal）の入った版で足された市場の結果。そのまま渡す
            res = original(config, orders, filled, *rest)
            cats: dict[str, list[int]] = {}
            for k, (order, party) in enumerate(orders):
                if party.clearance or party.fuel_reserve or party.stockpile or party.export_plan:
                    continue
                g = market.party_group(config, party)
                if g == market.GROUP_HOUSEHOLD:
                    cat = "hh"  # 食料かどうかは、読むときに財で分ける
                elif g in (market.GROUP_PRIVATE, market.GROUP_STATE):
                    cat = "public" if party.public else kinds.get(party.kind, "fac_other")
                else:
                    continue
                row = cats.setdefault(cat, [0, 0])
                row[0] += order.quantity
                row[1] += filled[k] if k < len(filled) else 0
            side[id(res)] = (res, cats)
            return res

        # 市場の段は呼ぶときにモジュールの名前を引くので、包んだ物が呼ばれる
        market._by_group = by_group

    def new_turn(self) -> None:
        self.side.clear()

    def island(self, island: Any, key: str, start: dict, food_goods: set[str]) -> None:
        """経済のある島の 1 ターン分を足す。key は "grp|period"、start は島の初めの値段。"""
        out = self.out
        _add(out["unmet_islands"], key, 1)
        # 分け → [注文した量, 約定した量]（初めの値段で足した額）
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
            _add(out["unmet_sum"], k2, share)
            _add(out["unmet_n"], k2, 1)
            _add(out["unmet_want_real"], k2, want_v)
            _add(out["unmet_got_real"], k2, got_v)
            for tail in TAILS:
                if share * 100 >= tail:
                    _add(out[f"unmet_tail{tail}"], k2, 1)


def unmet_summary(d: dict, cat: str, grp: str | None = None, p: str | None = None) -> dict:
    """参考の欄の和（grp・p が None なら全部）: 島×ターンの数 n・割合の和・裾の数・
    注文と約定の額と、買いたい量が 0 で平均に入れなかった島×ターンの数 zero
    （経済のある島×ターンの数 − n）。"""
    acc = {"n": 0, "sum": 0.0, "tail20": 0, "tail50": 0, "want": 0.0, "got": 0.0, "islands": 0}
    for k, cnt in (d.get("unmet_islands") or {}).items():
        g, pp = k.split("|")
        if (grp is None or g == grp) and (p is None or pp == p):
            acc["islands"] += cnt
    for k, cnt in (d.get("unmet_n") or {}).items():
        c, g, pp = k.split("|")
        if c != cat or (grp is not None and g != grp) or (p is not None and pp != p):
            continue
        acc["n"] += cnt
        acc["sum"] += d["unmet_sum"].get(k, 0)
        acc["tail20"] += (d.get("unmet_tail20") or {}).get(k, 0)
        acc["tail50"] += (d.get("unmet_tail50") or {}).get(k, 0)
        acc["want"] += (d.get("unmet_want_real") or {}).get(k, 0)
        acc["got"] += (d.get("unmet_got_real") or {}).get(k, 0)
    acc["zero"] = acc["islands"] - acc["n"]
    return acc

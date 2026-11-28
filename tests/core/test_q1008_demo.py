"""Q.1008（W-295）の再現見本: 「機械が高い」で止まる部品工場の、買いの上限のずれ。

これは直すための試験ではなく、今の仕組みでずれが起きることを数字で見せる見本です
（掲示板 #7044 の2件目。本体コードは触りません）。

あらすじ:
- 財の初値は「一番安い作り方の原価（資本の費用込み）＋1割」で解かれる
  （hakoniwa_core/economy/prices.py の _solve_prices / _recipe_cost）。
- 一方、買い手の指値の上限 input_limit は「変動費の利益がちょうど0になる値段」で、
  資本の費用を入れない（同ファイル variable_profit / input_limit）。
- なので全部が初値のうちは上限は機械の初値より上にあり、買える。
- でも上限は「今の価格表」から残りとして計算されるので、作る物（自動車部品）の
  値段が少し下がるだけで大きく下がる。機械の値段が初値のままでも、上限がそれを
  下回れば市場で買えず、不足のわけが「価格」になって INPUT_PRICE（機械が高い）で止まる。

数字は 2026-11-29 時点の main（e63445dc）での実測です。定義データが変わったら
数字も変わります（そのときは関係だけを見ること: 初値では上限 > 機械の初値、
部品が下がった後は上限 < 機械の初値）。
"""

from __future__ import annotations

from hakoniwa_core.economy.prices import input_limit, variable_profit
from tests.core.test_rules import add, make_island, with_economy
from tests.core.test_rules import game as game  # noqa: F401 （試験の部品を使い回す）


def test_q1008_buying_limit_shifts_away_from_initial_price(game):
    island = make_island(game)  # 地下資源は石炭・鉄鉱石の小さい島
    f = add(island, "auto_parts_plant", 5, 5)  # 自動車部品工場（作り方 default）
    with_economy(game, island)
    defs, config = game.defs, game.config
    wage = f.economy["wage"]
    prices = island.economy.prices  # この島の初値の表

    # 初値の表: 機械 2,808,892、自動車部品 24,658、賃金 1,000。
    assert prices["machinery"] == 2_808_892
    assert prices["auto_parts"] == 24_658
    assert wage == 1_000

    # 全部が初値のうちは、変動費の利益はプラスで、機械の買いの上限は機械の初値より上。
    # （初値には資本の費用＋1割が入っているが、上限の計算は資本の費用を見ないため。）
    assert variable_profit(defs, config, f, prices, wage, 0) > 0
    limit_at_initial = input_limit(defs, config, f, "machinery", prices, wage, 0)
    assert limit_at_initial == 3_115_940
    assert limit_at_initial > prices["machinery"]  # 初値の機械なら買える

    # ここから機械の値段は初値のまま動かさず、自動車部品の値段だけを 5% 下げる
    # （値段の動きの幅は1ターン10%までなので、1ターンでも起きうる動き）。
    moved = dict(prices)
    moved["auto_parts"] = round(prices["auto_parts"] * 0.95)
    assert moved["auto_parts"] == 23_425  # 24,658 → 23,425（-1,233）
    assert moved["machinery"] == prices["machinery"]  # 機械の値段は初値のまま

    # 上限は 3,115,940 → 1,882,940 へ 1,233,000 下がり、機械の初値を下回る。
    # 部品は全力で 200 組作るのに機械は 0.2 個しか使わないので、部品の値下がり分が
    # 200 / 0.2 = 1,000 倍になって上限に効く。変動費の利益もマイナスに転じる。
    assert variable_profit(defs, config, f, moved, wage, 0) < 0
    limit_after = input_limit(defs, config, f, "machinery", moved, wage, 0)
    assert limit_after == 1_882_940
    assert limit_at_initial - limit_after == 1_233_000

    # 結論: 機械の値段が初値から1つも上がっていなくても、この工場はもう機械を
    # 初値では買えない。市場に初値以上の売りしか残っていなければ買えず、
    # 生産は INPUT_PRICE（「機械が高い」）で止まる。これが Q.1008 のずれの実例。
    assert limit_after < moved["machinery"]

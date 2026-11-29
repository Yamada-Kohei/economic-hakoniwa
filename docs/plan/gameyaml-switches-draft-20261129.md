# 既定が切の切り替え（game.yaml）の一覧 — 下書き

台帳 P1（測りの土台）の材料。掲示板 #7121 の 5 件目として作成（2026-11-29、むぎ）。
台帳 P1 の行: 「既定は切の切り替えの一覧（今 6 つ以上）」。

- 基にした版: origin/main `ce6189bc` の `game.yaml`（リポジトリのルート。サーバー設定）。
- 数え方: 「入にすると仕組みが動き、既定では動いていない」ものを本表に入れた。
  boolean の `false` と、「0 で切」とコメント・コードで決まっている 0 が対象。
  0 でも量や上限そのものは、末尾の「参考」に分けた。
- 結果: 本表 **9 件**（false が 7 件、0 で切が 2 件）。

## 本表 A: false が既定の切り替え（7 件）

| 設定（game.yaml の行） | 既定 | 何を切り替えるか | コードの参照先 | 台帳の番号 |
|---|---|---|---|---|
| `market.shortage_response`（253 行） | false | 要望B（品切れの伝わり方）。入にすると、supply で買えなかった買い手も指値を上げ、売り手は島の買えなかった量を、採算が合って増やせる施設に「増やせる余地」の割合で配る | `hakoniwa_core/modules/market/__init__.py` の `shortage_response_on()`（838 行。設定が無い場合も切として読む） | 要望B（倭国さん。台帳 C1 の行に「切り替えは切のまま」と記載。W 番号なし） |
| `trade.trader_expand`（345 行） | false | 商社の建て増し。扱える重さで取り逃した引き合う輸入が直近 12 ターンの半分以上にあり、儲けが費用に引き合えば規模を 1 つ上げる（1 社 1 回まで、`trade.trader_max_size: 2`）。計画経済の島は対象外 | `hakoniwa_core/trade/setup.py` 302 行 | W-308 |
| `trade.shipping_reentry`（350 行） | false | 海運業の再参入。倒れた海運の会社を管財人の売りで船団ごと引き継ぎ（国営の島では政府が引き取り）、買い手が付かなければ船を国の倉庫に残し、後継の会社を置く | `hakoniwa_core/trade/reentry.py` 71 行、`hakoniwa_core/modules/trade/__init__.py` 2649 行 | W-308 |
| `trade.offtake.enabled`（356 行） | false | 商社と作り手の引き取り契約。市場経済の島の商社が、輸出の狙う量まで島の作り手に期間つきの契約を申し込む。対象の財は `trade.offtake.goods`（既定は石炭だけ） | `hakoniwa_core/trade/offtake.py` 87 行、`hakoniwa_core/trade/traders.py` 758 行 | W-307（FX-87。続きの観測は台帳 ST-24） |
| `power.household_curve`（745 行） | false | 家計の電気の買い方。入にすると、家計の層はいつもの電気料金を真ん中に段の注文を出し、払える分だけ買う。切なら前の 1 本の注文（`power.household_share` を超える料金では層の全員が買わない） | `hakoniwa_core/modules/production/__init__.py` 445 行（`_household_curve` は `modules/market/__init__.py` 3574 行） | LB-47（台帳 C2 で「入と切」を 1 回測る予定） |
| `population.return_to_land`（761 行） | false | 帰農。入にすると、町の仕事のない人のうち働き口の近くの町へ移れずに残った人が、空きのある近い村へ移り住んで自給の農業に戻る。切なら村へは移らない（飢饉のときを除く） | `hakoniwa_core/modules/population/__init__.py` 1228 行 | W-272 の PO-64（W-272 本体は 2026-11-25 に済み。PO-64 は切のまま） |
| `planning.export.borrow_age_limit`（1008 行） | false | 輸出の計画の融通の借り方（案 1）。入にすると、1 年を超えた元本が残っている計画経済の島は、融通で新しく借りない。案 2 の `planning.export.debt_service` は既定が入 | `hakoniwa_core/modules/trade/__init__.py` 1799 行 | FX-86 の案 1（関連は W-299。案 2 は導入済み） |

## 本表 B: 0 で切になる切り替え（2 件）

| 設定（game.yaml の行） | 既定 | 何を切り替えるか | コードの参照先 | 台帳の番号 |
|---|---|---|---|---|
| `trade.plan_fx_reserved`（334 行） | 0 | 計画経済の国営の商社の外貨の取り置き。財の定義の `fx_priority` がこの値以下の財だけ、外貨を先に取り置く。0 は取り置かない（順は効いていない）。1 にすると輸出の計画の上で停電・崩れが悪くなった記録がある | `hakoniwa_core/modules/trade/__init__.py` 2323 行 | FX-76（関連は W-275） |
| `fiscal.minimum_wage`（684 行） | 0 | 最低賃金の建国のときの値。0 は決めない。建国のときに国の政策（`policy.minimum_wage`）へ読み込まれ、その後は命令 `set_labor_policy` で変える。仕組みの入切というより「政策の初めの値が無し」なので、A の 7 件とは性質が少し違う | `hakoniwa_core/economy/start.py` 70 行 | 番号なし（最低賃金の命令の注意表示は W-255 で済み） |

## 参考: 0 だが切り替えではないもの

本表には入れなかったが、0 のために「無い・しない」になっている値。測りの軸にするなら別扱いが要る。

| 設定（game.yaml の行） | 既定 | 内容 |
|---|---|---|
| `labor.max_cut`（197 行） | 0 | 賃金が 1 ターンに下がる上限。0 で賃金は下がらない（下げ幅の上限であって、仕組みの入切ではない） |
| `trade.idle_crew`（316 行） | 0.0 | 港につないでいる船を守る船員（船団に対する割合）。0 で船員を置かない（`hakoniwa_core/trade/ships.py` 399 行）。台帳の番号なし |
| `world.sample_resources` の `copper_ore`・`uranium_ore`（77 行） | 0 | 一括シミュレーションとサンプルの島が初めに選ぶ鉱業資源の重み。銅は `world.veins` の鉱脈で上限の外に置かれるので、ここでは選ばない |
| `fiscal.budget` の `housing`・`security`・`subsidies`・`defense_personnel`・`defense_procurement`（703 行） | 0 | 建国のときの年の予算の額（0 円）。計画経済は `fiscal.budget_planned` で `housing` だけ 150 になる |
| `population.happiness_phase1`・`happiness_phase2` の `consumer_goods`・`water`・`education`、`happiness_before_housing` の `housing`（823〜827 行） | 0 | 昔のフェーズから移し替えた島向けの幸福度の重み。その時代に無かった項目の重みが 0 |
| `founding.fit_share.food`（155 行） | 0.0 | 建国の施設の置き方のしきい値。0 は「切」ではなく「残りがあれば置く」の意味 |
| `labor.dismissal.weak.months`（219 行） | 0 | 弱い解雇の決まりの手当の月数（0 か月）。1 つの段の値 |

## 対象外にしたもの

- 既定が入の切り替え（例: `foreign_merchant.enabled: true`、`population.farming_by_housing: true`、`population.subsistence_sales: true`、`housing.upgrade_without_subsistence: true`、`planning.export.deposit_surplus: true`、`planning.export.debt_service: true`）は、この一覧の対象外。
- `stages`（ターンの段の並び）は全て入っている。段を外すこと自体は game.yaml でできるが、「既定が切」には当たらない。

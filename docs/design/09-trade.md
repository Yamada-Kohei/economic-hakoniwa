# 9 貿易と為替

島と島をつなぐ仕組みです。全島の段の形と島をまたぐお金、港と海運、貿易圏と圏の市場、商社、二国間契約と援助、海外の商人、為替の板寄せ、外貨準備と介入と固定相場、中央銀行どうしの融通、資本取引と外国の国債、国際収支を扱います。関税・輸出補助・輸入の割り当て・禁輸の中身はタブ 6、島の中の市場と運賃はタブ 3、国債の入札と売買の市場と市中銀行はタブ 7、国をまたぐ移民はタブ 2、議会が要る命令と計画経済の貿易の独占の決め方はタブ 10 を見ます。

## コードの場所と試験

- 貿易の段（全島）と貿易の確かめの段: `hakoniwa_core/modules/trade/`（段 `trade`・`trade_check`）
- 部品: `hakoniwa_core/trade/`（`money.py` 島をまたぐお金、`fx.py` 為替、`swap.py` 中央銀行どうしの融通、`ships.py` 港と海運、`orders.py` 船の前注文、`reentry.py` 海運業の再参入、`blocs.py` 貿易圏と圏の市場、`traders.py` 商社、`contracts.py` 二国間契約と物の援助、`merchant.py` 海外の商人、`food_merchant.py` 物がないときの海外の食料商人（FX-73）、`policy.py` 産業政策と国際金融の政策、`abroad.py` 資本取引と外国の国債、`balance.py` 国際収支、`setup.py` 建国と移し替えで置くもの、`staff.py` 港・海運業・商社の雇う人数）
- 国債の段の外国の買い手: `hakoniwa_core/modules/bonds/`（3-3 から全島の段）
- 定義: `packs/base/data/facilities.yaml` の `port`・`shipping`・`trading`・`shipyard`、`goods.yaml` の `transport_ship` と各財の `freight_weight`、`regimes.yaml` の `capital_controls`
- 試験: tests/core/test_trade.py、tests/core/test_trade_charter.py、tests/core/test_ship_orders.py、tests/core/test_shipping_reentry.py、tests/core/test_disaster_food.py、tests/core/test_phase3_3.py、tests/core/test_playtest5_fixes.py、tests/core/test_codex_turn300_fixes.py、tests/server/test_trade.py、tests/server/test_phase3_3.py

## つながり

- 前提にしていること: 島の市場の値段と買えなかった量（タブ 3）、施設の帳簿と運転資金（タブ 5）、国庫と国の倉庫と産業政策（タブ 6）、中央銀行と政策金利と国債の入札（タブ 7）、議会と経済体制（タブ 10）。
- 前提にされていること: 島の市場の売り手と買い手としての商社（タブ 3）、石炭の出ない島の産業（タブ 5）、関税の収入（タブ 6）、外国の国債の持ち手（タブ 7）、移民の送金と預金の持ち出し（タブ 2）、計画経済の貿易の独占（タブ 10）、為替と国際収支の画面（タブ 11）、関門の為替と外国の資産の目安（タブ 12）。
- 詳しくは下の「前提と依存」。

## 決まりの一覧

| 番号 | 決まり（一行） | 状態 | 設定の名前 | 試験 |
| --- | --- | --- | --- | --- |
| FX-01 | 島をまたぐ処理は全島の段（`collect` → `resolve` → `apply`）で書き、島の順番は結果に効かない。取り合いは距離・優先順位・島の番号の順で、並んだときだけ世界の種の乱数を使う | 決定 |  | tests/core/test_phase3_3.py::test_island_order_does_not_change_the_bond_stage |
| FX-02 | 通貨は島ごとに1つで、番号は島の番号。島の帳簿はその島の通貨だけで書く | 決定 |  | tests/server/test_trade.py::test_currencies_with_the_same_name_show_the_country |
| FX-03 | 外国の主体が持つ自国通貨は、発行した島の帳簿の非居住者の預金（持ち手 `nr:<島>:<主体>`、中央銀行に置く、利子なし）。持つ側の島では帳簿に入れず、主体ごとの外貨の持ち高に持つ | 決定 |  | tests/core/test_trade.py::test_central_bank_buys_when_there_are_only_sellers |
| FX-04 | 外貨の持ち高は量と帳簿の値打ち（手に入れたときの自国通貨の額）を持ち、売ったときの差を為替の実現損益にする。評価益は売るまで配当・税・納付に回さない | 決定 |  | （未確認） |
| FX-05 | 世界の確かめ（`trade_check`）: どの組でも「Y が持つ X の外貨 = X の帳簿の `nr:Y:*` の預金」、運ぶ途中の荷は消えも増えもしない、融通と外国の国債の貸し借りが両側で合う。崩れたらそのターンを失敗にする | 決定 |  | tests/core/test_phase3_3.py::test_world_check_finds_swap_mismatch, tests/core/test_phase3_3.py::test_world_check_finds_foreign_bond_mismatch |
| FX-06 | 島の外との物の出入りはすべて港を通り輸送船で運ぶ（海外の商人だけは要らない）。港は海か浅瀬に接する平地の施設で、1ターンに積み下ろせる重さに上限があり、扱った量に合わせて雇う | 決定 | `trade.port_capacity`, `trade.port_labor` | tests/core/test_trade.py::test_blocs_form_and_goods_are_shipped |
| FX-07 | 海運業は島に1つでマスを持たず、輸送船を設備として持つ。航海に出ている船の数に合わせて船員を雇い、港につないだ船には置かない | 決定 | `trade.ship_crew`, `trade.idle_crew` | tests/core/test_trade.py::test_trade_facilities_hiring_for_their_cargo_are_not_short_of_workers |
| FX-08 | 荷は買う側の島の船で運ぶ（圏の市場の荷は、足りなければほかの国の船を借りる。FX-56）。船は空で売り手の港へ行き、積んで戻る。片道のターン数は「距離 ÷ 船の速さ」の切り上げで少なくとも1。船（と船員・燃料）を使うのは実際に走る時間（区画 ÷ 船の速さ）の分だけで、近い島へは1ターンに何度も行き来できる（2026-11-01。前は往復のターンのあいだ船を占め、近い島への運賃が船員と燃料に足りなかった） | 決定 | `trade.ship_speed`, `trade.ship_capacity` | tests/core/test_trade.py::test_blocs_form_and_goods_are_shipped |
| FX-09 | 船は燃料か石炭の、今の値段で安い方で動き、船出のときに往復の分（実際に走る時間の分の船の数で）を使う。足りなければ運べる重さが減る | 決定 | `trade.ship_fuel`, `trade.fuel_turns` | tests/core/test_trade.py::test_shipping_keeps_its_ship_shortages_apart |
| FX-10 | 運賃は「荷1トン×区画1つ」あたりで、直近の費用（船員の賃金・燃料・船の傷み）÷ 運んだ量 ×（1＋上乗せ）。運んだ量は船を半分使った量を下限に数える。港の使用料も同じ上乗せ | 決定（割り方は 2026-11-12 に FX-74 で置き換えた） | `trade.cost_turns`, `trade.cost_markup` | tests/core/test_trade.py::test_freight_rate_is_per_ton_and_cell |
| FX-11 | 船は決めたターン数使ったら解体する（代わりの船が届くまでは使い続ける。FX-79）。海運業は船が足りずに輸入を減らしたターンが続くと、市場で船を1隻買う（船が足りないと数えるのは、どの国の船にも載らなかったときだけ。FX-57）。寿命まで決めたターン数になった船は、使っている分だけ前もって買う。買う船の代金は次の支払いに数え、手元の資金で足りなければ運転資金を借りるか持ち主が出し、配当で外に出さない | 決定 | `trade.ship_life`, `trade.ship_order_turns` | tests/core/test_trade.py::test_shipping_keeps_its_ship_shortages_apart, tests/core/test_balance_round6.py::test_ships_are_replaced_before_they_retire, ::test_an_island_that_lost_every_ship_orders_new_ones |
| FX-12 | 国は命令で貿易圏を作り、作った国が代表。代表は加盟の決まり（誰でも・承認制）と決済通貨（加盟国の通貨から1つ）、圏内の関税をなくす決まり、圏内の固定価格を決める | 決定 |  | tests/core/test_trade.py::test_closed_bloc_needs_approval_and_leaving_moves_the_currency, tests/server/test_phase3_3.py::test_bloc_rules_show_to_members_and_the_representative_sets_them |
| FX-13 | 代表は別の加盟国に譲れ、代表の島が休止中ならほかの加盟国が引き継げる。1つの国はいくつもの圏に入れ、抜けるのは次のターンから（運ぶ途中の荷は届く）。変わったことは加盟国すべてのログに出す | 決定 |  | tests/core/test_trade.py::test_take_over_needs_an_inactive_representative, tests/core/test_trade.py::test_bloc_changes_are_told_to_every_member |
| FX-14 | 圏の市場は圏×財ごとに貿易の段で板寄せ（値段は決済通貨）。約定は近い島の組から割り当て、代金はその場で決済通貨の島の帳簿で払う | 決定 | `trade.bloc_band` | tests/core/test_trade.py::test_blocs_form_and_goods_are_shipped |
| FX-15 | 圏内の固定価格のある財は値幅0で板寄せし、余った側を量に比例して分ける | 決定 |  | tests/core/test_phase3_3.py::test_fixed_bloc_price_clears_at_the_price |
| FX-16 | 商社はオフィス街のマスに建ち島にいくつも置ける独立採算の施設。島の市場で輸出する物を買い圏で売り、圏で買った物を島の市場で売る。荷は港の倉庫に置き、島の中の運賃は港のマスから数える | 決定 | `trade.trader_capacity` | tests/core/test_trade.py::test_blocs_form_and_goods_are_shipped |
| FX-17 | 商社の指値: 輸出は圏の前の値段を自国通貨に直して取り分と港の使用料を引き輸出補助を足した値段まで買い、輸入は島の前の値段から取り分・運賃・使用料・関税を引いた値段まで圏で買う | 決定 | `trade.trader_cut` | tests/core/test_phase3_3.py::test_tariffs_are_paid_on_bloc_imports_and_lower_the_bids |
| FX-18 | 商社の狙う量は財ごとに、売れた量と足りない量の分け前へ毎ターン少しずつ近づける。輸入の量は空いた船・持っている決済通貨・扱える重さで頭打ち | 決定 | `trade.target_speed` | tests/core/test_playtest5_fixes.py::test_import_bids_stop_at_the_band_top_and_say_why_they_fall_short |
| FX-19 | 輸入の指値は圏の値幅の上端まで。狙う量を買えなかったわけ（値段・船・積める量・お金・売り手）を貿易の画面に出す | 決定 |  | tests/core/test_playtest5_fixes.py::test_import_bids_stop_at_the_band_top_and_say_why_they_fall_short, tests/server/test_trade.py::test_every_import_shortfall_reason_has_a_name |
| FX-20 | 売れ残った荷の扱い: 輸出の荷は圏で決めたターン数売れ残れば指値を外し、長く売れ残ったら島の市場に戻す。輸入した物の売り値の下限と値下げは FX-63・FX-64 | 決定（2026-11-12 に輸入した物の分を FX-63・FX-64 へ移した） | `trade.clearance_turns` | （未確認） |
| FX-21 | 島で買い手がいるのに売りに出ていない物は、前のターンに圏の市場に売りがあった財だけ、輸入が引き合う値段まで値幅ずつ上げる。売りに出ているのに買い手のいない物は、輸出が引き合う値段まで下げる。引き合うかは売りの指値でなく、売り手が作る費用（運賃込み）で見る（2026-11-01） | 決定 |  | tests/core/test_phase3_2.py::test_import_floor_only_for_goods_on_sale_in_the_bloc, tests/core/test_trade.py::test_goods_nobody_buys_fall_toward_the_export_price |
| FX-22 | 民営の商社は、島の商社の扱った重さの平均が上限の決めた割合を超えるか、取り逃した輸入の儲けが参入の線を超え（FX-62）、空いたオフィス街があり、資本家階級が出資できれば開く（計画経済は開かない）。島に商社がなくなったら、決めたターン数の後に体制の既定の持ち主で開き直す | 決定 | `trade.entry_threshold`, `trade.entry_turns`, `trade.trader_capital` | tests/core/test_trade.py::test_new_port_and_trading_company_start_rather_than_restart |
| FX-23 | 二国間契約は一方の政府が「相手・財・1ターンの量・値段・通貨（どちらかの国）・期間」を示し、相手が受けると次のターンから効く。申し込んだ国は自分で受けられない | 決定 |  | tests/core/test_trade.py::test_contract_delivers_goods_and_money, tests/core/test_trade.py::test_contract_cannot_be_accepted_by_the_proposer |
| FX-24 | 売り手の国は国の倉庫から出し、足りなければ島の市場で買う。この買いは、ほかの注文の板寄せの後で売れ残りから市場の値段（売れ残りの指値がそれより上なら指値、上限は値幅の上端）で買い（2026-11-29、W-309。前は一緒に板寄せし、上端の指値と高い順位で国内の火力発電の石炭まで先に取った）、島の値段は押し上げない。計画経済の公定価格の財は PL-62 の表の順位のまま。この買いの代金は、ターンの初めに国債の利払いの次の順で国庫から取り置く（FS-09。契約は外国との約束で、代金は相手から入るため。前は、どの予算にも取り置いていない国庫の残りから払い、予算を大きく決めた国では残りがなく、売りが余っていても不足の 1 割も買えなかった。報告 #9）。取り置けずに量を減らしたターンは、減らした量と「国庫が足りない」をログに出す。足りないターンは払える分だけ履行し、不足を両方のログと契約の画面に残す（罰はない）。やめるのは命令の決めたターン数の後。不足分の国内調達の指値は島の値段の値幅の上端とする（2026-11-12 に戻した）。国内の値段が契約の値段より高くても買い、差は国庫の損になる（約束を守る。2026-11-10 から 11-12 は契約の値段までで、国内が少しでも高いと売りが余っていても買えず、契約が届かなかった。掲示板 #31）。取り置きの見積もりも上端で数える。売りが契約の量より少ない島では約定の値段が毎ターン上端で決まり値段が上がり続けうる（MK-16）が、公開世界の形で 120 ターン回した試し（2026-11-12、X870）では、作り増しが追いつき最大 2.6 倍で止まった。輸入でしか手に入らない島では残る（候補） | 決定 | `trade.contract_cancel_turns`, `fiscal.payment_order` | tests/core/test_trade.py::test_contract_delivers_goods_and_money, tests/core/test_report9_warehouse_contract.py::test_contract_supply_is_reserved_before_large_budgets, ::test_contract_supply_cut_by_treasury_is_logged, tests/core/test_contract_supply_prices.py::test_contract_buys_when_the_home_price_is_above_the_contract_price、::test_home_users_are_served_before_the_contract |
| FX-25 | 契約で届いた物の行き先は買い手が契約ごとに選ぶ: 市場に出す（既定。売り切れるまで島の今の値段で売る）か国の倉庫に入れるか。腐る物はどちらでもすぐ市場に出す | 決定 |  | tests/core/test_playtest5_fixes.py::test_contract_goods_go_to_the_market_by_default, tests/core/test_playtest5_fixes.py::test_contract_goods_can_stay_in_the_warehouse, tests/core/test_playtest5_fixes.py::test_only_the_buyer_chooses_where_contract_goods_go, tests/core/test_trade.py::test_perishables_arriving_in_the_warehouse_go_to_the_market |
| FX-26 | 物の援助は値段0で相手の承諾の要らない片道の契約として船で運び、お金の援助は国庫から一度だけ送る。どちらも国際収支の移転に入れる。禁輸している相手には送れない | 決定 |  | tests/core/test_phase3_3.py::test_goods_aid_ships_goods_for_free, tests/core/test_phase3_3.py::test_money_aid_is_a_transfer_in_both_balances, tests/core/test_phase3_3.py::test_aid_to_an_embargoed_country_is_refused |
| FX-27 | 海外の商人は、貿易の仕組みを置いたターン（建国か移し替え）から `foreign_merchant.turns` ターンだけ、決まった値段と1ターンの上限で島の市場に売り、同じ品目を安い決まった値段で買う（FX-49）。`foreign_merchant.taper_from` ターンを過ぎると売る量と買う量を同じ割合で直線に減らし、`foreign_merchant.turns` ターンで 0 になって去る（2026-11-01 本人のカード「0まで減らして去る」。10-26 の「今のまま去る」を置き換え）。値段は初めの値段 × `foreign_merchant.multiplier` × 島の物価で、最後の値上げはしない。売りの代金は島の外で消える | 仮 | `foreign_merchant.turns`, `foreign_merchant.taper_from`, `foreign_merchant.multiplier`, `foreign_merchant.goods` | tests/core/test_trade.py::test_foreign_merchant_sells_at_the_start, tests/core/test_trade.py::test_foreign_merchant_comes_for_a_limited_time |
| FX-28 | レートは「決済通貨1単位が自国通貨でいくらか」。為替の市場は「自国通貨と、その国が使う決済通貨」の組ごとに貿易の段で板寄せし、1ターンに値幅より大きく動かない。初めのレートは両方の島の平均賃金の比 | 決定 | `fx.band` | tests/core/test_trade.py::test_fx_moves_at_most_the_band_each_turn |
| FX-29 | 注文を出すのはその島の主体: 商社（次の数ターンの輸入の分を残して売り買い）・政府（契約の支払い）・中央銀行・市中銀行。指値は輸入・輸出が引き合うレートまでの5つの段 | 決定 | `fx.keep_turns` | tests/core/test_trade.py::test_rate_moves_toward_buyers_without_sellers |
| FX-30 | 中央銀行は受け身の注文を出す: 前のレートより安い側で市場の厚みの分を買い、高い側で持っている分を売る。厚みはこの通貨で払い・受け取った額の直近の平均（下限あり）に、このターンの契約の代金を足したもの | 決定 | `fx.depth_turns`, `fx.min_depth` | tests/core/test_trade.py::test_central_bank_buys_when_there_are_only_sellers, tests/core/test_codex_turn300_fixes.py::test_passive_fx_orders_place_the_whole_depth, tests/core/test_playtest5_fixes.py::test_fx_depth_covers_the_contracts_due_this_turn |
| FX-31 | 政府は外貨建ての契約のそのターンに払う分を、中央銀行が持っているその通貨から今のレートで先に受け取り、足りない分を値幅の上端の買い注文で先に買う（外貨建ての契約の代金はほぼ全部そろう）。商社の輸入の外貨は為替の市場で買う。足りなかったターンは、手持ち・中央銀行から・市場で用意できた額と足りない額をログと契約の画面に出す | 決定 |  | tests/core/test_playtest5_fixes.py::test_foreign_currency_contract_larger_than_the_depth_is_delivered, tests/core/test_playtest_round1_trade.py::test_contract_is_paid_from_the_central_bank_reserves_first, tests/core/test_playtest_round1_trade.py::test_contract_short_of_foreign_currency_tells_where_it_came_from |
| FX-32 | 片側だけの注文は、相手のない量 ÷（相手のない量＋市場の厚み）の割合だけ、出ている一番よい指値へ動く | 決定 |  | tests/core/test_trade.py::test_one_sided_orders_move_by_the_unmatched_share |
| FX-33 | 同じ通貨の組のレートは1つ（島 A の板で決まったレートの逆数を島 B の板にも入れる） | 決定 |  | （未確認） |
| FX-34 | 受け身の買いは、中央銀行の外国の資産から融通で借りている額を引いた正味が年の GDP の決めた割合に届いたら出さない。それより多く持ちたい国は介入の命令で買う | 仮 | `fx.reserve_share` | tests/core/test_phase3_3.py::test_passive_orders_stop_at_the_reserve_cap |
| FX-35 | 中央銀行どうしの融通: 受け身の売りに要る外貨が足りない中央銀行は、同じ圏で余っている加盟国の中央銀行から余りに比例して借り、足りなければ発行した国の中央銀行が作って貸す（最後の手）。発行国が外国の板で自分の通貨を売り買いする注文はない | 決定 | `fx.swap_keep_turns` | tests/core/test_phase3_3.py::test_central_bank_borrows_from_a_bloc_surplus_before_the_issuer, tests/core/test_phase3_3.py::test_issuer_central_bank_no_longer_hoards_member_currencies, tests/core/test_trade.py::test_central_bank_borrows_a_currency_nobody_on_the_island_holds |
| FX-36 | 融通で借りられるのは年の GDP の決めた割合まで、発行国が作って貸すのはその国の年の GDP の決めた割合まで。使い切ると受け身の売りが止まり通貨が安くなる。利子は発行国の政策金利＋上乗せで、余ったら発行国から先に返す | 仮（発行国が作って貸す上限の数え方は 2026-11-15 に FX-81 で置き換えた） | `fx.swap_quota`, `fx.swap_issuer_share`, `fx.swap_spread` | tests/core/test_phase3_3.py::test_swap_borrowing_stops_at_the_quota, tests/core/test_phase3_3.py::test_swap_interest_is_paid_and_the_issuer_is_repaid_first |
| FX-37 | 介入: 中央銀行は命令で通貨ごとに毎ターン買う・売る額を決め、買いは値幅の上端・売りは下端の指値。買う代金は自国通貨を作る（仕訳の種類 `fx_intervention`） | 決定 |  | tests/core/test_phase3_3.py::test_intervention_buys_foreign_currency_with_new_money |
| FX-38 | 固定相場: 決めたレートの幅の端で、下に量の限りのない買い、上に持っている外貨の全部の売りを出す。値幅の外なら1ターンに値幅ずつ寄せる。持っている外貨を全部売っても買いが残るか上の端を超えたら外れ、変動相場に戻る | 決定 | `fx.peg_band` | tests/core/test_phase3_3.py::test_peg_holds_the_rate_near_the_peg, tests/core/test_phase3_3.py::test_peg_breaks_when_reserves_run_out, tests/core/test_phase3_3.py::test_peg_far_from_the_rate_moves_it_by_the_band |
| FX-39 | 中央銀行が独立しているときは、介入・固定相場・中央銀行の外国の国債の命令をやめる | 決定 |  | tests/core/test_phase3_3.py::test_independent_central_bank_stops_steering_the_rate |
| FX-40 | 資本取引は自由・政府と中央銀行だけ・禁止の3つ（既定は経済体制の `capital_controls`）。持つ側では誰が外国の国債を新しく買えるか、出す側では外国の誰に売るかを決める。持っている国債の利払いと償還は変えても続く | 決定 |  | tests/core/test_phase3_3.py::test_capital_controls_decide_who_may_buy |
| FX-41 | 外国の国債は発行国の通貨で、入札と売買の市場に外国の買い手が加わる。外貨建ての国債はない。政府と中央銀行は命令の額面を毎ターン指値なしで売り買いし、不履行の切り下げは外国の持ち手も同じ割合で負う | 決定 |  | tests/core/test_phase3_3.py::test_central_bank_buys_foreign_bonds_at_auction_and_is_repaid, tests/core/test_phase3_3.py::test_central_bank_order_buys_foreign_bonds_over_turns, tests/core/test_phase3_3.py::test_default_cuts_foreign_holders_too, tests/core/test_phase3_3.py::test_foreign_holders_trade_in_the_secondary_market |
| FX-42 | 資本取引が自由な国の市中銀行は、利回り − 値下がりの率が自国より決めた差以上高い通貨の外貨と国債を、預金の決めた割合まで少しずつ買う（タブ 7 BK-32） | 決定 | `banking.foreign_margin`, `banking.foreign_share`, `banking.foreign_step` | tests/core/test_phase3_3.py::test_banks_plan_foreign_currency_only_when_it_pays_and_capital_is_free |
| FX-43 | 国際収支は、島をまたぐお金がすべて通る `money.transfer` で仕訳の種類ごとに集める。経常収支（貿易・サービス・所得・移転）と金融収支（資産の増加 − 負債の増加）がいつも合う | 決定 |  | tests/core/test_phase3_3.py::test_balance_of_payments_items_add_up, tests/server/test_phase3_3.py::test_fx_page_shows_balance_of_payments_to_everyone |
| FX-44 | 建国と移し替えで、海運業（輸送船と燃料つき）・首都に一番近い海沿いの港・首都の近くのオフィス街の商社を1つずつ置く。持ち主は体制の既定で、商社と海運業はどの体制でも独立採算。建国の輸送船は、使い始めた年を寿命の決めた割合の中でずらす（2026-11-01） | 決定 | `trade.start_ships`, `trade.start_ship_spread`, `trade.start_fuel` | tests/core/test_trade.py::test_trade_is_set_up_on_every_island |
| FX-45 | 貿易の画面・為替の画面・世界マップは、自国には全部を、他国には国の番号と公表するものだけを出す | 決定 |  | tests/server/test_trade.py::test_trade_api_for_others_shows_only_country_numbers, tests/server/test_trade.py::test_fx_api_for_owner_and_others |
| FX-46 | サーバーが島を作る（建国・サンプルの島）ときに、港と商社を置く（`founding.open_for_business`）。次の更新まで最長 4 時間、港も商社もない島ができていたため。核の建国と一括シミュレーションは今までどおり最初の更新で置く（置く時点を変えると回の測りが動くため） | 決定（W-140） |  | tests/core/test_trade.py::test_open_for_business_places_port_and_trader_at_founding, ::test_refound_moves_the_turns_of_the_trade_setup |
| FX-47 | 倒産して差し押さえられた商社だけが残る島も、動いている商社がない島として開き直す。民営の持ち主が出資できない市場では、`trade.entry_turns` の 2 倍のターンだけ待って国営の商社を開く | 決定（W-140） | `trade.entry_turns` | tests/core/test_trade.py::test_a_foreclosed_trader_does_not_keep_the_island_without_a_trader, ::test_the_state_opens_a_trading_company_when_private_owners_cannot |
| FX-48 | 商社が雇う人数は、直近 `trade.entry_turns` ターンの扱った重さの平均が扱える重さに占める割合 × 定義の人数。下限は定義の人数の `trade.staff_floor`（少なくとも 1 人。港の下限と同じ 2%）。荷がないまま貿易圏に入れない島の商社が、収入のないまま定義の人数の 1 割の賃金を払い続けていた（8001 の島1〜3）。取引は人数で止まらない（扱える重さの上限だけ）ので、圏に入って荷が出れば、直近の量に合わせて人が増える | 決定（W-157） | `trade.staff_floor`, `trade.entry_turns` | tests/core/test_trade.py::test_a_trader_without_cargo_keeps_only_a_caretaker_and_grows_with_its_cargo, ::test_an_island_outside_every_bloc_pays_its_trader_one_wage |
| FX-49 | 海外の商人は売りと同じ品目を、初めの値段 × `foreign_merchant.buy_multiplier` の指値と売りと同じ1ターンの上限で買う（W-186 回4）。買うのは施設の売りから（国の倉庫と穀物の備蓄の売りは、ほかの買い手が先）。順位は商社の輸出と同じ一番下。代金は島の外から入るお金（仕訳 `merchant_export`）で、GDP と貿易収支では輸出、金融収支では資産の増加。計画経済の島では施設は公定価格を受け取り、商人の指値との差は政府が受け取る。指値が約定価格より安くて買えなかった分は、島の需要（品切れ・値上げ・作り始めの見方）に数えない | 仮 | `foreign_merchant.buy_multiplier`, `foreign_merchant.goods` | tests/core/test_recession_round4.py::test_merchant_bids_for_the_same_goods_below_the_selling_price, ::test_islands_sell_to_merchants_with_balanced_books, ::test_merchant_bids_below_the_price_are_not_island_demand |
| FX-50 | 戦争で港が封鎖された島には、海外の商人が封鎖の強さ（`military.naval.blockade_full` 隻で全部）の割合だけ少なく来る（売りも買いも。前のターンの貿易の段が数えた値） | 仮 |  | tests/core/test_recession_round4.py::test_blockaded_port_gets_fewer_merchants |
| FX-51 | 暴動・災害・占領で止まっている商社（施設の止まりの期間）は、人が来ないので新しい注文を出さない: 島の市場で輸出する物を買わず輸入した物を売らず、圏の市場に出さず、外貨を両替せず、狙う量も見直さない（売れなかった分で狙う量を下げない）。手元と運ぶ途中の荷はそのまま持ち、止まりが解けたら売り買いを続ける。足りない分を商社で分けるときは、動いている商社だけで分ける | 決定（W-159） |  | tests/core/test_trade.py::test_a_halted_trader_places_no_orders_and_keeps_its_targets |
| FX-52 | 計画経済の島の国営の商社（独立採算）が、仕入れ値より安く売った差は、政府が貿易の項目（どの項目にも取り置いていない国庫）から価格差の補給金として払う（払える分だけ。仕訳 `price_gap_subsidy`、統計 `trade.price_gap_subsidies`）。輸入した物を公定価格で島に売った分（市場の段）と、公定価格で買った余りを圏の値段で輸出した分（貿易の段）の両方。国庫直轄の商社は国庫の中なので払わない | 決定（W-158。2026-11-01） |  | tests/core/test_playtest_round1_trade.py::test_planned_state_trader_gets_the_price_gap_from_the_treasury |
| FX-53 | 圏×財の板寄せで約定しなかった買いの分は、商社が取り置いたお金（指値 × 量）と運ぶ重さを戻し、同じターンのほかの財の買いに使える。戻した後の残りは今の手元（自国通貨なら預金、外貨なら持ち高）までにする | 決定（2026-11-01） |  | tests/core/test_trade_fixes.py::test_unfilled_bloc_bids_give_back_money_and_room |
| FX-54 | 計画経済の島の商社が輸出を狙う量は、市場経済の島の商社と同じく圏で売れる量（売れた量と買えなかった量の分け前）までで、島の売れ残りを輸出する商社で分けた分を超えない | 決定（2026-11-01） |  | tests/core/test_phase3_4.py::test_planned_traders_export_only_what_the_bloc_takes |
| FX-55 | 海運業が船が足りないと数えるのは、空いた船に合わせて減らした輸入の注文が圏の板寄せで全部約定した（船があればもっと買えた）ときか、輸入したいのに空いた船が1隻もない（注文を出せない）ときだけ。商社の狙う量が空いた船より多くても、売り手やお金が足りずに約定しない分では数えない（前は狙う量と空いた船を比べたので、約定しない分のために船を買い続け、国営の海運業が国のお金で1隻 6 億を超えて値上がりした船を毎ターン買い、借金を銀行と中央銀行が抱えた） | 決定（2026-11-02）、FX-57 で置き換えた（S1 で輸入の注文を船で前もって減らさなくなったので、どの国の船にも載らなかったときだけ数える） |  | tests/core/test_trade_fixes.py::test_bids_that_find_no_sellers_do_not_count_as_short_of_ships, tests/core/test_balance_round6.py::test_an_island_that_lost_every_ship_orders_new_ones |
| FX-56 | 圏の市場で約定した荷を運ぶ船は、買い手の島の船、売り手の島の船、圏のほかの加盟国の船（売り手に近い順。同じなら島の番号の順）の順に、空いている分から割り当てる。どの船にも載らない分は買わない。買い手か売り手と戦っている国と、買い手か売り手との間でその財を禁輸している国の船は借りない。借りた船の運賃（船の国の運賃の率 × 重さ × 区画、戦争の危険の上乗せ込み）は決済通貨で船の国の海運業に払い、船の国のサービスの輸出、買い手のサービスの輸入に数える。払えるかの確かめは品物の代金と借りた船の運賃の合計（決済通貨の島は自分の船の運賃も足す）。借りた船は船の国の船団で使い、着くか届け先がなくなると戻し、沈めば船の国の船団から除いて船の国に数える。借りた船の運ぶ時間と区画は、買い手と売り手の間だけで数える（傭船も積む港で受け取る）。空いている船を貸すかは国が命令 `set_ship_lending` で選ぶ（初めは貸す。売り手の船も貸す国のものだけ使う。2026-11-02 本人カード）。契約と物の援助は今までどおり買い手の船だけで運ぶ。外貨の見込みには直近 `trade.cost_turns` ターンに借りた船の運賃の実績（借りた船の運賃の合計 ÷ 買った量。FX-63）を入れ、板寄せの前に、自分の船と圏で借りられる空いた船の全部でも運べない分は注文しない | 決定（2026-11-02） | `trade.cost_turns` | tests/core/test_trade_charter.py |
| FX-57 | 海運業の「船が足りない」（船を買う見込み）は、約定した荷か板寄せの前の注文が、どの国の船にも載らなかったときだけ数える。板寄せの前の注文は 1 ターンに流れる分までで数え（FX-66）、二国間契約と物の援助は買い手の船に載らなかったときに数える。輸入の注文を出すときに狙う量と自分の空いた船を比べて減らすのはやめる。お金が足りずに減らしたとき、港のない島、封鎖で船出を断られたとき（わけは「封鎖」）は数えない（前は使わない船まで買い、船の値段が 2〜75 倍、運賃が 10 倍になった） | 決定（2026-11-02。不具合の直し） |  | tests/core/test_trade_charter.py::test_ship_shortage_is_counted_only_when_cargo_finds_no_ship |
| FX-58 | 計画経済の島の商社の圏での売りの指値は、圏の公定の値段があればそれ、なければ圏の今の値段（前の約定の値段、なければ加盟国の平均）。国内の値段との差は国庫が持つ（FX-52）。圏の値段より下では売らないので、買い手のいないターンは売れずに在庫が積み上がる（作り過ぎを計画の側で減らす仕組みは後回し） | 決定（2026-11-02） |  | tests/core/test_phase3_4.py::test_planned_traders_sell_at_the_bloc_price |
| FX-59 | 海外の商人の売り値・買い値は、その島の初めの値段（島で使える作り方の原価＋1割）を元に決める。島で作れない財は、どの島も同じ初めの値段を使う | 決定（2026-11-07） | `foreign_merchant.multiplier`, `foreign_merchant.buy_multiplier` | tests/core/test_recession_round4.py::test_merchant_prices_use_the_islands_initial_prices |
| FX-60 | 船の前注文（2026-11-10、W-244）: 島に造船所があれば、海運業は船を市場で買う代わりに、島の造船所に前もって注文する。注文する隻数は、直近 `trade.cost_turns` に船が足りなかったターンの割合と載せられなかった荷の重さから見込んだ足りない隻数と、寿命の来る船の買い替え（FX-11）の大きいほうから、手元の船と注文済みで届いていない隻数を引いた分。代金は注文のときに `trade.order_deposit`、造船所が作り始めてから作り上げるまでに分けて、引き渡しで残りを払う。造船所は注文の船を、作る量の見込みに入れて先に作る。造船所が倒産しても管財人のもとで作り続ける（FM-59）。届く見込みのターンを `trade.order_late_turns` 過ぎても届かない注文は取り消し、前払いは造船所の預金から返す（足りなければ貸し手と同じ順の請求に残す）。海運業はその分を市場で買う形に戻る。注文した海運業が倒産したら、注文は取り消し、作りかけの船は造船所が作り上げて市場で売り、前払いは返さない（買い手の不履行）。島に造船所がなければ圏の造船所に注文する（FX-78）か市場で買う | 決定（2026-11-10。段4 で実装） | `trade.cost_turns`, `trade.order_deposit`, `trade.order_progress`, `trade.order_late_turns` | tests/core/test_ship_orders.py、tests/core/test_balance_round6.py::test_an_island_that_lost_every_ship_orders_new_ones |
| FX-61 | 商社の外貨の見込みと貿易金融（2026-11-11、W-269）: 商社は財ごとに「狙う量 − 手元と運ぶ途中の荷」を輸入の割り当ての残り・圏の船で運べる量・扱える重さの残りで縮め、圏の市場に出す指値で値を付けた輸入の見込みまで外貨を持つ（前の輸入額の倍や手元の一部での頭打ちはしない）。外貨を買うのは、預金から次の `fx.keep_turns` ターンの賃金と輸出の仕入れの見込みを残した分だけで、複数の通貨は見込みの比で分ける。持ち高は1ターンに1ターン分ずつ見込みへ近づける。足りないお金は銀行の運転資金で借り（次の支払いの見込みに「1ターン分の見込み − 持っている外貨」を入れる。BK-51）、自己資金は仕入れの `1 − loans.trade_ratio`。計画経済の商社は変えない | 決定（2026-11-11） | `fx.keep_turns`, `loans.trade_ratio`, `loans.working_turns` | tests/core/test_trade_finance.py::test_the_import_need_is_the_targets_valued_at_the_bloc_bid, ::test_the_import_need_shrinks_with_the_import_quota, ::test_fx_is_bought_one_turn_at_a_time_and_only_with_spare_money, ::test_wages_and_export_purchases_are_not_turned_into_fx, ::test_next_payments_add_the_import_need_minus_the_fx_held, ::test_planned_traders_keep_the_old_payments |
| FX-62 | 取り逃した儲けでの商社の参入（2026-11-11、W-269）: 商社が自分の担保・出資の枠か扱える重さで買えなかった引き合う輸入の量（島の市場の買えなかった量まで。銀行の自己資本比率・為替・船・割り当てで買えなかった分は数えない）× 1単位の儲け（島の値段 − 輸入の原価）の直近の平均を年に直し、商社を開く出資と取り逃した仕入れの自己資金の分の和で割った利回りが、工場の参入と同じ線（借りる金利 ＋ `firms.entry_margin`）を超え、資本家階級が出資できれば、民営の商社がもう1つ開く（FX-22 の扱った重さの合図と並べる） | 決定（2026-11-11） | `trade.entry_turns`, `trade.trader_capital`, `firms.entry_margin`, `loans.trade_ratio` | tests/core/test_trade_finance.py::test_missed_profit_above_the_entry_line_opens_a_trader, ::test_money_missed_behind_a_bank_wall_is_not_counted |
| FX-63 | 輸入した物の売り値の下限と運賃込みの原価（2026-11-12、商社の売り値の直し 案 1・8）: 輸入した荷を島で売る指値の下限は「手元の荷の帳簿の値（平均の仕入れ値）」と「仕入れ直しの値」の安い方（低価法。FM-64 と同じ考え）。仕入れ直しの値 = その荷を買う圏で前のターンに約定した値段 × 今のレート（関税を足す）＋ 自国の船の運賃の見込み ＋ 借りた船の運賃（前のターンの実績の 1 単位あたり）と戦争の割増 ＋ 港の使用料（取り分は入れない）。圏で約定がなかったターンは荷ごとに残した最後の値、一度も値がなければ帳簿の値。封鎖・禁輸で仕入れ直せない財は帳簿の値。圏で買う指値・輸入が引き合うレート・輸入が引き合う島の値段・FX-62 の儲けも、同じ運賃込みの原価から出す。実装（2026-11-12）: 借りた船の運賃は、直近 `trade.cost_turns` ターンの借りた船の運賃の合計 ÷ 買った量（自国の船で運んだ分も入れる。1 ターンだけだと、引き合わずに買わなかった次のターンに忘れて振れる）。自国の船の運賃の見込みは、借りた船で運んだ割合の分だけ減らす。借りた船の運賃は決済通貨で払うので、外貨の見込み（FX-61）と割り振り（FX-67）にも足す。買う圏がなくなった荷は残した最後の値を使い、港も圏もない島は帳簿の値 | 決定（2026-11-12。実装は商社の売り値の直し） | `market.band`, `trade.cost_turns` | tests/core/test_trader_ask.py::test_the_floor_is_the_lower_of_the_book_and_the_restock_value, ::test_import_costs_include_the_chartered_freight_and_restock_needs_a_trade, ::test_the_trade_stage_keeps_the_chartered_freight_for_the_cost_turns, ::test_goods_embargoed_with_every_other_member_cannot_be_restocked |
| FX-64 | 輸入した物の持ちすぎの分の値下げ（2026-11-12、案 2・4）: 手元の荷が「狙う量 × `market.inventory_turns` × `market.clearance_ratio`」を超えたまま `trade.clearance_turns` 続いたら、超えた分だけを MK-41 のアウトレット（1 回目の板寄せで買えなかった買い手だけの 2 回目の板寄せ。島の値段に入れない）に出す。指値は FX-63 の下限（値幅の下端の方が高ければ下端）から売れ残るターンごとに値幅ずつ下げ、「FX-63 の下限 × `market.clearance_floor`」と輸出し直して引き合う値（`export_limit`）の高い方で止める。止まりの値でさらに `trade.clearance_turns` の 2 倍のターン売れ残れば、その荷を輸出の荷に替えて圏で売る。売れ残りは市場の段で指値つきで出した分で数える（傷みかけの指値なしの売りと、市場の段の後に着いた荷は数えない）。実装（2026-11-12）: 止まりの輸出し直す値は、輸出し直す圏（荷を買う圏、なければ輸出の見込みの圏）の値段 × 今のレート − 取り分 − 港の使用料（輸出補助は入れない）。輸出し直す荷は、その圏で圏の今の値段を指値に売り（値段を受け入れる側）、輸出補助は出さず、同じ島の輸入とは組まない。圏で `trade.clearance_turns` の 2 倍のターン売れなければ島に戻す（輸出の荷が島に戻る決まりと同じ）。輸出し直す圏がなければ止まりの値で島に出し続ける | 決定（2026-11-12。実装は商社の売り値の直し） | `market.inventory_turns`, `market.clearance_ratio`, `market.clearance_floor`, `trade.clearance_turns` | tests/core/test_trader_ask.py::test_only_stock_beyond_the_line_is_marked_down_step_by_step, ::test_the_markdown_stops_at_the_export_value_when_that_is_higher, ::test_markdowns_stop_when_stock_falls_back_and_planned_islands_never_mark_down, ::test_home_orders_send_the_markdown_to_the_outlet_and_sell_the_rest_as_usual, ::test_reexport_is_offered_in_the_bloc_at_the_bloc_price, ::test_reexported_cargo_returns_to_the_island_when_the_bloc_does_not_buy |
| FX-65 | 輸入を増やす合図は本当の品不足だけ（2026-11-12、案 3・5）: 輸入の狙う量に足す「島の買えなかった量」と FX-62 の取り逃した量は、約定の値段以上を付けたのに買えなかった量（市場の段が財ごとに残す）。商社の輸出の買い残しは島の外の引き合いなので、値段によらず数えない（輸出する財を同じ島が輸入で積み増さない。2026-11-12、スレッド「経済の計算の残りを直す」の調べ）。分け前はそのターンに売りを出して売り切った商社で分ける。商社の荷が FX-64 の線を超えている間は、狙う量を据え置く（下げも積み増しもしない）。実装（2026-11-12）: 荷が持ちすぎの線を超えている間と輸出し直す荷がある間は、狙う量を据え置き、注文もしない（売れない物を追加で仕入れない）。分け前は、そのとき荷が余っていない商社で分ける | 決定（2026-11-12。実装は商社の売り値の直し） | `trade.target_speed` | tests/core/test_trader_ask.py::test_only_buyers_at_or_above_the_price_count_as_a_shortage, ::test_the_market_records_true_shortages_and_trader_sales, ::test_targets_hold_still_while_the_cargo_is_beyond_the_line |
| FX-66 | 輸入の荷の持つ量（2026-11-12、案 6）: 商社は輸入の荷を、手元と運ぶ途中を合わせて「狙う量（1 ターンに流れる量）×（注文してから島で売れるまでのターン数 ＋ 在庫の目安 `inventory_turns`）」まで持つ。かかるターン数は自社の荷の（着いたターン − 積んだターン）の移動平均 ＋ 1（実績がないうちは 2 × 一番近い加盟国までの片道 ＋ 1）。注文は「狙う量 ＋（持つ量 − 手元と運ぶ途中の荷）× `market.inventory_adjust`」。外貨の見込み（FX-61）・FX-62 の取り逃し・船の不足の見込みは 1 ターンに流れる分で数える（埋める分のために外貨を前もって買わず、持っている外貨の余りで買う。2026-11-12 の full で、外貨の足りない島が埋まらない分の外貨を毎ターン買い続け、通貨が前の 2〜9 倍の速さで下がり食料も輸入できなくなったため）。引き合わなくなったら持つ量はすぐ 0。実装（2026-11-12）: 計画経済の島の商社の注文は前のまま（狙う量 − 手元と運ぶ途中の荷）。2026-11-13: 持つ量の「流れる量」は狙う量と島の買いたい量の少ない方にし、島の値段が輸入の原価より高いときに買いたい量より多めに狙うのをやめた（売り値の下限を仕入れ直しの値にした FX-63 で、売りが余れば商社の指値が値幅ずつ下がるので、値段を下げるために多めに入れる必要がなくなった。5 回目の full と調べ 4 で、島の製油所の燃料が売れ残っているのに燃料を買いたい量の 8 倍まで積み、燃料の値段が崩れて製油所が原油を買えず、原油・化学品の取引が止まった。7 回目の部分ごとに外した比べで、多めに入れるのをやめると取引の止まりが main 55 に対し 82→47。現実の商社も、市場に在庫が積み上がる間は値段の差だけで積み増さない） | 決定（2026-11-12。実装は商社の売り値の直し） | `market.inventory_turns`, `market.inventory_adjust` | tests/core/test_trader_ask.py::test_the_import_order_closes_a_quarter_of_the_gap_to_the_holding, ::test_lead_turns_start_from_the_round_trip_and_follow_the_record, ::test_targets_set_the_holding_to_the_flow_times_lead_and_stock_turns, ::test_planned_traders_order_as_before, ::test_foreign_currency_is_bought_ahead_only_for_the_flow, ::test_imports_aim_no_higher_than_the_island_demand |
| FX-67 | 扱える重さと外貨の割り振り（2026-11-12、案 7）: 扱える重さと決済通貨が足りないときは、財の名前の順でなく、儲けの割合（島の値段 − 運賃込みの原価）÷ 原価の大きい財から配る（2026-11-12 の full で見直し。初めの「割合で割り振る」は、外貨の足りない島で食料まで全部の財が細り、値段が 5〜8 倍になって反乱が出た。本人のカード 11-12 14:46「儲けの大きい財から配る」）。全部の圏・財の注文を先に集め、まず 1 ターンに流れる分をその順に、余りを足りない分を埋める注文に同じ順に配る。外貨で縮む財を先に決めてから残りで重さを分け直す。約定しなかった分の重さは後の財に戻す。外貨の見込み（FX-61）も同じ割り振り。船の頭打ちは今のまま。計画経済の島の商社は割り振らない（注文は前のまま。儲けの順で配ると、公定価格が輸入の原価より安い原料・部品が後回しになり、化学品・自動車の工場が止まって品切れが増えた。2026-11-13 の full と部分ごとに外した比べ） | 決定（2026-11-12。実装は商社の売り値の直し） | `trade.trader_capacity` | tests/core/test_trader_ask.py::test_share_by_rank_gives_the_most_profitable_flow_first, tests/core/test_trade_finance.py::test_the_import_need_is_the_targets_valued_at_the_bloc_bid, tests/core/test_trader_ask.py::test_planned_traders_are_not_allocated_by_margin |
| FX-68 | 無期限の契約（2026-11-12、W-266）: 二国間契約の期間の代わりに「無期限」を選べる（申し込みと変更の命令の印 `indefinite`。付けたときは期間を書かない）。満期がなく、どちらかのやめる命令から `trade.contract_cancel_turns` ターン後に終わる。休止中の国の契約も、今の契約と同じく履行が続く（PL-56）。当事者の島が世界から消えたら終わりにする。条約の契約の条項と物の援助は今のまま期間を決める | 決定 | `trade.contract_cancel_turns` | tests/core/test_trade.py::test_an_indefinite_contract_runs_until_a_cancel_order, ::test_an_indefinite_contract_ends_when_a_party_leaves_the_world, ::test_a_contract_order_takes_turns_or_indefinite_but_not_both、tests/server/test_trade.py::test_an_indefinite_contract_row_can_be_cancelled_and_shows_no_end |
| FX-69 | 受け取り方の切り替え（2026-11-12、掲示板 #25 の 52 番）: 買い手は契約を結んだまま、命令 `set_contract_delivery` で届いた物の行き先（FX-25）を替えられる。相手の承諾は要らない。命令を処理したとき、その契約の海の上の荷の行き先も書き換え、次のターンに着く荷から効く。前に届いた物は動かさない（市場に出した分は売り切れるまで売りに出したまま、国の倉庫の分は倉庫のまま）。腐る物はどちらでもすぐ市場に出す。条約の契約は替えられない（条約を結び直す） | 決定 |  | tests/core/test_trade.py::test_buyer_switches_delivery_alone_and_in_transit_cargo_follows |
| FX-70 | 条件の変更（2026-11-12、掲示板 #25 の 52 番）: 有効な契約のどちらの国も、命令 `propose_contract_change` で「1ターンの量・値段・期間（効くターンから数え直すターン数か無期限）」のうち変えたい物を申し込める（書かない物は今のまま。品目・通貨・行き先は変えない）。相手が申し込みの番号を名指しして命令 `accept_contract_change` で受けると、受けたターンの履行は前の条件のまま、そのターンの満期を見る前に新しい条件にする（次のターンの予算の取り置きと国内の買い（FX-24）から新しい量で見る。受けたターンが満期でも新しい期間で続く）。申し込みは契約ごとに国ごとに1つで、出し直すと置き換えて番号が変わり、何も書かずに出すと取り下げ。受けなければ今の条件のまま続き、申し込みは 12 ターンか契約の終わりで消える。全島の受ける命令をほかの契約の命令より先に処理し、両方の国が同じターンに相手の申し込みを受けたら、どちらも効かせず両方消す（島の順番によらない、FX-01）。やめる命令を出した契約は変更を申し込めず受けられず、出したときに申し込み中の変更は消える（続けたいなら終わった後に結び直す）。物の援助・条約の契約・入札の契約（W-268）は変えられない | 決定 |  | tests/core/test_trade.py::test_contract_change_applies_only_after_acceptance, ::test_contract_change_expires_and_cancel_blocks_changes, ::test_contract_change_orders_run_through_the_trade_stage |
| FX-71 | 入札で結ぶ契約（2026-11-12、W-268）: 買う国の政府が命令 `open_tender` で「品目・1ターンの量・期間・上限の値段・締め切り（1〜`trade.tender.max_open_turns` ターン後）・届いた物の行き先」を示すと、入札がすべての国に見える（設定の `trade.tender.*` は作るときに game.yaml に置く）。払う通貨は出す国の通貨だけ。重さのある財は、出す国にも札を入れる国にも港が要る。ほかの国の政府は命令 `bid_tender` で値段を入れる（上限 × `trade.tender.floor`（切り上げ）〜 上限。伏せる。締め切りのターンまで出し直せ、何も書かずに出すと取り下げ）。締め切りのターンの貿易の段で、全島の命令（取り下げを先に）を済ませた後の1か所で、いちばん安い札の国と、その値段で二国間契約を結び、次のターンから効く。同じ値段ならくじ（世界の種の乱数、FX-01）。落とすときに、どちらかが休止中・島がない・貿易を始めていない・その財をどちらかが禁輸している・未払いの罰金がある札は飛ばし、次に安い札にする。合う札がなければ流れる。出した国は締め切りまで命令で取り下げられる。落とした国と値段はすべての国に見せ、ほかの札は誰にも（出した国にも）見せない | 決定 |  |  |
| FX-72 | 入札の契約の罰金（2026-11-12、W-268）: 入札で結んだ契約が届かなかった量を、契約の不足の上限の順に分ける: 第三国の封鎖 → 罰金なし（不可抗力）、売り手の物と港 → 売り手、買い手のお金と船 → 買い手。当事者が出した禁輸は出した国、当事者どうしの戦争の封鎖は宣戦した国のわけ。わけのある国への罰金（その量 × 契約の値段 × `trade.tender.penalty_rate`）は、出たターンには請求できる罰金として記録だけする。損をした国は、行政力 0 の命令 `settle_tender_default` で、その契約のまだ決めていない罰金をまとめて「取る」「許す」「やめる」（取ったうえで、相手のわけとして契約を次のターンに終える。やめる罰金はかからない）から選ぶ。選ばないまま 12 ターン（契約の申し込みと同じ）たつと「取る」になる。取った罰金は、わけのある国が自国の通貨で今のレートに換えて相手の国に払う（お金の援助と同じ道。仕訳の種類は罰金）。払うのは、取ったターンの次のターンの契約の履行の前で、番号の順。払いの取り置きは予算の段の契約の項目（`contract_supply`、FX-24）に足す。払えない分は未払いとして残り、払い終わるまでその国は入札を出すことも札を入れることもできない。やめる命令で抜けた国には、1 ターンの代金 × `trade.contract_cancel_turns` × 同じ割合の罰金を、相手が同じく選べる（相手に未払いがあるとき、両方が同じターンにやめたときは請求できない）。休止中の国からは取らず、当事者の島が消えたらその国の未払いと、その国への未払いを消す。入札の契約は条件を変えられない（FX-70）が、受け取り方は替えられる（FX-69） | 決定 | `trade.contract_cancel_turns` |  |
| FX-73 | 物がないときの海外の食料商人（W-239）: 前のターンに飢えた家計（タブ 2 PO-58）があり、食料がお金のある買いに届かず（買えなかった量があり）、海外の商人のほかの売り手（島の施設・国の倉庫・商社・契約の荷）の食料に売れ残りがなかった島には、そのターンの市場の段から海外の商人が国の穀物の備蓄の財（`food_reserve.good`）を売りに来る。量は、前のターンの買えなかった栄養と前のターンに商人が売れた量の和から、このターンに国の倉庫が放出する穀物を引き、穀物に直した量で、`trade.port_capacity`（大きさの倍を掛けた設定の値。港の有無や止まりによらない）まで。前のターンに商人の穀物が売れた間は来続け、売れなかったら来ない（ほかの売り手の売れ残りは来始めにだけ見る。売れ残りは家計がその値段や層の取り分では買えなかった分のことがあり、来続けるのにも見ていたときは 1 ターンおきに来る・去るを繰り返して飢えた。2026-11-15 掲示板 #713）。`foreign_merchant.turns` を過ぎても、貿易圏に入っていなくても来る。値段は FX-59 の形で、物価は来始めたターンの前の値で止める。代金・封鎖・計画経済の差額は FX-27・FX-50 と同じで、売れ残りは持ち帰る。商人の買い（FX-49）の品目には入れない。来たことと、計画経済の差額の予算で削られたことはターンログと貿易の画面（JSON API・MCP も）に出す | 仮 | `food_reserve.good`, `foreign_merchant.multiplier`, `trade.port_capacity` | tests/core/test_disaster_food.py::test_food_merchant_comes_when_food_runs_out_and_brings_the_missing_grain, ::test_food_merchant_stays_while_its_grain_sells_and_leaves_when_food_is_back, ::test_food_merchant_sells_on_the_market_after_the_food_runs_out |
| FX-74 | 運賃を船の使われ方で決める（2026-11-12、W-233。FX-10 の割り方を置き換える）: 運賃（荷 1 トン × 区画 1 つ）＝（1 ＋ `trade.cost_markup`）×（運航費 ＋ 資本費 × min(1, 2u)）÷ 1 隻を 1 ターン全部使ったときに運ぶ量（積める重さ × 速さ ÷ 2）。運航費は 1 隻 1 ターンの船員の賃金と一番安い燃料（今の値段）、資本費は直近 `trade.cost_turns` ターンの船の傷みと沈んだ船の値段 ÷ 延べ隻数、u は同じターンの運んだ量 ÷ 船団を全部使ったときの量（1 まで）。船が余れば運航費まで下がり、半分より多く使えば船の傷みまで回収する全部の費用で止まる（足りないときの割増は付けない。2026-11-12 の X870 の比べで、割増が輸入を減らし、使った船の数で決める買い替えが減って船が細った）。船団の数はターンごとに残して延べ隻数と u に使い（解体の後に運賃が跳ねない）、寿命で解体した船はその割合だけ設備の額から除く | 決定（2026-11-12、本人のカード「推しの 1〜4 を全部」） | `trade.cost_turns`, `trade.cost_markup` | tests/core/test_trade.py::test_freight_rate_is_per_ton_and_cell, tests/core/test_trade.py::test_scrapping_a_ship_keeps_the_rate_and_writes_off_its_capital |
| FX-75 | 海運業が船と燃料を買う指値は今のまま値幅の上端にする（2026-11-12、W-233。MK-16 の残りを閉じる）: 船は要るとき（載らない荷が続く・寿命の買い替え・前注文）だけ買い、運賃で元が取れる額の上限は付けない（付けると船の少ない時期に買い替えられず船が尽きる）。燃料の値上がりは FX-74 の運航費で運賃に乗る（現実の燃料割増） | 決定（2026-11-12、本人のカード「推しの 1〜4 を全部」） |  |  |
| FX-76 | 計画経済の国営の商社が少ない外貨を使う順（2026-11-13、計画経済の電気不足の調べ）: 輸入に使える決済通貨（輸出で得た外貨。自国が決済通貨の圏では国営の商社の預金）は、財の定義の `fx_priority` の順（1 燃料と主食、2 設備、3 原料と部品、4 消費財。同じ順の中は財の名前の順）に使う。圏の市場は今どおり財の名前の順に回し、名前の順で先に来る財を買うときは、外貨を使う順で先にあってまだ板寄せの来ていない財の見込み（狙う量の残りを輸入の割り当てと扱える重さで縮め、圏の市場に出す指値で値を付けた額。島と主体ごとに足して、前のターンに圏で売りに出た量・輸入の割り当て・空いた船・扱える重さまで）を取り置いた残りで買う。取り置くのは順が `trade.plan_fx_reserved` までの財だけで、既定は 0（取り置かない。1 にして燃料と主食を取り置くと、輸出の計画 PL-62・FX-77 の上でも計画経済の停電・家計の買えた割合・崩れのどれも悪くなった。2026-11-13 の 4 通りの比べ。財の順の表と取り置きの仕組みは輸出の計画の蓄えが使う）。設備（機械など）は 1 にしても名前の順のまま（要る額が稼ぎの何十倍もある機械まで取り置くと、鉄鉱石や綿花などの原料が買えず、島の自動車と衣類の工場が止まって品切れが増えた。2026-11-13 の X870 の測り）。前のターンに圏で約定がなかった財と、封鎖で船出を断られた財は取り置かない。取り置きのために買えなかったときは、貿易の画面のわけを「外貨が足りない」と分けて出す。市場経済・混合経済の島の商社は変えない | 決定（2026-11-13、本人のカードで案 2） | `trade.plan_fx_reserved` | tests/core/test_plan_fx_priority.py::test_planned_trader_keeps_fx_for_coal_before_buying_cars, ::test_market_and_mixed_traders_keep_no_fx, ::test_queue_is_the_target_valued_at_the_bid, ::test_every_tradable_good_has_an_fx_priority, ::test_no_fx_is_kept_for_goods_that_did_not_come_in, ::test_goods_of_the_same_rank_keep_nothing_for_each_other, ::test_queue_is_capped_by_what_the_bloc_offered, ::test_cut_for_the_queue_is_shown_as_its_own_reason, ::test_only_the_first_ranks_are_kept, ::test_nothing_is_kept_by_default |
| FX-77 | 計画経済の島の商社は、輸出の計画（タブ 10 PL-62）のある財を、島の売れ残りがなくても輸出の向きにし、狙う量を「輸出の計画の量 ＋ 売れ残りの分け前」にする（圏で売れる量までの頭打ちは FX-54 のまま）。計画の分と売れ残りの分は島の市場に別の注文で出し、計画の分（と売りの二国間契約の政府の買い）は食料も国営施設と同じ順位で配られる。遊ぶ人が命令で名指しした量（PL-62）は、圏で売れる見込みで縮めない。扱える重さは 1 段の財の輸入の見込み（持つ外貨で買える分）を先に取り置き、計画の分に売れ残りの分より先に充てる | 決定（2026-11-13、本人の表の 1-2・2-2） |  | tests/core/test_export_plan.py |
| FX-78 | 船の前注文を圏の造船所に広げる（2026-11-13）: 島に造船所がない（差し押さえ・止まりを含む）海運業は、圏の加盟国の造船所のうち届く見込みの一番早い所に前もって注文する（戦っている国・その財を禁輸している国は除く。遠い島は走るターンを届く見込みに足す）。注文・払い・返金・引き渡しは貿易の段でし、注文に買い手の島・決済通貨・値段（注文のときの造船所の島の値段を決済通貨に直して固定）を持たせる。代金の割合は FX-60 と同じで決済通貨で払い、海運業は払う外貨を為替で買う（計画経済の島は政府の持つ外貨から払う）。手付けと建造中の払いは前払い（金融の動き）、財の輸出入は引き渡しで付け、関税・禁輸・割り当ても引き渡しで通す。引き渡した船の設備の額は払った額。注文済みの隻数は世界全体で数え、市場で買う量からも引く。造船所は島の中の注文を先に作る。新しい注文は戦争・禁輸・圏から抜けた相手には出さず、そうなった作りかけの注文は取り消して前払いを返す（返しきれない分は FX-60 の請求の形）。商社が船を輸入する形は残す | 決定（2026-11-13、本人のカード「1〜4 を全部」。実装は別のスレッド） | `trade.order_deposit`, `trade.order_progress`, `trade.order_late_turns` | （実装で足す） |
| FX-79 | 寿命を過ぎた船は、代わりの船が届くまで使い続ける（2026-11-13）: 寿命を過ぎた船は、寿命の前の船・在庫の船・届いた船で直近に使った分が足りるときに、足りる分だけ解体する（延長中の船は「足りている」に数えない）。寿命の決めた倍（設定は実装で足す）を過ぎた船は必ず解体する。判定は在庫の船を船団に入れた後。延長中の船は傷みの費用に数えない | 決定（2026-11-13、本人のカード「1〜4 を全部」。実装は別のスレッド） | `trade.ship_life` | （実装で足す） |
| FX-80 | 船が混んできたら買い増す（2026-11-13）: 海運業の目標の船団を、直近 `trade.cost_turns` ターンに使った船（ほかの国に貸した分を含み、借りて運んだ分は貸し手の側で数える）÷ 目標の混み具合（設定は実装で足す）とし、寿命の前の買い替えと買い増しを同じ決まりで決める（前注文 FX-60・FX-78 の隻数も同じ）。どの国の船にも載らない荷が続いたときの買い足し（FX-11・FX-57）は残す | 決定（2026-11-13、本人のカード「1〜4 を全部」。実装は別のスレッド） | `trade.cost_turns`, `trade.ship_order_turns` | （実装で足す） |
| FX-81 | 決済通貨を発行した国が作って貸す上限を、その通貨を使う国の大きさで決める（2026-11-15、W-269 の残り。FX-36 の上限の数え方を置き換える）: 発行した国の中央銀行が新しく作って貸すのは、未返済の残り（返せば戻り、払えない利子は足される）で、その通貨を決済通貨にする圏の加盟国（発行した国を含め、2 つの圏に入っていても 1 度だけ）の年の GDP の合計の `fx.swap_issuer_share` まで。加盟国の GDP は、その島の今の決済通貨のレートで発行した国の通貨に直して足し、レートのない島（まだその通貨を取引していない加盟国）と圏を抜けた島は数えない。借り手の枠（自国の年の GDP の `fx.swap_quota`）・利子・返し方は FX-36 のまま。圏の上限は借り手の枠の合計とほぼ同じ大きさになり、引き締めは借り手ごとの枠が受け持つ（共通の上限は、発行した国 1 島の大きさや体制で世界の輸入が決まるのをやめるための物。IMF の引き出し枠が借りる国の経済の大きさで決まるのに近い）。50 島が 1 島の通貨で決済する圏で、上限が圏の GDP の 0.25% ほどしかなく 30 ターンで使い切り、赤字の島の為替の板に売り手がいなくなって衣料・綿花などの輸入が止まったため（設計 /mnt/project-files/w269-clothing/rest-20261114/design.md の案 1。根の原因の地図の根 1 の 1-a） | 決定（2026-11-15、本人のカード「案 1 で進める」） | `fx.swap_issuer_share`, `fx.swap_quota` | tests/core/test_phase3_3.py::test_issuer_room_counts_the_gdp_of_the_currency_users, tests/core/test_phase3_3.py::test_issuer_room_counts_a_member_of_two_blocs_once, tests/core/test_phase3_3.py::test_issuer_room_skips_members_without_a_rate, tests/core/test_phase3_3.py::test_issuer_room_drops_a_member_that_left, tests/core/test_phase3_3.py::test_borrower_quota_still_binds_before_the_wider_issuer_room, tests/core/test_phase3_3.py::test_issuer_room_counts_what_is_still_owed |
| FX-82 | 融通の払えない利子を借りに足すのは、借り手の枠の残りまで（2026-11-15、FX-81 の後の測り。掲示板 #732）: 借り手の中央銀行が手元の決済通貨で払えない利子は、min（払えない利子, max（枠 − 借り, 0））だけ借りた額に足し、残りは免除する。枠と借りは同じ決済通貨・同じ時点の値で比べる（借り手の枠は自国の年の GDP の `fx.swap_quota`、借りは今のレートで直す）。払える分の利子と元本の返し方は FX-36 のまま（手元の外貨が増えれば元本が減る）。出回った決済通貨は消さない。未収の利子は帳簿に載せていないので、免除した利子は貸し手の利子の収入にしない（資産を消す損でもない）。免除した額は貸し手の島に借り手ごとに累計で残す（`island.ext["trade"]["swap_waived"]`、指標 `fx.swap.waived`）。FX-81 で借りる量が増え、枠に届いた国の払えない利子が借りに足され続けて、plan 種1 500T で借りが枠の合計の 8 倍（自国通貨の値。決済通貨の値で 0.82）まで膨らんだため。返せない借りの本当の扱い（再編・帳消し）は根の原因の地図の根 1 の設計で決める | 仮（仮の決まりの表あり） | `fx.swap_quota` | tests/core/test_phase3_3.py::test_unpaid_interest_is_added_only_up_to_the_quota, tests/core/test_phase3_3.py::test_unpaid_interest_is_waived_when_the_borrower_is_over_the_quota, tests/core/test_phase3_3.py::test_interest_and_principal_are_still_paid_over_the_quota |
| FX-83 | 計画経済の国営の商社は、蓄えの目標を超えた外貨を自国の中央銀行に預ける（2026-11-18、W-299 (a)。掲示板 #1513 の候補 1。2026-11-22 に既定で入れた）: 貿易の段の終わり（輸出の計画 PL-62 を決めた後）に、国営の商社の主体ごとに、外貨の持ち高のうち蓄えの目標の分（`reserve_of`。要る外貨の `planning.export.reserve_turns` ターン分を持ち高の比で分けた分）を超える分を自国の中央銀行に移し、預けた量を請求として残す（`island.ext["plan"]["export"]["deposit"]`）。次のターンの為替の段の後に、請求の分を中央銀行の持ち高の範囲で主体に戻す。為替の段の間は中央銀行の持ち高なので、融通の貸し手の余り（`swap.lenders`、FX-36）に入る。貸し出されて中央銀行に残っていない分は請求のまま残り、返されたら戻す。仕訳の種類は `fx_deposit`（発行した島の帳簿の非居住者の預金の持ち手が替わるだけで、島をまたがないので国際収支には入れない）。新しい数は置かない。W-299 (a) の測り（plan 種 1〜5、500 ターン）で、外に出た決済通貨が少数の計画の島の政府に溜まり（後半は持ち主の上位 3 島で 65〜92%）、市場の島は払い受けの約 1 ターン分の手持ちで融通の借りに頼っていた。計画の島の商社は外貨を売らず（3-4）、輸入は行列のある物だけ、融通で貸せるのは中央銀行の持ち高だけなので、蓄えを超えた外貨の出口がなかった。現実では、ソ連の外国貿易銀行が余ったドルを西側の自国系の銀行に預け、それが貸し出された（ユーロダラー）。外貨を溜めること自体は現実の動きで、出口の決まりが無いのが仕組みの欠け（#1513 の線引き）。X870 の比べ（4b4aa0f4、plan 種 1〜5 の 500 ターンと full）: 預けた請求は後半 13〜76 億、計画の島の中央銀行が貸している額は main の 0.6〜12.5 億から 16〜74 億に増え、後半の融通の貸し手は発行した島（main で 3〜84%）から計画の島の中央銀行（48〜99%）に替わり、発行した島が新しく作って貸す分は 0% になった。市場の島の外貨の詰まりは大きくは変わらない（まだ借りられる量が払い受け 1 ターン分に届かない島は後半 47〜90%、main 34〜93%。決めているのは借り手の枠 `fx.swap_quota` の残りで、貸し手の余りではない。民間の買いの約定 29〜40%、main 27〜39%）。full の崩れは 470 → 455（帯の中）、暮らしと餓死は帯の中、商社が外貨を買えずに残った量は種 1・4 で −12〜13% | 仮 | `planning.export.deposit_surplus` | tests/core/test_export_plan.py::test_surplus_over_the_reserve_is_deposited_at_the_central_bank_and_comes_back |
| FX-86 | 外貨の足りない計画経済の島は、優先する輸入のために中央銀行が融通を借りる（2026-11-22、W-299 の 2。掲示板のレビューで採用。2026-11-23 に既定を順 1 までにした）: 圏の市場の前（市場の島の融通を為替の段で済ませた後）に、国営の商社の外貨を使う順が `planning.export.borrow_rank` 段まで（1 燃料と主食、2 設備。`reserve_rank` より上だけ）の輸入の注文の額（`_import_order` と同じ量と指値、借りた船の運賃を含む）が商社の持ち高を超える分を、島の中央銀行が融通（`swap.draw`、FX-36）で借りて商社に渡す（`export_plan.borrow_for_imports`）。全部の計画の島で順 1 の分を先に借り、残りの枠で順 2 を借りる（枠に当たれば順 2 から絞られる）。借りた外貨は、その段より下の財の輸入に使わない（`_fx_ahead` で取り置く）。借りられる枠（`fx.swap_quota`）・貸し手の順・利子・免除（FX-82）・返し方は今の融通のまま。新しい数は置かない。枠で借りられなかった分は注文に出ない（輸入の圧縮）。島の stats に、段ごとの借りたい額・借りた額・借りきれなかった額（`fx.plan_borrow.want.<段>`・`got.<段>`・`short.<段>`、自国通貨）と、止まった枠の種類の回数（`fx.plan_borrow.stop.quota`＝借り手の枠、`stop.supply`＝貸し手の余りと発行した島の枠）を書く。中央銀行から商社に渡した分は国の中のメモ（`island.ext["plan"]["export"]["loan"]`）に残す。商社は蓄えの目標を超えた外貨を、預ける（FX-83）前にまず中央銀行に戻してメモを減らす（国の中の付け替え。預けた請求は削らない）。仕訳の種類は `fx_plan_loan`。中央銀行は、持ち高が手元に置く分を超えたら今の決まりで融通を返す。下調べ（963ca89b、plan 種 1〜5、500 ターンの後半）: 計画の島の外貨は島ごとに偏る（注文のときの持ち高の上位 3 島で 59〜92%）。目標以下の島（144〜205 / 300 の島×通貨）は、持ち高が目標の 0.29〜0.36 倍で、輸入の注文したい額の 82〜88% を持つのに、出せたのは 2〜6%（外貨不足で止まった注文の大半）。目標を超える島は、注文の後も 1.1〜4.1e10 が残る。計画の島は為替を使わない（3-4）ので融通を借りられず、黒字の計画の島から赤字の計画の島へ外貨の流れる道がなかった。商社の扱える重さ（使っているのは 22〜32%）や通貨の取り違え（0）は詰まりではなかった。現実では、コメコンの国際経済協力銀行が振替ルーブルの決済で赤字の加盟国に短期の信用を与えた形。消費財などは自分の稼ぎの範囲で買う（外貨計画の優先順。本人の B と同じ線）。比べ（31fdf234、plan 種 1〜5 の 500 ターンと full。今＝0・順 1 だけ＝1・順 1＋2＝2）: 赤字の計画の島の順 1 の出せた割合は後半 84〜97% → 1 で 100%・2 で 94〜100%。1 の借りは 1 ターン 4e4〜4.5e5 と小さく、残高は 9e5〜3.8e8 で枠に当たらなかった。2 は順 2（設備）も一時 96〜100% まで出たが、151 ターンごろから借り手の枠に張り付き（後半に枠で止まった回数 313〜1,143）、借りの残高 1.2〜1.6e10 が返らず、後半の順 2 は 14〜36%（今 6〜17%）に戻った。その間、黒字の計画の島の預けた外貨が赤字の島に貸し出されたまま戻らず、黒字の島の出せた割合は 35〜66% → 23〜42% に下がり、上位 3 島への集中は 72〜95% → 69〜97% になった。full の崩れは 466 → 461（1）・453（2）で、どちらもばらつきの帯の中。そこで既定は 1。設備まで借りるのは、返し方（借りが返らず枠に張り付く・預けた外貨が戻らない）を別の W で見直してから。現実では、設備の輸入を外国の信用でまかなって借りが返らなくなった 1980 年代のポーランド・ルーマニアに当たる。確かめ A（借り手ごとの集計）で、順 1 だけでも借りが伸び続ける借り手が種 1〜4 に 1〜2 島あり、伸びの大半は払えずに元本に足した利子だった（計画の島の中央銀行は、商社が蓄えの目標を超えない限り外貨を持たないので、利子を払えない）。そこで掲示板 #3308 で、払う順を「燃料・主食の最低限 → 利子 → 1 年を超えた元本（古い順） → 残り」とし、2 つの手を入れて比べる（案 1 の borrow_age_limit は既定は切り。案 2 の debt_service は 2026-11-24 の会議 W-299 の 2（#3858・#4102）で既定を入にした）。1 年を超えた元本は、返済は古い元本から消えるとみなし、借りの残高から直近 1 年（12 ターン）に元本に足した額（借りた額と元本に足した利子。`island.ext["trade"]["swap_added"]`、計画経済の借り手だけ）を引いた分（`swap.overdue`）。案 1（`planning.export.borrow_age_limit`）: 1 年を超えた元本が残っている借り手は新しく借りない（`fx.plan_borrow.stop.age`）。案 2（`planning.export.debt_service`）: 融通の利払いと返済（為替の段の終わり）の前に、借り手の国営の商社が、その通貨の燃料と主食の注文の額を残した外貨で、このターンの利子と 1 年を超えた元本に中央銀行の持ち高で足りない分を中央銀行に回し（`export_plan.pay_to_central_bank`。まず融通の外貨のメモを減らす。預けた外貨は先に引き出す）、中央銀行は手元に置く分を残さずに返す。回した額は `fx.plan_borrow.service`（自国通貨）。回した商社に残した燃料と主食の分は、財の名前の順で先に来る下の段の財（設備など）に使わない（まだ板寄せの来ていない燃料と主食の見込みを、借りた分と合わせて残した分まで取り置く。`_fx_ahead`。2026-11-23 の比べで、案 2 だけでも燃料と主食の不足が続く島（最長 17 ターン）が残り、`trade.plan_fx_reserved` 0 では残した分を名前の順で先の設備が使えるため）。支払いのないターンでも、借りた商社は同じく燃料と主食の見込みを取り置く（案 2 を入れたときだけ。案なしでは前の形に戻す。借りる額は持ち高を足して見込みに届く分なので、持ち高を名前の順で先に来る設備に使うと借りても足りない。2026-11-23 の比べで、案 2 の直した版の種 2 で、借りたターンに主食・肉が外貨で削られていた）。現実では、外貨計画で債務の支払いを蓄えより先に置き、返せなくなると輸入を絞った（輸入の圧縮）1980 年代のルーマニアに当たる | 仮 | `planning.export.borrow_rank`、`planning.export.borrow_age_limit`、`planning.export.debt_service` | tests/core/test_export_plan.py::test_short_planned_island_borrows_by_swap_and_pays_the_central_bank_back_first、tests/core/test_export_plan.py::test_old_swap_principal_stops_new_borrowing_and_debt_service_pays_from_the_trader |
| FX-87 | 商社と作り手の引き取り契約（2026-11-23、W-307。セビーリャさんの発案、掲示板【結論】#3591。`trade/offtake.py`）: 市場経済の島の商社の輸出の狙う量は「島の売り手の売りたい量」で頭打ちになり（`traders.update_targets`）、今の産出を超える海外の需要が作り手に届かなかった（作り手の投資の合図の需要には商社の輸出の買いも入っているが、量が売りたい量を超えない）。そこで、計画経済でない島の商社は、`trade.offtake.goods` の財を輸出しているとき、頭打ちにする前の狙う量（`item["xo"]`。圏で売れた量と圏の買えなかった量の分け前から、狙う量と同じ決まりで育てる）まで、島の作り手（その財を作る独立採算の施設）に無期限の引き取り契約を申し込む。増やすのはその財が輸出で引き合う（`traders.exportable`）ときだけ。作り手は本当に余る分（全力の産出 − 設備の傷みの分・原料か電力で動けない分 − 国内に売る見込み − 結んだ契約。国内に売る見込みは売れ行きの見込みから前のターンに商社が市場で買った量を引いた分）まで、余る分の多い順に引き受ける。引き受けられなかった量は作り手の売り逃し（設備投資の合図）と島の買いたい量・品切れの記録（参入の合図）に重み 1 で足す。納品は市場の段の板寄せの前に作り手の在庫から商社の荷へ移し（作り手が売りに出す前）、代金は量 × 前の値段の値幅の上端 ＋ 商社の運賃を取り置き、板寄せの後にこのターンの島の市場の値段で精算する（運賃はそれぞれの率で島の運送業へ。上乗せ・最低の値段・違約金は置かない）。約定した分は商社が引き取り、外貨は輸出できたときに入る。狙う量が契約を下回るか輸出をやめたら、新しい契約から `trade.contract_cancel_turns` ターン後に縮める・やめる。作り手か商社が `contract_cancel_turns` ターン続けて渡せなければ、渡せた量の平均まで縮める（0 なら終わる）。作り手は操業目標に契約の量から前のターンに商社が市場で買った量を引いた分を足す（重み 1、二重数えの差し引き）。契約で受け取った量は、商社の狙う量を見直すときの島の売りたい量に足す。初版に入れない物: 1 ターンずつの注文、政府の国内向け義務（別の論点）、複数の仕入れ先への按分、初回の納期までに動く増設の分を先に引き受けること（増設は今の建て増しの決まりで動き、動いた後の申し込みで引き受ける）。現実では石炭・鉄鉱石の長期の引き取り契約（offtake）と、商社が工場に出す先の注文に当たり、計画経済の輸出計画が国の命令でやることを市場経済では契約がやる形 | 仮 2026-11-23 の比べ（X870、plan 5 種）で、頭打ち前の狙う量で結んだ契約は、試しの上乗せで揺れる量と圏で売れない量まで引き取り、商社の荷に積み上がって市場での買いがなくなり、石炭の産出が 18〜29% 減り値段が 2〜31 倍になった。そこで契約の量は、圏で実際に売れた輸出の量（頭打ち前の狙う量まで）の直近 `contract_cancel_turns` ターンの一番小さい値までにし、島の売り手の売りたい量で抑えた分（頭打ち前 − 頭打ち後）は契約にせず、作り手の売り逃しと島の品切れの記録に重み 1 で足す（投資と参入の合図）。 | `trade.offtake.enabled`、`trade.offtake.goods`、`trade.contract_cancel_turns` | tests/core/test_offtake.py |
| FX-88 | 外国の船の受け皿（2026-11-29、船の市場の設計 D。掲示板「会議: 船の市場」【結論】#7169、本人の OK）: `trade.foreign_carrier.enabled` のとき、圏・条約の空いた船（FX-56）を割り当てた後に載らない荷は、外国の船会社が運ぶ（圏の市場の荷も二国間契約の荷も）。運賃は買い手の島の満船時の運賃（運航費と船の傷みを全部乗せた額、`ships.full_rate`）の `trade.foreign_carrier.rate` 倍で、戦争の危険の上乗せも乗る。決済通貨で払い、お金は島の外へ出て消える（海外の商人と同じく通貨を出した島の中央銀行が受け取って消す。仕訳の種類 `foreign_freight`、国際収支はサービスの支払い）。払える分までで、足りない分は未払いに数える。島の船も燃料も使わず、往復のターン数は自分の船と同じ。外国の船の荷が沈んでも島の船は減らない。中立の船を沈める命令の国だけが沈め、ほかは追い返す。外国の船に回した分も「船が足りない」に数える（海運業が船を買う見込み（FX-57）は変えない）。統計 `trade.foreign_freight`（払った額）・`trade.foreign_load`（運んだ重さ）。根は、その航路の船が足りないと荷が積み残され、船のない国に物が届かない行き止まりがあること。現実では傭船市場の外国船（便宜置籍船） | 決定（2026-11-30。入。72 本の比べで、船で届かない島ターン 3005 → 0、運賃の中央値は切の 1.003 倍、島ごとの輸入充足率の下位 1 割は平均 0.104 → 0.107。`rate` は 1.2・1.35・1.5 で差がなく 1.35） | `trade.foreign_carrier.enabled`、`trade.foreign_carrier.rate` | tests/core/test_foreign_carrier.py |
| FX-89 | 混み具合の運賃（2026-11-30、船の市場の設計 A。掲示板「会議: 船の市場」【結論】#7169、本人の OK、W-305）: `trade.scarcity_rate.enabled` のとき、運賃（FX-74）の資本費の倍率を、直近 `trade.cost_turns` ターンの船の使われ方 u が `trade.scarcity_rate.from`（0.8）を超えた分で段差なく上げ、満杯（u = 1）で `trade.scarcity_rate.top`（3）倍にする。外国の船の受け皿（FX-88）があれば、島の満船時の運賃 × `trade.foreign_carrier.rate` を超えない。根は、運賃が費用の上乗せだけなので海運会社に船を買い直すお金が残らないこと。2026-11-12 の比べでは割増が輸入を減らして船が細ったが、そのときは外国の船の受け皿がなく上限もなかった。現実では、ばら積み船の運賃市場（船が足りないと運賃が急に上がり、余ると運航費近くまで下がる） | 仮。既定は切 | `trade.scarcity_rate.enabled`、`trade.scarcity_rate.from`、`trade.scarcity_rate.top` | tests/core/test_scarcity_rate.py |

### 仮の決まり

| 番号 | 何の代わりか | いつ外すか |
| --- | --- | --- |
| FX-27 | 島の外の世界（遊ぶ国のいない外国）との貿易。始めの数年に貿易圏ができるまで、資材の足りない島が止まらないための割高な売り手で、お金は島の外で消える | 外の世界との貿易を入れるときか、ベータ版の前の見直し |
| FX-34 | 中央銀行が外貨準備をどこまで持つかの判断（輸入の何か月分を持つか、持ちすぎの費用）。関門で、決済通貨を発行した国の外貨準備が年の GDP の何倍にも増え続けたための上限 | 中央銀行が準備の持ち方を自分で決める仕組みを入れるとき |
| FX-36 | 外貨建ての借りが返せなくなった国の扱い（現実の通貨危機と国際機関の支援）。上限は新しく借りる分を止めるだけで、通貨が安くなって膨らんだ借りは返すように求めない | 返せない国の扱いを決めるとき（未決。タブ 14） |
| FX-82 | 返せない融通の借りの扱い（現実の債務の再編・帳消し・国際機関の支援）。払えない利子が積もり続けるのを止めるだけの代わりで、枠を超えた借りの元本は残る | 根 1（外貨が回らない）の設計で、返せない借りの再編・帳消しを決めるとき |
| FX-73 | 島の外の世界（遊ぶ国のいない外国）から、飢えた島へ値上がりを見て食料を運ぶ商人。命令なしの国は貿易圏に入らず輸入の道がないので、災害でただ1つの食料の施設が止まると食べ物がまったくなくなる（W-239）。お金は FX-27 と同じく島の外で消える | 外の世界との貿易を入れるとき（FX-27 と一緒に） |

## 仕組み

### 全島の段と島をまたぐお金

- 島をまたぐ処理は、進行役の全島の段（`WorldStage`。注文を集める `collect` → 一度に決める `resolve` → 各島に返す `apply`）で書く。`collect` は段が始まる前の写しだけを読み、`apply` は自分の島だけを書き換えるので、島の順番は結果に効かない（タブ 1）。
- 通貨は島ごとに1つで、通貨の番号は島の番号。島の帳簿はその島の通貨だけで書き、帳簿の確かめ（タブ 7）は島ごとに続ける。同じ名前の通貨がほかの島にもあるときは、画面で国の名前を付けて見分ける。
- 外国の人が持つ自国通貨は、発行した島の帳簿の「非居住者の預金」（持ち手 `nr:<島>:<主体>`、中央銀行に置く）。その島のお金の総量には入るが、統計では「海外が持つ自国通貨」として分ける。利子は付かない（欲しければ外国の国債を買う）。
- 持っている側の島では、外貨を帳簿の勘定に入れず、主体ごとの「外貨の持ち高」（`island.ext["trade"]["fx"]`。主体 → 通貨 → 量と帳簿の値打ち）に持つ。通貨 C での支払い（`money.transfer`）は C の島の帳簿でふつうの支払いになり、払い手と受け手の外貨の持ち高も同じだけ動くので、どちらの島の確かめも崩れない。
- 施設の帳簿と統計では、外貨をそのターンのレートで自国通貨に直して数える。帳簿の値打ちは手に入れたときに払った・受け取った自国通貨の合計で、払うときは平均の値打ちで減らす。売ったときの「受け取った自国通貨 − 帳簿の値打ち」が為替の実現損益で、評価益は国債と同じく売るまで配当・法人税・納付に回さない（タブ 7 BK-31）。
- 世界の確かめ（段 `trade_check`。記録の段の後）は、外貨の持ち高と非居住者の預金、融通の貸しと借り、外国の国債の額面が両側で合うか、運ぶ途中の荷が積んだ量と下ろした量の差に等しいかを見て、崩れたらそのターンを失敗にする。
- 貿易圏・契約・運ぶ途中の荷は世界の `world.ext["trade"]`、外貨の持ち高・レート・入っている圏の前の値段は島の `island.ext["trade"]` に JSON で置く（Django の表は作らない。画面で検索が要るようになったら表にする）。

### 港と海運

| もの | 持ち方 | 中身 |
| --- | --- | --- |
| 港 `port` | 海か浅瀬に接する平地の施設。国営で建て、会計は体制の既定 | 1ターンの積み下ろし（積む量と下ろす量の合計）に `trade.port_capacity` の上限。直近の扱った量の平均 × `trade.port_labor` 人を雇う。都市が育つ核で、島の中の運賃の拠点 |
| 海運業 `shipping` | 島に1つ、マスなし（運送業と同じ作り）。持ち主は体制の既定（混合経済は基幹産業として国営） | 輸送船を設備として持つ（`economy["fleet"]`）。航海に出ている船1隻に `trade.ship_crew` 人 |
| 輸送船 `transport_ship` | 財（単位は隻）。海運業の設備 | 1隻で1航海 `trade.ship_capacity` トン。`trade.ship_life` ターン使ったら解体 |
| 造船所 `shipyard` | 海に接する平地の施設。国営・民営どちらも | 鋼鉄と機械と電力（3-2 からアルミを使う作り方も）で輸送船を何ターンかかけて作る |

- 港の使用料は荷1トンあたり「`trade.port_labor` × 平均賃金 ×（1 ＋ `trade.cost_markup`）」で、積む国と下ろす国がそれぞれ自国の港に払う。下ろしきれない荷は次のターンに回り、その間も船は待たされる。
- 航海: 距離は世界マップの区画の中心どうしの直線の距離。船は1ターンに `trade.ship_speed` 区画進み、片道のターン数は切り上げで少なくとも1。荷は買う側の島の船で運ぶ（2026-10-14 決定）。荷が着くのは往復のターン数（片道の 2 倍。重さのない財は片道）の後で、往復の間（`economy["busy"]`）は、荷の重さ ×（区画 ÷（片道のターン数 × 船の速さ））の分の船を使う。船は実際に走る時間の分だけ使うので、近い島へは1ターンに何度も行き来でき、燃料と船員もその分だけ要る（2026-11-01。前は 1 区画の航路でも往復のターンのあいだ船を占め、運賃が船員と燃料に足りず、海運業が赤字で倒産して船が消えた）。船の数が貿易の大きさを決める。
- 財の重さ: 財ごとの `freight_weight`（1単位のトン）。電力は運べない。量の単位はタブ 3（1トンは実物のおよそ 25 トン）。腐る財は航海中も持ち越せるターン数が減っていく。
- 燃料: 航海中の船は `trade.ship_fuel` の財のどれか1つで動き、今の値段で1隻1ターンあたり安い方から使い、買う。船出のときに往復の分を使い、足りなければその分だけ運べる重さが減る。海運業は船を全部出したときの `trade.fuel_turns` ターン分を持っておく。
- 運賃は「荷1トン×区画1つ」あたりで、（1 ＋ `trade.cost_markup`）×（運航費 ＋ 資本費 × min(1, 2u)）÷ 1 隻を全部使ったときに運ぶ量（積める重さ × 速さ ÷ 2。FX-74）。運航費は 1 隻 1 ターンの船員の賃金（島の平均賃金）と一番安い燃料（今の値段）、資本費は直近 `trade.cost_turns` ターンの船の傷みと沈んだ船の未償却の額 ÷ 延べ隻数、u は同じターンの運んだ量 ÷ 船団を全部使ったときの量。実績がないうちは船があれば u = 0.5、船がなければ資本費 0 の見積もりを使う。
  - 運賃の割り方（2026-11-12、W-233、FX-74）: 前は費用を「船団の半分を使ったときの量」を下限に割っていたので、船が 1 か月の 1〜8% しか走らない島（6 島 60 ターンの試し）では運賃がいつも下限で決まり、売上は費用の 1 割ほどで、船 1 隻が寿命の間に稼ぐのは船の値段の 0.1〜18% でした。運賃を、運航費（船員と燃料）に使われ方 u に比例する資本費（船の傷みと沈んだ船）を足した形にします: 運賃 ＝（1 ＋ `trade.cost_markup`）×（運航費 ＋ 資本費 × min(1, 2u)）÷ 1 隻を全部使ったときに運ぶ量。船が余れば運航費の 1.1 倍まで下がり（現実の海運も、船が余れば運賃は運航費まで下がって係船と解体が進む）、半分より多く使えば船の傷みまで回収する全部の費用で止まります。足りないときの割増（現実の運賃の高騰）は付けません。初めは u に比例する割増（4u、全部使うと前の約 2.3 倍）にしましたが、X870 の比べ（2026-11-12、main 1070fdc 対 890c285）で取引の止まりが 71→108 に増え、301 ターンの船の数も減りました。割増が輸入を減らし、使った船の数で決める先回りの買い替えが減って船が細る回り道に入るためで、このゲームの海運業は運賃の高さを見て船を買い足さないので、割増は船を呼ぶ合図にならず、荷を止めるだけでした。足りない島の荷は、圏のほかの国の空いた船を借りて運べます（FX-56。貸す国の安い運賃で）。
  - 船団の数はターンごとに残し、延べ隻数と u はその合計で数えます（前は今の船団で 12 ターン分を数えたので、解体のターンから運賃が 12 ターンの間約 2 倍に跳ねた）。寿命で解体した船は、その割合だけ設備の額と償却済みの額から除きます（前は除かず、1 隻になっても 2 隻分の減価償却が続いた。沈んだ船は前から除いている）。
  - 余っている間は資本費の一部を回収しないので、海運業の帳簿の赤字は少し深くなります（現金では黒字のまま）。使っていない船は寿命で替えないので（先回りの買い替え）、船団はゆっくり使う分まで減ります。余った船を中古で売る形は、測りで船が余り続けるときに考えます。
  - 船と燃料を買う指値は値幅の上端のままにします（FX-75）。上限を付けた試し（記録 pricing-fix-impl-20261101）では、船の少ない時期に寿命の船を買い替えられず船が尽きました。売りの薄い島で燃料が 1 ターンに 1 割ずつ上がっても、売り手の指値で止まります（試しで 5 ターン +61%）。
- 船の買い足し: 直近 `trade.cost_turns` ターンの半分以上で船が足りずに荷（圏の市場や契約の荷）を載せられなかったら、海運業が市場で 1 隻買う（先回りの買い替えと大きいほうを取り、手元の在庫の船を引く。造船所の船か輸入した船。買った船は在庫から船団に移す）。
- 船の前注文（2026-11-10、W-244、FX-60）: 島に造船所があれば、海運業は市場で1隻ずつ買う代わりに、足りない隻数の見込み（船が足りなかったターンの割合と載せられなかった荷の重さから。寿命の来る船の買い替えと大きいほうを取り、手元の船と注文済みで届いていない船を引く）を島の造船所に前もって注文する。代金は注文のときに `trade.order_deposit`、建造の間に分けて、引き渡しで残りを払う（現実の新造船の契約は、契約・起工・進水・引き渡しの分割払いで、造船所が返還の保証を付ける）。造船所は注文を作る量の見込みに入れるので、買い手がいなくて止まることが減る。造船所が倒産しても管財人のもとで作り続ける（タブ 5 FM-59）。造船所が止まって届く見込みを `trade.order_late_turns` 過ぎた注文は取り消し、前払いは造船所の預金から返し（足りなければ貸し手と同じ順のふつうの請求。倒産の前の請求なので、管財人の運転資金や未払い賃金より先にはしない）、海運業は市場で買う形に戻る。注文した海運業が倒産したときは、注文を取り消し、作りかけの船は造船所が作り上げて市場で売り、前払いは返さない（現実の契約でも買い手の不履行では前払いは返らない）。前は船が足りない状態が半分以上のターン続いてから1隻ずつ買い、造船所は買い手が来るまで作らないので、船の足りない時期が長かった。
  - 実装（hakoniwa_core/trade/orders.py）: 注文は1隻単位。足りない隻数は、直近 `trade.cost_turns` ターンの半分以上で船が足りなかったときに、載せられなかった荷を運ぶのに要った船の平均（荷の重さ × 2 × 区画 ÷ 船の速さ。1ターンの船出は往復の間ずっと船をふさぐので、毎ターン同じだけ荷が残るならこれだけ足りない）を隻数に切り上げた分（少なくとも1隻）。寿命の来る船の買い替えと大きいほうから、手元の船と注文済みで届いていない船を引く。代金は注文のときに `trade.order_deposit`（2 割）、作り上げた割合に合わせて `trade.order_progress`（4 割）、引き渡しで残り。払えない分は持ち越して次の支払いの見込みに入れ、運転資金を借りるか持ち主が出す（手付けが払えない分は注文しない）。造船所は手元の輸送船を古い注文から取り置いて市場に出さず、注文の残り（全力の1ターン分まで）を操業目標に足す。届く見込みは、前の注文を作り終えてから全力で作ったときのターン。引き渡したら、海運業の船が足りなかった記録は数え直す（同じ不足でまた注文しない）。新しい注文は、差し押さえ・閉鎖の途中・止めた造船所には出さず、差し押さえた海運業は注文しない（市場で買う形のまま）。作り上げたのに残りが払われないまま期限を過ぎた注文も、買い手の不履行として取り消す。差し押さえでない造船所が返しきれない前払いは造船所の借りに残して後のターンに返し、倒産すると差し押さえの請求（貸し手と同じ順。`arrears.ORDERS`）になる。造船所をたたむ・取り壊すときは注文をみな取り消して前払いを返す（差し押さえた造船所の取り壊しでは、返しきれない分を請求に足す）。船団の画面に、島の造船所に注文している隻数を出す。
- 先回りの買い替え（回6。Codex E31）: 寿命まで `trade.ship_order_turns` ターン以内の船があれば、直近 `trade.cost_turns` ターンに一番多く航海に出ていた船の数から寿命の来ない船の数を引いた分を、寿命の来る船の数まで買う（使っていない船は替えない）。回2 で、初めに配った船が 300 ターン目に一度に寿命になり貿易が止まった。
- 船の代金（回6）: 買いたい船の代金（指値の値段で）を海運業の次の支払いに足す。手元の資金で足りなければ運転資金を借り、借りられなければ持ち主が出資する（船がなければ稼げないので、変動費の利益は見ない）。手元の資金の目安を超えた分を配当に回すときも、この代金と運転資金の借入の残りは残す（2026-11-01。船を買うために借りた運転資金が、注文をやめたターンに余りとして配当に出て、返済が遅れて倒産し、船団が消えた）。回5 までは、船の傷みの分を運賃で集めても配当で出ていき、どの海運業も船1隻の代金の 1% ほどしか持っていなかった。燃料を先に取り置き、残りで船を買う。
- 標準の計画（測りと試験だけ）は、海運業が輸送船を買えずにいて島に造船所がなければ、造船所を1つ建てる（回6 まではどの世界も造船所を建てず、船が寿命になると貿易が止まった）。
- 船が戻らない弱さの直し（2026-11-13、本人のカード「1〜4 を全部」。実装は別のスレッド）: 建国で配った船は 150〜300 ターンに寿命になるが、その時期に世界に造船所がなく（最初の造船所は 219〜254 ターン）、船は商社の輸入でしか島をまたげず（船 1 隻の値段は商社の元手の数十倍で、外貨と預金が足りずにかけらしか入らない）、前注文は同じ島の造船所だけだった。そのため 300 ターンで船のない島が 50 のうち 44〜47 になり、家計の電気（LB-47）を入にすると世界の船は 7 隻まで減って貿易が半分の島で止まった（X870 の時系列、/mnt/project-files/ship-recovery-20261113/design.md）。次の 4 つで直す。
  - 前注文を圏の造船所に広げる（FX-78）。現実の船主も外国の造船所と直接契約し、代金を分けて払う。
  - 寿命を過ぎた船も代わりが届くまで使う（FX-79。現実の解体の年は 20〜35 年で、運賃の高い時期は解体が減る）。
  - 船が混んできたら買い増す（FX-80。現実の船主は船が混んで運賃が上がると新しい船を頼む）。
  - 標準の計画は、圏の船のうち買い替えの前の決めたターン数に建てる・作る間を足した間に寿命の来る船があり、圏の造船所の届く見込みが間に合わなければ、鋼鉄と機械が手に入る島に決まった順で 1 島ずつ造船所を建てる（今の「買いが売りより多い」に加える）。
  - 中古船の売り買いは入れない（遊んでいる船は借りる形 FX-56 で使える）。
- 海運業の倒れと再参入: 海運業に自発的な撤退はなく、返済の遅れで倒産すると差し押さえ・管財人のもとに移る。差し押さえ中の海運業は前注文を出せないが、管財人が動かしている間は運航と市場での燃料・船の買いを続ける。既定（`trade.shipping_reentry: false`）では居抜きの売りにも後継の設置にも入らず、取り壊されると船団ごと消える。切り替え `trade.shipping_reentry`（W-308。`reentry.py`）を入れると、①管財人の売りで船団ごと引き継ぐ（民営は資本家階級、国営は政府が別の道で売り値と運転資金の不足分を出せるときに引き取る）、②取り壊し時に船団を船齢の組のまま国の倉庫へ移して市場に出す、③港があり海運業がなく前のターンに運べなかった荷がある島に後継の会社を置き、倉庫の一番古い組から船を買って船団に入れる、の 3 段が動く。
- 港がない島は海外の商人とだけ取引できる。

### 貿易圏と圏の市場

- 貿易の道は3つ: 貿易圏の市場（商社が値段の差を見て自動で売り買いする）、二国間契約（政府どうしが決めた値段で約束する）、海外の商人（初めだけ、割高に買える）。始まりの貿易圏はなく、圏はプレイヤーが作る（2026-10-14 決定）。
- 国は命令で圏を作り、作った国が代表になる。代表は、加盟の決まり（誰でも入れるか承認制か）、決済通貨（加盟国の通貨から1つ。新しい通貨は作らない。2026-10-12 決定）、圏内の関税をなくす決まり（タブ 6）、財ごとの圏内の固定価格を決める。どう決めるかは遊ぶ人に任せる。
- 代表は別の加盟国に譲れ、代表の島が休止中になったら、ほかの加盟国が命令で引き継げる。1つの国はいくつもの圏に入れる。抜けるのは次のターンからで、運ぶ途中の荷はそのまま届く。代表が抜けると決済通貨も移る。
- 圏の命令（作る・入る・抜ける・設定・譲る・引き継ぐ）は命令の段で島の申し送りに積み、貿易の段の初めに島の番号の順に決める。決められなかったわけはその島のログに、決済通貨・加盟の決まり・代表が変わったことは加盟国すべてのログに書く（決済通貨は商社の売り買いにすぐ響くため）。
- 圏の市場: 圏×財ごとに、貿易の段で板寄せする。値段は決済通貨で、関数は島の市場と同じ `clear`（値幅 `trade.bloc_band`）。初めの値段は、加盟国の島の値段を為替で決済通貨に直して平均したもの。売り買いのどちらかしかない財は出ている一番よい指値の方へ値幅の中で動き、どちらもない財は加盟国の島の値段の平均に戻す。
- 約定した荷は「近い組から」売り手と買い手を割り当て、買い手の船に積む。代金はその場で、決済通貨の島の帳簿の上で買い手から売り手に移る。3か国以上の圏では、決済通貨の国でない2国の取引も決済通貨で決まる（現実のドル建ての貿易）。2国のどちらかの通貨で決めたいときは二国間契約を使う。決済通貨の島の商社は為替なしで取引でき、ほかの国はその通貨を稼がないと輸入できない（企画書の「基軸通貨」の強さ）。
- 圏内の固定価格のある財は値幅0で板寄せし、余った側を量に比例して分ける。
- 圏の値段の記録は `trade.history_turns` ターン残す。

### 商社

- 商社 `trading` は銀行と同じくオフィス街のマスに1社ずつ入る施設で、島に何社も置ける（上限は `facilities.yaml` の `max_per_island`）。帳簿・税・配当・運転資金の融資はほかの独立採算の施設と同じで、外貨は外貨の持ち高に持つ。扱った荷に合わせて雇う（定義の人数を全部は雇わず、荷がなければ `trade.staff_floor` の割合で 1 人。`staff.py`。FX-48）。暴動・災害・占領で止まっている間は人が来ず、新しい注文も両替もしない（荷は持ったまま、止まりが解けたら続ける。FX-51）。
- 荷は港の倉庫に置き、島の市場で買う・売るときの島の中の運賃は港のマスから数える（商社のマスの場所で値段が変わらないように）。商社の荷は商社が自分で売り買いし、市場の段が施設の在庫として売りに出すことはない（タブ 3）。
- 島の市場（市場の段。前のターンの圏の値段とレートを見る）:
  - 輸出: 圏の前の値段を自国通貨に直し、取り分 `trade.trader_cut` と港の使用料を引き、輸出補助（タブ 6）を足した値段まで買う。量は「狙う量 − 手元の輸出の荷」。
  - 輸入した物: 帳簿の値（圏の代金・運賃・港の使用料・関税の平均）と仕入れ直しの値の安い方を下限に売る（低価法、FX-63）。持ちすぎた分だけを値下げに回す（FX-64）。下の「輸入した物の売り値と持ち方」。
- 圏の市場（貿易の段）:
  - 輸出の荷を、仕入れ値に取り分と積む港の使用料を足した値段を指値に売る。`trade.clearance_turns` ターン売れ残ったら指値を外し、その2倍のターン売れ残ったら島の市場に戻して指値なしで売る。売る圏は、前の値段の一番高い圏。ただし売れ残った荷がある間は、その荷を売りに出した圏で売り続ける（輸入は売りのあった圏へ来るので、輸出も相手のいた圏へ移ると、両方が毎ターン入れ違い続けるため）。売れ残ったわけ（圏の買い）は貿易の画面に出す。
  - 輸入: 島の前の値段から取り分・運賃・下ろす港の使用料を引き、関税の分を割り引いて決済通貨に直した値段を指値に、圏の値幅の上端まで買う。量は「狙う量 − 手元と運ぶ途中の輸入の荷」で、空いた船・持っている決済通貨・扱える重さ `trade.trader_capacity` で頭打ち。運賃の見込みは圏の加盟国のうち近い半分までの平均の距離で見る。買えなかったわけ（値段・船・積める量・お金・売り手）は貿易の画面に出す。2 つ以上の圏に入っているときは、前のターンに売りのあった圏のうち指値との開きの一番大きい圏で買い、どの圏にも売りがなければ開きの一番大きい圏で売りを待つ（商社は取引の成り立つ市場に注文を出す。試し遊び1回目で、2 つの圏に入った国どうしの売りと買いが別の圏に分かれ、どちらも約定しないままだった）。航路の荷にはどの圏の取引かを出す。
- 島で前のターンに買い手のいなかった物は輸入せず、売りに出ていなかった物は輸出しない。狙う量は島の買いたい量（輸入）と売りたい量（輸出）まで。
- 狙う量は財ごとに、毎ターン「売れた量 ＋ 足りない量の分け前」へ `trade.target_speed` の割合だけ近づける（荷が島と圏の間で行ったり来たりしないように）。足りない量は同じ財を扱う商社の数で分ける。値段の差があって手元の荷を売り切ったときは全力の1割ずつ多めに狙い、島の値段が輸入の原価より高くても、島の買いたい量より多めには狙わない（売りが余れば売り値の下限まで商社の指値が下がる。FX-66）。
- 島の値段の合図: 島で買い手がいるのに売りに出ていない物は、作る施設の変動費と同じく、輸入が引き合う値段まで1ターンに値幅ずつ島の値段を上げる。前のターンに圏の市場に売りがあった財だけにする（誰も作っていない自動車で、島の値段と圏の買いの指値が互いを追いかけて上がり続けたため）。売りに出ているのに買い手のいない物は、輸出が引き合う値段まで下げる（タブ 3 MK-13）。引き合うかは、売りの指値でなく、売り手の施設が作る費用（`unit_floor`）に運賃を足した額で見る（指値より高くはしない。国の倉庫と商社は指値）。指値は前の値段の値幅に縛られるので、造船所の売れ残った船の値段が費用の 2〜3 倍のまま 100 ターン以上止まり、輸出されなかった（2026-11-01）。
- 空いた船と港の積み下ろしの余裕は、契約の分を先に取り、残りを各社の扱える重さに比べて分ける。商社どうしは島でも圏でもそれぞれ注文を出して競うので、増えるほど取り分が薄くなる。
- 開業と撤退: 民営の商社は、島の商社の扱った重さが直近 `trade.entry_turns` ターンの平均で上限の `trade.entry_threshold` を超えるか、下の取り逃した儲けの合図（FX-62）が出て、商社の数が上限に届いておらず、空いたオフィス街のマスがあり、資本家階級が `trade.trader_capital` の出資をできれば、もう1つ開く。民営が入れるかは経済体制による（計画経済は開かない）。撤退の決まりはなく、ふつうの倒産だけ。島に動いている商社（差し押さえで止まったものは数えない）がなくなったら `trade.entry_turns` ターン後に体制の既定の持ち主で開き直す。その持ち主が民営で、民営が出資できない市場なら、その 2 倍のターン待って国営の商社を開く（FX-47）。サーバーが作った島では、島を作った時点で港と商社を置く（FX-46）。政府は建設の命令で国営の商社を建てられる。
- 外貨の見込みと貿易金融（2026-11-11、W-269、FX-61・BK-51）:
  - 輸入の見込み: 財ごとに「狙う量 − 手元と運ぶ途中の荷」を、圏の市場の注文と同じ頭打ち（輸入の割り当ての残り・圏の船で運べる量・扱える重さの残り）で縮め、圏の市場に出す指値で値を付ける。1ターン分と `fx.keep_turns` ターン分を出す。前は「直近に輸入に払った額の平均の 1.5 倍か、手元の預金の 5%」で外貨を頭打ちにしていて、輸入の少ない島ほど枠が小さく増えなかった（W-269。45 ターンの調べで、枠は見込みの約 3%、手元の預金でも約 2 割）。
  - 使えるお金: 外貨を買う（島の通貨の圏ならそのまま払う）のは、預金から次の `fx.keep_turns` ターンの賃金と島の市場で輸出する物を買う見込みを残した分だけ。複数の通貨の圏に入っていれば、見込みの比で分ける。同じ通貨の中は引き合う一番高いレートの財から当てる。
  - 持ち高は1ターンに1ターン分の見込みずつ近づける（一度にそろえると、入れたターンに世界中の商社が外貨を買い、受け身の売りと融通を使い切る）。見込みより多い外貨は売る。管財人のもとの商社も売る。
  - 足りないお金は銀行の段で運転資金として借りる。商社の次の支払いの見込みは、賃金・輸出の仕入れの見込みと「1ターン分の輸入の見込み − 持っている外貨（今のレートで自国通貨に直す）」の和（前は直近の輸入の平均で、同じ爪車だった）。担保と審査はタブ 7 BK-51。政府が持つ商社でも、借りきれない輸入の分は政府が出資しない。
  - 現実の信用状・荷為替・輸入の借り（世界の貿易の8割ほどは貿易金融か信用保険で払われる）に当たる。信用状の書類のやり取り、外貨建ての貸し、為替予約は作らず、自国通貨の運転資金を借りて外貨を買う形にまとめる。
  - 計画経済の島（公定価格のある島）の商社は変えない（外貨を買わず、輸出で得た外貨で輸入する）。
- 取り逃した儲けでの参入（2026-11-11、W-269、FX-62）: 商社が自分の担保・出資の枠で借りられずに、か扱える重さで買えなかった引き合う輸入の量を、財ごとに島の市場の買えなかった量までで数える（銀行の自己資本比率で断られた分・為替が引き合わなくなった分・船・割り当ては数えない。新しい商社も同じ壁に当たるため）。その量 × 1単位の儲け（島の値段 − 輸入の原価）の直近 `trade.entry_turns` ターンの平均を年に直し、商社を開く出資（`trade.trader_capital` × 平均賃金）と取り逃した仕入れの自己資金（`1 − loans.trade_ratio`）の和で割る。これが工場の参入と同じ線（借りる金利 ＋ `firms.entry_margin`。タブ 5）を超えれば開く。新しい輸入業者は、儲かる品があって今の業者が扱いきれないときに入る。
- 輸入した物の売り値と持ち方（2026-11-12、商社の売り値の直し、FX-63〜FX-67）:
  - 売り値の下限（FX-63）: 商社は過去の仕入れ値ではなく、今の市況で値を付ける。下限は帳簿の値と「仕入れ直しの値」（買う圏で前のターンに約定した値段を今のレートで直し、関税・自国と借りた船の運賃・戦争の割増・港の使用料を足した値）の安い方。帳簿との差は売ったときの損に出る。現実の石油元売りは仕切り価格を毎週の市況で決め、高く仕入れた在庫の分は「在庫評価損」として別に出す。棚卸資産の低価法（企業会計基準第 9 号、IAS 2）も同じ考え。圏で約定がなかったターンは最後に残した値を使う（圏の気配は島の値段から作った買いの指値で動くので、それを使うと仕入れ直しの値が島の値段を追いかける）。封鎖・禁輸で仕入れ直せない財は帳簿の値（補充できない島で安く出さない）。
  - 運賃込みの原価（FX-63）: 圏で買う指値と輸入が引き合うかは、借りた船の運賃（前のターンの実績の 1 単位あたり）と戦争の割増まで入れた原価で見る（現実の CIF 建ての比べ）。前は自国の船の運賃の見込みだけで決め、届けてみると借りた船の運賃で原価が島の値段を超え、商社が荷を抱えて売れなかった（2026-11-11 の調べ、open-s1 の嗜好作物で 1 単位の代金 12.8 万に運賃 96.8 万）。
  - 持ちすぎの分の値下げ（FX-64）: MK-41 の施設の値引きと同じ形で、ふだん持つ在庫（FX-66）の `market.clearance_ratio` 倍を超えた分だけを、アウトレットで値幅ずつ下げて売る。止まりは下限の `market.clearance_floor` 倍と、輸出し直して引き合う値の高い方（ほかの商社が島で安く買って輸出し直す行ったり来たりを起こさない）。止まりでも売れなければ、輸出の荷に替えて圏で売る（輸出の荷が島に戻る決まりの逆向き。転売）。
  - 本当の品不足だけで積み増す（FX-65）: 自分の売りの指値で買われなかった問い合わせは品不足に数えない。前は商社が高値で売れ残ると、島の市場の買えなかった量が増え、それを品不足と読んで借りてまで輸入を積み増した（open-s1 の島4 で手元の荷 23.5 万）。
  - 持つ量（FX-66）: 輸入商社は届くまでの分（パイプライン在庫）と手元の分を持つ。前は運ぶ途中を含めて 1 ターンに売れる量しか持たず、船は往復で着くので 1 ターンに届く量が売れる量に届かなかった。足りない分は国内の高い作り手から買われ、その値で島の値段が決まり、衣料が輸入の原価の 3〜8 倍のまま続いた（W-269 の残り）。2026-11-02 の価格の見直しの試作で、輸入品の島の値段は仕入れ直しの 3〜6 倍から 1.1 倍になった。足りない分は施設の操業目標と同じく `market.inventory_adjust` の割合ずつ埋める（外貨・借り・船が一度に膨らまないように）。
  - 割り振り（FX-67）: 持つ量を増やすと注文が大きくなり、扱える重さを財の名前の順に使うと後の財（鋼材など）に回らない（11-02 の試作で品切れが増えた）。限られた元手は儲けの割合の大きい財から回す（同じ割合で薄く配ると、外貨の足りない島で食料まで細った。2026-11-12 の full）。
  - 計画経済の島（公定価格）の商社と、国営の商社の価格差の補給金は変えない。
- 国が貿易の施設1つに出す運転資金は、国庫の使えるお金の1割まで（`setup.py` の `GOV_SHARE`）。
- 計画経済の島（公定価格のある島）の商社は、値段の差でなく貿易の独占として動く（タブ 10）: 島の市場で買えなかった量（行列）のある財を圏の値段の一番安い圏から輸入し、売れ残った財を輸出する。島では公定価格で売り買いし、圏では輸出の荷を圏の今の値段（公定の値段があればそれ）を指値に売り（FX-58。前は指値なしで売り、圏の石炭の値段が作る費用の 1/15 まで崩れた）、輸入は値幅の上端まで買う。輸入に使えるのは商社が輸出で得た外貨だけ（為替で外貨を買わず、余った外貨も売らない）。何社あっても計画の量を扱える重さに比べて分ける。輸出の計画（タブ 10 PL-62）のある財は、島の売れ残りがなくても輸出し、狙う量を「輸出の計画の量 ＋ 売れ残りの分け前」にする（FX-77）。輸出を狙う量は、圏で売れた量と買えなかった量の分け前（市場経済の島の商社と同じ）までで、売れ残りを輸出する商社で分けた分を超えない（FX-54。売れ残りをぜんぶ狙うと、圏に買い手のない物の島での買いに扱える重さと預金を使い切り、圏に買い手のいる物を輸出できなかった）。
- 計画経済の島の国営の商社が少ない外貨を使う順（FX-76）: 財の定義の `fx_priority` で、1 燃料と主食（石炭・燃料・原油・穀物・魚・食料・肉）、2 設備（機械・鋼鉄・建材・電子機器・輸送船。施設の設備の直しに使う物）、3 原料と部品、4 消費財（消費財・衣類・自動車・嗜好品）の順に外貨を使う。圏の市場は財の名前の順に回すので（市場経済・混合経済の島の動きを変えないため）、名前の順で先に来る財を買うときは、順で先の財にこれから要る外貨を取り置き、残りで買う。取り置くのは `trade.plan_fx_reserved` の順までで、既定は 0 で取り置かない（燃料と主食の 1 段だけでも、輸出の計画の上で停電・家計・崩れが悪くなった。稼ぐ力を足す輸出の計画の方が効き、少ない外貨の取り合いの順を変えても、外貨そのものは増えない）。1 にしても設備は取り置かない（設備の直しに要る機械は稼ぎの何十倍にもなり、取り置くと原料が買えず工場が止まった。機械は外貨の順でなく、借款や輸出の計画のような別の枠で賄う物）。取り置くのは前のターンに圏で売りに出た量までで、前のターンに圏で約定がなかった財と封鎖で船出を断られた財には取り置かない（入らない財のために外貨を寝かせない）。前は使う順が財の名前の順そのままで、外貨の少ない島が自動車や衣類を石炭と燃料より先に買い、石炭も機械も作れない計画経済の島が、海外の商人の去った後に火力を止め、設備の傷みで水力も細って 45〜88% 停電した（計画経済の島の電気不足の 2026-11-12 の調べ。種1 の島 6 は 1 ターンに 59 万を稼ぎ、石炭と燃料の分 19 万は払えたのに、石炭は狙いの 16%、燃料は 5%、機械は 0 しか買えていなかった）。現実のソ連・東欧の外貨の割り当て計画でも、燃料と設備の部品と穀物が先で、消費財は後だった。稼ぐ力のない島（輸出がほぼ 0 の島）の停電は、この順では直らない（輸出の計画は別に設計する）。
- 計画経済の島の国営の商社の価格差（FX-52）: 公定価格で買った余りを圏の値段で安く輸出した損と、輸入した物を公定価格で安く売った損は、政府が貿易の項目から補給金で埋める。国の貿易の独占では、国内の値段と外国の値段の差は国庫が持つ（ソ連の対外貿易の価格差補填）。前は損を銀行の運転資金で借り続け、利子が雪だるまになって銀行が中央銀行から借り続けた（第 1 弾の賃金の直しで、計画経済の島の大インフレがなくなって見えた。手元の 6 島 150 ターンで、商社の借金が約 6 億から約 8 千万に減った）。
- 輸出の向きと狙う量で見る島の売りと売れ残りは、島の売り手（施設と国の倉庫）の分だけで、海外の商人の売りと商社の売り（輸入した物と、圏で売れ残って島に戻した荷）は数えない（市場の段が財ごとに島の外から来た売りの量と売れた量を残す）。島で作っておらず国の倉庫にもない物を、海外の商人の売れ残りを見て輸出しようとしていた（試し遊び1回目で、油井も製油所もない計画経済の島の商社が、原油と燃料を海外の商人の1ターンの上限ほど輸出の狙いにしていた）。

### 二国間契約と援助

- 一方の政府が命令で「相手・財・1ターンの量・値段・通貨（どちらかの国の通貨）・期間」を示し、相手が命令で受けると、次のターンから効く。申し込んだ国は自分で受けられない。
- 売り手の国は国の倉庫から出し、足りなければ島の市場で優先して買う（指値は値幅の上端。FX-24）。買い手の国は国庫から契約の通貨で払い、外貨が要るときは中央銀行が持っているその通貨から先に受け取り、足りない分を政府が為替の市場で買う（下の「為替」）。船と港の余裕は契約が先に使う。
- 届いた物の行き先は、買い手が契約ごとに選ぶ（2026-10-15 決定。命令 `propose_contract`・`accept_contract` の `delivery`）: 「市場に出す」（既定。売り切れるまで毎ターン島の今の値段を指値に売る）か「国の倉庫に入れる」（命令 `warehouse_trade` で売るか使う）。腐る物はどちらでも、届いたらすぐ市場に出す。選べるのは買い手だけで、決める前からある契約と運ぶ途中の荷は「市場に出す」。
- 契約の画面の「送り出した量」は、売る国の港で積んで代金を払った量の合計で、まだ海の上の荷を含む（届くのは買う国の船が戻ってから）。まだ海の上の量と着く見込みのターン（運ぶ途中の荷の `arrive`）を契約ごとに並べて出す（W-226。画面・JSON API・MCP で同じ。値は `server/web/trade.py` の `contract_rows`）。
- 物かお金が足りないターンは払える分だけ履行し、不足を両方のターンログと契約の画面に残す。罰は入れず遊ぶ人に任せる（違反を信用の傷にするのはフェーズ4の条約。タブ 14）。どちらからでも命令でやめられ、やめるのは `trade.contract_cancel_turns` ターン後。
- 物の援助は、値段0で相手の承諾の要らない片道の契約として同じ仕組みで動かす。送る国の倉庫の物（足りなければ島の市場で買った物）を、次のターンから相手の国の船で運ぶ。国際収支では送った国の島の値段で、輸出（受け取った国は輸入）と移転の両方に入れる。
- お金の援助は国庫から一度だけ、どちらかの通貨で送る（相手の通貨なら政府の持つ外貨から）。経常収支の移転に入る。
- どちらかの国が相手を禁輸していれば、契約（援助を含む）は届かず、援助の命令は断る（禁輸の中身はタブ 6）。

#### 無期限の契約と、契約のままの変更（2026-11-12）

公開の世界の掲示板 #25 の 37 番（リキシさん）と 52 番（倭国さん）から。期間で切れるたびに手紙で相談して結び直すのが遊び手の負担になっていたので、続けたまま直せるようにする。

- 無期限（FX-68）: 申し込みで「無期限」を選ぶと満期がなく、どちらかがやめる命令を出してから `trade.contract_cancel_turns` ターン後に終わる。現実の自動で続く契約（エバーグリーン条項）と解約の予告期間に当たる。休止は鎖国ではないので（PL-56）、休止中の国の契約も届き、払われ続ける。相手の国はいつでもやめる命令で終わらせられる。当事者の島が世界から消えたら終わりにする。満期のない契約は終わりのターンを持たない（大きな数で代えない。画面と JSON API に出るため）。禁輸の間は今の契約と同じく届かないまま残る。
- 受け取り方の切り替え（FX-69）: 買い手だけの命令で、届いた物を市場に出すか国の倉庫に入れるかを替える。現実でも、買った荷を売るかためるかは買い手が決める（本船渡しで買った荷の行き先は買い手が決める）。命令を処理したときに、その契約の海の上の荷の行き先も書き換えるので、次のターンに着く荷から効く。前に届いた物は動かさない。
- 条件の変更（FX-70）: 量・値段・期間を、相手の承諾で変える。現実の長期の供給契約（LNG・鉄鉱石・石炭）でも、量や値段を変えるには両方の書面の合意が要り、片方だけでは変えられない。数年ごとの値段の見直しの条項を持つ契約もあるが、この版は自動の見直しや市場の値段への連動は入れず、遊び手が必要なときに申し込む。
  - 変えられるのは 1 ターンの量・値段・期間だけ。品目や通貨が違えば別の契約として結び直す。量を 0 にする変更はできない（やめる命令を使う）。
  - 受けたターンの履行は前の条件のまま。そのターンの終わり（満期を見る前）に新しい条件にするので、次のターンの予算の取り置きと国内の買い（FX-24）、外貨の用意（FX-31）は新しい量と値段で見る。国内で買う指値の決め方は FX-24 のまま変えない。新しい期間は次のターンから数え直し、無期限にも、無期限から期間ありにもできる。届けた量と払った額の合計は続けて数える。
  - 断る命令は作らない。受けなければ今の条件のまま続き、申し込みは 12 ターンで消える。こちらの案で答えたいときは、自分の変更を申し込む（契約ごとに国ごとに1つ。両方の国の申し込みが並び、どちらかが受けると両方消える）。受ける命令は申し込みの番号を名指しするので、出し直された古い申し込みは受けられない。
  - やめる命令を出した契約は変えられない（申し込み中の変更も消える）。続けたいなら終わった後に結び直す。解約の取り消しを作らないのは、古い申し込みを受けて相手の解約を消せてしまうのを防ぎ、仕組みを小さくするため。
  - 条約の契約・物の援助・入札で決まった契約（W-268）は条件を変えられない。現実の公共調達でも、落札の後に条件を大きく変えるのは禁じられている（EU の公共調達指令 72 条など）。条約の契約は条約を結び直す。
- 申し込み・受ける・切り替えは、両方の国のターンログと契約の画面（申し込み中の変更は、誰からと変える中身）に出し、画面・JSON API・MCP で同じにする。命令の行政力はどれも契約の命令と同じ。島の AI（標準の計画）は契約の命令を出さないので、AI の島への変更の申し込みは 12 ターンで消える。

#### 入札で結ぶ契約（2026-11-12、W-268）

公開の世界の掲示板 #25 の 38・41・42 番（倭国さん）から。値段を手紙で何往復も相談しなくても契約が決まるように、役所の一般競争入札の形を1種類入れる。売りの権利の競り（高く買う国が取る形）は後で。

- 出す（FX-71）: 買う国の政府が、品目・1 ターンの量・期間・上限の値段・締め切りと、届いた物の行き先を決めて出す。払う通貨は出す国の通貨だけ（契約の通貨が1つに決まり、出す国が外貨を用意しなくてよい）。無期限は選べない。重さのある財は港のない国では出せず、札も入れられない（船で運べないと毎ターン届かないため）。
- 札（FX-71）: ほかの国の政府が値段を入れる。値段は伏せ、締め切りのターンまで出し直せる。上限の `trade.tender.floor` 倍より安い札は入れられない（現実の最低制限価格に当たる。安く落として届けない札を防ぐ）。同じ値段ならくじ（現実の同じ札のくじ引き）。
- 落とす（FX-71）: 締め切りのターンに、全島の命令を済ませた後でいちばん安い札の国と、その値段・出した条件で二国間契約を結び、次のターンから効く。札の後で事情が変わった札（休止・禁輸・未払いなど）は飛ばして次に安い札にする。あとは今の二国間契約と同じに動く（売り手の国内の買いは FX-24）。札がなければ流れる。落とした国と値段は公表し、ほかの札は伏せたまま（現実の落札の結果の公表）。
- 罰金（FX-72）: 現実の公共調達の違約金に当たる。届かなかった量を、第三国の封鎖（不可抗力）・売り手の物と港・買い手のお金と船の順に分け、わけのある側が相手に払う。罰金を取るかは損をした側が選ぶ（掲示板 #25 の 42 番の倭国さんの案。2026-11-12 本人「2 だけ B」）: 行政力 0 の命令で、その契約のまだ決めていない罰金をまとめて「取る」「許す」「やめる（取ったうえで契約を終える）」から選び、選ばないまま 12 ターンたつと取る（遊べない間に権利が消えないように）。現実でも、違約金を請求するか、許して続けるか、契約を解除するかは発注者が決める。自分で出した禁輸や、相手への宣戦で止めた分は自分のわけになる（罰金を逃れる抜け道をふさぐ）。罰金は払う国の通貨で今のレートに換えて払い（お金の援助と同じ）、外貨の用意の決まりは増やさない。取ると決まった次のターンの履行の前に払う（同じターンだと、お金が尽きて不足した買い手が払えるはずがないため）。取り置きは契約の項目（FX-24）に足す。
- やめるとき（FX-72）: やめる命令は使えるが、抜けた国には、1 ターンの代金 × やめるまでのターン数 × 罰金の割合を、相手が同じく取るか許すか選べる（額に上限がつくように残りの期間では数えない）。相手のわけで届いていないとき（相手に未払いがあるとき）と、両方が同じターンにやめたとき（合意で終わる）は取らない。
- 未払い（FX-72）: 払えない分は国の未払いとして残し（`world.ext["trade"]` の罰金の記録。契約が終わって消えても残る）、次のターンから先に払う。払い終わるまで、その国は入札を出すことも札を入れることもできない（現実の指名停止に当たる）。休止中の国からは取らず（条約の違反と同じ）、島が消えたら、その国の未払いとその国への未払いを消す。
- 罰金は国際収支の移転に入れる。罰金のわけの分け方は、条約の契約の条項の見張り（売り手のわけ・買い手のわけ）と1つの表にそろえる。
- 大きな国がまとめて落とすことへの手当ては、この版では入れない（届かなければ罰金と指名停止で止まる）。偏ったら、出す国が量を区切りに分けて区切りごとに落とす形を考える。
- 命令の行政力はどれも契約の命令と同じ。入札の一覧（出した国・品目・量・期間・上限・締め切り、自分の札）と落とした結果、罰金と未払いを、貿易の画面・JSON API・MCP で同じに出す。伏せた札は、出した国のログ・状態・JSON に出さない。島の AI（標準の計画）は入札を出さず札も入れない。

### 海外の商人

- 島の市場の段に、「決まった値段・1ターンの上限つきの売り手」として加わる。港も船も為替も要らない。島に貿易の仕組みを置いたターン（建国、前のフェーズの島は移し替え。2026-10-14 決定）から `foreign_merchant.turns` ターンの間だけ来る。
- `foreign_merchant.taper_from` ターンを過ぎると、1ターンに売る量と買う量を同じ割合で直線に減らし、`foreign_merchant.turns` ターンで 0 になって去る（2026-11-01 本人のカード「0まで減らして去る」）。前は 120 ターンで急に去り、最後に値段を上げていた。去った後に島どうしの貿易が代わりになるまで間があり、50 島の測りで混合経済の失業（121〜300 ターン）が 11.5% から 6.1% に、計画経済の失業（301〜500）が 6.9% から 2.4% に下がった（見直しのスレッドの測り）。現実でも、外国の商人は一度に去らず、取引を少しずつ細らせていく。
- この決まりを入れる前に建国から 120〜239 ターンたっていた島（LAN の試しの世界だけ。公開の世界は一番早い国でも 30 ターンほど）には、商人が減らした量で戻ってきて、240 ターンで去る。去った印を残す仕組みは足さない。
- 売り値は、その島の初めの値段（島で使える作り方の原価＋1割）× `foreign_merchant.multiplier` × 島の物価（小売りの物価指数。建国のとき 1）。買い値も同じ島の初めの値段と物価を元にする（FX-59）。島で作れない財は、どの島も同じ初めの値段を使う。島の物価が上がると商人の値段も上がる（外国の値段は島の物価と為替で動くが、商人には為替がないので島の物価で代える。W-203 の一番小さい形）。最後の値上げはしない（量を減らす形に替えた）。品目は `foreign_merchant.goods`、1ターンの上限はその財を作る標準の施設1つの全力の産出に、減らす割合を掛けた量。
- 売りの代金は自国通貨で払い、島の外に出て消える（仕訳の種類 `merchant`。お金が消える場面に数え、貿易収支では輸入、金融収支では負債の増加に入れる）。管理者は `foreign_merchant.enabled` でいつでも止められる。
- 商人は同じ品目を買いもする（W-186 回4。FX-49）: その島の初めの値段 × `foreign_merchant.buy_multiplier`（0.7）× 島の物価の指値で、1ターンの上限は売りと同じ。島は世界の市場とつながった小さな国で、一次産品の島の値段は、輸入の値段（世界の値段＋運賃と商人のもうけ）と輸出の値段（世界の値段−運賃と商人のもうけ）の間に収まる（値段の式に上下の限りは足さない。島の値段が商人の買い値まで下がると商人が買い、売り値まで上がると商人が売る）。品目は今までどおり。穀物は 1 ターンの上限（標準の農場 1 つの産出）が島の食べる量の半分を超え、島の食料の値段を商人が決めてしまうので入れない。綿花と木材は、足して測ると、少ない島の世界で商人の売る綿花に頼った計画経済の島が、商人の去った後に綿花が品切れのまま飢饉になった（300 ターンの比べ。外すと消えた）ので入れない（どちらも上限を港や島の大きさから決める形と一緒に後で。タブ 14 W-204）。
- 買うのは施設の売りから（約定の組み合わせで、国の倉庫と穀物の備蓄の売りは最後に回す。輸出業者は作り手から仕入れる）。順位は商社の輸出と同じ一番下（値幅の端で止まったときと、計画経済の配給の順では島の買い手が先）。買った物は島の外へ持ち出し、GDP の輸出（`trade.exports`）に入れる。代金は島の外から入るお金で、中央銀行の帳簿から生まれる（仕訳 `merchant_export`。売りの逆。BK-03）。国際収支は貿易収支の輸出と、金融収支の資産の増加（`assets.merchant`）。統計は `trade.merchant_sold`（受け取った額）。
- 計画経済の島では、施設は公定価格を受け取り、商人の指値と公定価格の差は政府（貿易の項目）が受け取る（`trade.merchant_premium`。売りの差を政府が払う形と対の、国の貿易の独占）。公定価格が商人の指値より高い財は買わない。
- 指値が約定価格（気配）より安くて買えなかった商人の買いは、島の需要に数えない（市場の記録・品切れと取引の止まりの見張り・計画の需要・値上げの見方・作り始めの値段の見方から外す）。指値が約定価格以上で買えなかった分は、輸出の値段まで下がった島の本当の需要なので数える。
- 回4 の測り（6 島 × 種 1〜3、命令なし、150 ターン）では、商人の買いは一度も約定しなかった。島の一次産品の値段は初めの値段の 1.1〜2 倍で、商人の買い値より高いまま（その間では外と取引しない現実の形）。島の値段が下がりすぎたときの支えとして効く。
- 戦争で港が封鎖された島には、封鎖の強さ（`naval.blockade_share`）の割合だけ少なく来る（FX-50。貿易の段が次のターンの分を数える）。
- 値段を為替とつなぐ形（通貨が安くなると商人の値段が上がる）は、世界の共通の値段の単位がないので入れていない（タブ 14 W-203）。
- 物がないときの食料（2026-11-12、W-239、FX-73）: 前のターンに飢えた家計があり、食料がお金のある買いに届かず（買えなかった量があり）、海外の商人のほかの売り手（島の施設・国の倉庫・商社・契約の荷）の食料に売れ残りがなかった島には、そのターンの市場の段から海外の商人が穀物（国の穀物の備蓄の財 `food_reserve.good`）を売りに来る。漁港が止まった次のターンに在庫を売り切って飢えれば、その次のターンに来る。
  - 量: 前のターンの買えなかった栄養（商人がいなければ買えなかった分として、前のターンに商人が売れた量も足す）から、このターンに国の倉庫が放出する穀物（タブ 6 FS-25。前のターンに飢えた家計があれば放出する）を引き、穀物の栄養（`food`.`nutrition`）で割って穀物の量に直す。まず国の備蓄が出て、足りない分だけ商人が持ってくる。上限は `trade.port_capacity`（大きさの倍を掛けた設定の値を、穀物の `freight_weight` で量に直す）。商人は今までどおり港の余裕を使わず船も要らないので、港の有無・災害や差し押さえでの止まりによらない（大きな船で運べる量の目安として上限の値だけ借りる）。買えなかった量は市場の記録のもの（お金がなくて出せなかった買いは入らない）なので、お金のない家計の飢えでは来ない。
  - 来る間: 前のターンに商人の穀物が売れ、ほかの売り手に食料の売れ残りがない間は来続ける（食べられるようになったターンに去ると、次のターンにまた飢えて、来る・去るが1ターンごとに入れ替わるため）。島の施設が戻ると、商人の値段は島の値段より高いので家計は島の物を先に買い、商人の穀物が売れなくなるか島の売り手に売れ残りが出て、次のターンから来ない。`foreign_merchant.turns` を過ぎても、貿易圏に入っていなくても来る。
  - 値段と代金: 今の海外の商人と同じく、その島の穀物の初めの値段 × `foreign_merchant.multiplier` × 島の物価（FX-59）。ただし島の物価は来始めたターンの前の値で止める（飢饉で食べ物の値段が上がると物価が上がり、商人の値段がそれを追ってつり上がるため）。代金は島の外に出て消え（仕訳 `merchant`）、輸入に数える。封鎖された島には封鎖の強さの割合だけ少なく来る（FX-50）。公定価格のある島では差を政府が払い（`trade.merchant_gap`）、予算で払えない分は量を削ってそう知らせる。売れ残りは持ち帰り、島の在庫にしない。商人の買い（FX-49）の品目には穀物を入れない。
  - 島の値段と参入: 商人の値段は島で作る原価より高いので、島の農場・漁港が作り始める値段の合図（タブ 3 MK-13）と参入（タブ 5）は残る。商人の売りは輸出の向き・狙う量で見る島の売りに数えない（今の商人と同じ）。
  - 国の備蓄とのかみ合い: 商人が来ている間は国の穀物の備蓄を買い足さない（商人の穀物を備蓄に買わない。タブ 6 FS-25）。
  - 知らせ: 来たターンに「食料が足りず、海外の商人が穀物を運んできました」と量と値段をターンログに出し、貿易の画面の海外の商人の欄にも出す（JSON API・MCP も同じ値）。
  - 現実との対応: 食料が足りずに値段が上がると、商人が外から食料を運び込む（1993 年の冷夏の米の不作で、日本は 250 万トンあまりの米を緊急輸入した）。買うお金のない人は値段が上がると買えずに飢える（センの飢饉の研究。1943 年のベンガル）ので、お金の足りない家計の飢えは変えない。命令なしの国は貿易圏に入らないので、遊ぶ国のいない外国からの商いをこの形で代える（仮。FX-27 と同じく外の世界との貿易を入れるときに置き換える）。食料の施設を建てずにお金で買い続ける島には商人が来続け、代金が外へ出続ける（食料を輸入に頼る島国の形）。
- 去る形は、2026-11-01 に「0まで減らして去る」に替えた（10-26 の「今のまま去る」は置き換え）。石炭の鉱山のない島は、それまでにほかの島との貿易か国営の商社で石炭を手に入れる道を作る必要がある（難しさとして残す）。自動の遊び手は、量が減り始めたら、商人から買っている物を作る施設を建て始める。
- 公定価格のある島（計画経済。タブ 10）では、島の買い手は公定価格で払い、商人の値段との差は政府が払う（`trade.merchant_gap`）。GDP の輸入（`trade.imports`）と貿易収支（`trade.balance`）は島の買い手が払った額で数え（生産の側と合わせる）、海外の商人から買った額（`trade.merchant`）と国際収支の貿易収支は政府が払った差も含めるので、計画経済の島では海外の商人から買った額が輸入より大きくなることがある。画面の名前と説明にそう書き、差も並べて出す（試し遊び1回目で、食い違いに見えた）。

### 為替

- レート e は「通貨 C の1単位が自国通貨でいくらか」で、`units.BASIS` 分の1の整数で持つ（`island.ext["trade"]["rates"]`）。初めの e は両方の島の平均賃金の比。組のない通貨どうしのレートは、画面のために共通の決済通貨を通して計算する。
- 為替の市場は「自国通貨と、その国が使う決済通貨」（入っている圏の決済通貨と、契約で使う相手の国の通貨。どれもどこかの島の通貨）の組ごとで、貿易の段で板寄せする。関数は財と同じ `clear`、値幅は `fx.band`（財の市場より狭い）。
- 注文を出すのはその島の主体: 商社は次の `fx.keep_turns` ターンの輸入の見込み（FX-61）より多い決済通貨を売り、足りない分を使えるお金の分だけ買う。政府は契約の支払いに要る分を買い、受け取った分を売る。中央銀行（受け身の注文・介入・固定相場）と市中銀行（外国の資産）が加わる。商社と政府の注文は量を5つの段に分け、買いは前のレートから「値幅の上端と、輸入が引き合う一番高いレートの低い方」まで、売りは「値幅の下端と、輸出が引き合う一番低いレートの高い方」までの指値にする。
- 中央銀行の受け身の注文（3-1 から）: 前のレートより安い側で市場の厚みの分を5つの段に分けて買い（余りは一番遠い段に足す）、高い側で持っている分を同じように売る。厚みは、その島の主体がこの通貨で払い・受け取った額の直近 `fx.depth_turns` ターンの平均で、少なくとも平均賃金の `fx.min_depth` 倍、それにこのターンに効く契約の代金を足す。島に商社が1つしかないと売りと買いがそろわず両替できないための注文で、輸出の稼ぎが多い島は中央銀行が買い取って通貨が高くなり、輸入が多い島は中央銀行の持ち高と融通で借りられる額が尽きると通貨が安くなる。
- 契約の外貨（2026-10-15 決定）: 政府は契約のそのターンに払う分を、値幅の上端の1本の買い注文で先に買う。厚みに契約の代金が入っているので、外貨建ての契約の代金はほぼ全部そろい、為替が1ターンに値幅より大きく動くことはない。
- 契約の外貨は中央銀行の外貨から先に（2026-10-20 決定「国の契約だけ」）: 板寄せの前に、政府は契約のそのターンに払う分のうち手持ちで足りない分を、中央銀行が持っているその通貨から今のレートで受け取る（政府が自国通貨を中央銀行に払う。仕訳の種類 `fx_exchange`。中央銀行の売りとして `fx.dealt` に数える）。板で買うのは残りだけで、次のターンからの払いの分を前もって買うのも、中央銀行に残っている分で足りない分だけ。介入か固定の注文を出している通貨では中央銀行の受け身の売りが出ないので、前は外貨を介入で貯めている国ほど契約の外貨を板で買えず、契約が毎ターン届かなかった（試し遊び1回目）。商社の輸入の外貨は今どおり為替の市場で買う（中央銀行の外貨は回さない）。足りなかったターンは、政府の手持ち・中央銀行から・為替の市場で用意できた額と足りない額を、両方のログ（わけの文は為替介入に触れる）と、買う国の契約の画面（契約の `fx`）に出す。
- 片側だけで相手がいないとき（中央銀行の注文も相手にならないほど偏ったとき）は、出ている一番よい指値の方へ「相手のない量 ÷（相手のない量＋市場の厚み）」の割合だけ動く。中央銀行の注文はこの量に数えない（介入と固定は数える）。
- 同じ通貨の組のレートは1つ: 島 A の板で決まった通貨 B のレートの逆数を、島 B の板の通貨 A のレートにも入れる（前は、ほとんど売り買いのない側の板のレートが初めのまま残っていた）。
- 為替の板は島ごとで、島どうしの裁定（安い島で買って高い島で売る）はない。黒字の島に入った決済通貨が赤字の島に回る道は、下の中央銀行どうしの融通。

### 外貨準備と介入と固定相場

- 政府と中央銀行は外貨と外国の国債を持てる。中央銀行の外国の資産は、外貨・外国の国債・融通で貸している外貨（`abroad.foreign_assets`）。
- 受け身の買いの上限: 中央銀行の外国の資産から融通で借りている額を引いた正味が年の GDP の `fx.reserve_share` に届いたら、受け身の買いを出さない（上の「仮の決まり」）。新しく買う分を止めるだけで、GDP が縮んでも持っている分は売らない。それより多く持ちたい国は介入で買う。
- 介入（3-3）: 中央銀行は命令で、レートのある通貨ならどれでも、通貨ごとに「毎ターンいくら買う・売る」（`policy.fx_intervention`）を決める。買いは値幅の上端、売りは下端の指値（持っている分まで）。買うときは自国通貨を作る（仕訳の種類 `fx_intervention`。お金が生まれる場面。タブ 7）。介入と固定の注文を出している通貨では、受け身の注文を出さない。
- 固定相場（`policy.fx_peg`）: 決めたレートの ±`fx.peg_band` で、下の端に量の限りのない買い（自国通貨を作って払う）、上の端に持っている外貨の全部の売りを出す。決めたレートが値幅の外なら、寄せる向きの注文だけを値幅の端に出すので、1ターンに値幅ずつ寄る。
  - 通貨安の圧力で、持っている外貨を全部売っても買いが残るか、レートが上の端を超えたターンに外れ（準備が尽きた）、ログと知らせを出して変動相場に戻る。
  - 通貨高の圧力なら自国通貨を作って買い続けられるが、その分お金が増えて物価に効く。
  - 防衛に外国の国債は使わず、準備が尽きたかは持っている外貨だけで見る。
- 中央銀行が独立しているときは、介入・固定相場・中央銀行の外国の国債の命令をやめる（政策金利と同じ扱い。タブ 7 BK-19）。
- 為替の始まりは変動相場で、介入と固定は 3-3 から（2026-10-14 決定）。

### 中央銀行どうしの融通

- 為替の受け身の注文を出すのは、その島の中央銀行だけ。通貨を発行した国の中央銀行が外国の板で自分の通貨を売り買いする注文（3-1 の `issuer_orders`）はやめた（2026-10-15 のカード「続きのPR」。赤字の国に売った分と黒字の国の中央銀行が買った分が両側にたまり続け、上限のない版の 240 ターンで発行国の年の GDP の 6.5 倍になったため）。
- 中央銀行は、受け身の売りに要る通貨 Z が手元に足りないとき、Z を借りる（`swap.py`）。
  - 貸し手は、まず同じ圏で Z を決済通貨にしている加盟国の中央銀行のうち、手元に置く分（自分の島の主体が Z で払い・受け取った額の平均の `fx.swap_keep_turns` ターン分）より多く持ち、Z を借りていない国で、余りに比例して貸す。
  - 足りなければ、Z を発行した国の中央銀行が新しく作って貸す（最後の手）。現実の米国の中央銀行のスワップや、アジアの中央銀行どうしの融通に当たる。
- 為替の板寄せ中に使える融通の外貨準備は、全島で契約の支払い分を中央銀行から政府へ回した直後の持ち高を写して決める（W-71）。板で売った分や貸した分は写しから引き、板で買った外貨は板寄せの後から融通に使える。発行枠も板寄せの初めに計算し、貸した分を引く。同じ外貨準備や発行枠を使うときは島番号順に決済する。貸し手の取り分の端数が後の貸し手の余りに収まらない場合は、先の貸し手がその分を引き受ける。
- 借りられるのは、借りている額の合計（自国通貨に直す）が年の GDP の `fx.swap_quota` まで。発行国が作って貸すのは、未返済の残りで、その通貨を決済通貨にする圏の加盟国（発行国を含め、二重に数えない）の年の GDP の合計（今のレートで発行国の通貨に直す。レートのない島は数えない）の `fx.swap_issuer_share` まで（FX-81。2026-11-14 までは発行国 1 島の年の GDP で数えていた）。使い切ると受け身の売りが止まり、その国の通貨は安くなる。上限は新しく借りる分を止めるだけ（上の「仮の決まり」）。
- 利子は Z を発行した国の政策金利に `fx.swap_spread` を足した年率で、毎ターン貸し手に払う（仕訳の種類 `swap_interest`。所得収支）。手元の Z が足りなければ借りた額に足すが、足すのは借り手の枠の残り（同じ時点の Z の値）までで、残りは免除して貸し手の島に記録する（FX-82。仮）。
- 借りている中央銀行が手元に置く分（同じ平均の1ターン分）より多く Z を持ったら、発行国から先に返し、残りを加盟国に借りた額に比例して返す。
- 利払いと元本返済に使えるのは、その処理を始める時点の持ち高（FX-86 の債務支払いのために商社から外貨を回す場合は、その直後）。同じ処理で受け取った利子や元本は、処理が終わってから使える（W-71）。
- 持ち方: 借りた側は `island.ext["trade"]["swap_owed"]`、貸した側は `swap_lent`。貸している外貨は外国の資産に入れ、受け身の買いの上限は借りている額を引いた正味で数える。為替の画面に相手ごとの借り・貸し・金利と、まだ借りられる額を出す（自国だけ）。

### 資本取引と外国の国債

- 国は命令で資本取引を「自由・政府と中央銀行だけ・禁止」から選ぶ（既定は `regimes.yaml` の `capital_controls`。市場経済は自由、混合経済と計画経済は政府と中央銀行だけ）。民主主義の国では議会の賛成が要る（タブ 10）。
  - 持つ側の島: 禁止なら誰も新しく買えない。政府と中央銀行だけなら市中銀行は買えない。
  - 出す側の島: 禁止なら外国の誰にも売らない。政府と中央銀行だけなら外国の政府と中央銀行だけに売る。
  - 売ることと、持っている国債の利払いと償還は、制限を変えても続く。どちらかの国が相手をすべての財で禁輸していれば、売り買いしない。
- 外国からお金を借りるのは、外国に自国の国債を買ってもらう形だけ。国債は発行国の通貨で、外貨建ての国債は入れない。
- 国債の段（3-3 から全島の段。タブ 7）は、段の初めに全部の島の外国の注文を決めてから、発行した島ごとに利払いと償還・売買の市場・入札を行う。外国の持ち手と買い手は「その島の通貨で」加わる。
- 持ち方: 島 H の主体 e が持つ島 X の国債は、X の帳簿の勘定 `nr:<H>:<e>/bond:<番号>/gov`（非居住者の預金と同じ名前の持ち手）。H の側は主体ごと・発行した島ごとの合計（額面・帳簿の値打ち・時価）を `island.ext["trade"]["fx_bonds"]` に持ち、時価は国債の段の終わりに X の利回りの曲線で付け直す。償還・売却で受け取った外貨に帳簿の値打ちを引き継ぎ、その外貨を売ったときに国債と為替の損益をまとめて実現損益にする。
- 利子は X の政府から H の持ち手の外貨の持ち高に払う（仕訳の種類 `bond_interest`。所得収支）。不履行の切り下げは外国の持ち手も同じ割合で負う（タブ 7 BK-33）。
- 外国が求める利回り（市中銀行）: 発行した島の `bond_yield` に、その通貨の前の 12 ターンの値下がりの率（持ち手の島から見たレートの下がり方。上がったときは0）を足した利回りより低くは買わない。
- 政府と中央銀行: 命令 `set_foreign_bonds` の額面を毎ターン、指値なしで買う・売る（売買の市場で売り手が足りなければ、入札の一番低い段で）。買うのに使えるのは持っている外貨だけ（政府は貿易の段で要る外貨を買い、中央銀行は外貨準備だけを使う）。
- 市中銀行（資本取引が自由な島）: 利回りの曲線の平均から値下がりの率を引いた値が、自国の平均より `banking.foreign_margin` 以上高い通貨のうち一番高い通貨を選ぶ。外国の資産（外貨と外国の国債）が預金の `banking.foreign_share` になるまで、1ターンに預金の `banking.foreign_step`（準備預金の余りの半分まで）ずつ外貨を買い（貿易の段）、その外貨で求める利回りで買う。当てのない外貨は売る（タブ 7 BK-32）。
- 移民の預金の持ち出しと送金も為替の市場を通る（資本の逃避。タブ 2 PO-42）。

### 国際収支

- 島をまたぐお金はすべて `money.transfer` を通るので、そこで払い手と受け手の島ごとに、そのターンの流れを仕訳の種類で集める（`balance.py`）。額はその島の通貨で、そのターンのレートで直した値。
- 経常収支:
  - 貿易収支: 圏の市場の代金（`trade`）・二国間契約（`contract`）・海外の商人（`merchant`）・物の援助。
  - サービス収支: 他国の船の運賃と港の使用料（`shipping_freight`・`port_fee`）。借りた他国の船の運賃（FX-56）は買い手から船の国の海運業に決済通貨で払われ、船の国の輸出・買い手の輸入に数える。自国の船の運賃と港の使用料はそれぞれ自国の海運業・自国の港に払うので入らない。
  - 所得収支: 外国の国債の利子（`bond_interest`）と融通の利子（`swap_interest`）。
  - 移転: お金と物の援助（`aid`）、移った人の仕送り（`remittance`）、移る人が持ち出す預金（`migrant_deposits`。タブ 2）。
- 金融収支（資産の増加 − 負債の増加）: 資産は外貨の持ち高・外国の国債・融通で貸した外貨、負債は非居住者の預金・外国が持つ自国の国債・融通で借りた外貨・海外の商人に払ったお金（島の外で消えるので、負債が増えて消えたものとして入れる）。
- どの流れも経常収支の側と金融収支の側に同じ額を入れるので、経常収支＝金融収支（試験で確かめる）。為替の評価損益は流れではないので入れない。
- GDP: 輸出は売り手の島の商社の売上（契約は国の倉庫の売り渡し）、輸入は買い手の島の商社の仕入れ（契約は国の倉庫の買い入れ）と同じ額を、貿易の部門の `exports`・`imports` に足す。運ぶ途中の荷は買ったときに買い手の商社の在庫に数える。

### 建国と移し替え

- 島に貿易の仕組みを置くのは、建国の後と前のフェーズの島の移し替えの1度だけ（`setup.py`。2026-10-14 決定「港 1 つと輸送船 2 隻を配る」）。
  - 海運業（輸送船 `trade.start_ships` 隻と燃料 `trade.start_fuel`）。船の使い始めた年は、寿命の `trade.start_ship_spread` の割合の中で隻数の等分ずつずらし、ずらしの初めは島ごとに変える（島の番号 × 黄金比の端数。乱数は使わない）。帳簿はその年数だけ前に今の値段で買って減価償却してきたのと同じにする（2026-11-01。前はどの船も建国のターンに使い始め、建国から 300 ターンで世界じゅうの船が一斉に解体された）。この決まりの前に建国した島の船はずらさない（公開の世界の国は建国のターンがそれぞれ違い、寿命の前の買い替えで替わるため）。
  - 港: 首都に一番近い、海か浅瀬に接する空いた平地に工事の済んだ港を1つ（国営）。置けるマスがなければ置かずにログに書く。
  - 商社: 首都の近くの空いたオフィス街のマスに1つ（なければ首都の近くの空いた平地をオフィス街にして）。持ち主は経済体制の既定（市場経済と混合経済は民営、計画経済は国営）。
  - 海外の商人は、このターンから来る。
- 商社と海運業は、外貨と船の費用を施設ごとに分けるため、どの経済体制でも独立採算にする。持ち主が運転資金を出す（商社は平均賃金の `trade.trader_capital` 倍、海運業は船員の賃金と燃料の何ターン分か）。
- 移し替えでは、政策はなし、資本取引は経済体制の既定から始める。
- 標準の計画（測りと自動の試験だけ。タブ 12）は、貿易の始まった島ぜんぶで1つの誰でも入れる貿易圏を作って入り（2026-11-01。前は北と南に1つずつで、同じ財の売りと買いが別の圏に分かれて約定しなかった）、船は海運業が市場で買う。サーバーのサンプルの島は貿易圏を作らない。

### 統計と画面

- 統計: `port.handled`、為替のレートとその推移、外貨の持ち高と外貨準備、外国の資産、融通の借り・貸し、経常収支と金融収支の内訳、貿易圏の値段と約定した量、商社の買えなかったわけ。
- 画面: 世界マップに貿易圏と航路、貿易の画面（圏・契約・援助・産業政策の命令は自国だけ）、為替の画面（国際収支は誰でも、政策・外国の国債・融通は自国だけ）、統計の順位の画面（お金の額は見る人の国の通貨に今のレートで直し、レートのない通貨の国は最後に並べる）。他国の圏・契約の中身は国の番号と公表するものだけ。画面の全体はタブ 11。
- 命令・画面・画面に出す値を変えたら、JSON API・MCP の道具・国の要約と差分も同じ PR で合わせる。

## 境目の表

| 場面 | 誰が・何を | どれくらいの間に | 元に戻る道 | 現実の例 | 設定の名前 |
| --- | --- | --- | --- | --- | --- |
| 足りない | 決済通貨が足りない島: 中央銀行が融通で借りて受け身の売りを続け（遅らせる役）、借りきるとレートが値幅ずつ下がり輸入が高く輸出が安くなる（ずらす役）。船が足りない: 買える量が減り、海運業が船を買い足す。港があふれた荷は次のターンへ（船は待たされる）。契約の物かお金が足りない: 払える分だけ履行して不足を記録 | レートは1ターンに値幅まで。融通は年の GDP の決めた割合まで | 輸出を増やす、介入、契約の見直し、造船所 | 1997年のアジア通貨危機（タイのバーツは半年で約半分） | `fx.band`, `fx.swap_quota` |
| 余る | 輸出の稼ぎが多い島: 中央銀行が受け身に買い、通貨が高くなる。外国の資産が年の GDP の決めた割合に届くと受け身の買いをやめ、さらに高くなる。売れ残った輸出の荷は指値を外し、長く残れば島の市場に戻す | 外国の資産は上限まで、荷は数ターン | 介入で買う、輸入を増やす | 2000年代の中国の外貨準備の積み上げ | `fx.reserve_share`, `trade.clearance_turns` |
| 0 になる | 固定相場の外貨準備が0: 固定が外れて変動相場に戻る。商社が0: 決めたターン数後に開き直す。船が0: 圏の市場の荷は売り手や圏のほかの国の空いた船を借りて運び、運賃を払う（FX-56）。圏のどの国にも空いた船がなければ輸入が止まる（海外の商人だけ）。契約と物の援助は買い手の船だけで運ぶので止まる。船が足りない月が続くと海運業が船を買いに出て、代金は運転資金か持ち主の出資で賄う。売り手が0の財: 圏で約定せず、島の値段の合図も上げない 動いている商社が 0 の島（差し押さえで止まった分を含む）: `trade.entry_turns` ターン後に開き直し、民営が出資できなければその 2 倍のターン後に国営で開く。荷が 0 のまま続く商社（貿易圏に入っていない島など）: 人は `trade.staff_floor` の割合（1 人）まで減り、賃金は 1 人分になる。 | 準備は防衛した分だけ。商社は `trade.entry_turns` ターン | 変動相場で落ち着く、造船所、輸入 | 1992年の英国のポンド危機（固定の幅から外れた） | `fx.peg_band`, `trade.entry_turns` |
| 一部だけ（層の中の少しの人、島の中の 1 か所） | 圏の一部の加盟国だけが赤字: 黒字の加盟国の中央銀行が融通で貸し、決済通貨が赤字の島に回る。島の一部の財だけ品切れ: その財だけ輸入が引き合う値段まで島の値段を上げる | 毎ターン | 融通の返済 | ユーロ圏の中央銀行どうしの貸し借り（TARGET2） |  |
| 持ち主・相手がいない | 圏の代表が休止中: 加盟国が引き継げる。決済通貨を誰も持たない島: 中央銀行が発行国から借りて払う。島に買い手のいない物は輸入せず、売りに出ていない物は輸出しない | 次のターンから | 命令で代表を引き継ぐ |  |  |
| 時間がたつ（満期・寿命・一巡・育ちきった後） | 船は決めたターン数で解体し、寿命の `trade.ship_order_turns` ターン前から使っている分を買い替える。海外の商人は `foreign_merchant.taper_from` ターンを過ぎると量を少しずつ減らし、決めたターン数で 0 になって去る。契約は期間で終わり、やめる命令から決めたターン数で終わる。融通の利子は払えなければ借りに足され膨らむ | 船の注文から引き渡しまでの間（造船所は1隻に4ターン） | 先回りの注文、造船所の参入（標準の計画は造船所を建てる） | 外貨建ての借りが通貨安で膨らむ（1980年代の中南米の債務危機） | `trade.ship_life`, `trade.ship_order_turns`, `foreign_merchant.turns`, `foreign_merchant.taper_from`, `trade.contract_cancel_turns` |
| 持ち主・相手がいない（前注文の造船所が倒産、FX-60） | 造船所は管財人のもとで注文の船を作り続ける（タブ 5 FM-59）。止まって期限を過ぎた注文は取り消し、前払いはふつうの請求として返す | 倒産から取り壊しまで | 管財人の施設を買った会社が注文を引き継ぐ | 新造船の前払いの返還保証 | |
| 持ち主・相手がいない（前注文の海運業が倒産、FX-60） | 作りかけと作り上げた船は造船所の在庫になり、市場で売る。注文を取り消し、前払いは返らない（買い手の不履行） | 倒産のターン | 別の海運業が市場で買う | 注文の取り消しと転売 | |
| 足りない（造船所の鋼鉄・機械、FX-60） | 注文の船も原料が来るまで進まず、届くのが遅れる。注文済みの隻数は二重に頼まない | 原料が来るまで | 輸入か島の生産が戻る | 造船所の資材不足による引き渡しの遅れ | |
| 足りない（商社の外貨のお金、FX-61） | 外貨を買うのは賃金と輸出の仕入れの見込みを残した分だけ。足りない分は荷を担保に運転資金で借りる（BK-51）。銀行が貸せなければ使えるお金の分だけ買う。外貨の買いが増えると通貨が値幅ずつ安くなり（ずらす役）、受け身の売りと融通が先に受ける（遅らせる役）。持ち高は1ターン分ずつ近づける | 次のターン〜数ターン | 輸入で島の値段が下がれば見込みと借りが減る。通貨安で輸出が増え外貨が入る | 1997 年のアジア通貨危機で銀行が信用状を開けず輸入が止まった。輸入が膨らんだ国の通貨安 | `fx.keep_turns`, `fx.band`, `loans.working_turns` |
| 一部だけ（割り当て・船・扱える重さ、FX-61） | 見込みは圏の市場の注文と同じ頭打ちで縮めるので、買えない分の外貨と借りは持たない。通貨の間は見込みの比でお金を分ける | そのターン | — | 割り当てのある品の信用状は割り当ての分だけ | `trade.trader_capacity` |
| 持ち主・相手がいない（担保の荷が沈む・禁輸・封鎖・圏を抜ける、FX-61） | 運ぶ途中の荷がそのターンに消え、借りは残る。担保を超えた分は借り換えられず遅れの道（積み荷の保険は作らない） | そのターン〜 | 荷が売れる・倒産 | 海難・禁輸での焦げ付き | `loans.arrears_limit` |
| 足りない（取り逃した儲け、FX-62） | 商社が自分の枠か扱える重さで買えない引き合う輸入が続くと、新しい民営の商社が自分の出資と借りの枠で入る。銀行の体力の壁では開かない。資本家階級が出資できなければ開かない | `trade.entry_turns` ごと | 輸入で値段が下がれば合図が消える | 儲かる品に新しい輸入業者が入る | `trade.entry_turns`, `trade.trader_capital` |
| 余る（商社の輸入の荷が売れ残る、FX-63〜FX-65） | 下限は帳簿と仕入れ直しの安い方。持ちすぎた分だけアウトレットで値幅ずつ下げ、下限の半分か輸出し直す値で止まる。止まりでも売れなければ輸出に替える。荷が余っている間は狙う量を据え置く | 数ターン〜十数ターン | 荷が減れば売れ行きの分だけ仕入れる | 2008 年秋の資源の暴落で商社が在庫を市況で売り評価損を出した。2022〜23 年の衣料の在庫過多の値下げ | `market.clearance_ratio`, `market.clearance_floor`, `trade.clearance_turns` |
| 0 になる（圏で約定がない・封鎖、FX-63） | 圏で約定がなければ最後に残した仕入れ直しの値、一度もなければ帳簿の値。封鎖・禁輸の財は帳簿の値 | 約定が戻るまで | 圏で約定すれば今の値に戻る | 封鎖下の品は希少で高く売れる | — |
| 時間がたつ（運ぶ間にレートや圏の値段が動く、FX-63・FX-66） | 着いたときの今の値で下限を出す。帳簿との差は売ったときの損益に出る。持つ量はかかったターン数の実績で決める | 荷ごと | — | 石油元売りの在庫影響 | `market.inventory_turns` |
| 足りない（変えた後の量を売り手が出せない・買い手が払えない、FX-70） | 今と同じく払える分だけ履行し、不足を両方のログと契約の画面に残す。変更を受けた次のターンからは新しい量で取り置き・国内の買い・不足を数える | 毎ターン | 量を減らす・値段を直す変更を申し込む、やめる | 原料高で長期契約の量や値段を見直す交渉 | |
| 余る（買い手が要らなくなった、FX-69・FX-70） | 受け取り方を国の倉庫に替えて置いておく（遅らせる役）、量を減らす変更を申し込む（ずらす役）。相手が受けなければ、やめる命令で決めたターン数の後に終わる | 次のターン〜 | 倉庫から命令で売る・使う | LNG の買い手が余った荷を転売する、引き取り量の見直し | `trade.contract_cancel_turns` |
| 0 になる（量を 0 にしたい、FX-70） | 量を 0 にする変更はできず、やめる命令を使う | — | — | — | |
| 一部だけ（項目の一部・同じ財の契約の一部、FX-69・FX-70） | 書いた項目だけ変え、ほかは今のまま。受け取り方は契約ごとに替え、同じ財の別の契約は今のまま。前に届いた物は動かさない | 次のターン | 自分の変更を申し込み直す | | |
| 持ち主・相手がいない（無期限・変更、FX-68・FX-70） | 相手が休止中: 契約は今の条件のまま履行が続き（PL-56）、変更の申し込みは 12 ターンで消える。相手の国はやめる命令で終わらせられる。当事者の島が世界から消えたら終わりにする | 12 ターン | やめる命令 | | `trade.contract_cancel_turns` |
| 時間がたつ（無期限・変更、FX-68・FX-70） | 無期限の契約は満期がなく、やめる命令から決めたターン数で終わる。変更の申し込みは 12 ターンか契約の終わりで消える。受けたターンが満期でも新しい期間で続く。やめる命令の後は変えられない | 次のターン〜 | やめる命令、終わった後に結び直す | 自動で続く契約（エバーグリーン条項）と解約の予告期間 | `trade.contract_cancel_turns` |
| 足りない（札がない・届かない、FX-71・FX-72） | 札がなければ流れ、出した国は上限を上げて出し直す（ずらす役）。届かないターンは、損をした側が罰金を取る・許す・やめるを選び（選ばなければ 12 ターンで取る）、取った罰金はわけのある側が次のターンに払う。払えない分は未払いとして残り、先に払う（遅らせる役） | 締め切りのターン、毎ターン | 出し直す、未払いを払う | 応札のない入札の不調と再入札、違約金 | `trade.tender.penalty_rate` |
| 余る（札が多い、FX-71） | いちばん安い札が落とし、同じ値段ならくじ。事情の変わった札は飛ばす | 締め切りのターン | — | 最低価格落札、同じ札のくじ | |
| 0 になる（値段が安すぎる、FX-71） | 上限の決まった割合より安い札は入れられない | 札のとき | — | 最低制限価格 | `trade.tender.floor` |
| 一部だけ（一部だけ届いた、FX-72） | 罰金は届かなかった量のうち、わけのある国の分だけ。第三国の封鎖の分は取らない | 毎ターン | — | 一部の納入の遅れの違約金 | `trade.tender.penalty_rate` |
| 持ち主・相手がいない（入札、FX-71・FX-72） | 休止中の国の札は落とすときに飛ばし、休止中の国からは罰金を取らない。落とした後の契約は続く（PL-56）。島が消えたら入札は流れ、契約は終わり、その国の未払いとその国への未払いを消す | 締め切りのターン | — | | |
| 時間がたつ（入札、FX-71・FX-72） | 入札は締め切りで落とすか流れる。契約は期間で終わる。未払いの罰金は払い終わるまで残り、その間は入札に加われない | 締め切り〜払い終わるまで | 未払いを払う | 指名停止 | `trade.tender.max_open_turns` |
| 足りない（災害で島の食料が止まる、FX-73） | 1ターン目は施設の在庫と国の穀物の備蓄の放出で食べる（遅らせる役）。飢えた家計が出て食料が売り切れたら、次のターンから海外の商人が備蓄で足りない分の穀物を割高で売りに来る（ずらす役: 輸入）。島の値段が上がり、作り手の参入の合図も出る | 商人は飢えた家計が出た次のターン（近い海の船で数週間）。施設が戻るまで毎ターン | 施設が戻り、商人の穀物が売れなくなるか島の売り手に売れ残りが出れば、次のターンから来ない | 1993 年の日本の米の緊急輸入。2015 年のバヌアツのサイクロンで作物が大きくやられ、外からの食料で食いつないだ | `food_reserve.good`, `foreign_merchant.multiplier` |
| 0 になる（買うお金がない、FX-73） | お金がなくて出せなかった買いは買えなかった量に入らないので、お金のない家計の飢えでは商人は来ない。来ていても預金のない家計は買えず飢える。失業手当と家族の支え合い（タブ 4・6）が埋める。売れ残りは商人が持ち帰る | 毎ターン | 失業手当・仕事に戻る | 1943 年のベンガルでは、食べ物はあっても値上がりで買えない人が飢えた |  |
| 一部だけ（島の食料の一部だけが止まる、FX-73） | 足りない分だけ来る。少しの不足で飢えた家計（PO-58）が出なければ来ない。ほかの売り手に売れ残りがあれば（足りないのが値段やお金のせいなら）来ない | 毎ターン | ほかの売り手が足りれば来ない |  |  |
| 持ち主・相手がいない（貿易圏がない島、FX-73） | 商社は輸入できないが、海外の商人は来る（`foreign_merchant.turns` の後も）。国の穀物の備蓄は島に売り手がいないと積めない（タブ 6 FS-25） | 次のターン | 施設が戻る・圏に入る | 小さな島国が災害のときに外の商船と援助に頼る |  |
| 時間がたつ（食料の施設を建てない島、FX-73） | 食料の施設が足りず、お金のある買いが毎ターン売り切れる島には商人が来続け、代金が島の外へ出続ける。商人の値段は島で作る原価より高いので、農場・漁港の参入の合図は残る | 届かない間ずっと | 島で食料を作る・圏に入って安く輸入する | 食料を輸入に頼る島国（輸入の代金は外貨の稼ぎで払う） | `foreign_merchant.multiplier` |
| 足りない（船が足りない、FX-74） | 運賃は船の傷みまで回収する全部の費用で止まる（割増は付けない）。載らない荷は圏のほかの国の空いた船を借りる。半分のターンで載らなければ船を買うか造船所に前注文する | 船が届くまで | 船が届けば u と運賃が下がる | 船が足りない時期の運賃の高騰 | `trade.cost_turns` |
| 余る（船が余る、FX-74） | 運賃は運航費の（1 ＋ `trade.cost_markup`）倍まで下がる。帳簿は傷みの分の赤字、現金は黒字。使っていない船は寿命で替えない | 寿命まで | 荷が増えるか、ほかの国が借りる | 船余りの運賃の底と係船 | `trade.cost_markup` |
| 0 になる（船か荷がない、FX-74） | 船がなければ運賃は見積もり（運航費の 1.1 倍）で、延べ隻数 0 なら資本費は 0（0 で割らない）。荷がなければ運賃は運航費の 1.1 倍、船員は減る | — | 船を買う・借りる、荷が出る | — | |
| 時間がたつ（解体と戦争、FX-74） | 寿命で解体した船は設備の額から除き、運賃は跳ねない。沈んだ船の値段は資本費に入り、`trade.cost_turns` ターン運賃が上がる | `trade.cost_turns` | 記録から抜ける | 戦時の運賃の上がり | `trade.cost_turns` |

## 前提と依存

### この仕組みが前提にしていること

- 島の市場の前のターンの値段・買えなかった量・売れ残り（タブ 3）。
- 独立採算の施設の帳簿・運転資金・倒産（タブ 5）、国庫・国の倉庫・産業政策の率（タブ 6）。
- 中央銀行・政策金利・独立・国債の入札と売買の市場（タブ 7）。
- 議会と経済体制・公定価格（タブ 10）、世界マップの区画（タブ 1）。

### この仕組みの結果を前提にしている仕組み

- 島の市場の売り手と買い手（商社の荷）と、品切れの財の値段のせり上げ（タブ 3）。
- 石炭の出ない島の産業と、海外の商人のいる間の資材（タブ 5）。
- 関税の収入と輸出補助（タブ 6）、外国が持つ国債と市中銀行の外国の資産（タブ 7）。
- 国をまたぐ移民の送金と預金の持ち出し（タブ 2）。
- かみ合い: 為替 × 中央銀行の受け身の注文 × 融通（赤字の国の通貨が下がる速さ）。商社の輸入 × 島の値段の合図 × 品切れのせり上げ（値段が互いを追いかけて上がらないように前のターンに売りがあった財だけ）。海運業の人手 × 食料の輸入（人手が 0 になった島が食料を輸入できず人口が尽きた。タブ 14）。

## 見直しの記録

| 日付 | 見つけた場面 | 設計に足したこと |
| --- | --- | --- |
| 2026-10-14 | 為替の値幅が設計の案のままだと、1島に商社が1つで売りと買いがそろわないうちに年に倍ほど振れた | 値幅を財の市場より狭くし（FX-28）、中央銀行の受け身の注文を足した（FX-30） |
| 2026-10-15 | 誰も作っていない自動車で、島の値段と圏の買いの指値が互いを追いかけて上がり続けた | 輸入が引き合う値段の合図は前のターンに圏に売りがあった財だけ（FX-21） |
| 2026-10-15 | 決済通貨を発行した国が赤字の国に通貨を作って売り続け、外貨準備が年の GDP の 6〜12 倍まで増え続けた | 受け身の買いの上限（FX-34）と中央銀行どうしの融通（FX-35・FX-36） |
| 2026-10-15 | 外貨建ての契約が厚みを超えると6割しか届かなかった（試し遊びのターン 200） | 厚みに契約の代金を入れ、政府が先に買う（FX-30・FX-31） |
| 2026-10-18 | 設計書の整理で書き直した。境目の表は本文の分だけ埋めた | 3-1〜3-3 の「詰めたこと」を今の決まりとして書き直し、為替の値幅・港と船と商社の大きさは設定の名前で書いた |
| 2026-10-25 | 建国の直後に港と商社が置かれない島があった。置くのが次の更新だったことと、倒産した商社が残って開き直しを塞いでいたことが原因（試し遊びの指摘） | サーバーが島を作る時点で置く・止まった商社は数えない・民営が出資できなければ国営で開く（FX-46・FX-47） |
| 2026-10-25 | 貿易圏に入っていない島の商社が、取引量 0 のまま定義の人数の 1 割（5 人）の賃金を払い続け、営業利益が毎月負だった（8001 の島1〜3。試し遊びの指摘） | 雇う人数の下限を 1 割から `trade.staff_floor`（2%、少なくとも 1 人）に下げた（FX-48）。計画経済の国営の商社の赤字は仕様どおりで後回し（W-158） |
| 2026-10-26 | 市場経済の国が建国直後から不況になる（W-186）。商人への払いが GDP の 6% 前後で、払ったお金は島の外で消え、商人は買わないので島で余った物の値段が下がり続けた（回4 の測り、6 島 × 種 1〜3、命令なし） | 商人が同じ品目を安い値段で買う形（FX-49）と封鎖（FX-50）。去る形は本人のカードで残した（W-195） |
| 2026-11-01 | 計画経済の島の国営の商社が、余りを圏の値段で安く輸出した損と利子を運転資金で借り続け、銀行が中央銀行から借り続けた（価格の決まり方の直しの第 1 弾の測りで bank_rescue 0→19） | 価格差を政府が貿易の項目から補給金で埋めるようにした（FX-52、W-158） |
| 2026-11-11 | 世界で衣料が 2 倍ほど余っているのに、工場のない島で衣料の値段が初めの 4 倍を超えたまま何十ターンも続いた（W-269）。商社の外貨が「前の輸入額の 1.5 倍か手元の 5%」で頭打ちになり、輸入の見込みの約 3% しか外貨を持てず、運転資金の見込みも前の輸入額で決まっていた。新しい商社も扱った重さでしか開かなかった | 外貨は輸入の見込みまで、足りないお金は荷を担保に運転資金で借りる（FX-61・BK-51）。取り逃した儲けでも商社が開く（FX-62）。見直し役が挙げた、賃金まで外貨に換える・担保を島の高い値段で見る輪・外貨を引かずに借りる、などを決まりに入れた |
| 2026-11-12 | 商社が借りた船の運賃を数えずに輸入し、島の値段の 2〜3 倍の帳簿の値で荷を抱えて売らず、売れ残りを品不足と読んで積み増した。衣料は運ぶ途中を含めて 1 ターン分しか持たず、輸入の原価の 3〜8 倍のまま続いた（HAL の調べ 6 本、/mnt/project-files/trader-ask-20261111/design.md） | FX-63〜FX-67。見直し役 2 回の指摘（転売の行ったり来たり・アウトレット・封鎖・圏の気配・往復で着く・注文の膨らみ・割り振りの穴など）を反映 |
| 2026-11-12 | 無期限と条件の変更の設計を見直し役が読み、受けた変更を効かせる時期（予算と国内の買いが1ターンずれる・満期のターンに消える）、解約の取り消しで古い申し込みが相手の解約を消せること、同じターンの受けとやめるの順番、休止中の国の契約も履行が続くこと（PL-56）、海の上の荷の行き先、を挙げた | 受けたターンの終わりの満期の前に効かせる・解約の取り消しは作らない・受ける命令を先に処理し両方が受けたら両方消す・休止は PL-56 どおり・命令を処理したときに海の上の荷も書き換える（FX-68〜65） |
| 2026-11-12 | 入札の設計を見直し役が読み、罰金を同じターンに払わせると不足した買い手は必ず未払いになること、売り手の外貨の用意の道がないこと、不足のわけを最小の上限1つで決めると当てる国がずれること、自分で出した禁輸・宣戦で罰金を逃れられること、港のない国の入札、やめる罰金の額に上限がないこと、同じターンの両方のやめる・落とす処理の順番（FX-01）、休止中の国と消えた島の未払い、を挙げた | 罰金は次のターンに払う・払う国の通貨で換えて払う・上限の順に分ける・自分の禁輸と宣戦は自分のわけ・港が要る・やめる罰金はやめるまでのターン数分・取り下げを先に全島の後で落とす・休止中は取らない（FX-71・FX-72） |
| 2026-11-14 | 50 島が 1 島の通貨で決済する圏で、発行国が作って貸す上限（発行国 1 島の年の GDP の 1 割）を 30 ターンで使い切り、赤字の島の為替の板に売り手がいなくなって衣料・綿花などの輸入が止まった。発行国が計画経済の場面ほど強く、衣料の値段の外れが発行国の体制で 10 倍違った（W-269 の残り） | 発行国の上限を、その通貨を使う加盟国の年の GDP の合計で数える（FX-81）。引き締めは借り手ごとの枠（FX-36）が受け持つ |
| 2026-11-15 | FX-81 の後の plan 種1 500T で、300T までに 29 島が借り手の枠に届き、新しく借りるのも返すのも止まったあと、払えない利子が借りに足され続け（50T あたり 36 億）、借りが枠の合計の 8 倍（自国通貨の値）まで膨らんだ | 払えない利子を足すのは枠の残りまでにし、残りは免除して記録する（FX-82。仮。本当の扱いは根 1 の設計で） |

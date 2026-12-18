# 5 施設と企業

物を作る施設の形と、施設のお金の持ち方、民営工場の参入・撤退・倒産、国有化と民営化、補助金、工業団地、産出の式と経験・集積を扱います。回6 の設備の傷みと回7 の企業の仕組みもここに書きます。値段と作り方の替え方はタブ 3、雇用と賃金はタブ 4、税と予算と産業政策はタブ 6、融資の審査と銀行はタブ 7、工事の進め方とインフラ・教育の係数はタブ 8、商社と海運業と造船はタブ 9、暴動と経済体制の変更はタブ 10 を見ます。

## コードの場所と試験

- 施設の形と産出: `hakoniwa_core/facilities.py`（`outputs_of`・`productivity_of`・`labor_ratio`）、`hakoniwa_core/modules/production/`（式 `output_rate`）、`hakoniwa_core/economy/productivity.py`
- 経験と集積・称号: `hakoniwa_core/economy/experience.py`、`hakoniwa_core/modules/experience/`（段 `rankings`）
- 会計と決算: `hakoniwa_core/modules/accounts/`（段 `accounts`、命令 `set_accounting`）、`hakoniwa_core/economy/books.py`
- 参入・撤退・国有化・補助金: `hakoniwa_core/modules/firms/`（段 `entry_exit`、`entry_return`・`nationalize`・`privatize`・`set_subsidy`・`set_zone`）
- 倒産と差し押さえ: `hakoniwa_core/modules/failures/`（`bankrupt`・`close_foreclosure`）。施設の定義: `packs/base/data/facilities.yaml`
- 名前: `hakoniwa_core/naming.py`（`ensure_names`・`name_firm`）、材料 `packs/base/data/naming.yaml`、試験 tests/core/test_company_names.py
- 試験: tests/core/test_finance.py、tests/core/test_shocks.py、tests/core/test_playtest_fixes.py

## つながり

- 前提にしていること: 値段と売れ行き（タブ 3）、人手と賃金（タブ 4）、融資と金利（タブ 7）、予算と国庫（タブ 6）、インフラ・教育・自然条件（タブ 2・8）。
- 前提にされていること: 雇用と失業（タブ 4）、物の供給と値段（タブ 3）、銀行の貸し倒れ（タブ 7）、国庫への納付（タブ 6）、計画経済と輸出入（タブ 9・10）、統計と関門（タブ 11・12）。
- 詳しくは下の「前提と依存」。

## 決まりの一覧

| 番号 | 決まり（一行） | 状態 | 設定の名前 | 試験 |
| --- | --- | --- | --- | --- |
| FM-01 | 施設の種類・建てる場所・働き手・作り方（レシピ）・産業の分類は定義データ（`packs/base/data/facilities.yaml`）に持つ。町の住宅・役所・学校・銀行・運送業・港・海運業・商社・サービスも施設として定義する | 決定 |  | （未確認） |
| FM-02 | プレイヤーは命令で施設を建て、取り壊す。工事は工期の間に資材と作業員で進め（タブ 8。切り替え `contractor.sites` が入なら人手はまず土木業者に頼む。IN-39〜IN-42）、取り壊すと在庫は国の倉庫に戻り、送電線も外れる | 決定 |  | tests/core/test_rules.py::test_build_order_checks, ::test_demolish_returns_stock_and_removes_power_line |
| FM-03 | 稼働率は人手・投入財・電力の充足率の一番低いものと操業目標で決まる。産出は基本の産出量×稼働率×生産性で、生産性はインフラ・教育・汚染・自然条件・経験・集積の係数の積。どれが効くかはレシピの `factors` で決める | 決定 | `infrastructure.factor`, `infrastructure.pollution_floor` | tests/core/test_infrastructure.py::test_infrastructure_and_education_change_productivity |
| FM-04 | 施設の会計は、民営（独立採算）・国営の独立採算・国営の国庫直轄の3つ。国営の形は建てるときに経済体制の既定（regimes.yaml の `state_accounting`）で決まり、命令で変えられる | 決定 |  | （未確認） |
| FM-05 | （FM-36 に置き換え）施設1つがお金の主体1つで、民営の持ち主は資本家階級1つ（企業という単位がない） | 置き換え（回7） |  | （未確認） |
| FM-06 | 独立採算の施設は自分の預金と借入を持ち、税引き後の利益の決めた割合を配当（民営）か国庫への納付（国営）に回す。手元の資金が決めたターン数分の支払いを超えた分も回す（運転資金の借入の残りは超えた分から除く。2026-11-01）。赤字のターンは配当せず、赤字は決めたターン数まで繰り越す | 決定 | `firms.payout`, `firms.cash_turns`, `firms.loss_carry_turns` | tests/core/test_rules.py::test_no_dividend_in_a_loss_turn |
| FM-07 | 国庫直轄の施設は口座を持たず、売上は国庫へ、費用は国庫から予算の範囲で払う。倒産しない。国庫が足りなければ仕入れが削られて止まる。投入財は損をしても現在価格では買うが、買い上がりは変動費の利益が0になる値段までとし、通常の指値に値幅分を先取りしない。全力で動き、在庫が目安を超えたら下げる | 決定 |  | tests/core/test_shocks.py::test_planned_economy_never_bankrupts_or_stops |
| FM-08 | 国営の独立採算の施設は民営と同じく操業目標を決めるが、自分で閉鎖せず倒産しない（返済が足りなければ政府が出資して埋める）。決めたターン数続けて赤字なら、補助金・縮小・閉鎖を選ぶようプレイヤーに知らせる | 決定 | `firms.loss_notice_turns` | （未確認） |
| FM-09 | 計画経済の島では倒産を起こさず、返済が遅れた国営施設には国営銀行が借り換えで穴を埋める | 決定 |  | tests/core/test_shocks.py::test_planned_economy_never_bankrupts_or_stops |
| FM-10 | 設備を持たない施設（店・港・銀行・商社・運送業・海運業など）は、実際に払った建設費を決めたターン数で減価償却し、損益の費用に入れる。設備を持つ施設は FM-11 | 作り直した（回6） | `firms.depreciation_turns` | tests/core/test_balance_round6.py::test_depreciation_is_the_worn_share_of_the_book_value |
| FM-11 | 施設は建てたときの資材を設備として持ち、毎ターン傷み、傷んだ分だけ作れる量が減る。持ち主は、この先稼ぐ額と直す費用を比べて直すかを決め、稼げない施設は傷むに任せて閉じる。直す資材の指値は工事の資材と同じ（高ければ待つ）だが、海外の商人しか売っていない資材と、施設が自分で作っている資材（木材所の木材。2026-12-03）は値幅の上端まで払う（民営は直す採算が合うときだけ）。帳簿の減価償却は実際に傷んだ値打ちに置き換える | 決定 | `equipment.wear`, `equipment.default_wear`, `equipment.scrap` | tests/core/test_balance_round6.py::test_equipment_wears_by_the_yearly_rates, ::test_worn_equipment_caps_hiring_inputs_and_output, ::test_repairs_pay_up_for_a_material_the_facility_makes, ::test_private_owner_repairs_only_when_it_pays, ::test_repairs_stop_at_the_scarcest_material, ::test_repairs_pay_the_import_price_when_only_the_merchant_sells, ::test_scrapped_private_plant_closes, ::test_a_foreclosed_plant_keeps_its_worn_equipment, ::test_depreciation_is_the_worn_share_of_the_book_value |
| FM-12 | 国営の施設は国が予算から直す。予算が足りなければ傷み、作れる量が落ちる。回7 で国営企業の稼ぎから積み立てて直す形へ移れるようにする | 決定 | `equipment.state_priority`, `equipment.notice` | tests/core/test_balance_round6.py::test_state_facilities_are_repaired_from_the_construction_budget |
| FM-13 | 民営工場の参入は参入と撤退の段で決める。見込みの年の利益率（式 `entry_return`）に売れる見込みの割合を掛け、借りるときの金利＋上乗せを上回れば建つ | 決定 | `firms.entry_margin`, `firms.price_turns` | tests/core/test_finance.py::test_entry_fill_follows_shortage_size |
| FM-14 | 参入の合図は、その財が品切れ続き（足りない量が新しい工場の全力の決めた割合以上のターンが、直近の決めたターンのうち決めた数以上）か、値段が原価の決めた倍率を超えていること | 決定 | `firms.entry_gap`, `firms.shortage_turns`, `firms.price_turns`, `firms.cost_ratio` | tests/core/test_finance.py::test_entry_fill_follows_shortage_size |
| FM-15 | 原料のどれかが島で作られていない作り方、工事の資材が島で作られず売りにも出ていない、原料が品切れ続き、原料を作る施設が上限で原料の空きが足りない、のどれかなら建たない | 決定 | `firms.price_turns`, `firms.entry_gap` | tests/core/test_finance.py::test_private_entry_needs_inputs_on_the_island, ::test_entry_waits_while_inputs_are_short, ::test_entry_needs_spare_input_when_its_source_is_capped |
| FM-16 | 民営工場が建つのは空いた工業団地のマスだけ（土地で営む施設 = 農場・漁港・林業場・採石場・鉱山・油井・牧場は、指定のない人の住んでいないマスにも建つ。回6、2026-11-08）。地形と資源が合い、通勤圏の失業者が要る人数に見合うマスのうち、運賃の率が一番低いマスに、1つの島で1ターンに決めた数まで建つ。混合経済の基幹産業と計画経済の島では建たない。工場も、空いた工業団地のマスにも建て増しの場所にも建てられないとき（地形が合わない・人手が足りないのどちらでも）は、指定のない人の住んでいないマスに建つ（造成の費用を足す。FM-61） | 決定 | `firms.entries_per_turn`, `firms.open_land`, `firms.site_work` | tests/core/test_finance.py::test_private_entry_happens_only_where_allowed, tests/core/test_balance_round6.py::test_farms_and_fishing_ports_open_on_land_with_no_use_set, tests/core/test_balance_round6.py::test_land_based_facilities_open_on_land_with_no_use_set |
| FM-17 | 建設費（1割増しと動き出しの支払い分を足す）の決めた割合を資本家階級が出資し、残りを銀行の建設資金で借りる。実績のない会社は出資の割合が多い（FM-55）。借りきれなければ多く出資し、出資しきれなければ建たない | 決定 | `firms.equity_share`, `firms.startup_equity_share`, `firms.operating_turns` | tests/core/test_playtest3_fixes.py::test_private_entry_waits_for_lending |
| FM-18 | 設備投資補助のある参入では、補助を参入のときに補助金の予算から先に出す。差し押さえ中の施設があれば、その買い取り値を建設費として新しく建てる案と比べる | 決定 | `firms.foreclosure_price` | tests/core/test_playtest_fixes.py::test_capital_subsidy_is_paid_at_entry |
| FM-19 | 民営工場と民間銀行が建たないわけ（工業団地がない・働き手がいない・出資が足りない・融資が断られた・儲からない・オフィス街がない）を島に残し、変わったときにログで知らせる | 決定 |  | tests/core/test_playtest_fixes.py::test_entry_block_is_recorded_and_logged_once |
| FM-20 | 撤退: 動かない（売る在庫もない）ターンが決めた数続くか、変動費の利益が決めたターン数続けて決めた幅を超えてマイナスなら閉鎖に入る。人を雇わず仕入れず在庫を売り、施設を居抜きで売りに出す（FM-60）。売れないまま決めたターン数たてば、借入を預金で返し、残りを出資者に返してマスを空ける（工業団地の指定と送電線は残す）。国が引き取った残りの在庫は、売れるまで市場に出す | 決定（2026-11-10 作り直し。FM-60） | `firms.exit_idle_turns`, `firms.exit_loss_turns`, `firms.exit_loss_margin`, `firms.sale_turns` | tests/core/test_finance.py::test_closed_facility_leaves_power_line, tests/core/test_balance_round6.py::test_stock_of_a_closed_plant_goes_back_on_the_market, tests/core/test_receivership.py::test_closing_facility_stays_on_sale_until_sale_turns |
| FM-21 | 倒産: 返済が決めたターン数続けて遅れると倒産し、いちばん多く貸していた銀行が差し押さえる。施設は止めず、銀行が管財人として動かしながら売りに出す（FM-59）。買うのは参入する民間か国有化する政府で、管財人が動かしても採算が合わず売れもしなければ取り壊す | 決定（2026-11-10 作り直し。FM-59） | `loans.arrears_limit`, `firms.foreclosure_price` | tests/core/test_finance.py::test_arrears_bankrupt_private_facility |
| FM-22 | 倒産と撤退の後、設備と在庫を売った代金は、未払い賃金 → 未払いの税 → 貸し手（貸した額の割合で）の順に分け、余れば持ち主に返す。撤退した施設の残りの在庫は国が市場の値段で引き取る | 決定 |  | tests/core/test_balance_round3.py::test_foreclosure_money_goes_to_wages_then_taxes_then_lenders_by_share, ::test_leftover_stock_is_bought_by_the_state_at_market_price, ::test_bankruptcy_pays_unpaid_wages_before_the_lenders |
| FM-23 | 民営の工事が決めたターン数進まなければ工事をやめる。建設資金は預金で返し、返しきれない分は貸し倒れ、買ってあった資材は国の倉庫に入る | 決定 | `firms.abandon_turns` | tests/core/test_finance.py::test_stalled_private_site_is_abandoned |
| FM-24 | 民営の施設はプレイヤーが取り壊せない（国有化すれば取り壊せる） | 決定 |  | （未確認） |
| FM-25 | 国有化（命令）: 民営の施設を純資産（0未満なら0）で政府が買い取り、代金を国庫から資本家階級に払い、借入は引き継ぐ。差し押さえ中の施設は銀行から売り値で買う。今の国庫で払えなければ、命令を出したとき（議会にかける前）に知らせ、実行のときにも見直す | 決定 |  | tests/core/test_finance.py::test_nationalize_then_privatize |
| FM-26 | 民営化（命令）: 国営の施設を純資産で資本家階級に売る。国庫直轄の施設は運転資金を出資して独立採算に移してから売る。資本家階級の預金で払えなければ、命令を出したときに知らせ、実行のときは会計を移す前に断る。計画経済の島と混合経済の基幹産業ではできない | 決定 | `firms.operating_turns` | tests/core/test_finance.py::test_nationalize_then_privatize, ::test_planned_economy_cannot_privatize_or_license_banks |
| FM-27 | 補助金（命令。補助金の予算から払い、足りなければ比例で減らす）は、生産補助（品目か工業団地のマスに売上の割合）・設備投資補助（品目に建設費の割合）・救済補助（施設の赤字を決めたターン数埋める）の3つ。民間は参入の判断で見込む | 決定 | `fiscal.budget.subsidies` | tests/core/test_finance.py::test_subsidy_is_set_and_cleared |
| FM-28 | 命令 `set_zone` で陸のマスを工業団地かオフィス街に指定・解除する（首都と町のマスは指定できず、マスの数に上限がある）。指定したマスには町が建たない。解除しても建っている施設は残る | 決定 |  | tests/core/test_finance.py::test_set_zone_marks_tiles, tests/server/test_finance.py::test_zone_order_runs_and_shows_on_tile |
| FM-29 | 鉱山は鉱業資源ごとの作り方を持ち、島に決めた数まで（工事中も数え、民営も数える。採石場は含まない）。掘る物は替えられない | 決定 |  | tests/core/test_phase3_2.py::test_a_mine_cannot_switch_to_another_deposit |
| FM-30 | 施設の定義に産業の分類 `industry`（農業・鉱業・鉄鋼・非鉄・機械・自動車・繊維・石油・食品・消費財・造船・エネルギー）を持ち、経験・集積・称号・計画経済の重点産業がこれを使う | 決定 |  | （未確認） |
| FM-31 | 経験: 島×産業ごとに施設が出した産出の倍率（稼働率×生産性）を足して数え、係数を累積の対数で上げる（上限あり、組み立て産業は上限が高い）。その年に動かした量が少ない産業は、年の終わりに累積が減る。建国の施設の産業（昔からの産業）は累積 `founding.experience_turns` から始める | 決定 | `founding.experience_turns`, `experience.base_turns`, `experience.slope`, `experience.cap`, `experience.assembly`, `experience.assembly_cap`, `experience.dormant_share`, `experience.decay` | tests/core/test_phase3_3.py::test_experience_factor_follows_the_formula_and_its_caps, ::test_experience_grows_with_output_and_raises_productivity, ::test_an_industry_left_idle_for_a_year_fades, tests/core/test_recession_round1.py::test_founding_industries_start_with_experience_and_cheaper_prices |
| FM-32 | 集積: 工場（分類が industry の施設）だけに、半径の中の同じ産業のほかの施設1つごとに生産性を上げる（上限あり）。汚染も重なる | 決定 | `experience.cluster_radius`, `experience.cluster_step`, `experience.cluster_cap`, `experience.cluster_categories` | tests/core/test_phase3_3.py::test_cluster_counts_same_industry_factories_nearby |
| FM-33 | 各産業の累積が世界1位の国に「鋼都」（鉄鋼）などの称号を付け、統計の画面に得意産業と世界の順位を出す（他国からも見える） | 決定 |  | （未確認） |
| FM-34 | 暴動で止まるのは都市のマスの近くの施設で、農林水産業（農場・漁港・牧場・製材所）は止まらない（暴動の起き方はタブ 10） | 決定 |  | tests/core/test_phase3_4.py::test_riot_halts_urban_facilities_and_police_hold_it_down |
| FM-35 | 商業・サービス業（島に1つの店）は倒産と撤退をせず、持ち主は経済体制の既定（細部はタブ 4 LB-29） | 置き換え（回7。FM-37・FM-38） | `services.facility` | tests/core/test_balance_round4.py::test_every_money_island_has_one_services_firm_owned_by_regime |
| FM-36 | 施設の束としての企業を主体にする。企業は預金・借入・株主を持ち、産業をまたいで何でも持てる（財閥も許す）。投資・閉鎖を企業が選ぶ。国の工場は国営企業の下にまとめ、国有化と民営化は企業ごとでも工場ごとでもできる | 決定 | `firms.payout`, `firms.idle_cash_years`, `firms.firm_cash_turns`, `firms.restructure_turns` | tests/core/test_balance_round7.py::test_firm_sweeps_extra_cash_and_supports_short_plant, ::test_nationalize_and_privatize_whole_firm |
| FM-37 | 店を企業の施設として作り直す。賃金で人を取り合い、電力・食料・消費財を少し使い、建設費と減価償却があり、民営は採算で参入・撤退・倒産する。小さな店は町の中、大きな店は指定した商業地のマスに建つ（タブ 4 LB-34） | 決定 | `settlements.*.shops` | tests/core/test_balance_round7.py::test_shop_goes_into_town_slots_only, ::test_department_store_needs_commercial_zone |
| FM-38 | 家計は電気と町の資材を除く品物を店を通して買う。品物の量に見合う小売り（品物ごとに量 × 島の初めの値段から数える。2026-11-12、W-261）を商店と百貨店から買い、店の売れる上限は届くお客の割合まで。買いきれない分は小さな店と屋台から割高に買う | 決定 | `retail.value_per_unit`, `retail.direct_premium`, `retail.persons_per_car` | tests/core/test_balance_round7.py::test_households_buy_retail_from_shops_then_direct, ::test_department_store_reaches_car_owners_island_wide |
| FM-39 | 百貨店の出店の規制は「規制なし・許可制・禁止」。許可制は企業の申請（1件、期限つき）を国が許すまで建たない。町の商店は規制しない | 決定 | `retail.permit_turns` | tests/core/test_balance_round7.py::test_large_store_ban_and_permit |
| FM-40 | 企業の1つの施設が倒産すると、同じ企業の借入のある施設もみな倒産する（クロスデフォルト）。分け方は施設ごと | 置き換え（2026-11-12、FM-65） |  | （FM-65 の試験に置き換え） |
| FM-41 | 作物替えの途中で前の作物の畑の肥料が手元になければ、その畑は肥料なしの作り方で動く。島でただ1つ食べ物を作る施設は作物を替えない。畑が育つ間は撤退の動かない月に数えない | 決定 |  | tests/core/test_balance_round7.py::test_fields_without_fertilizer_fall_back_instead_of_stopping_the_farm, ::test_only_grain_farm_does_not_switch_crops |
| FM-42 | 民営の企業の施設が返済か未払いの賃金・税に足りないとき、企業の預金で足りない分は、同じ企業のほかの施設の手元のうち次の支払いの `firms.pool_floor_turns` ターン分と返済の見込みを超えた分から回す（資金の一本化）。運転資金と設備の直しには回さない。`firms.restructure_turns` ターン続けて回してもらった施設は閉める | 決定（回7 後半） | `firms.pool_floor_turns`, `firms.restructure_turns` | tests/core/test_balance_round7b.py::test_short_plant_draws_on_sibling_cash_when_the_firm_has_none, ::test_plant_supported_by_siblings_too_long_is_closed |
| FM-43 | 自動車は部品工場（鋼鉄・アルミ・化学品・衣料・機械・電力 → 自動車部品）と組み立て工場（部品・車体の鋼鉄・塗料・電力 → 自動車）に分け、2つを足した材料は回6 の自動車工場と同じ。部品工場は組み立てより人が多い。経験は2つで自動車1台分（`experience_share`） | 決定（回7 後半。W-76） |  | tests/core/test_balance_round7b.py::test_parts_plant_and_assembly_share_the_experience_of_one_car, tests/core/test_balance_round6.py::test_automobile_needs_the_parts_of_a_real_car |
| FM-44 | 組の参入: 原料が島で作られていなくても、島にある原料で作れる民営の施設があれば、その施設を先に建てる（建っている途中の施設の作る物は、使う工場の参入で作られている物に数える）。原料が品切れ続きで参入できない工場も、採算に合えば品切れの原料を作る施設を候補にする（売れる見込みは足りない量と新しい工場の使う量の和 ÷ 原料の工場の全力。2026-11-02）。新しい施設の出資は、同じ種類の施設を持つ企業と新しい企業を起こす資本家階級のうち出資に使える預金の多い方、どちらも出せなければ売り先 → 原料 → ほかの企業の順（系列・垂直統合・財閥。2026-11-02） | 決定（回7 後半、2026-11-02） |  | tests/core/test_balance_round7b.py::test_maker_of_a_missing_input_is_found_for_a_bundle_entry, ::test_maker_of_a_short_input_joins_the_entry, ::test_assembler_invests_in_its_parts_supplier_first, ::test_capitalists_found_a_new_firm_outside_the_firms_trades |
| FM-45 | 水力発電所の出力は、集水域（半径 4 マス。水力発電所の定義 `facilities.yaml` の `water`）に降る水で決まる。マスごとの流れ込む水は地形ごとの重み（山 1・森 0.25・平地 0.03）に気候帯の雨の多さと年ごとの雨の係数を掛けた量で、重なるマスは近くの水力発電所（工事中も数える。閉鎖中と差し押さえ中は数えない）で等分する。全力に要る水（`water.full`）に対する割合を生産性に掛け（係数 `water`）、割合が `water.min` に満たない場所には建てられない（天気は数えず、平年の雨で見る）。雨の係数は 12 月に島ごとに引き直す（`climate.rain`）。水が足りない年はログに書く。標準の計画は `WATER_MIN` に満たない場所に建てない | 決定（W-148） | `climate.rain.sigma`, `climate.rain.min`, `climate.rain.max` | tests/core/test_hydro.py::test_a_mountain_mass_gives_full_power_and_a_lone_hill_does_not, ::test_nearby_plants_share_the_water_and_far_ones_do_not, ::test_a_second_plant_cannot_be_built_on_what_is_left, ::test_productivity_follows_the_water, ::test_climate_and_the_year_change_the_output, ::test_the_rain_of_the_next_year_is_drawn_in_december_and_drought_is_reported, ::test_the_standard_plan_counts_only_the_water_it_will_get |
| FM-46 | 施設と企業の自動の名前は、生まれたときに一度だけ決めて残す（民営の企業は創業者の姓か生まれた地名を頭の名前にし、工場は「頭の名前＋地名＋業種」、土地に根ざす施設は地名＋業種、国営は体制ごとの形）。付け直すのは国有化・民営化・体制の変更・企業の移り替えのときだけで、ターンログに出す。プレイヤーが付けた名前が最優先。名前は計算に使わず、乱数は島の乱数と別に引く | 決定（仮: 創業者と地元の出資の割合） | `naming.founder_share`, `naming.early_years` | tests/core/test_company_names.py::test_names_are_stored_at_birth_and_firms_get_a_brand, tests/core/test_company_names.py::test_state_facilities_are_renamed_when_the_regime_changes, tests/core/test_company_names.py::test_naming_does_not_change_the_economy |
| FM-47 | 施設の規模（段6 A3、W-85）: 同じ施設の建っているマスに同じ施設を建てる命令は、建て増しの工事になる。工事はマスを取らず、資材・人手・お金の出どころは新しく建てる工事と同じで、工事の間も元の施設は動く。済むと元の施設の規模が 1 つ上がり、働き手・技術者・投入・産出・設備・汚染・建設費・兵舎の定員・港の容量が規模の倍になる。作り方は元の施設のまま。土地や資源に縛られる施設（農場・鉱山・林業・漁港・住宅など、`facilities.yaml` の `max_size: 1`）と島に1つの施設は建て増せない（農場は同じマスへの建てる命令が段階の工事になる。FM-50）。標準の計画は空いたマスと同じ順で建て増しも選び、民営の会社は空いたマスがないときだけ自分の施設を建て増す（出資は元の施設の持ち主、済むと預金・融資・出資を元の施設へ移す）。国営の施設は民営の会社が建て増さない。工事の間に元の施設がなくなれば、マスが空いていれば新しい施設として建てる。工事の間に元の施設の持ち主が替わった（国有化・民営化・差し押さえ）ときは建て増しをやめ、資材を国の倉庫に戻す。壊れて直している施設には建て増す。直しの資材と人手は規模の分。済んだときに操業目標を割り直すのは売れ行きで目標を上げ直す施設だけで、物を作らない施設と発電所は割り直さない（物を作らない施設は止めた施設を除き目標はいつも全力、雇う人数は予算で決まる）。水力発電所（集水域の水で出力が決まる）と島に決めた数までの施設は建て増せない | 決定 |  | tests/core/test_scale.py::test_build_on_the_same_facility_starts_an_expansion, tests/core/test_scale.py::test_size_multiplies_workers_inputs_outputs_and_equipment, tests/core/test_scale.py::test_land_bound_facilities_cannot_expand, tests/core/test_public_expansion.py::test_only_facilities_that_raise_targets_by_sales_are_rescaled, tests/core/test_public_expansion.py::test_expanded_school_hires_the_whole_size_when_the_budget_allows, tests/core/test_public_expansion.py::test_half_target_left_by_the_old_version_returns_to_full, tests/core/test_public_expansion.py::test_stopped_facility_keeps_its_target |
| FM-48 | 損益の在庫の増減は原価法・低価法で数える: 施設の作る物は「1 単位の原価（変動費と設備の傷み）とそのターンの値段の安い方」、仕入れた物はそのターンの値段。作って売れていない物はもうけにしない。GDP はそのターンの値段で数える。島の「もうけ」の統計には、売上のない公務員の施設（役所・学校など）を入れない | 決定 |  | tests/core/test_recession_round1.py::test_profit_counts_unsold_output_at_cost, tests/core/test_recession_round1.py::test_profit_stat_leaves_out_public_services |
| FM-49 | 設備投資（W-186 の直し 回3）: 民営の独立採算の施設が、直近 `firms.invest_turns` ターンの半分以上で売り逃し（売り切れて買えなかった量を作り手ごとに売れた割合で分けた量）があり、全力の近く（設備の割合×`firms.invest_use`）で動いていたら、売り逃しの平均を「売れると見込む割合」にして参入と同じ採算（entry_return×割合＞参入に要る利益率）で、その場で建て増す（新しい土地は要らない）。工事中・建ってすぐ・規模の上限・同じ財の民営の工事中・設備の直しが先・原料や資材が足りない・通勤圏に人がいないときは建て増さない。銀行の審査は建て増す施設の今の借り入れを足して見る。建ち終わると操業目標を規模の比で割り直す | 決定（回3） | `firms.invest_turns`, `firms.invest_use` | tests/core/test_recession_round3.py::test_a_factory_that_keeps_missing_sales_expands_in_place |
| FM-50 | 農場の段階（W-190）: 農場は規模でなく段階で集約する（max_size 1 のまま）。段階は工場の自動化（MI-43）と同じく作り方の組で持ち、工事が済むとその段階の作り方が使えるようになる。1 機械化: 今の作り方ごとに、働き手を約 3 分の 1・産出を 1 割増し・燃料を毎ターン使う作り方。工事の資材は機械と鋼鉄。2 近代化（灌漑・改良品種）: 肥料ありの機械化の上に、産出を約 1.5 倍・化学品を 2 倍使う作り方。工事の資材は建材。手作業・肥料なしから見て全部で約 2 倍。農場のマスに同じ農場を建てる命令は次の段階の工事になる（工事の間も動き、資材・人手・お金の出どころは建て増しと同じ） | 決定（W-190 の回で作る） | （facilities.yaml の farm の grades） | （作る回で） |
| FM-51 | 農場の機械（W-190）: 機械は段階の設備として施設の設備（FM-11）と別に持ち、傷む（寿命 10〜15 年）。機械の設備の割合が下がった分だけ、その割合の畑が手作業の作り方で動き人手が戻る（農場は止まらない。FM-41 の肥料のない畑と同じ形）。燃料が手元に足りない分も手作業に戻る（雇用の段の初めに手元の割合を決める。燃料を買う量は全部の機械の畑の分のままにして、買えれば機械に戻る）。標準の計画は燃料が島で作られるか国の倉庫にあるときだけ機械化する。近代化した農場は作物替えの候補から肥料なしの作り方を外す | 決定・実装済み（W-190 回3） |  | tests/core/test_farm_grades.py::test_mechanized_fields_without_fuel_work_by_hand_instead_of_stalling, tests/core/test_farm_grades.py::test_autoplan_does_not_mechanize_an_island_without_fuel, tests/core/test_farm_grades.py::test_worn_machines_bring_the_fields_back_to_hand_work, tests/core/test_farm_grades.py::test_worn_machines_do_not_stall_the_farm, tests/core/test_farm_grades.py::test_machines_are_repaired_to_new_not_to_the_operating_target, tests/core/test_farm_grades.py::test_only_recipes_of_the_current_grade_can_be_chosen |
| FM-52 | 民営の農場の集約（W-190）: 作り方を見直す周期（`recipe_turns`）ごとに、次の段階に上げたときの「浮く賃金 ＋ 増える収穫の売上 − 増える燃料・化学品 − 機械の傷み」の建設費に対するもうけ率が、参入に要る利益率（FM-49 と同じ）を超え、銀行の審査が通れば上げる（お金の出どころは FM-49）。銀行がない島では上げない。増える収穫の売上は、市場が引き取れる分だけ見込む（直近の買いたい量の平均 − 動いている施設の全力の産出 − 上げている途中の農場の増える産出 − 今ターン上げると決めた農場の増える産出 を余地とし、余地を超える収穫の売上はもうけに数えない。浮く賃金や燃料は需要によらない。みなが同じ値段を見て一斉に上げ、売れ残りで潰れるのを避ける）。国営の農場は命令と標準の計画で上げ、標準の計画は新しい施設の場所選びに段階の工事を入れず、島に人手の足りない施設が続くときに機械化、機械化したあと食料が足りず新しい農場の平地もないときに近代化する（国勢の `food.ratio` で見る）。要らなくなった働き手は今の解雇の決まりで失業の層へ移る | 決定・実装済み（W-190 回3） | `firms.recipe_turns` | tests/core/test_farm_grades.py::test_private_farm_raises_its_own_grade_when_it_pays, tests/core/test_farm_grades.py::test_private_farm_stays_manual_when_wages_are_low, tests/core/test_farm_grades.py::test_autoplan_mechanizes_state_farms_only_when_hands_are_short, tests/core/test_farm_grades.py::test_autoplan_needs_the_materials_and_one_site_at_a_time, tests/core/test_stage7_fixes.py::test_a_farm_does_not_count_harvest_the_market_cannot_take |
| FM-53 | 肥料ありの作り方の農場は、肥料（化学品）が手元にない割合の畑を、同じ作物の肥料なしの作り方で動かす（段階は同じか、なければ一番近い下の段階。近代化の畑は機械化の肥料なし）。肥料を買う量は全部の畑の分のまま（買えれば肥料ありに戻る）。雇用の段の初めに手元の割合を決める（FM-51 の燃料と同じ形）。前は今の作り方の畑に肥料が届かないと農場ごと止まり、戦争で化学品が入らなくなった島で穀物が消えて飢饉になった | 決定（2026-11-02） |  | tests/core/test_farm_grades.py::test_fields_without_fertilizer_grow_the_plain_crop_instead_of_stalling |
| FM-54 | 企業の立て直しは、企業の施設に閉鎖の途中のものがあるあいだは次を閉めず、島でただ1つの作り手で変動費の利益が出ている施設は閉める候補にしない（閉めても企業の現金収支は良くならず、島からその物が消える）。前は閉まる途中の農場の赤字で、島にただ1つの儲かる漁港まで閉め、島から食べ物が消えて飢饉になった | 決定（2026-11-02） |  | tests/core/test_balance_round7b.py::test_restructuring_waits_while_a_plant_is_closing, ::test_restructuring_keeps_the_only_profitable_maker |
| FM-55 | 創業融資: 実績のない会社（資本家階級が新しく起こす会社と、建国の後にできて決めたターン数たたない会社）は、銀行が建設費の (1 − 出資の割合) までしか貸さず、実績のある会社より多く出資する。建国のときからある会社は実績のある会社とみる | 決定（2026-11-03） | `firms.startup_equity_share`, `firms.track_record_turns`, `firms.equity_share` | tests/core/test_firm_founding_three.py::test_firms_without_a_track_record, ::test_new_firms_put_up_more_equity_than_firms_with_a_track_record |
| FM-56 | 資本家階級の預金で新しい会社の出資に足りなければ、持っている民営の会社の株（会社の預金と施設の純資産）を担保に、掛け目の分まで銀行から借りて足す（BK-49）。同じ種類の施設を持つ会社が預金で出せるならその会社が先、借りても足りなければ系列 → 垂直統合 → 財閥の会社 | 決定（2026-11-03） | `firms.pledge_ratio`, `firms.pledge_turns` | tests/core/test_firm_founding_three.py::test_capitalists_borrow_on_their_shares_to_found_a_firm, ::test_no_pledge_when_the_owners_have_enough |
| FM-57 | 生産補助（売上の率 r）を受ける施設の売り値の下限は、1単位の変動費 ÷ (1 + r)（補助の分だけ安く売れる）。救済補助・設備投資補助は下限に入れない | 決定（2026-11-07） | `fiscal.budget.subsidies` | tests/core/test_phase3_4.py::test_production_subsidy_lowers_seller_floor, ::test_production_subsidy_raises_power_fuel_bid |
| FM-58 | 民営の参入（FM-17・FM-56 の後）と民営化（FM-26）の出資や代金が資本家階級の預金で足りなければ、足りない分を一般の労働者の層の預金から出し、出した額 ÷ 一般の層の1人あたりの預金の人数が、その預金と一緒に資本家階級へ移る（働く人の貯蓄からの起業）。移るのは住民の割合の人数までで、資本家階級の人数の上限（LB-42）は移った人数まで上げる（次の人口の段で、財産と所得で暮らせる人数に数え直す）。新しい施設の出資する者を選ぶ順では、企業も資本家階級も預金と株を担保にした借入で出せないときの最後。資本家階級が0人の島でも、断りの理由は「資本家階級の預金が足りない」を一般の層の預金も合わせて判定する。資本家階級が出資・代金（新しい施設・建て増し・農場の増資・商社・土木業者・銀行の参入、民営化）に使えるのは、暮らしの分（次のターンの市場の段で使う見込みの額と、人数分の1ターンの食べ物の額の多い方に、株を担保にした借入の次のターンの返済を足した額）を残した預金だけで、移ってくる人も1人あたりの預金から自分の1ターンの食べ物の額を残して出す（配当は決算の段より後に入り、次のターンの買い物と担保の借入の返済は今の預金から払うため。命令の前の確かめは暮らしの分を引かずに見て、実行のときに引いて見直す。2026-11-15） | 決定（2026-11-08、暮らしの分は 2026-11-15） | `household.layers.owners.share` | tests/core/test_owners_cap.py::test_founders_bring_their_savings_from_workers, ::test_change_from_planned_starts_owners_from_what_they_own, ::test_owners_keep_next_turns_living_before_investing |
| FM-59 | 管財人（W-18・W-200・W-254 の直し）: 倒産した施設は、差し押さえた銀行が管財人として動かし続ける。働き手と操業目標は倒産の前のまま引き継ぎ、操業目標は民営と同じ決め方。支払いに預金が足りなければ、差し押さえた銀行（貸せなければ島のほかの銀行）が管財人の運転資金を貸す（BK-50。売れたときか取り壊すときに一度に、前からの請求より先に返す）。変動費の利益が出ていない間は貸さず、施設は止まる。設備は直さず、配当もしない。売り値は差し押さえたときの帳簿の設備の値打ちの `firms.foreclosure_price` から始め、`firms.sale_cut_turns` ごとに初めの売り値の `firms.sale_cut` ずつ、その帳簿の値打ちの `firms.sale_floor` まで下げる。取り壊すのは、売れないまま撤退の決まり（FM-20 の動かない・変動費の赤字が続く・設備が傷みきる）に当たったときだけ。閉鎖の途中で返しきれずに倒産した施設は動かさず、売るか取り壊すだけ。銀行の破綻処理では引き継いだ銀行が管財人を引き継ぎ、引き継ぐ銀行がなければ政府が管財人になって運転資金を出資で入れる。2026-12-17（W-338）: 切り替え `firms.receiver_limits.enabled`（既定は切）が入のときは、管財人の期限と清算への移行（FM-78）と、運転資金の歯止め（タブ 7 BK-56）が加わる。2026-12-19（W-339）: 切り替え `firms.receiver_limits.budget`（既定は切。`enabled` が入のときだけ効く）が入のときは、作り方に産出のある施設の運転資金を来月の資金計画の全額で貸すか貸さないか（タブ 7 BK-57）と、賃金か税を払えない管財の清算（FM-79）と、清算に移した月の始末（FM-80）が加わる | 決定（2026-11-10） | `firms.foreclosure_price`, `firms.sale_cut`, `firms.sale_cut_turns`, `firms.sale_floor`, `firms.exit_idle_turns`, `firms.exit_loss_turns` | tests/core/test_receivership.py::test_bankrupt_facility_keeps_working_under_the_receiver, ::test_closing_bankruptcy_stops_the_facility, ::test_sale_price_falls_in_steps_to_the_floor, ::test_stopped_receivership_is_demolished_after_idle_turns |
| FM-60 | 居抜きの売り（W-18・W-200 の直し）: 差し押さえた施設と閉鎖に入った施設は、売りに出ている間、毎ターン参入の段で買い手を探す。買い手は資本家階級（同業の企業を先に。元の企業は買い手にしない）で、民営の参入が許される施設（混合経済の基幹産業でない）だけ。動いている施設は直近の実際の変動費の利益で、止まった施設は新しく建てる参入と同じ見込みの利益 × 売れる見込みの割合で、「年の利益 ÷（売り値 ＋ 傷んだ設備を直す代金 ＋ 在庫の値打ち）」を参入に要る利益率と比べ、超えれば買う。代金は管財人の運転資金を先に返し、残りを倒産の分け方（FM-22）で分ける。閉鎖に入った施設は、代金と預金で借入を返して前の出資を消し、残りを持ち主に返す（返しきれない分は貸し倒れ）。島で1ターンに買えるのは `firms.entries_per_turn` に数える | 決定（2026-11-10） | `firms.entries_per_turn`, `firms.ebitda_turns`, `firms.sale_turns` | tests/core/test_receivership.py::test_receivership_is_resold_to_another_firm, ::test_receivership_waits_for_a_record_before_it_is_valued, ::test_original_firm_is_not_a_buyer, ::test_receivership_repays_its_loan_first_when_sold |
| FM-61 | 工業団地のない国の工場（W-256）: 民営の工場（`firms.open_land` でない施設）は、空いた工業団地のマスにも建て増しの場所（FM-47）にも建てられないとき（地形が合わない・人手が足りないのどちらでも）、指定のない人の住んでいないマスにも建つ。建設費と工期に造成（`firms.site_work` の資材・作業員・ターン数）を足し、場所を選んだ後に、その建設費で参入の見込みの利益率を出し直す。建ったマスは工業団地にはならず、施設を取り壊せば指定のないマスに戻る。オフィス街の施設（商社・銀行）と町の中の店はこれまでどおり。造成の資材は木材だけ（建材工場そのものが建たない国で、建材を造成の資材にすると建たないままになる） | 決定（2026-11-10） | `firms.site_work` | tests/core/test_open_land_factory.py, tests/core/test_balance_round6.py::test_farms_and_fishing_ports_open_on_land_with_no_use_set |
| FM-62 | 食品工場の作り方（2026-11-10、W-249）: 食品工場は穀物の作り方のほかに、魚の作り方（魚と電力 → 食品。魚の重さの約 3 分の 2 が食品になり、栄養の量は加工で増えも減りもしない）を持つ。民営は作り方の見直し（`firms.recipe_turns`）で変動費の利益の大きい方を選び、国営は命令で選ぶ。参入は両方の作り方を候補にする。電子機器で自動化した作り方は穀物の作り方からだけ | 決定（2026-11-10。段4 の実装で作った） | `firms.recipe_turns` | tests/core/test_food_factory_fish.py |
| FM-63 | 火力発電所の燃料の備え（2026-11-11、掲示板 #25 の 45 番）: 動いている火力発電所（次のターンに動くつもりの稼働率が 0 より大きく、閉鎖・差し押さえ・管財人・災害の停止でない）は、次のターンに使う見込みの燃料の `power.fuel_stock_turns` ターン分を在庫の目標にする。注文の量は min(目標 − 手元, 使う分 + 使う分 × `power.fuel_restock`)。使う分（手元で足りない分）は今までどおり出し、買い足しの分は別の注文にして、指値を今の値段まで（公定価格の財は公定価格）・板寄せの順位を一番低く（計画経済は家計の後の層）し、買い負けても上げない。2026-12-04 から（`power.fuel_restock_after_clearing`、既定 入）、買い足しはふだんの板寄せの後の2巡目に、売れ残った燃料から、指値を前のターンの値段とこのターンの約定価格の高いほう（公定価格の財は公定価格）にして買う（国庫直轄の2巡目と同じ板。2巡目の値段で払い、記録する約定価格は1巡目のまま。手元にはこのターンに手に入れた分が入っているので、注文の量は min(目標 − 手元, 使う分 × (1 + `power.fuel_restock`) − このターンに手に入れた量)）。前は前のターンの値段を指値にふだんの板寄せに入れていたので、売り手の指値が前のターンよりわずかでも上がったターンは、同じ売り手が売れ残りを抱えていても1tも買えなかった（公開世界 島 2 T224・T225: 鉱山が 11,644t を売りに出し、製鉄所は 2,710 で買えたが、黒字の民営の発電所の買い足し 2,371t は 0。燃料は1か月分まで減り「割高で買えていません」と出た）。現実: 発電所は構内の貯炭を、その月の市場の値段で売り手の余りから積み増す。買い足しは品不足・需要・買えなかったわけ（`_record_shortages`・指値の記録）に数えず、国の倉庫からの受け取り（MK-38）と備蓄の放出（MK-39）も使う分だけを見る。払うのは手元から次の支払いの `firms.operating_turns` ターン分と返済の見込みを残した額だけで、買い足しのために運転資金を借りない。国庫直轄は、ほかの国営の施設の使う分と MK-38 の後に、月割りの予算の残りで出す。燃料が割高・品切れ・資金不足で買えないターンは在庫を使って動く。もう1つの作り方の燃料は、作り方を戻すまで売らずに持つ。設定の名前は作るときに `game.yaml` の `power` に足す | 決定 | `power.fuel_stock_turns`, `power.fuel_restock`, `power.fuel_restock_after_clearing` | tests/core/test_power_fuel_reserve.py::test_reserve_accumulates_by_a_fifth_and_stops_at_target, ::test_private_restock_buys_leftovers_at_this_turns_price_after_clearing, ::test_restock_after_clearing_does_not_raise_the_price_for_other_buyers, ::test_restock_after_clearing_counts_fuel_already_bought_this_turn, ::test_reserve_at_target_replaces_what_was_burned, ::test_stopped_seized_and_receivership_plants_do_not_restock, ::test_households_receive_fuel_before_reserve_orders, ::test_failed_restock_is_excluded_from_shortages_demand_and_input_estimate, ::test_restock_keeps_operating_payments_and_debt_service_and_never_borrows, ::test_treasury_restock_uses_only_the_remaining_monthly_budget |
| FM-64 | 火力発電所の電力の売り値の下限（MK-24 の1単位の変動費）と撤退の判断の変動費の利益（FM-20）の燃料の分は、在庫の燃料の取得原価の平均（運賃を除く約定の値段の移動平均。運賃は今どおり下限の式で足す）と今の値段の安いほうで見る（棚卸資産の低価法）。在庫が次のターンに使う分に足りなければ、足りない割合は今の値段で見る。燃料の買いの指値（採算の上限）は今までどおり今の値段で見る。帳簿の値打ちは買った代金と国の倉庫から受け取った代金で増え、使った量 × 平均で減り、施設の会計の燃料の費用も使った量 × 平均で数える。建国の燃料は初めの値段、帳簿のない古いセーブは移し替えのときの値段で始め、売却・国有化・民営化のときは在庫の値打ちと同じ今の値段に置き直す（2026-11-11 本人のカード「在庫の買値で見て動かす」） | 決定 |  | tests/core/test_power_fuel_cost.py::test_power_floor_and_exit_profit_use_cheap_inventory_but_bids_use_current_price, ::test_power_plant_sells_with_old_fuel_after_a_price_spike, ::test_power_fuel_accounts_charge_average_cost_and_book_inventory, ::test_power_fuel_founding_and_legacy_upgrade_start_at_the_right_price, ::test_power_fuel_sale_revalues_even_when_receiver_keeps_operating |
| FM-65 | 担保の施設だけの差し押さえ（2026-11-12、W-238。FM-40 を置き換える）: 返済の遅れが `loans.arrears_limit` に届いた施設だけが倒産し、貸し手はその施設（その借入の担保）だけを差し押さえる。同じ企業のほかの施設の借入は期限を早めず、自分の返済が続く限り企業に残る（遅れれば、それぞれの限度で倒れる）。①担保割れの不足（施設の預金と、後で売れた代金で返しきれない分）は企業への担保のない債権として残り、企業は預金から、配当と新しい出資より先に返す。返し終わるまで配当しない。施設のなくなった企業が消えるときに残りは消える。②倒産を出した企業は、そのターンから `firms.track_record_turns` の間は融資の実績がないとみる（FM-55 の新しい会社と同じに出資を多く求められる）。③資金の一本化（FM-42）の返済と未払いの分は、今の値段で変動費の利益が正の施設にだけ回す（FM-54 と同じ見方。採算の合わない施設に兄弟の手元を注ぎ続けない） | 決定（2026-11-12、本人のカード「担保の施設だけにする」） | `loans.arrears_limit`, `firms.track_record_turns` | tests/core/test_balance_round7.py::test_default_of_one_plant_forecloses_only_that_plant, tests/core/test_balance_round7.py::test_deficiency_of_a_seized_plant_is_owed_by_the_firm, tests/core/test_balance_round7.py::test_a_firm_owing_a_deficiency_pays_no_dividend, tests/core/test_balance_round7b.py::test_a_plant_losing_money_at_todays_prices_gets_no_sibling_cash |
| FM-66 | 鉱山の数の上限（2026-11-12、W-241）: 1 つの国が持てる鉱山の数は、`max_per_island`（2）と、島が持つ鉱業資源（鉱脈を含む）のうち鉱山の作り方で掘れるものの数の大きい方（施設の定義の `limit_by_resources`）。`max_per_island` を超える鉱山は、島の鉱山がまだ掘っていない資源を掘るものだけ建てられる（石炭・鉄鉱石・銅の鉱脈の島の 3 つ目は、まだ掘っていない資源の鉱山。石炭の 3 つ目は建たない）。工事中も民営も数え、1 つの鉱山は 1 種類だけ掘る（FM-29 のまま）。油井は原油の 1 種だけなので今のまま。島ごとの上限は画面と JSON API にも出す | 決定 |  | tests/core/test_phase3_2.py::test_mines_are_limited_by_the_mineable_resources_of_the_island, ::test_a_third_mine_must_dig_a_resource_no_mine_digs_yet |
| FM-67 | 店（商店と百貨店）は包装などの消耗品（`optional_inputs`）が手元になくても動き、手に入った分だけ使う。消耗品の品切れでは店の参入を止めない（2026-11-12、W-261。前に作った版の FM-58 を番号を取り直して入れる） | 決定（2026-11-12、本人のカード「推しの全部」） |  | tests/core/test_retail_fix.py::test_optional_packaging_does_not_limit_shop_production, ::test_packaging_shortage_does_not_block_department_store_entry |
| FM-68 | 商店と百貨店の建設費は、働く人1人あたりで製造業より軽くする。商店は製鉄所の4割ほど、百貨店は商店の1.4倍ほど（上場企業の労働装備率の中央値は小売業 1,055 万円、鉄鋼 2,553 万円、食料品 2,117 万円）（2026-11-12、W-261。前に作った版の FM-59 を番号を取り直して入れる） | 決定（2026-11-12、本人のカード「推しの全部」） |  | tests/core/test_retail_fix.py::test_shops_are_lighter_than_factories_per_worker |
| FM-69 | 店の参入（2026-11-12、W-261）: 民営の店の参入は、工場の参入と別に1島1ターン1店まで数える。同じ財の店の工事中・開いたばかりの店を待たず、足りない量（屋台と小さな店から買った量）から工事中と開いて間もない店の全力の分を引いた残りが店1つ分を超えたら建てる。合図は小売りの財だけで見る。ただし資材が足りずに止まった店の工事があれば、次の店は着工しない（2026-11-12 の実装で足した。待たずに建てると資材の足りない島で店の工事が十いくつも積み上がり、300 ターンの関門で飢饉が出た） | 決定（2026-11-12、本人のカード「推しの全部」） | `firms.entries_per_turn`, `firms.price_turns`, `firms.entry_gap`, `firms.shortage_turns` | tests/core/test_retail_posted.py::test_shop_entry_does_not_wait_for_shops_being_built, ::test_shop_entry_is_counted_apart_from_factories |
| FM-70 | 町の店の枠（2026-11-12、W-261）: 町に入る商店の数は、町の段階の数（`settlements.yaml` の `shops`）と、住む人 ÷（660 人 × 国の大きさの倍）の大きい方（660 人は設定ではなく `settlements.yaml` の段階ごとの値に置く。建てる命令の確かめが設定を読めないため） | 決定（2026-11-12、本人のカード「推しの全部」） |  | tests/core/test_retail_posted.py::test_town_shop_slots_grow_with_people_but_villages_get_none, tests/core/test_balance_round7.py::test_shop_goes_into_town_slots_only |
| FM-71 | 段階の作り方で建てる農場（W-257）: 機械化・近代化の作り方を選んで農場を建てる命令は、初めからその段階の農場として建つ。工期と資材は、手作業の農場の工事に、その段階までの段階を上げる工事（FM-50）の工期と資材を足したもの（手作業で建ててから段階を上げるのと同じ。機械を払わずに機械化の作り方で動かさない）。建ち終わると機械は新品の設備になる。この直しの前に建った農場と工事中の農場は、移行で段階を作り方にそろえ、機械を新品で持つことにする（工事中の農場の資材と工期は手作業のまま）。段階を上げる工事が残っている農場はそろえず、その工事が済むと上がる | 決定 | （facilities.yaml の farm の grades） | tests/core/test_farm_build_grade.py, tests/server/test_migration.py::test_farm_grade_from_recipe_migration |
| FM-72 | 組の参入の値段と採算（W-26 の自動車の値段の外れ）: 原料が島で作られていない工場（自動車工場）でも、島の原料で原料の工場（部品工場）を建てられるなら、組（使う工場と原料の工場）で見込みを出す。組の建設費は使う工場と、原料の工場の建設費 × 要る数（使う量 ÷ 原料の工場の全力の産出を整数に切り上げ）の和、組の中の原料は島の値段でなく原料の工場の変動費（使う量だけ）、設備の傷みは両方。参入が見合う値段（entry_price。売りのない財の値段を上げる先）も組で解き、組で要る利益率を超えれば原料の工場を先に建てる（融資の審査の返済の余裕は組の利益のうち原料の工場の建設費の割合）。続く使う工場は原料の工場の企業が先に出し、資本家階級が出すならその企業に入れる。原料の工場は使う工場が動き出すまで動かないターンと赤字のターンを数えない。期限（原料の工場の工事 ＋ `firms.price_turns` までに使う工場の工事が始まらないか、始まってから使う工場の工事 ＋ `firms.price_turns`）を過ぎれば組を解いていつもの撤退に戻し、その島では `firms.track_record_turns` の間、同じ組を組まない | 決定（2026-11-15） |  | tests/core/test_group_entry.py |
| FM-74 | 発電所の働き手（2026-11-14、本人「電力会社としてだもんな」「全部一気にやっていい」）: 火力発電所と水力発電所の働き手は、電力会社 1 社分として数える。発電所の運転員と保守員に、送電線と変電所の見回り・配電・検針と料金の係の分（作る電気に比例し、水力も火力も同じだけ）を足した人数で、技術者が 3〜5 割。水力発電所は遠隔で動かし燃料も灰もないので、発電所の分は見回りと保守の班だけにする。人数は `facilities.yaml` の `workers` に書く。建てる工事の人手は変えない | 決定 |  | tests/core/test_power_staff.py::test_power_plants_are_staffed_as_one_utility, ::test_hydro_needs_fewer_hands_than_thermal_for_the_same_power |
| FM-75 | 工事の資材をその場で作る（2026-11-16、W-289。掲示板 #1058〜#1061・#1115、本人「いいよ」）: 工事の資材のうち、建てる施設の作り方（原料の要らない作り方）が産む物（今は森の伐採場の木材だけ）が島で手に入らない（市場に売りも輸入もなく、国営の工事なら国の倉庫にもない）とき、工事の人手でその場で作って建てる。要る人手は 量 × その作り方の全力の働き手 ÷ 全力の産出 を、建てるマスの生産性（林業場の産出と同じ島の係数。人手の側で 1 度だけ）で割った人・ターンで、工期のターン数で割って 1 ターンの工事の人手に足す（工期は延ばさない）。売りがあれば今までどおり買う（市場があるときに値段で作るか買うかを選ぶのは、値段と生産性の根拠がそろってから別に決める）。森のマスに木の量はなく林業場も森を減らさないので、切っても森は減らない。民営・国営・命令の工事とも着工のときに決め、参入の判断と標準の計画の資材待ちも、その場で作れる資材は手に入るものとして見る | 決定 | | tests/core/test_own_materials.py |
| FM-76 | 製油所の化学品寄りの作り方（2026-12-02、倭国さんの要望 C。掲示板 #25/83・#24/40）: `firms.refinery_cracking` のとき、製油所に作り方 `petrochemical`（原油 10・電力 4 → 燃料 5・化学品 3。産出の合計は標準の作り方と同じ 8、燃料を 1 減らして化学品を 1 増やし、分解の熱と電力で電力は 3 → 4）を足す。民営の製油所は作り方の見直し（変動費の利益。化学品が燃料より電力の増えた分と見直しの幅 `firms.recipe_margin` 以上に高いときだけ替わる）で、国営は命令 `change_recipe` で替えられる。定義を読み込むときに作り方を入れるかを決める（`requires_setting`。切のときは定義に入らず、何も変わらない）。現実では、軽質の留分（ナフサ）を増やすように分解装置を回すと、燃料を減らして石油化学の原料を増やせる。倭国さんの要望 C の残りは入れない: 「電子機器なしでも作れるように」は、自動車の組み立てが電子機器を要るのは現実どおりで、電子機器を使う工場の作り方（自動化）は電子機器がなければ人手の作り方に戻るので、すでに止まらない。「油井の人の調整」は、油井も操業目標（売れ行きの見込み）で動かす人数を決めるので足りる。「燃料の使い道を増やす」は新しい要素なので Steam 版の後（台帳 C の後ろ） | 試し（既定は切。測りの後に入れ替える） | `firms.refinery_cracking` | tests/core/test_refinery_cracking.py |
| FM-77 | 共同出資（2026-12-06、本人のカード「複数の企業で共同出資にする」。ChatGPT の Steam 版 36 か月の試しの No.20・28）: 新しい会社の出資を、1 社でも資本家階級（株を担保に借りても）でも出せないとき、資本家階級が持つ民営の企業の手元の `share`（0.5）の割合までを、つながる業種の順（同じ種類の施設を持つ・売り先・原料・ほか。companies.choose_investor と同じ）・手元の多い順に出し合って足す。会社から資本家階級へ資本を戻し（出資の持ち物はその額まで消す。減資）、資本家階級が新しい会社を起こす。民営の企業はみな資本家階級の持ち物なので、持ち株会社が子会社の余ったお金を集めて新しい事業を起こすのと同じ。合わせても足りなければ出し合わない。建国から 2〜3 年は、資本家階級の預金は暮らしの分で尽き、銀行は大口融資の規制（自己資本 × 0.25）で 1 つの会社に 0.4〜0.6 億しか貸せず、1 社の手元も工場 1 つの出資（中央値 0.75〜1.37 億）に届かず、見込みの黒字の工場が「出資する人のお金が足りない」で建たなかった（命令なし 8 島で 6 か月に 6〜28 回。島の企業の手元の合計は 1.7〜3.7 億） | 決定・既定で入（2026-12-06、測り pool-equity-1206 で線 9 本とも合格） | `firms.pool_equity` | tests/core/test_pool_equity.py |
| FM-78 | 管財人の期限と清算への移行（2026-12-17、W-338。切り替え `firms.receiver_limits.enabled`、既定は切）: 入のとき、差し押さえから `firms.receiver_limits.loan_turns`（24。売り値が帳簿の値打ちの 0.5 倍から下限の 0.1 倍に着くまでのターン数）たった管財人の施設には、管財人の運転資金（BK-50・BK-56）を新しく貸さない。そのとき運転資金（先に償却した元金と未収の利子を入れる。タブ 7 BK-56）が残っているか、次のターンの支払いに預金が足りなければ、動かすのをやめて清算に移る（会社更生の廃止から破産へ。米国の Chapter 11 から Chapter 7 へ）。運転資金を返しきって自分の稼ぎで回せている施設は、期限の後も動かして売りに出し続ける。清算に移った施設（次の雇用の段で全員を解雇する。`firms.receiver_limits.budget` が入のときは清算に移した月のうちに解雇し、海運業はその月に取り壊す。FM-80）と、閉鎖の途中で倒産して動かさない差し押さえの施設は、動かさなくなってから（清算に移ったターン、ほかは撤退の段で初めて見たターンから）`firms.sale_turns` の間は売りに出したまま買い手を探し、売れなければ、売れない在庫を持っていても取り壊す（在庫は国が島の値段で引き取る）。海運業は、清算に移った施設も閉鎖の途中で倒産した施設も、管財人が動かしている間と同じく船団の帳簿で売り値の元を付け直し、取り壊すときは船団を船齢の組のまま国の倉庫へ移す（タブ 9 の海運業の倒れと再参入の②）。ログ `receivership_converted`、統計 `firms.receiver_converted`。切のときは前のまま（期限がなく、取り壊すのは撤退の決まりに当たったときだけ） | 実装済み・既定は切（2026-12-17、本人のカード「載せて直す」。ネオンの見直し #9018・#9019 の直しを入れた。測りの前） | `firms.receiver_limits.enabled`, `firms.receiver_limits.loan_turns`, `firms.sale_turns` | tests/core/test_receiver_limits.py::test_receivership_past_its_term_moves_to_liquidation, ::test_receivership_that_pays_its_own_way_keeps_running_after_its_term, ::test_term_counts_written_down_and_unpaid_claims, ::test_stopped_seizure_with_unsold_stock_is_demolished_only_when_switched_on, ::test_converted_shipping_receivership_leaves_its_fleet_to_the_warehouse, ::test_switch_is_off_by_default |
| FM-79 | 賃金を払えない管財の清算（2026-12-19、W-339。切り替え `firms.receiver_limits.budget`、既定は切。`firms.receiver_limits.enabled` が入のときだけ効く）: 入のとき、作り方に産出のある施設（タブ 7 BK-57 の資金計画が当たる施設）を動かしている管財人が、差し押さえの後の賃金か税を払えずに残し（未払い賃金・未払いの税）、その月に管財人の運転資金を来月の資金計画の全額で借りられなかった（変動費の利益が出ていない、枠に収まらない、貸し手が全部を貸せない。タブ 7 BK-57）月が `firms.receiver_limits.unpaid_turns`（3）か月続けば、動かすのをやめて清算に移る（FM-78 と同じ。清算に移した月の始末は FM-80）。資金計画の全額が預金か借入でそろった月と、払えずに残した賃金も税もない月で数え直す。差し押さえの月は、差し押さえの前の未払いが請求の記録に移っているので数えない。期限（FM-78）を先に見て、期限の内の施設だけ数える（期限に着いた月は FM-78 で清算に移り、同じ月に二度は移さない）。ログは FM-78 と同じ `receivership_converted`、統計は `firms.receiver_converted`（FM-78 と合わせた数）に足し、`firms.receiver_unpaid` にも数える。作り方に産出のない施設（海運業・商社など）は数えない（管財人が前から貸さないので、前のまま）。切のときは前のまま（払えない月が続いても、撤退の決まりか期限に当たるまで動かし続ける） | 実装済み・既定は切（2026-12-19、本人のカード「W-339 を直して測り直す」。ネオンの見直し #9128・#9132・#9133 の直す点を入れた。測りの前） | `firms.receiver_limits.budget`, `firms.receiver_limits.unpaid_turns`, `firms.sale_turns` | tests/core/test_receiver_budget.py::test_receivership_that_cannot_pay_wages_moves_to_liquidation, ::test_unpaid_months_restart_when_the_plan_is_met_or_nothing_is_unpaid, ::test_wages_unpaid_before_the_seizure_are_left_to_the_claims, ::test_nothing_is_lent_unless_the_whole_plan_fits, ::test_term_comes_first_and_is_not_counted_twice, ::test_facilities_without_outputs_keep_the_old_receivership, ::test_budget_is_off_by_default_and_needs_the_limits |
| FM-80 | 清算に移した月の始末（2026-12-19、W-339。切り替え `firms.receiver_limits.budget`、既定は切。`firms.receiver_limits.enabled` が入のときだけ効く）: 入のとき、管財人の施設を清算に移した月（期限 FM-78 でも FM-79 でも。施設の種類によらない）は、その月の銀行の段のうちに次をする。①預金の全部で管財人の運転資金を返す（動かさない施設の余りは預金の全部。タブ 7 BK-56 の①②の順で、枠を超えれば④の償却も）。残すと、次のターンの雇用の段の未払いの支払いと賃金の段の解雇手当が、運転資金より先に預金を使う。②働き手を全員解雇する（割合の上限によらない。閉鎖・取り壊しと同じ LB-43 の扱い）。手当は残った預金から払い、足りない分は未払い賃金にする。差し押さえの後の未払いの賃金と税は請求の記録に移し、売れたとき・取り壊すときに運転資金の後に分ける。次の雇用の段の前に売れたり国有化されたりしても、買い手は前の働き手と手当を背負わない。③海運業（W-308 の再参入 `trade.shipping_reentry` が入）は、止まると居抜きの売りの輪にも国の引き取りにも入らず、後継の会社も置けないので、`firms.sale_turns` を待たずに、その月の参入と撤退の段で取り壊し、船団を組のまま国の倉庫へ移す（後継の会社が倉庫の船を買える）。ログと統計は FM-78 のまま（解雇は `labor.dismissed`、手当は `labor.severance`）。切のときは前のまま（次の雇用の段で全員を解雇し、預金は次の月の余りで返し、海運業も `firms.sale_turns` の後に取り壊す） | 実装済み・既定は切（2026-12-19、本人のカード「W-339 を直して測り直す」。ネオンの見直し #9128・#9132・#9133 の直す点を入れた。測りの前） | `firms.receiver_limits.budget`, `firms.sale_turns`, `trade.shipping_reentry` | tests/core/test_receiver_budget.py::test_liquidation_month_repays_the_receiver_loan_first_and_lets_everyone_go, ::test_term_conversion_without_the_budget_keeps_the_old_month, ::test_converted_shipping_is_wound_up_in_the_same_month, ::test_term_looks_at_the_plan |

### 仮の決まり

- 創業者と地元の出資の割合（`naming.founder_share`、FM-46）: ゲームにまだ創業者・出資者の区別がないので、生まれた民営の企業が姓か地名を名にする割合を決め打ちで引く。何の代わりか: 起業と地元の出資の現実の割合。外す時: 企業に創業者や出資者の区別ができたとき。
- 規模の上限 10（`facilities.DEFAULT_MAX_SIZE`、FM-47）: マス1つ（倍 20 で約 240 km²）に建てられる工場の広さから決めた目安。本来は施設の敷地の広さとマスの空いた土地から決める。外すのは敷地の広さを施設の定義に持たせるとき（W-177）。

（回7 で FM-05 を企業の仕組み FM-36 に置き換えた。）

## 仕組み

### 施設の形

- 施設は定義データの種類ごとに、建てる場所（地形・鉱業資源・海に接するか）、働き手（一般と技術者）、作り方（投入財・電力・産出・効く係数）、産業の分類を持つ。一覧は `packs/base/data/facilities.yaml` を見る。
- プレイヤーは命令で施設を建てる。工事は工期の間に資材と作業員で進む（タブ 8）。取り壊すと在庫は国の倉庫に戻る。民営の施設は国有化しないと取り壊せない。
- 土木業者（`contractor`）は公共事業の工事と維持を請け負う施設。売るのは持ち越せない「工事」で、市場に出さず公共事業との請負で売る。参入・撤退・倒産と国営の会計はほかの施設と同じ（決まりはタブ 8 IN-29〜IN-37）。
- 鉱山は島に決めた数まで（工事中も民営も数える。採石場は含まない）。決めた数は 2 と、島が持つ鉱山で掘れる鉱業資源の数の大きい方（FM-66。2026-11-12、掲示板 #11 の声）。山や海沿いのマスも工業団地にできるので、鉱山・漁港・水力発電所も民間が建てられる。
- 作り方が複数ある施設の替え方、農場の作付けはタブ 3、施設の優先順位と雇い方はタブ 4。
- 工事の資材のうち、建てる施設の作り方が産む物（森の伐採場の木材）が島で手に入らないときは、工事の人手でその場で作って建てる（FM-75。開拓地の最初の小屋は切った木で建てる）。売りがあれば買う。森は減らない（森を減らす仕組みがまだない）。島で木材が作られず輸入もないときに、木材を作る伐採場も木材がなくて建たない行き止まりにならない。

### 産出の式

```latex
Q = Q_0 \times u \times f_{\mathrm{infra}} \times f_{\mathrm{edu}} \times f_{\mathrm{pollution}} \times f_{\mathrm{nature}} \times f_{\mathrm{exp}} \times f_{\mathrm{cluster}}
```

- 稼働率 u は、人手・投入財・電力の充足率の一番低いものと、操業目標の小さい方。止まった理由（材料・電力・働き手・技術者・売れない）を記録する（タブ 11 の産業の鎖の画面）。電力不足は発電が足りなかったとき（発電が全部売れ、値段が上がって買い負けたときを含む）。電力が売れ残っているのに電気料金が採算に合わず買わなかったのは「原料が割高（電力）」、お金が足りずに少なく買ったのは「資金不足（電力）」と、投入財と同じわけにする。標準の計画は、この2つで止まった施設を電力不足と同じく稼働率で見る（同じ施設を建て増さない）。賃金も電力不足と同じ休業手当（04 LB-38）で、わけの表示を分けても経済の動きは変えない。
- 係数を掛けた値を施設の生産性として残し、産出の量、発電所の能力、変動費の利益の見込みに掛ける。どの係数が効くかはレシピの `factors` で決める。
- 水力発電所は山のマスならどこでも燃料なしで全力、という作りが有利すぎたので、立地を水で決める（W-148）。集水域の水は、周りのマスの地形ごとの重み（山が多く、森は少し、平地はほとんど流れ込まない）に、気候帯の雨の多さ（気候帯の定義 `climate.yaml` の `rainfall`。寒帯 0.85・温帯 1・熱帯 1.3）と年ごとの雨の係数を掛けて足す。重なるマスは近くの水力発電所で等分するので、同じ山に何基も建てるほど1基あたりの出力が下がる（温帯の島で試した形では、1基目がほぼ全力、2基目が9割強、3基目が6割ほどで、合計は発電所1.6基分あたりで頭打ち）。雨の係数は 12 月に島ごとの乱数で引き直し（平均 1・ばらつき `climate.rain.sigma`・範囲 `min`〜`max`）、少ない年は出力が下がって、`rain_dry` のログで知らせる。建てる前の確かめ（`reason_dry_site`）は平年の雨で見るので、天気で建てられたり建てられなかったりしない。マスの欄には山のマスに「水力の見込み」、水力発電所に「水の量」を出す。
- 湖への水没、上流の発電所の水を下流が使い回す流れ、月ごとの雨の変動は入れていない（W-154）。
- インフラ・教育・汚染の係数はタブ 8、気候帯と肥沃度（自然条件）はタブ 2、経験と集積は下の節。

### 会計の3つの形

| 形 | お金の持ち方 | 利益の行き先 | 赤字が続いたとき | 生産量 |
| --- | --- | --- | --- | --- |
| 民営（独立採算） | 自分の預金、銀行からの借入、資本家階級の出資 | 法人税の後、決めた割合を配当として資本家階級へ。残りは手元 | 操業を縮め、続けば閉鎖。返済が遅れ続ければ倒産 | 操業目標を自分で決める |
| 国営の独立採算 | 同じ（出資は政府） | 法人税の後、決めた割合を国庫へ納付 | プレイヤーに知らせ、補助金・縮小・閉鎖を選んでもらう。倒産しない | 民営と同じ決め方（自分で閉鎖はしない） |
| 国営の国庫直轄 | 口座を持たない。売上は国庫へ、費用は国庫から | すべて国庫 | 倒産しない。国庫が足りなければ仕入れが削られて止まる | 全力。在庫が目安を超えたら下げる |

- 国営の形は建てるときに経済体制の既定（`regimes.yaml` の `state_accounting`）で決まり、命令で変えられる。計画経済の島では倒産を起こさない。
- 手元の資金が `firms.cash_turns` 分の支払いを超えたら、超えた分も配当・納付に回す。運転資金の借入の残りは超えた分から除く（借りたお金を配当に出さない。2026-11-01。海運業が船を買うために借りた運転資金が、注文をやめたターンに余りとして配当に出て、返済が遅れて倒産した）。建国と出資のときに持たせる手元の資金は `founding.money.operating_turns`・`firms.operating_turns`。
- 操業目標の決め方（売れ行きの見込みと在庫の目安）はタブ 3。運転資金と建設資金の借り方と審査はタブ 7。

- 国庫直轄の投入財は通常は現在価格で買う。品切れで買い負けたときの競り上げは、変動費の利益が0になる値段まで。採算が合わなくても現在価格では買い、通常の買いだけで毎ターン値幅の分を先取りしない。支払いは従来の予算項目から行う。

### 設備の傷みと直し（回6）

- 物を作る施設（作り方に産出物のある、マスを持つ施設。農場・鉱山・工場・発電所・造船所など）は、建てたときの資材（定義の `construction.materials`）を設備として持つ。書いていなければ新品。店・港・銀行・商社・役所・学校・警察・運送業・海運業は、回6 では設備を持たない（海運業の船は寿命で解体する。タブ 9）。
- 傷み（決算の段）: 資材ごとに年 `equipment.wear` の割合（書いていない資材は `equipment.default_wear`）の 12 分の 1 を毎ターン減らす。機械 8%・鋼鉄 3%・建材 2.5%・木材 4%（現実の工業国の目安。機械は年 7〜10%、建物は年 2〜3%）。使っても使わなくても同じ速さ（現実は使うほど傷む）。
- 設備の割合: 資材ごとの「残り ÷ 新品の量」の一番小さいもの。稼働率・雇う人数・原料を買う量・発電の力・計画経済の割当の上限になる（機械が1割傷めば1割作れない。止まった理由は「設備の傷み」）。操業目標そのものは売れ行きで決め、設備の割合では切らない。
- 直す（市場の段）: 直したい割合 L =「操業目標 + `market.target_step`」（全力まで）に足りない資材を、工事の資材と同じ形で買い、買った分をそのまま設備に入れて設備の額に足す（GDP では設備への投資）。一番足りない資材が手に入らなければ、ほかの資材もその割合までしか買わない（設備の割合は一番少ない資材で決まるため）。
  - 国営の施設（国庫直轄も独立採算も）は、国が公共事業費から払い、国の倉庫の資材を先に使う。インフラの維持の後、新しい工事の前（`equipment.state_priority`）。採算は比べない。予算が足りなければ傷み、作れる量が落ちる（計画経済の国で設備が古びていった形）。回7 で国営企業の稼ぎから積み立てる形へ移れるよう、払う側は施設ごとに決める形にしてある。
  - 民営の施設は、直近の平均の値段で、全力の変動費の利益の 12 ターン分が、設備を持ち続ける年の費用（新品の設備が1年に傷む値打ち + 今直す代金 × `market.initial_prices.capital_rate`）以上のときだけ、次のターンの支払いを除いた預金の範囲で直す。下回れば直さずに傷むに任せ、設備の割合が `equipment.scrap` を切ったら閉じる（現実の「投資しないで退く」形）。
  - 指値は工事の資材と同じ（値幅の上端と、ふだんの値段 × 消費者の一番高い段の低いほう）。ただし、その財を売っているのが海外の商人だけなら、値幅の上端まで払う（民営は、その値段でも上の採算が合うときだけ）。商人が去る前の値上げで、ふだんの値段が追いつかずに売り手も買い手もいるのに1年以上直せず、施設が傷んで閉じていた（回6）。
  - 差し押さえ中・閉鎖中の施設は直さない。差し押さえた施設の売却・国有化・民営化では、設備は傷んだまま引き継ぐ（買い手は直す費用を建設費に足して比べる）。
  - 国営の施設の設備の割合が `equipment.notice` を切ったら、ログで知らせる（戻るまで1度）。
- 帳簿: 設備を持つ施設の減価償却は、帳簿の設備の値打ち（設備の額 − 償却済み）× このターンに傷んだ資材の値打ち ÷ 傷む前の設備の値打ち（今の値段で）。設備を持たない施設は今のまま `firms.depreciation_turns` の定額。
- 原価と参入: 初めの値段を解く原価の設備の費用は「建設費 × 利子 / 12 + 設備が1か月に傷む値打ち」。参入の見込みの利益率 R は、年の利益から新品の設備が1年に傷む値打ちを引いて見る。
- 統計: `equipment.wear`（傷んだ値打ち）、`equipment.repair`（直した代金）、`equipment.condition`（施設の平均の割合）。画面の施設の一覧・島の地図の詳しい所・MCP に「設備 85%」。
- 入れない話: 解体した船や閉じた工場から鉄くずを取り戻すこと。使うほど傷む形。

### 民営工場の参入

```latex
R = \frac{12 \times \left(P_{\mathrm{out}} Q - \sum P_{\mathrm{in}} q_{\mathrm{in}} - W L - P_{\mathrm{e}} E + S\right) \times (1 - \tau)}{K}
```

- R は見込みの年の利益率（名前付きの式 `entry_return`）。P は直近 `firms.price_turns` の平均の値段、Q は全力の産出、q_in と E は投入財と電力、W L は賃金の合計、S は生産補助、τ は法人税率、K は建設費（今の資材の値段と賃金で計算し、設備投資補助を引いた額）。
- R に売れる見込みの割合を掛け、「借りるときの金利＋`firms.entry_margin`」（体制の特色があればそちら）と比べる。割合は、値段が合図なら直近の買いたい量÷（今ある施設と新しい工場の全力の産出）、品切れが合図なら足りない量÷新しい工場の全力（どちらも1まで）。売買のない財で値段だけ見て建て、売れずに倒れるのを防ぐ。
- 合図: その財が品切れ続き（`firms.entry_gap` 以上足りないターンが直近 `firms.price_turns` のうち `firms.shortage_turns` 以上）か、値段が原価の `firms.cost_ratio` 倍を超えていること。
- 組の参入（回7 後半。FM-44）: 原料のどれかが島で作られていなくても、その原料を島にある原料だけで作れる民営の施設があれば、先にその施設を参入の候補にします（売れる見込みの割合は、使う工場の割合 × 使う量 ÷ 作る量。作り方が複数あれば原料を多く使う方）。原料が島で作られていても品切れ続きで参入できない工場は、その工場の見込みの利益率 × 売れる見込みの割合が参入に要る利益率を超えれば、品切れの原料を作る施設を候補にします（売れる見込みの割合は「直近の足りない量の平均 ＋ 新しい工場の全力の使う量 × その工場の割合」÷ 原料の工場の全力の産出、1まで。2026-11-02）。原料の工場は自分の品切れの合図（自分の全力の産出の `firms.entry_gap` 倍の不足）しか見ないので、新しい工場には足りないが原料の工場1つ分には届かない品切れで、上流も下流も建ちませんでした（2026-11-02 の調べで、500 ターンの島×ターンの 2 割余りがこの止まり）。現実では、作りたい会社の注文の見込みが原料の会社の増産の決め手になります。新しい工場の工事の資材が島で手に入らなければ候補にしません。原料の工場が建っている途中（国営も）・動き出したばかりの原料と、原料の工場の原料も品切れ続きか空きがない（作り手もこれ以上建てられない）作り方も候補にしません（品切れを上流へ移すだけなので）。原料の工場が建っている途中なら、その原料を使う工場も参入してよい。前は原料が島で作られていないと参入しなかったので、部品工場のない島に自動車工場が建たず、自動車工場のない島に部品工場も建たず、綿の畑のない島の繊維工場も同じでした（鶏と卵。現実では、組み立ての会社が来るときに部品の会社がいっしょに来る）。
- 組の参入の値段と採算（FM-72。2026-11-15）: 上の組の参入でも、原料の工場の採算は単体で、今の原料の値段で見ていました。だれも部品を作っていない島では部品の値段が初めのまま原価を割っているので、部品工場は要る利益率に届かず、売りのない自動車の値段を上げる先（参入が見合う値段）も原料が島にないので出ませんでした。HAL の 6 組・500 ターンでは、民営の自動車工場は 1 か所（建つと値段が初めの 10 倍から 2 倍に下がった）、工場のない島の自動車は国営工場の輸出を待つ間に初めの 97 倍まで上がりました。今は組（使う工場と原料の工場）で見ます。組の建設費は使う工場と、原料の工場の建設費 × 要る数（使う工場の全力の使う量 ÷ 原料の工場の全力の産出を整数に切り上げ）の和です。組の中の原料は原料の工場の変動費（原料・賃金・電気。使う量だけ）で数え、設備の傷みは両方を足します。参入が見合う値段もこの見込みで解くので、売りのない自動車の値段は組が見合う値段まで上がって止まります。組で要る利益率を超えれば、今までどおり原料の工場を先に建てます（銀行の審査の返済の余裕は、組の変動費の利益のうち原料の工場の建設費の割合の分）。続く使う工場の出資は、原料の工場の企業が預金で出せればその企業、出せずに資本家階級が出すならその企業に入れます（増資。現実の系列・垂直統合）。原料の工場は買い手の工場が建つまで売れないので、使う工場が動き出すまで動かないターンと赤字のターンを数えません。期限は、原料の工場の工事 ＋ `firms.price_turns` までに使う工場の工事が始まること、始まってからは使う工場の工事 ＋ `firms.price_turns` です。過ぎれば組を解いていつもの撤退（12 ターン）に戻し、その島では `firms.track_record_turns` の間、同じ組を組みません（建てては閉じるの繰り返しを避ける。現実でも、しくじった計画に銀行と出資者はしばらく慎重になる）。計画経済の島は民営の参入がないので変わりません。
- 建たないとき: 原料のどれかが島で作られておらず、島の原料で作れる施設もない、工事の資材が島で作られず売りにも出ていない、原料が品切れ続き、原料を作る施設を島にこれ以上建てられず原料の空きが足りない。国の倉庫の物は、政府が売りに出さなければ民間は買えない。海外の商人の売る物は、商人が持ってくる量を減らし始める（`foreign_merchant.taper_from`。タブ 9 FX-27）までだけ島で手に入る物に数える（去っていくただ1つの売り手の原料に新しい工場は建てない。2026-11-02）。ほかの施設が替えたばかり・替えると決めた財は選ばない。
- 場所: 空いた工業団地のマスのうち、地形と資源が合い、通勤圏に要る人数に見合う失業者がいて、運賃の率が一番低いマス。人のいない所に建てて雇えずに倒産しないようにする。土地で営む施設（`firms.open_land`: 農場・漁港・林業場・採石場・鉱山・油井・牧場）は、工業団地のほかに、指定のない人の住んでいないマスも候補にする（回6。現実の開墾は国が土地の用途を決めるのを待たない。命令を出さない国では工業団地が埋まると、魚が何倍に値上がりしても漁港が建たず、人が増えて飢饉になっていた。2026-11-08 に林業場・採石場・鉱山・油井・牧場を足した。現実の林業・鉱業・牧畜は森・山・牧草地で営まれ、町の工業地の指定を待たない。公開世界 T66 で、工業団地を指定しない国では民間の林業場・牧場が「空いた工業団地がない」で建たず、木材と肉が作られないままだった。食品工場などの工場は今どおり工業団地だけ。開発を止めるマスには建たない）。1つの島で1ターンに `firms.entries_per_turn` 件まで、R の大きい順に建つ。
- 工業団地のない国の工場（2026-11-10、W-256、FM-61）: 空いた工業団地のマスにも建て増しの場所にも建てられないとき（地形の合うマスがない・通勤圏に人手が足りないのどちらでも）だけ、土地で営む施設でない工場も、指定のない人の住んでいないマスに建つ。順は、工業団地 → 建て増し → 空き地。空き地のときは建設費と工期に造成（`firms.site_work` の資材・作業員・ターン数。整地・道路・引き込みの電線と水道）を足し、場所を選んだ後にその建設費で参入の見込みの利益率を出し直す（足りなければ建たず、わけを残す）。建ったマスは工業団地にはならず、取り壊せば指定のないマスに戻る。前は工業団地を指定しない国で、空き地の直し（#284）の後も建材工場と食品工場が「空いた工業団地がない」で建たず（X870 の quick で島×ターン 5,436 と 1,387）、木材や穀物が増えてもその先が作られなかった。現実でも工業団地の外に工場は建つが、造成と道路は自前で、団地より高くつく。
- 資金: 建設費の1割増しと動き出しの支払い分を合わせ、`firms.equity_share` を出資し、残りを銀行の建設資金で借りる。借りきれなければ多く出資し、出資しきれなければ建たない。金利が高いほど参入が減るのは、この条件から。
- 創業融資（2026-11-03、FM-55）: 実績のない会社は、銀行が貸すのを建設費の (1 − `firms.startup_equity_share`) までにし、残りを出資で用意します。実績のない会社は、資本家階級が新しく起こす会社と、建国の後にできて `firms.track_record_turns` ターンたたない会社（同じ業種の増設でも）です。建国のときからある会社（島を建国したターンの次のターンまでにできた会社）は、建国の前から続く会社とみて実績があるとします。現実の銀行は決算書が2〜3期そろうまで、新しい会社に自己資金と担保を多く求めます。出資が多い分、借りる額と返済が小さく、返済の審査（`loans.coverage`）は通りやすくなります。
- 株を担保にした借入（2026-11-03、FM-56）: 資本家階級の預金で新しい会社の出資に足りなければ、持っている民営の会社の株を担保に銀行から借りて足します（借り方と返し方はタブ 7 BK-49）。株の値打ちは、株の市場がないので非上場の会社と同じく純資産（会社の預金と施設の純資産の和）でつけ、借りられるのはその `firms.pledge_ratio`（掛け目）から今の残高を引いた分までです。現実の起業家が自分の会社の株を担保に次の事業の資金を借りるのと同じ形です。
- 建たない島: 混合経済の基幹産業、計画経済の島。中央省庁・銀行・運送業・町は民間の参入で建たない（銀行の参入はタブ 7）。
- 建たないわけを島に残し、変わったときにログで知らせ、金融の画面に出す。

### 撤退と倒産

- 撤退: 動かない（稼働率 0 で、売る在庫もない）ターンが `firms.exit_idle_turns` 続くか、変動費の利益が `firms.exit_loss_turns` 続けてマイナス（全力の売上の `firms.exit_loss_margin` を超える損）なら閉鎖に入る。人を雇わず仕入れず在庫を売り、施設を居抜きで売りに出す（下の「居抜きの売り」）。売れないまま `firms.sale_turns` たてば、借入を預金で返し、残りを出資者に返してマスを空ける。工業団地の指定と送電線は残す（施設のマスは送電網の一部なので、残さないと島全体が停電することがあった）。
  - 実績による赤字撤退（W-296、`firms.exit_use_actual_margin`、既定は切）。民営の施設で、当月の帳簿の売上から仕入れ・電気・運賃・賃金・関税を引き、在庫増減と受け取った補助を足した営業収支で赤字を数える。利子・減価償却を引く前の額で、許容幅は実売上の `firms.exit_loss_margin`。赤字が `firms.exit_loss_turns` 続き、今の価格で全力操業する従来の見込み（生産補助を含まない）も赤字か、預金で次の操業費を賄えないときに閉鎖する。帳簿がない月や作物を育て直している間は実績赤字を数えず、切り替えの際は別の物差しで数えた赤字を引き継がない。休止・設備の傷み・倒産・管財人・土木業者の判定は従来どおり。
- 倒産: 返済が `loans.arrears_limit` 続けて遅れると倒産し、いちばん多く貸していた銀行が差し押さえる。預金と請求の分け方はこれまでどおり（下の「分け方」）。施設は止めず、銀行が管財人として動かしながら売りに出す（2026-11-10、W-18・W-200・W-254 の直し）。前は倒産したその場で止まり、働き手は失業し、`firms.foreclosure_turns` 売れなければ取り壊していた。X870 の調べ（2026-11-08、plan・independent・none の3つの世界で品切れ 260 件）で、綿花の品切れ 21 件のうち 18 件、肉の 37 件のうち 17 件の前に作り手の倒産があり、倒産で島から作り手が消えていた。
- 管財人（FM-59）: 倒産しても働き手の人数と操業目標は前のまま引き継ぎ、操業目標は民営と同じ決め方（値段と在庫で決める）。支払いに預金が足りなければ、差し押さえた銀行（自己資本の規制で貸せなければ、島のほかの銀行の預金の多い順）が管財人の運転資金を貸す（タブ 7 BK-50）。この借入は共益債権で、施設が売れたとき・取り壊すとき・国有化や体制の替えで国に移るときに、施設の預金と売り値から一度に、未払い賃金・税・前からの貸し手より先に返す。変動費の利益が出ていない間は貸さず、施設は止まる。売上から変動費を払った残りは施設の預金にたまり、売れたときに売り値と合わせて分け方の順で分ける。
- 閉鎖の途中で返しきれずに倒産した施設（FM-20）は、採算が合わないから閉じた施設なので、管財人は動かさず、売るか取り壊すだけにする。
- 管財人のもとの施設ができること（今のコードは「差し押さえ中なら止まっている」で分けているので、管財人のもとかどうかを見分けて、所ごとに次のとおりにする）:

| すること | 管財人のもと（動かしている） | 管財人のもと（止めている）・閉鎖に入った施設 |
| --- | --- | --- |
| 雇う・作る・売る・仕入れる | する（雇用の段は解雇の決まり LB-43 も同じ） | しない（在庫は売る） |
| 運転資金を借りる | 管財人の運転資金だけ（BK-50） | 借りない |
| 設備を直す・建て増す・作り方を見直す | 直さない・建て増さない。作り方の見直しはする | しない |
| 配当・国庫への納付 | しない（稼ぎは施設にためる） | しない |
| 撤退の数え（動かない・赤字・傷みきる） | 数え、当たれば取り壊す（売れないとき） | 閉鎖は FM-20、管財人の止めている施設は動かないターンを数える |
| 企業の立て直し・資金の一本化・名前 | 企業を抜けているので入れない。名前は変えない | 同じ |
| 汚染・関門の見張り | 動いている施設と同じ | 止まった施設と同じ |
- 売り値の下げ方: 差し押さえたとき（閉鎖に入ったとき）の帳簿の設備の値打ちを覚えておき（差し押さえの間も減価償却で帳簿の値打ちは減るので）、その `firms.foreclosure_price` から始め、売れなければ `firms.sale_cut_turns` ごとに初めの売り値の `firms.sale_cut` ずつ下げ、帳簿の値打ちの `firms.sale_floor` で止める（競売の二度目・三度目の入札で下限を下げるのと同じ）。下限に着いても、変動費の利益が出ている間は管財人が動かし続ける。
- 取り壊し: 売れないまま、撤退と同じ決まり（動かないターンが `firms.exit_idle_turns` 続く、変動費の赤字が `firms.exit_loss_turns` 続く、設備が直す採算の合わないまま傷みきる）に当たったときだけ取り壊す。在庫は国が市場の値段で引き取る。
- 管財人の期限と清算への移行（FM-78、2026-12-17、W-338。`firms.receiver_limits.enabled`、既定は切）: 前の作りは管財人に期限がなく、管財人の運転資金（BK-50）を借りたまま、売れも取り壊されもしない施設が残りうる。W-203 の 2 回目の測り（w203-merchant-fx-2-1216）の入の種 19・島 31 では、管財人の施設 21 か所への運転資金が、返済のないまま利子だけで月 0.5〜0.6% ずつ増え、T1098 に 2 行の計 2,331.8 億が一度に貸し倒れて、翌月に銀行 2 行が破綻した（タブ 7 BK-56、掲示板 #9007）。21 か所がその時までなぜ取り壊されなかったのか（動かない・赤字・傷みきるのどれにも当たらなかったわけ）は、まだ確かめていない。入のときは、差し押さえから `firms.receiver_limits.loan_turns`（24）たったら運転資金を新しく貸さず、運転資金が残っているか次の支払いに足りない施設は清算に移す。24 は売り値が下限に着くまでのターン数で、それより安くはならないので、そこで買い手がいなければ、待っても売れる見込みは増えない。現実の会社更生は、更生計画案を出す期限の末日が開始の決定から 1 年以内（会社更生法 184 条 3 項。特別の事情があれば延ばせる）で、出なければ手続を廃止し（236 条）、破産に移る（牽連破産）。米国の Chapter 11 も、財産の損や目減りが続き立て直しの見込みがなければ Chapter 7（清算）に移すか棄却する（連邦倒産法 1112 条 (b)）。DIP ファイナンスの期限も 1 年以内が多い。運転資金を返しきって自分の稼ぎで回せている施設は、立て直しの見込みのある事業なので、期限の後も動かして売りに出し続ける（期限の後に足りなくなれば、新しく借りずに清算に移る）。清算に移った施設は次の雇用の段で全員を解雇し（LB-43 の止まった施設と同じ。`budget` が入のときは清算に移した月のうちに。FM-80）、閉鎖の途中で倒産した動かさない差し押さえの施設と同じく、`firms.sale_turns` の間は売りに出したまま買い手を探し、売れなければ在庫を国に引き取らせて取り壊す。在庫を売っている間は「動かない」に数えない決まり（回6）があるので、前の作りでは、売れない在庫を抱えた止まった施設が取り壊されずに残りうる（コードを読んで分かった穴で、測りで何件あったかは分からない）。期限の判定では、帳簿の残高が 0 でも、先に償却した元金や未収の利子が残っていれば返しきっていないとみる（償却は請求を捨てることではない）。海運業の船団を倉庫へ移す道（W-308）は管財人が動かしている間しか当たらないので、清算に移った海運業も取り壊すときに船団を倉庫へ移すようにした（前の版では船団が消えた。2026-12-17 のネオンの見直し #9018・#9019）。
- 賃金を払えない管財の清算（FM-79、2026-12-19、W-339。`firms.receiver_limits.budget`、既定は切。`enabled` が入のときだけ）: W-338 の歯止め（BK-56・FM-78）が入でも、管財人の運転資金が動けない工場の賃金に貸され続けうる。W-203 の 3b（w203-merchant-fx-3b-1217）の入・independent 種 2 の島 50 の消費財工場（施設 18）は、差し押さえ（T73）の後ずっと稼働率 0 のまま、管財人が T78〜83 に計 0.258 億を借り、T92 の取り壊しで 0.217 億が貸し倒れた。同じ回を手元で回して段ごとのお金を追うと（共有フォルダ w339/w339-trace-findings.md）、3 か所（島 50 の施設 18、島 14 と島 17 の食品工場）とも次の形だった。①差し押さえの前の未払い賃金は差し押さえのときに請求の記録へ移るが、差し押さえの後に払えなかった賃金は施設の未払い賃金に残り、次の雇用の段の初めに何より先に払われる（回3 の遅配の決まり）。②差し押さえの前から人を大きく抱えていた施設は、抱えた人の賃金が全力の変動費の利益を超えて運転資金の審査（BK-50）に通らず、差し押さえの後の数か月に未払い賃金がたまる（施設 18 は T74〜77 の 4 か月で 0.216 億、島 17 の施設 38 は T49〜51 の 3 か月で 0.121 億）。③解雇の決まり（LB-43）の割合で人が減って審査に通っても、運転資金は「次の支払い − 預金」しか貸さないので、貸した額は翌月の初めに未払い賃金の支払いで全部消え、原料と電気を取り置けずに稼働率 0 のまま、その月の賃金がまた未払いになる。人が減って未払い賃金が貸す額より小さくなるまで、これをくり返す（施設 18 は 6 か月、施設 38 は 10 か月くり返し、動かないまま取り壊された）。現実の会社更生では、開始の後の事業の費用（賃金を含む）も管財人の借入も共益債権で、更生計画によらず随時払う（会社更生法 127 条 2 号・5 号、132 条）。更生計画案を作る見込みがないことが明らかになれば手続を廃止し（236 条）、破産に移る。開始の後の賃金も払えないまま立て直せない会社はこれに当たると読める。米国の Chapter 11 でも、財産の損や目減りが続き立て直しの見込みがないこと（連邦倒産法 1112 条 (b)(4)(A)）や、申立ての後の税を期限に払わないこと（同 (I)）が、Chapter 7（清算）に移す理由になる。入のときは、運転資金を、先に払う未払いの賃金と税を入れた来月の資金計画の全額で貸すか、貸さないかにし（タブ 7 BK-57）、差し押さえの後の賃金か税を払えずに残し、その全額を借りられない月が `firms.receiver_limits.unpaid_turns`（3）か月続けば清算に移す（FM-78 と同じ）。3 か月は調整の値（測りで見る）。賃金を 1、2 か月払えないのは、審査の戻り（抱えた人が減る・値段が戻る）で解けることがあるので待つ。3 か所の記録に当てると、差し押さえの後に審査に通らない月が 1 か月（T74）で終わった島 14 の施設 57 は数えが 1 で止まり、翌月に資金計画の全額（0.146 億）を借りられれば（貸し手に貸す余力があれば）、未払い賃金と原料を一度に払える。3 か月と 4 か月続いた施設 38 と施設 18 は、運転資金を借りる前に清算に移る。清算に移した月のうちに FM-80 で全員を解雇するので、払えない管財のもとで人を抱え続けることはない（動かしている間の管財人の解雇を LB-43 の割合の外にする決まりは入れない）。差し押さえの後の未払いの賃金と税・解雇手当は前のとおり請求の記録に足し、売れたとき・取り壊すときに運転資金の後に分ける。 ネオンの見直し（掲示板 #9128）で次を足した。期限（FM-78）を先に見て、期限の内の施設だけ数える（期限と 3 か月目が同じ月に重なっても、清算に移るのは 1 回で、`firms.receiver_unpaid` には数えない）。数えるのは作り方に産出のある施設だけにする。海運業・商社など作り方に産出のない施設は、全力の変動費の利益が賃金の分だけ負になって管財人の審査にいつも通らず、前から運転資金を借りない。この施設まで数えると、運賃で稼げる海運業でも賃金を一時払えないだけで 3 か月で清算に移り、居抜きの売りに要る 6 か月の稼ぎの記録を待てない（タブ 7 BK-57。審査の見直しは別の項目）。
- 清算に移した月の始末（FM-80、2026-12-19、W-339。`firms.receiver_limits.budget`、既定は切。`enabled` が入のときだけ）: ネオンの見直し（掲示板 #9128 の 1-b・2-b・3-c）で、清算に移すとき（FM-78 の期限でも FM-79 でも）の次の 3 つの穴が分かった。①清算に移す前の余りの返済（キャッシュスイープ）は、動かしている施設として資金計画の分の預金を残すので、移した後も預金が施設に残る。次のターンの雇用の段の未払いの支払いと賃金の段の解雇手当が、次の銀行の段の返済より先にその預金を使い、何より先に返す管財人の運転資金を後回しにする。②清算に移しても、全員の解雇は次の雇用の段なので、その間（同じターンの参入と撤退の段の居抜きの売り、次のターンの命令の段の国有化）に買い手が付くと、施設の働き手の人数が残り、買い手（民間か政府）が前の働き手と解雇手当を背負う。③清算に移った海運業は、管財人が動かしている間だけ当たる再参入の道（W-308 の 0。居抜きの売りの輪と国の引き取り）から外れ、マスを持たないのでふつうの売りの輪にも入らず、海運業が島に残るので後継の会社（W-308 の 2）も置けない。`firms.sale_turns`（12 ターン）の間、島の船団がまるごと止まる。入のときは、清算に移した月の銀行の段のうちに、預金の全部で運転資金を返し（動かさない施設の余りは預金の全部。タブ 7 BK-56 の順）、働き手を全員解雇して手当を残りの預金から払い（足りない分は未払い賃金）、差し押さえの後の未払いの賃金と税を請求の記録に移す。海運業はその月の参入と撤退の段で取り壊し、船団を組のまま国の倉庫へ移す（後継の会社が倉庫の船を買える）。現実でも、更生の手続きを止めて破産（米国の Chapter 11 から Chapter 7）に移ると事業は止まり、管財人の借入（DIP）は手元の現金から先に返す（米国の連邦倒産法 364 条 (c)(1) の、ほかの管理費用より先に返す優先）。日本の事業譲渡は特定承継で、働く人の労働契約は、その人の個別の承諾がなければ買い手に移らない（厚生労働省「事業譲渡又は合併を行うに当たって会社等が留意すべき事項に関する指針」）ので、居抜きで買った者が前の雇用と解雇手当を当然に背負うことはない。海運業の清算では、止まった船を置いたままにせず売って、ほかの会社が使う。切のときは前のまま。
- 居抜きの売り（FM-60）: 差し押さえた施設と閉鎖に入った施設は、売りに出ている間、毎ターン参入の段で買い手を探す。買い手は資本家階級（同業の企業を先に）で、「年の利益 ÷（売り値 ＋ 傷んだ設備を直す代金 ＋ 在庫の値打ち）」を参入に要る利益率（借りるときの金利＋`firms.entry_margin`）と比べ、超えれば買う。年の利益は、管財人が動かしている施設なら直近 `firms.ebitda_turns` の実際の変動費の利益（売れ行きと抱えた人の賃金が入った値）から、止まった施設と閉鎖に入った施設なら新しく建てる参入と同じ見込みの利益 × 売れる見込みの割合（合図がなければ 0 で、買わない）から出す。動いている事業は、参入の合図がなくても実際の稼ぎで値が付く。全力の利益で見ると、売れずに閉じた施設が買われてはまた閉じるくり返しになる。元の企業は買い手にしない（わざと倒産させて銀行に損を負わせ、安く買い戻せないように）。民営の参入が許されない施設（混合経済の基幹産業）は、国有化でだけ買える。買い手は施設の作り方のまま買い、その後の作り方の見直しで替えられる。代金の集め方は参入と同じ（出資と建設資金の融資、FM-17・FM-55・FM-56）。閉鎖に入った施設の売り値も同じに下げる。代金は、管財人の施設なら管財人の運転資金を先に返し、残りを倒産の分け方で分ける。閉鎖に入った施設なら、代金と預金を未払い賃金 → 未払いの税 → 施設の借入の順に払い、前の出資を消して残りを持ち主に返す（施設は買い手に移るので、返しきれない借入は貸し倒れ、払いきれない賃金と税は消える）。売りに出している間に次の返済を預金で払えなくなった施設は、売るのをやめてその場でたたむ（返しきれなければ動かさない差し押さえ）。直す採算の合わないまま設備が傷みきった施設は、買い手が付かない。島で1ターンに買えるのは、新しく建てる参入と合わせて `firms.entries_per_turn` まで。国有化（命令）でも、そのときの売り値で買える。
- 見え方: 画面・JSON API・MCP の施設の欄と国の要約に「管財人のもと（銀行の名前・今の売り値・次に下げるターン）」と「閉鎖に入り売りに出ている（売り値・取り壊すターン）」を出す。ログは倒産・売れた・取り壊したときだけ出し、値下げのたびには出さない。
- 現実との対応: 会社更生・民事再生・米国の Chapter 11 は、工場を動かしたまま売り先を探し、手続きの中で貸すお金（DIP ファイナンス）を先に返す。電力会社の破綻（米 PG&E、2019 年）でも発電は止めなかった。廃業した工場や農地は売りに出て、次の持ち主が使う。
- 分け方: 現実の倒産の手続きと同じく、設備と在庫を売った代金を、未払い賃金（多くの国で優先される）→ 未払いの税 → 貸し手（貸した額の割合で）の順に分け、余れば持ち主に返す。出資は残りがなければ 0。撤退した施設の残りの在庫は国が市場の値段で引き取り、代金も同じ順で分ける。国が引き取った在庫（取り壊した差し押さえの施設の分も）は、国が持つと決めた備蓄ではないので、売れるまで毎ターン島の市場の値段で売りに出す（回6。閉じた製材所の木材が国の倉庫に眠り、木材を作る人がいなくなった島で漁港や農場が設備を直せずに飢饉になった）。
- 工事の中止: 民営の工事が `firms.abandon_turns` 進まなければやめる。建設資金は預金で返し、返しきれない分は貸し倒れ、買ってあった資材は国の倉庫に入る。
- 施設ごとの撤退は今の形のまま残し、企業は立て直し（下の「企業の仕組み」）で施設を閉めます。

### 国有化と民営化

- 国有化（命令）: 民営の施設を純資産（設備の値打ち＋預金＋在庫−借入、0 未満なら 0）で政府が買い取り、代金を国庫から資本家階級に払う。借入はそのまま引き継ぐ。差し押さえ中の施設は銀行からその売り値で買う。
- 民営化（命令）: 国営の施設を純資産で資本家階級に売る。国庫直轄の施設は、政府が運転資金を出資して独立採算に移してから売る。計画経済の島と混合経済の基幹産業ではできない。
- 経済体制を計画経済に替えるとすべて国有化され、計画経済から替えると国営の施設は残って民間が入れるようになる（タブ 10）。国有化と民営化は、企業ごと（命令 `nationalize_firm`・`privatize_firm`）でも工場ごとでもできます（回7）。

### 補助金と工業団地

- 補助金は命令で決め、「補助金」の予算（タブ 6）から払う。予算が足りなければ比例で減らす。
  - 生産補助: 品目か工業団地のマスを指定し、売上の決めた割合を払う。民営と国営の独立採算が受け取る。期限内の生産補助の率 r を合計し、売り値の下限と操業の判断は1単位の変動費 ÷ (1 + r)、投入財に払える指値は産出の値段 × (1 + r) の売上で見る（予算不足による比例減は見込まず、救済補助・設備投資補助は入れない。FM-57）。
  - 設備投資補助: 品目を指定し、建設費の決めた割合を払う（民営の参入では参入のときに先に出す）。
  - 救済補助: 施設を指定し、赤字を決めたターン数だけ埋める。
- 民間は参入の判断で生産補助（S）と設備投資補助（K が下がる）を見込むので、補助金で工場を呼び込める。輸出補助と産業政策はタブ 6・9。
- 工業団地とオフィス街: 命令 `set_zone` で陸のマスを指定・解除する（首都と町のマスは指定できず、指定できるマスの数に上限がある）。指定したマスには町が自動で建たない。工業団地には民営工場と民営の発電所が入り、プレイヤーも国営の施設を建てられる。オフィス街には銀行だけが入る。解除しても建っている施設はそのまま。

### 経験・集積・称号

- 経験: 島×産業ごとに、施設が1ターンに出した産出の倍率（稼働率×生産性）を足して、累積を「標準の施設が全力で動いたターン数」で数える（品目の単位が違っても比べられる）。係数は累積の対数で上がり（`experience.base_turns`・`experience.slope`）、上限は `experience.cap`、組み立て産業（`experience.assembly`）は `experience.assembly_cap`。
- その年に動かした量が `experience.dormant_share` に満たない産業は、年の終わりに累積が `experience.decay` 減る。移し替えた島の経験は 0 から。
- 建国の施設の産業（`start_island.yaml` に書いた施設の産業。農林水産業・消費財・電力・鉱業）は、島で昔から営んできた産業なので、累積 `founding.experience_turns`（標準の施設が 20 年ほど動いた分）から始める。その後の伸びは年 1〜3% ほどで、現実の生産性の伸びに近い。0 から始めると建国の 1 年目に生産性が 15% ほど伸び、費用と値段が下がり続けた（W-186）。島に新しく入る産業は 0 から（新しい産業の習熟）。初めの値段も、建国で置く施設の作り方はこの係数で出す（タブ 3 MK-29）。島の資源がなくて建国の施設を置かなかった産業（石炭も石材もない島の鉱業）は持たない。食料の見込みで農場を置かなかった島も、農業の経験は持つ（年の終わりに使わなければ減る）。
- 集積: 半径 `experience.cluster_radius` 以内の同じ産業のほかの施設 1 つごとに `experience.cluster_step` 上げる（上限 `experience.cluster_cap`）。工場（`experience.cluster_categories`）だけに効く。農場や鉱山は島じゅうに並べるのがふつうで、どの島も同じだけ上がり、得意産業の違いにならないため。汚染も重なるので、周りの幸福度と肥沃度が下がる。
- 称号: 統計の画面に得意産業と世界の順位を出し、各産業の累積が1位の国に「鋼都」（鉄鋼）などの称号を付ける（他国からも見える）。
- 経験の強さは、失業と値崩れが増えるのを見たうえで設計の強さのままにした（2026-10-15）。作るほど人手が要らなくなるが、食料と電気は1人あたりの量が決まっているので、浮いた人の行き先がない。直しの案（施設1つあたりで数える、参入を速める、計画経済の作りすぎは生産目標で扱う）はタブ 14。

### 企業の仕組み（回7）

工場ごとの採算ではなく、施設の束としての企業を主体にします（段 `firms_funds`。`hakoniwa_core/modules/companies/`、`hakoniwa_core/economy/companies.py`）。現実の会社と同じく、企業が預金を持って工場どうしでお金を回し、損益を通算して法人税を払い、配当と立て直しを決めます。

- 持ち方: 資本家階級が企業の株を持ち、企業が施設の株を持ちます。民営の施設はどれも企業に入り（建国・移し替え・民営化・差し押さえた施設の買い取りの後もそろう）、産業をまたいで何でも持てます。寡占や財閥は結果として出ます（財閥も許す）。新しい施設の出資は、同じ種類の施設を持つ企業（チェーンの出店・同じ業種の増設。作り方を知っている会社）と、新しい企業を起こす資本家階級のうち、出資に使える預金の多い方が出します（2026-11-02）。儲けをためた大手は工場を増やし、大手の手元が薄くて資本家の預金が多ければ同業の新しい会社が生まれます（現実の会社の拡大と起業）。どちらも出せなければ、資本家階級が持っている会社の株を担保に借りて足せるなら、資本家階級が新しい企業を起こします（FM-56。2026-11-03）。それもできなければ、売り先の施設を持つ企業（部品工場なら自動車工場を持つ会社。系列の下請け。回7 後半）、原料の施設を持つ企業（垂直統合）、ほかの企業（財閥）の順に、企業の預金で出せる企業が出します。同じ種類の施設を持つ企業も、できて `firms.track_record_turns` ターンたたなければ実績がなく、出資を多く求められます（FM-55）。前は預金で出せる企業があれば業種がつながらなくても企業が出し、資本家階級が新しい企業を起こすのはどの企業も出せないときだけだったので、建国の後に新しい企業がほとんど生まれませんでした（公開の世界のターン 34 で 0 社）。資本家階級が出した施設は、次の段 `firms_funds` で1つの施設の新しい企業になります。
- 国営企業: 国が持つ施設は業種ごとの国営企業にまとめます。お金は施設ごとのまま（政府が直接支える）で、名簿としてまとめます。
- 施設の手元と内部補助: 施設は次の支払いの `firms.operating_turns` ターン分と返済の見込みを手元に残し、超えた分を企業へ上げ、足りない施設には企業の預金から回します。未払いのある施設と閉鎖の途中の施設からは上げません。
- 資金の一本化（回7 後半。FM-42）: 返済と未払いの賃金・税に足りない施設には、企業の預金で足りない分を、同じ企業のほかの施設の手元のうち次の支払いの `firms.pool_floor_turns` ターン分と返済の見込みを超えた分から、多く持つ施設の順に回します（現実の会社のキャッシュ・マネジメント）。前は施設の手元を企業に上げないので、企業の預金が 0 だと、儲かる工場が手元を持ったまま兄弟の赤字の施設が返済に遅れ、クロスデフォルトで企業ごと倒れていました（回7 前半の測りの企業の倒産 26 件の元）。運転資金と設備の直しには回しません（手元を食いつぶさないように）。未払いか返済の遅れのある施設と閉鎖の途中の施設からは回しません。`firms.restructure_turns` ターン続けて回してもらった施設は、企業が閉めます（不採算部門の切り離し）。国営企業はお金が施設ごとのままなので当てません。
- 法人税: 施設の利益を足した連結の利益から、企業で繰り越した赤字を引いて掛けます（工場どうしの損益の通算）。
- 配当: 連結の税引き後の利益の `firms.payout`。返済の遅れか未払いのある施設を持つ企業と、連結の現金収支がマイナスの企業は配当しません（現実の財務制限条項）。`firms.idle_cash_years` 年施設を建ても買いもせず、手元が施設の支払いの `firms.firm_cash_turns` ターン分を超えた企業は、超えた分も配当します。残りは内部留保で、新しい施設の出資に使います。
- 立て直し: 施設が 2 つ以上の企業で、連結の現金収支が `firms.restructure_turns` ターン続けてマイナスで、企業の預金が施設の次の支払いに足りなければ、変動費の利益が一番低い施設を 1 つ閉めます。島でただ 1 つの作り手と、同じ企業の施設に原料を出している施設は後に回します。閉鎖の途中の施設があるあいだは次を閉めず、島でただ 1 つの作り手で変動費の利益が出ている施設は閉めません（FM-54）。国営企業には当てません。
- 施設の倒産と差し押さえ（2026-11-12、FM-65。前は FM-40 のクロスデフォルト）: 返済の遅れが続いた施設だけが倒産し、貸し手はその施設だけを差し押さえます。借入は施設ごとで担保はその施設なので、同じ企業のほかの施設は、自分の返済が続く限り企業に残ります。前は 1 つの施設の不履行で同じ企業の借入のある施設がみな倒れ（融資の契約のクロスデフォルト条項に見立てた）、儲かる農場まで 5 つまとめて差し押さえられて島の食べ物が細った例がありました（independent 種2 の島17、t73。W-238）。現実の工場ごとの担保の融資でも、担保を持つ貸し手が差し押さえるのは担保の工場で、担保を売っても足りない分は会社への担保のない債権になります。クロスデフォルト条項は期限を早める権利で、返済の続く借り手には使わない（権利の放棄）ことが多いので、それに合わせます。
  - 担保割れの不足: 倒産のターンに施設の預金を今までの順（未払い賃金 → 未払いの税 → 貸し手）で分け、返しきれない借入はそのターンに貸し倒れにします（今のまま）。施設が後で売れたら、代金を同じ順で分けます（今のまま）。それでも残る分は企業への担保のない債権として記録し、企業は預金から、配当と新しい出資より先に返します（返った分は貸し手の貸し倒れの戻り）。返し終わるまで配当しません（現実の財務制限条項）。施設のなくなった企業が消えるときに残りは消えます（会社の清算で無担保の債権者が取りはぐれる）。
  - 信用の記録: 倒産を出した企業は、そのターンから `firms.track_record_turns` の間、融資の実績がないとみます（FM-55。銀行は延滞を出した会社に担保と自己資金を多く求める）。倒産の直後に大口融資の枠いっぱいまで借り直せないようにするためです。
  - 資金の一本化との関わり: 前はクロスデフォルトで企業ごと倒れるのを防ぐために、兄弟の施設の手元から返済を回していました（FM-42）。道連れがなくなるので、返済と未払いの分を回すのは、今の値段で変動費の利益が正の施設（FM-54 の閉める施設の選び方と同じ見方）（売上で材料と賃金をまかなえている、一時の資金不足の施設）だけにします。採算の合わない施設に兄弟の手元を注ぎ続けて、倒れるのが遅れるだけの施設を残さないためです（現実の会社のキャッシュ・マネジメントも、立て直せる部門だけを支える）。
  - 企業の預金と全施設をまとめた1つの手続きにはしていません（現実の破産は会社ごとに1つの手続きなので、ずれとして残す。W-80）。
- 企業の国有化と民営化（命令 `nationalize_firm`・`privatize_firm`）: 企業を丸ごと買い取る・売ります。国有化の値段は企業の預金 − 未払いの税 + 動いている施設の純資産で、政府が株主に払い、施設は国営企業に入ります。民営化は施設の純資産の合計で資本家階級に売り、新しい民営の企業にします。工場ごとの国有化と民営化も今までどおりできます。
- 施設がなくなった企業は、差し押さえの残りがなければ、預金を株主に返して消えます。株式市場・買収・外国からの株の買いは、タブ 16 に案があります（2026-12-06 本人が作ると決め、設計中）。外国企業の進出はベータ版の後（タブ 14 W-152）。
- 画面: 施設の画面に企業の表（名前・持ち主・施設の数と種類・働く人・預金・連結の利益・税・配当・繰越の赤字）と国有化・民営化の欄、マスの欄と国の要約に企業を出します（タブ 11）。他国の施設の画面と国の要約には、お金の数字と命令の欄を除いた企業の表（名前・持ち主・施設の数と種類・働く人）を出します。世界の企業は統計の順位の画面に並べます（タブ 11 UI-54）。

### 自動車の部品工場と組み立て（回7 後半）

- 自動車部品工場（`auto_parts_plant`。産業は自動車、一般 1,250 人・技術者 130 人）: 鋼鉄・アルミ・化学品・衣料・機械・電力から、自動車1台分の部品の組（財「自動車部品」`auto_parts`、単位は組）を 1 ターン全力で 200 組作ります。アルミのない島の作り方は鋼鉄で（エンジンと足回り）。
- 自動車工場（一般 550 人・技術者 70 人）は組み立てで、部品 200 組・車体の鋼鉄 2.2・塗料（化学品）0.3・電力 1.5 から自動車 200 台を作ります。2 つを足した材料は回6 の自動車工場と同じ（W-75）。現実の自動車の製造は、組み立てより部品の会社（下請け）のほうが人が多いので、部品工場の人を多くしました（2 つを足して回6 の工場と同じ約 2,000 人）。
- 経験は 2 つの工場で自動車 1 台分です（施設の定義の `experience_share` が 0.5 ずつ）。集積は同じ産業なので、部品工場が組み立て工場の近くにあると上がります。
- 部品工場は民営の参入（組の参入）と国の命令で建ちます。今の世界の自動車工場の作り方「アルミ」は「部品を組み立て」に移します（移し替えの段と移行ファイル 0006）。今の世界に部品工場は置かず、参入で建つのを待ちます（試し遊びの1回目は新しい世界で始める）。

### 店と小売り（回7）

家計は、電気（送電網で届く）と町を育てる資材（工事として買う）を除き、食べ物も含めて品物を店を通して買います（2026-10-19 15:17）。店の働きを財「小売り」（`retail.good`。持ち越せず、その場で使う）で表し、家計は品物を買うとき、その代金に見合う小売り（`retail.value_per_unit` の代金ごとに1単位）を一緒に買います（`hakoniwa_core/economy/retail.py`、市場の段）。

- 商店: 町の中に入る小さな店（八百屋・衣料品店・雑貨店・スーパー）。マスを取らず、町のマスに属し、町の段階で入る数が決まります（`settlements.yaml` の `shops`。町 2、市 5、大都市 10）。プレイヤーはマスの欄の町から建て、民間は空きのある町のうち人の多い町に建てます。お客は通勤圏に住む人だけです。
- 百貨店: 指定した商業地のマス（命令 `set_zone` の commercial）に建つ大きな店で、働く人が多く、1人あたりの量が商店より多い（規模の経済）。電力を多く使います。企業が採算で建て、計画経済では標準の計画が国営で建てます（標準の計画は、いちばん大きな町が市になったら隣に商業地を指定する）。お客は、車を持つ家計（1台に `retail.persons_per_car` 人）は島じゅうから、ない家計は通勤圏の人です。
- 出店の規制（命令 `set_retail_policy`）: 百貨店の出店を「規制なし」「許可制」「禁止」にできます。許可制では、建てたい企業が申請を出し（ターンログで知らせる）、国が許すまで建ちません。申請は1件だけ、`retail.permit_turns` ターンで切れます。町の商店は規制しません（現実の大規模小売店舗法の型）。
- 買い方: 家計は品物の予算のうち前のターンの小売りの割合を取り分け、品物の市場が決まった後に、店ごとの売れる上限（届くお客の割合 × 島の要る量）までを買います。値段の上限は、小さな店と屋台から買うときの値段（サービスの値段 × (1 + `retail.direct_premium`)）です。
- 店の付け値（2026-11-12、W-261、タブ 3 MK-42）: 小売りは持ち越せない財なので、前は店の手元がいつも「傷みかけ」として値段なしで売りに出され、店が少し余るだけで値段が値幅の下端へ飛び（1 ターンで 1 割）、足りなければ屋台の値段まで上がっていました。店の粗利を決める人がいなかったためで、店を速く増やした試し（6 島 100 ターン）では値段の月の動きの 9 割の値が 1.4% から 6.6〜10% に荒れました。現実の店は業態ごとにほぼ決まった粗利の率で値札を付け、余れば値札を崩すより客が分かれます。そこで、市場経済と混合経済の島の独立採算の店は、小売りを 1 単位の変動費 ×（1 ＋ 上乗せ 0.5）の付け値で売りに出し、上限を屋台の値段 × 0.9 にします。家計が店に出す指値は、今の上限と店の付け値の最高の小さい方です。試しでは、上乗せ 0.5 で値段の動きの 9 割の値 2.0%、屋台の割合 25%（今 83%）、小売りの代金は品物の 33%（今 41%。現実の小売りの粗利、売上の 3 割弱の下の端）でした。上乗せ 0.8 では付け値が屋台に寄り、売れ残り 3 割・差し押さえ 4 倍になったので上げすぎない。前の版から続く島は、上乗せを今の値段 ÷ 変動費 − 1 から 0.5 へゆっくり寄せ、切り替えの日に小売りの値段が一度に下がらないようにします。計画経済の島の店は公定価格（タブ 10 PL-60 の小売の値段）のままです。実装の見直しで出た 5 つの穴も塞ぎます。(1) 混合経済で値段の下限（PL-32）があれば付け値はそれより下げず、上限があれば上げない（前は値幅の上端で下限を超えて約定していたが、指値を付け値に下げると約定しなくなる）。(2) 付け値は変動費を下回らない。サービスの値段が下がって屋台の値段 × 0.9 が変動費より安くなっても店は損をして売らず、客は屋台へ移り、続けば今の 12 ターンの赤字で閉じる（現実に、人件費の高い店が安い露店に負けて閉じる形）。(3) 独立採算でない国営の店も同じ付け値で出す。値段なしで出すと国営だけで足りる島で値段が下端まで下がり、民営の店が赤字で閉じるため（現実の公営の店も原価に上乗せした値札を付ける）。(4) 百貨店の運賃は付け値の上限の内に含め、運賃込みで屋台の値段 × 0.9 を超えない。(5) 前の版の島で今の値段が変動費より安ければ、上乗せ 0 から寄せ始める。値段は板寄せの値幅で 1 ターン 1 割までしか上がらないので、2 倍の開きで約 8 ターンかかり、12 ターンの赤字の判定の内に収まる。
- 店の増え方（2026-11-12、W-261、FM-69・FM-70）: 前は同じ財の店が工事中か開いて 6 ターン以内なら次を待ったので、約 9 ターンに 1 店しか増えず、屋台が小売りの 8 割を売っていました（町の枠は塞がっていなかった）。店の参入を工場と別に数え、工事中と開いて間もない店の分を足りない量から引く形で待ちをやめ、町の枠を住む人で増やします。包装なしで動く（FM-67）と軽い建設費（FM-68）も同じ版で入れます。どれも店を増やすので、付け値（MK-42）より先に入れると値崩れします（前の比べで、1 つずつ入れても連鎖倒産と飢饉が増えた）。余った店を閉じる新しい決まりは足さず、今の 12 ターンの赤字で、届くお客の少ない店から閉じます（試しの「余ったら閉じる」決まりは一度も効かないか害だった）。
- 小さな店と屋台: 店で買いきれなかった分は、商業・サービス業（島に1つの店の集まり）から割高に買います。その分の働く人は小売りに回り、サービスを出しません（`retail_seats`）。店が足りない島では、屋台と小さな店が先に埋め、店が開く合図になります（戦後の闇市・屋台の型）。
- 統計: 小売りの要る量・店の販売量・小さな店と屋台から買った量と額。国の要約（API・MCP）に店の数と出店の規制・申請も出します。

### 農場の作物替え（回7）

- 作物を替えている途中の農場で、前の作物の畑に要る化学品（肥料）が手元になければ、その畑を同じ作物の肥料なしの作り方にします（収量が下がるだけで、新しい作物の畑まで止まらない。台帳 2026-10-18 06:33）。
- 作物を替えていない農場でも、肥料が手元にない割合の畑は同じ作物の肥料なしの作り方で動きます（FM-53。肥料を買う量は全部の畑の分のまま）。
- 島でただ1つ食べ物を作っている施設は、ほかの作物に替えません（島から穀物が消え、値段が上がっても次の見直しと畑が育つまで戻らず、飢饉になったため。W-20）。
- 蒔き直した畑が育っている間は、撤退の「動いていない月」に数えません（作りすぎの月に人を減らした農場が、次の収穫を待たずに閉じたため。W-20）。
- 豚の循環（W-18）は、上の2つと、替えたばかりの財に替えない決まり（作り方と作付けの替え方。タブ 3）で足りるかを測りで見ます。

### 施設と企業の自動の名前（段6 の A4、FM-46）

- 民営の企業が生まれるとき（`ensure_names`。段 `firms_funds` の企業に入れた直後）、島の地名の作風の材料（`naming.yaml` の `companies`）で名前を一度だけ抽選する。`naming.founder_share` の割合で創業者の姓（建国から `naming.early_years` 年以内は「〇〇商会」、育った後は「〇〇工業」「〇〇・アンド・カンパニー」など作風の形）、残りは生まれた地名（「北浜製鉄」）。同じ島の中で企業の名前は重ならない。頭の名前（姓か地名）は企業が持つ。
- 工場の名前は「頭の名前＋地名＋業種の長い名前」（例 川端南岡機械工場）。頭の名前が地名なら地名は重ねない。農場・鉱山・港・発電所など土地に根ざす施設（`naming.yaml` の `land_bound`）は、会社の名前を付けず「地名＋業種」。1つの企業が違う業種を持てば同じ頭の名前が並ぶ（財閥の形。別会社を作る動きはまだないので、親の名前を継ぐ新会社は入れない）。同じ名前になる施設は地名に「第二」を付ける。
- 銀行・運送業・商社・海運業など企業に入らない民営の施設は、施設ごとに姓か地名で呼ぶ。国営は今までの体制ごとの形（公社・王立・第〇〇・記念）を、生まれたときに決めて残す。
- 付け直すのは、施設の事情（属する企業・国営か民営か・体制の3軸）が変わったときだけ（国有化・民営化・体制の変更・差し押さえた施設の買い取り）。付け直した施設があればターンログに1行出す（初めて名前を付けたときは出さない）。差し押さえ中の施設は名前を変えない。プレイヤーが付けた名前（`name`）は最優先で、空にすると保存した自動の名前に戻る。
- 名前は計算に使わない。抽選は `random.Random(文字列の種)` で島の乱数とは別に引くので、お金・人口・崩れは変わらない（試験で確かめる）。実在の会社名・人名は材料に入れない。業種の言葉がなかった施設（油井・製油所・アルミ精錬所・繊維工場・牧場・自動車部品工場・自動車工場・学校・大学・商店・百貨店・サービス業）の言葉も `naming.yaml` に足した。
- 既存の世界では、次のターンの `firms_funds` で全部の施設に初めての名前が付く（そのときは付け直しのログを出さない）。国営の施設は今までと同じ名前になる。

### 施設の規模と建て増し（段6 A3）

- 島の人口の伸びは土地の広さではなく、マス1つ・施設1つの大きさで止まっていた（main の測りで、陸地 140〜350 マスのうち使うのは 50〜67 マス）。そこで国の大きさの倍（タブ 2 の PO-49）に加えて、1 つのマスに同じ施設を重ねて大きくできるようにした（FM-47）。
- 規模は施設の `ext` の `size`（ない施設は 1）。建て増しの工事は町の中の店と同じ負の位置の施設で、`ext` の `site` に元の施設のマス、`expands` に元の施設の番号を持つ。済むと工事を取り除き、元の施設の規模を上げ、新品の設備を足す。
- 設備投資（回3、FM-49）: 会社は、工場がほぼ全力で動いても売れ行きに追いつかないとき、新しい設備のもうけ率が借りる金利＋差を上回れば、手元のお金と銀行の借り入れで設備を増やす（加速度原理と資本コスト）。市場の段は、民営の独立採算の施設ごとに、売り切れた財で買えなかった量を作り手の売れた割合で分けた「売り逃した量」（全力の産出に対する割合）を直近 `firms.invest_turns` ターン分残す（操業目標の作りたい量は在庫を戻す分と品切れの上乗せを含み、建て増すほど大きくなるので合図に使わない）。参入の段は、半分以上のターンで売り逃しがあり全力の近くで動いていた施設を、売り逃しの平均を売れると見込む割合にして、新しい工場の参入と同じ採算で見て、合えばその場で建て増す（1 施設 1 ターンに 1 つ、島の新しい工場の数には数えない）。お金の出どころと審査は建て増しの工事と同じで、大口融資の規制と返済の余裕は建て増す施設の今の借り入れと返済を足して見る。建ち終わったら操業目標を「規模−1」÷規模に直す（作る量が一度に跳ねない）。島の品切れで新しい工場を建てる今の道はそのまま残す。命令なしの世界では、売り逃しが小さく（全力の数%）、採算が合わずにほとんど建て増さない（需要の伸びがなければ投資しない。現実に近いので残す）。
- 建て増した後の操業目標（FM-47）: 済んだときに操業目標を「規模−1」÷規模に割り直すのは、市場の段の終わりに売れ行きで目標を上げ直す施設（電気のほかの物を作る施設）だけです。作る量を一度に跳ねさせず、売れ行きを見ながら上げるためです。物を作らない施設（学校・大学・警察・軍の施設）は売れ行きで上げ直す道がないので割り直さず、建て増した分の人を予算の許す分だけすぐ雇います。発電所は毎ターン電気の需要から目標を決め直す（`power_target`）ので割り直しません。止めた施設（閉鎖・動かさない差し押さえ）を除き、物を作らない施設の操業目標はいつも全力で、雇う人数は予算（学校と大学は教育費。タブ 4 LB-45）で決まります。前の版で目標が半分のまま残った施設は、市場の段の終わりに全力へ戻します（公開の世界で、規模 2 の学校が 8,000 人の席に 4,000 人しか雇わなかった。2026-11-15）。
- 現実の例: 製鉄所や発電所は同じ敷地に炉や発電機を足して大きくなる。土地そのものを使う農場や鉱山は、隣の土地を使う（ここでは別のマスに建てる）。校舎を広げても、教員を何人雇えるかは教育予算で決まる。

### 農場の集約化（W-190）

農業の近代化は2つの道で進みます。賃金が上がると機械が人手を置き換え（トラクター・コンバイン。アメリカでは 1930〜60 年に同じ収穫に要る人手が約 7 割減った）、土地が足りないと肥料・灌漑・改良品種で同じ畑の収穫を上げます（日本の米は 1950〜2000 年に約 1.7 倍、インドの小麦は 1960〜2000 年に約 3 倍）。どちらを選ぶかは人手と土地のどちらが高いかで決まり（速水・ラタンの誘発的技術革新）、浮いた人は町と工場へ移ります（日本では 1950 年に働き手の約半分が農業、1970 年に約 2 割）。

- 段階（FM-50）は、工場の自動化（MI-43）と同じく作り方の組で持ちます。手作業（今）→ 機械化（人手約 3 分の 1、産出 1 割増し、燃料）→ 近代化（肥料ありの機械化の約 1.5 倍、化学品 2 倍）。数は上の現実の比から `facilities.yaml` の farm の `grades` に置いてあります（回3で作った）。燃料が足りない分は手作業に戻ります（石油のない島で機械化しても農場が止まらないように）。
- 機械は段階の設備として施設の設備と別に持ちます（FM-51）。施設の設備に足すと、機械の傷みで農場そのものが止まって民営は閉じてしまうため。傷んだ分の畑だけ手作業に戻ります。
- 民営の農場は採算で自分で上げ（FM-52）、賃金が安く人が余る島では機械化しません。国営は命令と標準の計画で上げます。
- 1 つの農場で多く作れるので穀物の値段が下がり、採算の合わない農場は今の撤退の決まりで閉じ、平地が町と工場に空きます。浮いた人は失業の層へ移り、仕事のある町へ移り住みます（タブ 2 PO-22）。村の人は自給に戻れます。
- 牧場・漁港・林業場の集約化は入れません（W-208）。

### 発電所の燃料の備えと止まる前の知らせ（2026-11-11、FM-63・FM-64）

電気は町と工場の暮らしの土台なので、現実の発電所は燃料を何か月分か持ち、燃料が高い月や届かない月も在庫で動き続けます。アメリカの石炭火力は燃やす量のおよそ 2〜4 か月分の石炭を構内に積んでおき（エネルギー情報局の「何日分の在庫」の統計）、インドは発電所ごとにおおよそ 2〜4 週間分を下限に決めています。国の石油の備蓄は IEA の決まりで輸入の 90 日分です。電気料金の方も、日本の燃料費調整制度のように 3〜5 か月前の燃料費の平均で決まり、燃料の値上がりは数か月かけて料金に移ります。

今の作りでは、発電所は次のターンに使う分の燃料だけを買い、売り値の下限は今の燃料の値段で見ます。そのため燃料が品切れになったターンにすぐ止まり、燃料が急に上がったターンには下限が買い手の払える電気料金を超えて止まります（公開の世界の倭国では、輸入の石油燃料で動く発電所がターン 83 に「電気料金が発電の費用に届かず」で止まり、次のターンに石油燃料の荷が着いて動き出した）。建国の燃料（`founding.power_fuel_turns`）は3か月分ありますが、使い切った後は積み直しません。

- 備え（FM-63）: 動いている火力発電所は、次のターンに使う見込みの燃料の `power.fuel_stock_turns` ターン分を目標にし、足りなければ毎ターン使う分の `power.fuel_restock` の割合まで多く買います（倭国さんの案の「消費の予想より2割多め」）。1ターン分から満ちるまで、およそ (`power.fuel_stock_turns` − 1) ÷ `power.fuel_restock` ターンかかります。目標を全力でなく使う見込みで見るのは、稼働の低い発電所が使わない燃料にお金を寝かせないためです。止まっている発電所（閉鎖・差し押さえ・管財人・災害）は買い足しません。学校と大学の教材の備え（`market.public_stock_turns`）に近い形ですが、教材と違って国の倉庫からの受け取りと備蓄の放出には備えの分を入れません（国の倉庫の物が発電所の備えに流れないように）。
- 備えが値段を押し上げないように: 買い足しの分は今の値段までしか払わず、板寄せの順位を一番低くし（発電所の優先順位で家計やほかの施設に勝たないように）、買い負けても指値を上げません。品不足・需要・買えなかったわけにも数えないので、品切れの値上げ、鉱山の増産、参入の判断、備蓄の放出の合図は今までどおり使う分だけで動きます。品薄の島では買い足しが先に引っ込みます。現実の電力会社も、備えは安い月に積み、高い月は在庫を減らして買いを絞ります。
- お金: 買い足しは、手元から次の支払いの `firms.operating_turns` ターン分と返済の見込みを残した額だけで払い、運転資金の借り入れの見込みに入れません（民営の運転資金を燃料の在庫に寝かせすぎて賃金が払えなくならないように）。国庫直轄は国営の施設の財布を分け合うので、ほかの国営の施設の使う分と国の倉庫からの受け取りの後に、月割りの予算の残りで出します。
- 在庫で動く: 燃料が割高（買いの指値が 0）・品切れ・資金不足で買えないターンは、在庫を使って動きます。この間に打てる手（燃料の輸入、国の倉庫の放出、生産補助、公共料金の上限の見直し）の時間ができます。
- 売り値の下限（FM-64）: 燃料の分は、在庫の取得原価の平均と今の値段の安いほうで見ます（会社の会計の低価法）。施設の会計の燃料の費用も取得原価で数えるので、在庫で動いている間に赤字に見えて法人税や赤字の知らせがずれることはありません。値上がりの間は安く買った在庫の分だけ下限が低く、在庫のある間は止まりません。値下がりの間は今の値段で見るので、高く買った在庫のせいで売れなくなることもありません。後で高い燃料を買い直すと赤字になりやすいのは、2022 年の日本の電力会社と同じで、作りどおりです。燃料の買いの指値は今の値段のままで見るので、採算の合わない値段まで燃料を買い上がることはありません。
- 知らせ（タブ 11 UI-87）: 在庫が細って減り続けるときと、今の燃料の値段では採算が合わず在庫の取得原価のおかげで動いているとき（在庫が尽きると止まる）に、止まる前に知らせます。
- 現実と違う所: 民営の発電所も、規制のある電力会社の料金の決め方（過去の燃料費で売る）に寄せています。燃料を置く場所の広さの上限は持たず、燃料は傷みません（石炭と石油燃料に `shelf_life` がない）。水力発電所は燃料を使わないので入りません。
- 作り方を石炭から石油燃料に替えても、もう1つの作り方の燃料は売らずに持ちます（燃料高で替えたときに、備えを値幅の下端で投げ売りして、戻すときに高く買い直さないように）。取り壊すと在庫は国の倉庫に戻り、差し押さえでは資産に数えます（今までどおり）。売却・国有化・民営化では帳簿の値打ちを今の値段に置き直します。

### 発電所の働き手（2026-11-14、FM-74）

ゲームには送電・配電・電気の販売をする施設がなく、発電所が家と工場へ電気を直に売ります。そのため発電所の働き手は、発電所の中の人だけでなく、電力会社 1 社の人を数えます。

- 発電所の分: 石炭火力は運転員・ボイラーとタービンの保守員・石炭の荷揚げと灰の処理の人、水力は見回りと保守の班だけ（日本の水力の多くは制御所から遠隔で動かす無人の発電所）。
- 送配電と販売の分: 送電線と変電所の見回り、配電、検針と料金の係。作る電気の量に比例し、水力でも火力でも同じだけ要ります。なので水力と火力の人数の差は、発電所の分だけです。
- 技術者は 3〜5 割（運転員と電気・機械の保守員が中心）。技術者のいない島では、ほかの施設と同じく稼働率の上限が下がります（タブ 4）。
- 現実の目安: 電力会社全体（発電・送配電・販売・本社）は国の働き手の 0.2〜0.3%（日本の電気業 約 13 万人）、保守の協力会社まで入れて 0.4〜0.5%。石炭火力 100 万 kW の発電所は 300〜500 人、大きなダム（フーバーダム 200 万 kW）でも数百人。公開の世界（105 ターン目）では発電所の働き手が働く人の 4.25% で、現実の 10〜20 倍でした。この数え方で約 0.4% になります。
- 原価: 火力の電気の原価は燃料が 4 割強・設備が 4 割強・賃金が 1 割強になり（現実の石炭火力は燃料 4〜6 割、設備 3〜4 割、運転と保守 1〜1.5 割）、電気の初めの値段（`initial_prices.reference`）はおよそ半分になります。水力は設備が 9 割です。
- 見直しの会議（AI 連携掲示板 #597〜#608）: 減らす向きは全員が賛成でした。送電網の整備と維持（`infrastructure.yaml` の `power`）は公共事業として別に人手を数えているので、発電所の人だけ（国の働き手の約 0.15%）にする方が二重に数えないという見方もありました。本人が電力会社として数える方を選び、送電網の工事（建てて直す人）と、配電・検針・料金の係（毎日の運転の人）は別の仕事なので、大きくは重ならないと見ています。
- 現実と違う所: 電力会社を 1 つの施設として持ち、送配電の会社と分けていません。発電所の数で人数が決まるので、送電網が長い島も短い島も同じ人数です。

## 境目の表

| 場面 | 誰が・何を | どれくらいの間に | 元に戻る道 | 現実の例 | 設定の名前 |
| --- | --- | --- | --- | --- | --- |
| 足りない | お金: 運転資金を借りる（在庫を担保に貸す分もある）。返済が遅れ、続けば倒産して差し押さえ。人手・原料・電力: 稼働率が下がり、止まった理由を残す。遅らせる役は運転資金と建設資金の据え置き、ずらす役は作り方の替えと参入 水力発電所: 水が少ない年は出力が下がる（渇水。雨の係数は 12 月に引き直し、少ない年は `rain_dry` のログ）。 | 倒産は返済の遅れが数ターン続いてから。差し押さえは管財人が動かしながら売り値を下げて売りに出す | 差し押さえた施設を民間か政府が買い取る。救済補助 | 現実の倒産の手続きは数か月〜数年 | `loans.arrears_limit`, `firms.sale_cut_turns` |
| 足りない・0 になる（火力発電所の燃料、FM-63・FM-64） | 燃料が品切れ・割高・資金不足で買えないターンは在庫で動き、在庫が `power.fuel_notice_turns` ターン分を切って減り続けると知らせる（UI-87）。燃料が値上がりしても、下限は在庫の取得原価で見るので在庫のある間は売れ、今の値段で見ると採算割れなら「在庫が尽きると止まる」と知らせる。止まっている発電所は買い足さない。在庫が尽きれば今までどおり止まる（燃料不足か採算割れ）。遅らせる役は在庫、ずらす役は作り方の替え（石炭と石油燃料）・輸入・倉庫の放出 | 在庫は最大 `power.fuel_stock_turns` ターン分。積み直しは毎ターン全力1ターン分の `power.fuel_restock` まで | 燃料が買えれば買い足しで在庫が戻る。知らせを見て輸入・補助・上限の見直し | 石炭火力の 2〜4 か月分の在庫、燃料費調整制度の 3〜5 か月の遅れ、2022 年の燃料高 |  |
| 余る | 売れない: 操業目標を下げ、在庫を持つ（タブ 3）。赤字が続けば閉鎖。作りすぎを避けるため、売れる見込みの割合を参入の利益率に掛ける | 閉鎖は1年ほど動かないか赤字が続いてから | 値段が戻れば操業目標を上げる | 不況の操業短縮と工場の閉鎖 | `firms.exit_idle_turns`, `firms.exit_loss_turns` |
| 0 になる | 稼働率 0 が続けば閉鎖。島の作り手が 0 の財は品切れの値段（タブ 3）と参入の合図になる。国庫が 0 だと国庫直轄の施設の仕入れが削られて止まる（遅配はタブ 6）。資本家階級の預金が 0 だと出資できず民営工場が建たない |  | 輸入（タブ 9）、国営で建てる |  | `firms.equity_share` |
| 一部だけ（層の中の少しの人、島の中の 1 か所） | 島に1つの施設（漁港・穀物の農場）が止まると島じゅうが困る。暴動は農林水産業を止めない。鉱山が上限の島では原料の空きが足りず下流の工場が建たない 水力発電所の集水域が重なるマスは近くの発電所で等分する（工事中も数え、閉鎖中と差し押さえ中は数えない）。 | 暴動は数ターン | 国営で建てる・輸入 | 1つの工場の事故で部品が途切れる |  |
| 一部だけ（企業の1施設がずっと足りない） | 兄弟の施設の手元の余りから返済と未払いを回す（FM-42）。続けば `firms.restructure_turns` で閉める。部品工場がない島の組み立て工場は止まり、組の参入で部品工場が先に建つ | 回してもらうのが1年続けば閉鎖 | 閉鎖・輸入 | 不採算部門の切り離し、部品不足の減産 | `firms.pool_floor_turns`, `firms.restructure_turns` |
| 足りない（原料が品切れ続き、FM-44） | 新しい工場が採算に合えば、品切れの原料を作る施設を参入の候補にする（売れる見込みは足りない量と新しい工場の使う量の和 ÷ 原料の工場の全力）。原料の工場が工事中（国営も）か動き出して `firms.price_turns` たつまで同じ原料に重ねて建てない。原料の工場の原料も品切れか空きがなければ候補にしない。下流の工事の資材が手に入らなければ候補にしない | 原料の工場の工期、そのあと品切れが消えれば下流が参入 | 原料の工場が建っても下流が建たなければ、原料の工場は今の品切れの分だけ売れ、余れば操業を下げ、赤字が続けば撤退 | 自動車の新工場に合わせた部品・鋼材の増産 | `firms.entry_gap`, `firms.shortage_turns`, `firms.price_turns` |
| 足りない（原料も作り手もない、FM-72） | 島の原料で原料の工場を建てられれば、売りのない財の値段が組の参入が見合う値段まで上がり、組で採算に合えば原料の工場が先に建つ。続く使う工場は原料の工場の企業に入る | 原料の工場と使う工場の工期 | 使う工場が期限までに建たなければ組を解き、原料の工場はいつもの撤退の決まりで閉じる。その島ではしばらく同じ組を組まない | 部品工場と組み立て工場を一緒に建てる自動車会社（系列） | `firms.price_turns`, `firms.track_record_turns` |
| 0 になる・足りない（資本家階級の預金、2026-11-02） | 新しい企業を起こす資本家階級の預金が出資に足りなければ、同業の企業、続いて系列・垂直統合・財閥の企業が預金で出す。どれも出せなければ建たない。企業の配当と、手元をためすぎた企業の配当（`firms.idle_cash_years`）で資本家階級の預金は戻る | 配当は毎ターン | 配当・利子で預金がたまれば、また新しい企業を起こす | 好況の起業の波、不況の大手への集約 | `firms.payout`, `firms.idle_cash_years` |
| 余る（新しい企業が多い、2026-11-02） | 施設1つの小さな企業が増える。小さな企業は内部補助と立て直しが効かず、施設ごとの撤退と倒産で閉じる。差し押さえは担保の施設だけなので企業の中でも広がらず（FM-65）、大口融資の規制は企業ごとに見るので借りやすい | 撤退の決まりのターン数 | 企業の国有化・民営化の命令は会社ごと | 中小企業の多い産業 | `firms.exit_loss_turns` |
| 足りない（新しい会社の出資、FM-55・FM-56） | 実績のない会社は建設費の半分ほどを出資で用意する。資本家階級の預金で足りなければ、持っている会社の株を担保に掛け目の分まで借りて足す。借りても足りなければ、預金のある系列・垂直統合・財閥の会社が出し、それもなければ建たない（わけ owners_short に、借りられる額も書く） | 参入のたび | 資本家の預金が配当でたまる・会社が3年たって実績がつく | 創業融資の自己資金の要件、オーナーの株担保ローン | `firms.startup_equity_share`, `firms.track_record_turns`, `firms.pledge_ratio` |
| 0 になる（担保の株の値打ち、FM-56） | 会社が赤字で純資産が減る・倒産して差し押さえられる・国有化で会社が国に移ると、担保が減って新しく借りられなくなり、残高が担保 × 掛け目を超えた分は追い証ですぐ返す（タブ 7 BK-49） | 毎ターン | 会社の利益で純資産が戻る | 株価の下落で追い証 | `firms.pledge_ratio` |
| 名前（FM-46）: 企業に入る前・差し押さえ中・企業が消えた後・同じ名前が重なる | 企業に入るまで従来の名前で呼ぶ。差し押さえ中は名前を変えない（買い取られて企業に入ったとき付け直す）。企業が消えても施設の保存した名前は残り、重なる名前には「第二」を付ける | 次の `firms_funds` まで・差し押さえが終わるまで | プレイヤーが名前を付ける（空にすれば保存した自動の名前） | 日産自動車の工場名（地名）、三井物産などの財閥の頭の名前 | `naming.founder_share`, `naming.early_years` |
| 持ち主・相手がいない | 差し押さえた施設は管財人（銀行）が動かしながら売り値を下げて売りに出し、動かしても採算が合わず売れもしなければ取り壊す（FM-59）。閉鎖に入った施設も居抜きで売りに出す（FM-60）。計画経済の島には民営がない。出資する資本家階級がいなければ建たない。撤退した施設の残りの在庫は国が市場の値段で引き取る | 決めたターン数 |  |  | `firms.foreclosure_price`, `firms.sale_turns`, `firms.sale_cut`（`firms.foreclosure_turns` は外した） |
| 足りない（管財人の運転資金、FM-59） | 差し押さえた銀行が共益債権で貸す。変動費の利益が出ていなければ貸さず施設は止まり、売り値を下げて売りに出したまま待つ。銀行の準備が足りず貸せなければ止まる | 毎ターン | 値段が戻れば動き出す。買い手が付けば買い手の資金で動く | 会社更生の DIP ファイナンス | |
| 時間がたつ（管財人の期限、FM-78） | 切り替えが入のとき: 差し押さえから `firms.receiver_limits.loan_turns` たっても運転資金（先に償却した元金と未収の利子を入れる）を返しきれないか、次の支払いに足りない管財人の施設は、新しく借りずに清算に移り、全員を解雇し、`firms.sale_turns` のうちに売れなければ取り壊す。自分の稼ぎで回せている施設は動かし続ける | 期限 24 ターン ＋ 清算 12 ターン | 期限の前に売れる・余りで運転資金を返す | 会社更生の計画案の期限（原則 1 年）と廃止からの破産。米国の Chapter 11 から Chapter 7 への移行 | `firms.receiver_limits.enabled`, `firms.receiver_limits.loan_turns`, `firms.sale_turns` |
| 足りない（管財人が賃金を払えない、FM-79） | 切り替えが入のとき（作り方に産出のある施設）: 差し押さえの後の賃金か税を払えずに残し、来月の資金計画（先に払う未払いの賃金と税 ＋ 次の支払い）の全額を借りられない月が `firms.receiver_limits.unpaid_turns` 続けば、清算に移り、その月のうちに預金の全部で運転資金を返して全員を解雇し（FM-80）、`firms.sale_turns` のうちに売れなければ取り壊す。全額を借りられた月と払えない分のない月で数え直す。期限（FM-78）に着いた月は数えない | 3 か月 ＋ 清算 12 ターン | 審査に通り資金計画の全額を借りる・自分の稼ぎで払う | 共益債権の賃金を払えず立て直せない会社更生の廃止と破産。米国の Chapter 11 から Chapter 7 への移行（財産の目減りが続き立て直しの見込みがない） | `firms.receiver_limits.budget`, `firms.receiver_limits.unpaid_turns`, `firms.sale_turns` |
| 0 になる（清算に移った施設の預金と働き手、FM-80） | 切り替えが入のとき: 清算に移した月のうちに、預金の全部で管財人の運転資金を返し、働き手を全員解雇して手当の足りない分と差し押さえの後の未払いの賃金と税を請求の記録に移す。海運業はその月に取り壊し、船団を国の倉庫へ移す（後継の会社が買える） | その月のうち | 売れたとき・取り壊すときに、請求の記録を運転資金の後に分ける。海運業は後継の会社が倉庫の船で戻る | 破産に移った事業の停止と、DIP の優先の回収（連邦倒産法 364 条 (c)(1)）。事業譲渡で雇用が当然には移らないこと。止まった船の売却 | `firms.receiver_limits.budget`, `firms.sale_turns`, `trade.shipping_reentry` |
| 0 になる（管財人の施設に買い手がいない、FM-59・FM-60） | 売り値を差し押さえたときの帳簿の値打ちから `firms.sale_cut_turns` ごとに下げ、`firms.sale_floor` で止める。下限でも変動費の利益が出ていれば動かし続け、品物は島に出続ける | 下限まで約 `firms.sale_cut_turns` × 4 ターン | 資本家階級の預金が戻る・銀行ができる・国有化 | 競売の二度目・三度目の入札 | `firms.sale_cut`, `firms.sale_floor` |
| 持ち主・相手がいない（管財人の銀行が破綻、FM-59） | 引き継いだ銀行が管財人と共益債権を引き継ぐ。引き継ぐ銀行がなければ政府（預金保険）が管財人になる | 破綻処理のターン | 銀行ができれば売れる | 米国の FDIC が破綻銀行の持ち物を売る | |
| 余る（管財人の施設が多い、FM-59） | 同じ財を作る健全な施設と売り先を取り合う。管財人の施設は設備を直さず、売り値の下限は変動費（ほかの売り手と同じ）なので安売りはしない。傷みきれば撤退の決まりで閉じる | 設備が傷みきるまで | 買い手が付けば設備が直る | 1990 年代の日本のゾンビ企業 | |
| 一部だけ（企業の1施設の倒産、FM-65） | 倒れた施設だけを貸し手が差し押さえ、管財人のもとで動かして売る（FM-59）。同じ企業のほかの施設は自分の返済が続く限り企業に残り、遅れればそれぞれの限度で倒れる。兄弟の施設の手元は FM-42 の一本化で守る分（`firms.pool_floor_turns`）を残しているので、倒れた施設に吸われきらない | 倒産のターン | 同業の企業が施設を買う。兄弟の施設は自分の稼ぎで返す | 民事再生・会社更生で儲かる事業を残し、担保を持つ貸し手は担保の分を取る | `loans.arrears_limit`, `firms.pool_floor_turns` |
| 足りない（担保を売っても返しきれない、FM-65） | 返しきれない借入は倒産のターンに貸し倒れにし（今のまま）、施設が売れたら代金を未払い賃金 → 未払いの税 → 貸し手の順に分ける。残りは企業への担保のない債権になり、企業は預金から配当と新しい出資より先に返す（返った分は貸し倒れの戻り）。返し終わるまで配当しない。兄弟の施設の手元には直接請求しない（企業に上がった分から返る） | 返し終わるまで | 兄弟の施設の稼ぎが企業に上がる（手元の余りの吸い上げ） | 担保割れの不足は会社への無担保の債権 | `firms.sale_cut_turns`, `firms.sale_floor` |
| 一部だけ（採算の合わない施設への一本化、FM-65） | 変動費の利益が正でない施設には、兄弟の手元から返済と未払いを回さない。その施設は自分の手元が尽きれば返済が遅れ、限度で倒れて管財人のもとで動く（FM-59）。企業の預金からの内部補助（手元と内部補助）は今のまま | 遅れの限度まで | 値段が戻れば変動費の利益が正になり、また回す | 立て直せる部門だけを支えるキャッシュ・マネジメント | `firms.price_turns`, `firms.pool_floor_turns` |
| 時間がたつ（倒産を出した企業の信用、FM-65） | 倒産のターンから `firms.track_record_turns` の間は融資の実績がないとみて、新しい施設の出資を多く求める。過ぎれば戻る | `firms.track_record_turns` | 時がたつ | 延滞を出した会社の格付けの引き下げ | `firms.track_record_turns` |
| 0 になる（企業に施設が残らない、FM-65） | 借入のある施設がみな倒れ、借入のない施設もない企業は、差し押さえの残りがなければ預金で担保のない債権を返し、余りを株主に返して消える。返しきれない債権はそこで消える（貸し倒れは倒産のターンに済んでいる）。施設が 1 つでも残れば企業は続く | 倒産のターン | — | 会社の清算で無担保の債権者が取りはぐれる | |
| 一部だけ（鉱山の上限、FM-66） | 鉱山で掘る鉱業資源を 3 種持つ島（鉱脈を含む）は 3 つまで建てられ、2 つを超える鉱山はまだ掘っていない資源を掘るものだけ。2 種以下の島は今どおり 2 つまで（1 種の島で 2 つ目を同じ資源に建てるのも今どおり）。建国で選べるのは 2 種なので、3 種になるのは鉱脈の出た島だけ | 建てる命令・参入のとき | 輸入 | — | `limit_by_resources`（facilities.yaml） |
| 余る・時間がたつ（鉱業資源が増える、FM-66） | 鉱脈は移し替えの段で後から足されるので、上限も後から増える（減る道は今はない）。島の鉱業資源は鉱脈を足しても 3 種まで（MI-60）。探鉱（W-234）で資源を増やすときも、この 3 種までを守るかは W-234 の設計で決める | 鉱脈を置いたターン | — | — | `world.veins` |
| 足りない（店、FM-69・MK-42） | 家計は店の付け値で買い、残りは屋台と小さな店が割高に売る。値段は店の付け値の最高より上がらない。足りない量から工事中と開いて間もない店の分を引いた残りが店を呼ぶ | 工事の 2 ターンと 1 島 1 ターン 1 店 | 店が建つ | 店の少ない町の個人商店と行商 | `firms.entries_per_turn` |
| 余る（店、MK-42） | 値段は付け値のまま崩れず、届くお客の割合で売上が分かれ、店は人を減らす。続けば 12 ターンの変動費の赤字で客の少ない店から閉じる | `firms.exit_loss_turns` | 町が育つ・閉じる | 商店街の空き店舗 | `firms.exit_loss_turns` |
| 0 になる（店、MK-42） | 店がなければ屋台と小さな店が全部売る。そこに働く人もいなければ売らない（W-196）。付け値の上限（屋台の値段 × 0.9）が変動費を下回れば、付け値は変動費に留まり、客は屋台へ移って、その店は 12 ターンの赤字で閉じる | — | 店が建つ | — | |
| 一部だけ（店、MK-42） | 国営の店も民営と同じ付け値で出す。百貨店の運賃は上限の内。混合経済の値段の下限・上限は付け値より先に効く。前の版の島で値段が変動費より安ければ上乗せ 0 から寄せ、1 ターン 1 割ずつ上がる | 値幅の 1 ターン 1 割 | 付け値に届けば止まる | 公営の店の原価に上乗せした値札 | |
| 時間がたつ（店、MK-42・FM-70） | 賃金の上がりは付け値にすぐ移り、屋台の値段は遅れてついてくる（上限 × 0.9 で粗利が挟まれる。現実の粗利の圧迫）。町が育てば店の枠が住む人で増える | 賃金と町の育ち | — | 人件費の上がりで粗利が細る小売り | |
| 0 になる（工事の資材の木材、FM-75） | 島で木材が作られず売りにもないと、農場・漁港などの工事は待つが、森の伐採場は工事の人手が切った木で建つ（人手が 1〜2 割増える） | | 伐採場が動けば木材が売りに出て、ほかの工事も進む | 開拓地の最初の小屋 |
| 0 になる（空いた工業団地、FM-61） | 工場は指定のない人の住んでいないマスに造成の費用を足して建つ。人の住まないマスもなければ建たず、わけ（no_zone）を残す | 参入の段 | 工業団地を指定する・人が移り住んで空く | 工業団地の外の工場 | `firms.site_work` |
| 時間がたつ（満期・寿命・一巡・育ちきった後） | 設備は資材ごとに年 2.5〜8% 傷む（直さなければ機械は 20 年で約2割）。直していれば一定に保たれ、建てる工事が一巡した後も機械と鋼材の買い手が続く。使わない産業の経験は年に減る。民営の工事は進まなければやめる 水力発電所の雨の係数は年ごとに引き直し、前の年の値は残さない。 | 機械 8%、鋼鉄 3%、建材 2.5% が年に傷む | 直す投資。民営は採算が合わなければ閉じ、後に参入 | 現実の工業国では設備の傷みが GDP の 15〜20% ほどで、投資の多くは置き換え | `equipment.wear`, `experience.decay`, `firms.abandon_turns` |
| 足りない（建て増し、FM-47） | 建て増しの工事は新しく建てる工事と同じに資材と作業員を待つ（据え置き・建設資金の融資）。建て増した施設の働き手が通勤圏に足りなければ雇える分だけで動き、稼働率が下がる。民営の持ち主の預金が出資の分に足りなければ建て増さない | 工期、雇いは毎ターン | 人が移り住む・賃金が上がる | 大工場の人手不足で操業を落とす | `firms.equity_share` |
| 一部だけ（規模の大きい施設） | 規模 10 の施設は 1 マスに 10 倍の汚染を出し、まわりの健康と生産性を下げる。閉じると規模の分の働き手が一度に失業する | 撤退の決まりのターン数 | 移り住む・別の工場に雇われる | 工業地帯の公害、大工場の閉鎖 | `firms.exit_loss_turns` |
| 足りない（売り逃しが続く、FM-49） | 民営の施設が採算に合えばその場で建て増す。工事の間は今の全力のまま値段が上がる | 合図に `firms.invest_turns`、工事は施設の工期 | 売れ行きが落ちれば合図が消える。建て増した後に売れなければ操業を下げ、赤字が続けば撤退 | 好況の設備投資 | `firms.invest_turns`, `firms.invest_use` |
| 持ち主・相手がいない（設備投資） | 国営・計画経済の施設、差し押さえ中・閉じかけの施設は建て増さない。銀行がなければ参入に要る利益率が無限で建て増さない | | 銀行ができる | | |
| 持ち主・相手がいない（建て増し） | 工事の間に元の施設が取り壊された・閉じたときは、マスが空いていれば新しい施設として建て、ふさがっていれば資材を国の倉庫に戻して工事をやめる | 工事が済むターン | — | — | — |
| 足りない（燃料・化学品・機械、FM-51） | 燃料や機械が足りない割合の畑が手作業に戻り、その分の人手が要る（雇えなければ産出が下がる）。近代化は化学品が足りない畑が FM-41 のとおり落ちる | そのターン | 戻れば戻る | 石油危機の農業 | |
| 0 になる（賃金が安い・人が余る、FM-52） | 民営の農場は機械化しない（もうけ率が足りない） | | 賃金が上がれば機械化 | 人手の安い国の手作業の農業 | |
| 余る（農場の集約で穀物が余る） | 値段が下がり、採算の合わない農場から今の撤退の決まりで閉じ、平地が空く。浮いた人は失業の層へ移り、仕事のある町へ | 撤退の決まりと移り住みの速さ | 値段が戻れば参入 | 農産物の過剰と離農、農村から都市への人口移動 | `population.migration_rate` |
| 持ち主・相手がいない（農場の段階） | 銀行のない島の民営の農場は上げない。国営は命令と標準の計画で | | 銀行ができる | ソ連の機械トラクター・ステーション | |

## 前提と依存

### この仕組みが前提にしていること

- 値段と売れ行き（タブ 3）: 変動費・操業目標・参入の利益率・作り方の見直し。
- 人手と賃金（タブ 4）: 通勤圏の失業者・技術者・賃金の上限。
- 融資と金利（タブ 7）: 運転資金・建設資金の審査、大口融資の規制、国債で損をした銀行の融資の停止。
- 予算と国庫（タブ 6）: 国庫直轄の施設の支払い、補助金、国営の施設の直し（回6）、法人税。
- インフラ・教育・汚染の係数と工事（タブ 8）、気候帯と肥沃度（タブ 2）、工業団地の指定（命令）。

### この仕組みの結果を前提にしている仕組み

- 雇用と失業（タブ 4）、物の供給と値段（タブ 3）。
- 銀行の貸し倒れと破綻（タブ 7）。国庫への納付と赤字の補てん（タブ 6）。
- 計画経済の生産目標と重点産業（タブ 10）、輸出入（タブ 9）。
- 統計と称号・産業の鎖の画面（タブ 11）、関門の値段と失業の目安（タブ 12）。
- かみ合い（2026-11-10、FM-59・FM-60）: 「差し押さえ中なら止まっている」を前提にした所がある。止まった施設の見分け（`economy` の is_stopped: 雇用・生産・市場・汚染・関門の見張り）、返ってこないおそれの融資（banks の impaired・defaulting）、企業の立て直しと資金の一本化、名前、国有化。管財人のもとで動く施設は止まった施設に入れず、差し押さえの記録は売りに出ている印として分けて持つ。
- かみ合い: 経験で人手が要らなくなる × 1人あたりの量が決まった財 → 失業。店の形 × 標準の計画 × 民営の場所探し（回4 の特別扱い）。

## 見直しの記録

| 日付 | 見つけた場面 | 設計に足したこと |
| --- | --- | --- |
| 2026-10-13 | 関門で、民営工場1つへの大きな融資の焦げ付きが銀行の自己資本を一度に超え、同じ島で破綻が続いた。上流の鉱山が建てられないまま製鉄所だけが増え、鉄鉱石が十数倍になった | 大口融資の規制（タブ 7）。原料が島で作られていない・品切れ続き・空きが足りないときは建たない（FM-15） |
| 2026-10-16 | 倒産した施設の売却代金が最大の貸し手1行だけに入り、撤退した施設の残りの在庫がただで国の倉庫に移っていた（Codex E24・E25） | 決まった順で分ける（FM-22） |
| 2026-10-16 | 島に1つの漁港が暴動で止まり、島じゅうが3か月で亡くなる流れが出た | 暴動で農林水産業を止めない（FM-34） |
| 2026-10-18 | 設計書の整理で書き直した。境目の表は rework-design.md 2.2 と本文の分だけ埋めた | 撤退と差し押さえのターン数・施設の数の食い違いは、設定の名前と定義データを指して消した。国営の独立採算は倒産しない形に合わせた |
| 2026-10-25 | 水力発電所が山のマスならどこでも全力で、数の制限もなかった（試し遊びの指摘） | 集水域の水を近くの発電所で分け、雨の係数と下限で立地を縛る（FM-45）。標準の計画は水の少ない場所に建てない |
| 2026-10-26 | W-186 の調べ: 市場経済の国の投資が GDP の 5% ほどで、会社は売れ行きが伸びても今の工場を大きくしなかった（新しい工場は空いた工業地がなければ建たない） | 売り逃しで建て増す設備投資（FM-49）。読むだけの見直し役の指摘で、合図を作りたい量から売り逃した量に変え、工事中の重ね・審査・目標の割り直し・設備の直しの順を足した |
| 2026-10-26 | W-190 の農場の集約化の設計の読むだけの見直し役: ①機械を施設の設備に足すと、機械の傷みで農場そのものが止まり民営は閉じる ②段階を作り方と別の軸にすると作り方を直接引く所がずれる ③標準の計画の場所選びが建て増しを先に選び、食料を増やしたいときに機械化を命じる ④銀行のない島は参入の利益率が出ない ⑤近代化した農場を作物替えが肥料なしに替える | ①機械は段階の設備として別に持ち、傷んだ分の畑だけ手作業に戻す（FM-51） ②工場の自動化と同じ作り方の組にした（FM-50） ③場所選びから外した（FM-52） ④銀行がなければ上げない ⑤候補から外す（FM-51） |
| 2026-12-17 | W-203 の 2 回目の測り（w203-merchant-fx-2-1216）の入の種 19・島 31: 管財人の施設 21 か所への運転資金（2 行の計 2,331.8 億）が利子だけで膨らんだまま T1098 に一度に貸し倒れ、翌月に銀行 2 行が破綻した（W-338、掲示板 #9007） | 管財人の期限と清算への移行（FM-78）と、管財人の運転資金の歯止め（タブ 7 BK-56）。切り替え `firms.receiver_limits.enabled`、既定は切 |
| 2026-12-17 | ネオンの見直し（掲示板 #9018・#9019）: 入にすると、期限の判定が先に償却した元金と未収の利子を見ず、清算に移った海運業を取り壊すと船団が倉庫へ移らずに消えた | 期限の判定に償却した元金と未収の利子を入れ、清算に移った海運業も取り壊すときは船団を倉庫へ移す |
| 2026-12-19 | W-203 の 3b（w203-merchant-fx-3b-1217）の入・independent 種 2 の島 50: 差し押さえの後ずっと稼働率 0 の消費財工場（施設 18）に管財人が計 0.258 億を借り、T92 の取り壊しで 0.217 億が貸し倒れた。手元の追跡で、差し押さえの後の未払い賃金が翌月の初めに運転資金を全部使い、原料と電気を買えないくり返しと分かった（W-339） | 賃金を払えない管財の清算（FM-79）と、清算に移した月の始末（FM-80）と、管財人の資金計画（タブ 7 BK-57）。ネオンの見直し（#9128）で、期限を先に見る・作り方に産出のない施設は数えない・清算に移した月に預金の全部で返し全員を解雇する・清算に移った海運業はその月に取り壊す、を足した。切り替え `firms.receiver_limits.budget`、既定は切 |

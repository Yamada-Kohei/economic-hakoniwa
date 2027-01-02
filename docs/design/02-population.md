# 2 島と町と人口

世界マップと島（形・地形・気候帯・肥沃度）、建国の流れと建国直後の島、首都と地名、町（住宅）の段階と育ち方、人口（食料と飢え・生まれる人と亡くなる人・島の中の移り住み）、幸福度、汚染と災害、国をまたぐ移民を扱います。家計の層と買い物はタブ 4、移民の受け入れと出国の政策はタブ 10、インフラと教育はタブ 8、行政力はタブ 6、絵の見え方はタブ 11 にあります。

## コードの場所と試験

- 建国と地形: `hakoniwa_core/founding.py`（`auto_terrain`・`found_island`・`place_start`）、`hakoniwa_core/geo.py`、`hakoniwa_core/nature.py`、名前は `hakoniwa_core/naming.py`
- 人口・飢え・幸福度・町: `hakoniwa_core/modules/population/`（`food_need`・`hunger_step`・`birth_rate`・`death_rate`・`happiness`・`happiness_parts`、段 `population` と `housing`）
- 病院（PO-76）: 届いた割合は `hakoniwa_core/economy/health.py` の `reach`（亡くなる割合に掛けるのは `hakoniwa_core/modules/population/` の段 `population`）、建てるマスの勧めは同じ所の `best_sites`、技術者の賃金は `hakoniwa_core/economy/engineer_pay.py` の `public_pay`（まだ開いていない病院の見込みは `outlook`）、全力で動かす 1 か月の費用は `hakoniwa_core/economy/public_cost.py` の `month`（標準の計画の予算と、国庫の取り置きが同じ数を使う）、施設は `packs/base/data/facilities.yaml` の `hospital`、画面は `server/web/hospitals.py`。子育ての手当（PO-77）: `hakoniwa_core/economy/family.py`（段 `payroll` が `pay` を、段 `population` が `birth_factor` を呼ぶ）
- 島の中の移り住み: `hakoniwa_core/economy/households.py` の `move_people`。強制移住: `hakoniwa_core/modules/population/relocation.py`（命令 `force_relocate`。W-286）。補償つきの立ち退き: `hakoniwa_core/modules/population/eviction.py`（命令 `evict`。W-287）。国をまたぐ移民: `hakoniwa_core/modules/migration/`（段 `migration`）
- 汚染と災害: `hakoniwa_core/modules/events/`
- 試験: tests/core/test_founding.py、tests/core/test_migration.py、tests/core/test_forced_relocation.py、tests/core/test_eviction.py、tests/core/test_hospital.py、tests/core/test_child_allowance.py、tests/core/test_rules.py

## つながり

- 前提にしていること: 食料と町の資材が市場に出ること（タブ 3・5）、人手の足りない施設（タブ 4・5）、電力と教育（タブ 8）、警察と移民の政策（タブ 10）、為替（タブ 9）。
- 前提にされていること: 雇用と家計の層（タブ 4）、食料・消費財・電力の需要（タブ 3）、政情（タブ 10）、自然条件の係数（タブ 5・8）、国際収支（タブ 9）、関門の目安（タブ 12）。
- 詳しくは下の「前提と依存」。

## 決まりの一覧

| 番号 | 決まり（一行） | 状態 | 設定の名前 | 試験 |
| --- | --- | --- | --- | --- |
| PO-01 | 世界は区画の格子で、区画の数は島の数（目安 `world.default_islands`）のおよそ `world.cells_per_island` 倍。1 区画に 1 島で、距離は区画の距離 | 決定 | `world.cells_per_island`, `world.default_islands` | tests/server/test_phase3_2.py::test_world_and_founding_cells_show_climate |
| PO-02 | 1 つのアカウントで持てる島は 1 つ。同じ IP からの重複登録はサーバーの設定で止め、IP はハッシュで決めた期間だけ持つ | 決定 | （サーバーの設定） | tests/server/test_phase1.py::test_founding_creates_one_island_per_user, ::test_signup_is_limited_per_ip |
| PO-03 | 島は `island.size` 四方の中に描き、縁の 1 マスは海。陸地は `island.land_min`〜`island.land_max` マスで、同じ国の離れ小島も描ける | 決定 | `island.size`, `island.land_min`, `island.land_max` | tests/core/test_founding.py::test_shape_rules, ::test_islet_can_be_founded |
| PO-04 | 地形（海・浅瀬・平地・森・山）は描いた形と種だけから自動で配り、`founding.terrain_edits` マスまで描き直せる | 決定 | `founding.sea_terrain`, `founding.coast_terrain`, `founding.base_terrain`, `founding.land_terrain`, `founding.terrain_edits` | tests/core/test_founding.py::test_auto_terrain_is_deterministic_and_keeps_shape, ::test_auto_terrain_stays_put_when_land_is_added |
| PO-05 | 鉱業資源は石炭・原油・鉄鉱石・石材・ボーキサイトから `founding.max_resources` まで選ぶ。鉱山と油井は 1 国に持てる数の上限がある（`facilities.yaml` の max_per_island） | 決定 | `founding.max_resources`, `world.sample_resources` | tests/core/test_founding.py::test_plan_problems |
| PO-06 | 気候帯は世界マップの行を `climate.zones` の順に `climate.shares` で分け、島の気候は区画で決まる。倍率は `climate.yaml` にあり、0 の作り方はその島で使えない | 決定 | `climate.zones`, `climate.shares`, `climate.blend_turns` | tests/core/test_phase3_2.py::test_climate_decides_which_recipes_an_island_can_use, ::test_upgrade_gives_old_islands_a_climate_and_blends_it_in |
| PO-07 | 肥沃度は平地のマスに `climate.fertility` の幅でまとまりで配り、農場と牧場の産出に掛ける。汚染のあったターンが 1 年分たまるごとに下がる | 決定 | `climate.fertility`, `climate.fertility_cell`, `climate.fertility_terrain`, `climate.fertility_loss`, `climate.fertility_floor` | tests/core/test_phase3_2.py::test_fertility_is_spread_on_plains_in_patches, ::test_pollution_wears_fertility_down_to_the_floor |
| PO-08 | 首都は建国で選ぶ。候補は中央省庁を建てられる地形で、周りの陸地が多く、海から `founding.capital_margin` 以上離れたマスを優先する | 決定 | `founding.capital_margin` | tests/core/test_founding.py::test_start_island |
| PO-09 | 首都のマスには中央省庁が建ち、政治体制に応じた建物の見た目になる。体制を変えると、建て替えが済むまで前の体制の建物のまま | 決定 | （`regimes.yaml` の capital_building） | tests/server/test_web.py::test_map_api_capital_buildings, tests/core/test_phase3_4.py::test_amendment_starts_a_transition_and_rebuilds_the_capital |
| PO-10 | 政治体制（2 軸）と経済体制（市場・混合・計画）を建国で選び、初めの施設の持ち主を経済体制に合わせる（`regimes.yaml` の owner と state_owned） | 決定 |  | tests/core/test_founding.py::test_owner_follows_economy |
| PO-11 | 国名・首都名・通貨名と記号・国家元首の名前は建国で入れ（長さの上限は `founding.name_max`）、地名の作風を 22 から選ぶ（既定は `naming.place_style`） | 決定 | `founding.name_max.country`, `founding.name_max.capital`, `founding.name_max.currency`, `founding.name_max.currency_symbol`, `founding.name_max.leader`, `naming.place_style` | tests/core/test_founding.py::test_place_names_follow_style_and_capital |
| PO-12 | 地名は島を `naming.place_block` マス四方の区画に分けて作風で自動で付け、首都の区画は首都名。命令で変えられ行政力を使わない。町には名前を付けない | 決定 | `naming.place_block` | tests/core/test_rules.py::test_rename_place, tests/core/test_orders.py::test_renames_do_not_use_admin_power, tests/core/test_founding.py::test_housing_has_no_name_and_admin_has_no_place |
| PO-13 | 建国直後の島は `start_island.yaml` に従い、首都の町・周りの村・初めの施設・送電線・倉庫の資材と国の穀物の備蓄を置き、初めの施設には最初のターンに全力で動ける投入財を倉庫から渡す（発電所の燃料は `founding.power_fuel_turns` ターン分） | 決定 | `food_reserve.turns`, `founding.power_fuel_turns` | tests/core/test_founding.py::test_start_island |
| PO-14 | 初めの施設のうち `fit` を書いたものは、数を要る量に合わせる: 食料は建国の住民の食べる量、原料はそれより前に置いた施設が全力で使う量で、その島の生産性（気候・肥沃度・経験と、建国の後に置く道路・教育の初めの値）の見込みの産出から、残りが施設 1 つの産出の `founding.fit_share`（食料は 0 で切り上げ、原料は 0.5 で四捨五入）以上ある間だけ置く。飢饉の備えは余分の農場でなく国の穀物の備蓄（タブ 6 FS-15） | 決定 | `founding.fit_share` | tests/core/test_founding.py::test_start_island, tests/core/test_recession_round1.py::test_start_facilities_fit_the_need |
| PO-15 | 建国のお金は、建国の国債 → 家計への給付 → 出資 → 銀行の国債買い、の順の仕訳で作る。額は `founding.money` と、建国の予算・失業手当・教育・道路・技術者の設定で決まる。一般の層の預金は家計が持っていたい額「(1 − c1) ÷ c2 × 建国の使う額」（c1 は初めの預金金利で物価が動かないときの値） | 決定 | `household.layers.general.c1`, `household.c2`, `household.base_income`, `founding.money.owner_deposit`, `founding.money.treasury`, `founding.money.operating_turns`, `founding.money.bond`, `fiscal.unemployment_benefit`, `fiscal.budget.construction`, `education.start`, `education.start_school`, `education.start_budget_years`, `education.engineer_share`, `infrastructure.start_road` | tests/core/test_founding.py::test_start_island, tests/core/test_infrastructure.py::test_groundwork_sets_roads_water_school_and_engineers |
| PO-16 | 町（住宅）は自動で建つ施設 `housing.facility` で、段階（村・町・都市・大都市・高層都市・超高層）ごとの床の上限（最低の広さ `housing.space.min` で住める人数で書く）・見た目・床を足す資材・上下水道の条件は `settlements.yaml` にある。高層の2段階は、1km² あたりの延べ床が東京都の平均と東京 23 区ほどになる大きさ。見た目の段階は建った段階 | 決定 | `housing.facility`, `housing.space.min` | tests/core/test_playtest3_fixes.py::test_settlement_grew_is_logged_when_the_town_level_rises, tests/core/test_housing_floor.py::test_floor_defaults_to_the_level_cap_and_materials_follow_the_floor, tests/core/test_high_rise.py::test_two_high_rise_levels_sit_above_the_metropolis_and_cost_more_per_floor |
| PO-17 | 町ができる・床を足すのは、人手の足りない施設（店が雇いきれなかった集落を含む）の通勤圏で、近くの町の「望む広さでの空き」（床 ÷ 住む人の望む広さ − 住む人）と近くの仕事のない人では足りないとき。所得が伸びて望む広さが広がると、人が増えなくても町が育つ | 決定 | `labor.commute_radius`, `housing.fill_ratio` | tests/core/test_rules.py::test_housing_grows_near_vacancies_but_not_on_no_development |
| PO-18 | 床は段階の幅の `housing.floor_step` ずつ足し、段階の上限を超えるときに次の段階へ上がる（人数で上がるのでなく床で上がる）。新しくできる数と床を足す町の数は 1 ターンにそれぞれ上限まで。開発を止めたマスと指定したマスには建たない | 決定 | `housing.floor_step`, `housing.max_new_per_turn`, `housing.max_upgrades_per_turn` | tests/core/test_rules.py::test_housing_grows_near_vacancies_but_not_on_no_development, tests/core/test_housing_floor.py::test_next_floor_is_a_quarter_of_the_level_and_stops_at_its_cap |
| PO-19 | 床を足す資材は、市場・混合の国では、人手の足りない所で町を育てる分は一般の層が、住み替えの分は望む広さに足りない層（一般・技術者・資産を持つ層。失業している家計は買わない）が、それぞれ市場で買い（預金から出すのは手入れと頭金を合わせて層の預金の `household.housing_share` まで、代金の残りは住宅ローン。タブ 7 BK-47）、計画経済の国と国の命令では国が住宅費で買う（PO-55・PO-56）。資材の在庫は持ち主（家計・国）ごとに分ける。そろうまで床は増えない。次のターンに買うのは1か所分まで。2 ターン続けて足りなければ知らせ、段階が上がったターンに「発展」を知らせる | 決定（国が買う分は回2 で作る） | `household.housing_share` | tests/core/test_rules.py::test_housing_short_is_logged_after_two_turns, tests/core/test_playtest3_fixes.py::test_settlement_grew_is_logged_when_the_town_level_rises, tests/core/test_housing_floor.py::test_owners_buy_floor_with_their_own_savings_and_mortgage |
| PO-20 | 都市・大都市に育つには、そのマスの上下水道が `settlements.yaml` の water 以上要る。足りずに育たない町はマスごとに 1 度知らせる | 決定 |  | tests/core/test_balance_round4.py::test_autoplan_brings_water_to_crowded_towns |
| PO-21 | 村の仕事のない住民は自給の農業で自分の食べる分をまかない、市場で買わない。村のままでいられる人数は、自給できない段階のいちばん小さい人数の手前まで | 決定 |  | tests/core/test_balance_round3.py::test_subsistence_farmers_do_not_starve_when_the_market_has_no_food |
| PO-22 | 仕事のない人は毎ターン `population.migration_rate` の割合で、人手の足りない施設の近くの空いた町（近く、幸福度の高い順）へ移る。町が育つのはこの移り住みから | 決定 | `population.migration_rate` | （未確認） |
| PO-23 | 住民は 1 人 1 ターン `population.food_per_person` の食料を要り、家計の層ごとに市場で買う。買い方と家計の分け方はタブ 4 | 決定 | `population.food_per_person` | tests/core/test_rules.py::test_market_sells_food_to_households |
| PO-24 | 飢えの蓄えは層ごとの不足の月数 S で、S ← S + 不足 − `population.hunger.tolerance` − `population.hunger.recovery` × S。体の余力の分布を S が超えた人から、何か月かに分かれて亡くなる | 決定 | `population.hunger.tolerance`, `population.hunger.recovery`, `population.hunger.reserve`, `population.hunger.reserve_spread`, `population.hunger.reserve_min` | tests/core/test_balance_round3.py::test_hunger_stock_builds_up_slowly_and_recovers, ::test_hunger_deaths_spread_over_months_weakest_first |
| PO-25 | 飢えるのは市場で食料を買う人で、お金のない家計（失業している家計）から。蓄えは市場で買う人と畑で食べる人で分けて持ち、行き来した人の分は人数で混ぜる | 決定 |  | tests/core/test_balance_round4.py::test_people_back_from_their_fields_do_not_carry_the_market_hunger |
| PO-26 | 飢えている間は幸福度が蓄え 1 か月分ごとに下がり、子が生まれにくくなる。飢えで亡くなった人は別に数え、毎ターン統計とターンログに出す | 決定 | `population.happiness.hunger`, `population.happiness.hunger_max` | tests/core/test_balance_round4.py::test_population_grows_by_births_without_jobs_and_hunger_holds_births |
| PO-27 | 飢え始めたら、国の要約と注意に「どの層が・なぜ買えないか（物がないのか、お金がないのか）」と亡くなるまでの危うさを出す | 決定（Codex の直しの束で作る） |  | （未確認） |
| PO-28 | 食べ物が買えないと、村の働き手は前のターンに食べられなかった割合だけ仕事を休んで畑に戻り、市場に食べ物が戻れば `labor.back_to_work` ずつ仕事に戻る | 決定 | `labor.back_to_work`, `population.hunger.tolerance` | tests/core/test_balance_round4.py::test_villagers_go_back_to_their_fields_when_food_cannot_be_bought, ::test_hungry_villagers_feed_themselves_instead_of_working, ::test_food_makers_hire_people_back_from_their_fields |
| PO-29 | 家計の飢えの蓄えが `population.hunger.flee` を超えている間、そのターンに食べられなかった割合の町の人が、空きのある近い村へ移って自給する（村のままでいられる人数まで） | 決定 | `population.hunger.flee` | tests/core/test_balance_round4.py::test_town_people_flee_to_villages_after_months_of_hunger, ::test_town_people_flee_only_as_far_as_the_villages_stay_villages, ::test_jobless_town_households_flee_while_others_still_eat |
| PO-30 | 生まれる割合は式 `birth_rate`（`population.births`）で、学んだ人の割合と層の実質の所得が上がるほど下がる。仕事がなくても増える | 決定 | `population.births.high`, `population.births.low`, `population.births.education`, `population.births.income`, `population.births.income_floor` | tests/core/test_balance_round4.py::test_births_fall_with_education_and_income |
| PO-31 | 亡くなる割合は式 `death_rate`（`population.deaths`）で、食事の質と上下水道で下がり、人が密に住むマスほど上がる。飢えで亡くなる人は別 | 決定 | `population.deaths.base`, `population.deaths.food`, `population.deaths.water`, `population.deaths.crowd` | tests/core/test_balance_round4.py::test_deaths_fall_with_food_and_water_and_crowding_raises_them |
| PO-32 | 生まれたマスに住む所がなければ島の空いた町へ移り、どこにも空きがなければ消えずに詰めて住む（過密）。過密の度合いで亡くなる割合が上がり、生まれる割合と幸福度が下がる。自給の村があふれた分は近い町へ出る。年齢の層は持たない | 決定 | `population.overcrowding.deaths`, `population.overcrowding.births`, `population.happiness.crowding`, `population.happiness.crowding_max` | tests/core/test_round5_village.py::test_births_are_kept_when_every_home_is_full, ::test_overflow_beyond_a_village_goes_to_the_nearest_town, ::test_crowding_lowers_happiness_and_immigration_room |
| PO-33 | 人口の増減は家計の層の人数に比例して割り振り、資本家階級は割合を上限に、暮らせる人数まで（タブ 4 LB-42）。層を移る人は 1 人あたりの預金を一緒に持つ（層の決まりはタブ 4） | 決定 |  | （未確認） |
| PO-34 | 幸福度は式 `happiness`（`population.happiness`）で層ごとに出し、人数で平均する。食料・働き口・電力・食事の質・衣料・ぜいたく品・上下水道・教育・住まいの広さ（PO-53）の項目と、汚染・実質賃金・物価・飢え・遅配の減点 | 決定 | `population.happiness.base`, `population.happiness.food`, `population.happiness.jobs`, `population.happiness.power`, `population.happiness.food_quality`, `population.happiness.clothing`, `population.happiness.luxury`, `population.happiness.water`, `population.happiness.education`, `population.happiness.pollution_per_point`, `population.happiness.real_wage_per_point`, `population.happiness.real_wage_max`, `population.happiness.inflation_threshold`, `population.happiness.inflation_per_point`, `population.happiness.inflation_max`, `population.happiness.arrears` | tests/core/test_phase3_4.py（幸福度の上限）, tests/core/test_playtest3_fixes.py::test_happiness_weight_change_is_announced_once |
| PO-35 | 前のフェーズから移し替えた島は、幸福度の重みをその時の重みから `population.blend_turns` かけて移し、移し始めのターンに 1 度知らせる | 決定 | `population.blend_turns`, `population.happiness_phase1`, `population.happiness_phase2`, `population.happiness_phase3_1`, `population.happiness_before_housing` | tests/core/test_playtest3_fixes.py::test_happiness_weight_change_is_announced_once |
| PO-36 | 汚染は施設が稼働率に応じて `facilities.yaml` の pollution の量を radius に広げ、毎ターン計算し直す。幸福度を汚染 1 あたり減らし、農場と漁港の産出と肥沃度を下げる | 決定 | `population.happiness.pollution_per_point`, `infrastructure.pollution_floor`, `climate.fertility_loss` | tests/core/test_phase3_2.py::test_pollution_wears_fertility_down_to_the_floor |
| PO-37 | 災害は 1 島 1 ターンに `disasters.rate` の確率で起き、施設 1 つが種類ごとの `halt_turns` の間止まる。マスごと消える災害はない | 決定 | `disasters.rate`, `disasters.kinds` | tests/core/test_rules.py::test_disaster_halts_a_facility, tests/core/test_playtest3_fixes.py::test_disaster_on_a_facility_without_a_tile_names_no_position, tests/core/test_balance_round6.py::test_a_disaster_does_not_shorten_a_longer_halt |
| PO-38 | 国をまたぐ移民は、暮らしの見込み V（実質賃金 × 仕事の見つかる割合 × 食べられた割合）の対数の差から費用を引いた分に応じて、組の人数 × `migration.response` が移りたいと思う | 決定 | `migration.response`, `migration.cost`, `migration.distance_cost`, `migration.floor`, `migration.ties` | tests/core/test_migration.py::test_people_move_to_an_open_island_with_their_deposits |
| PO-39 | 動く組は仕事のある一般の家計・失業している家計・技術者の家計で、資本家階級は動かない。行き先は差の比で分かれ、どこも受け入れなければ留まる | 決定 |  | tests/core/test_migration.py::test_nobody_moves_while_every_island_is_closed |
| PO-40 | 受け入れは 1 年に住民の上限（既定 `migration.default_cap`）と町の空きまでで、多ければ比例して分ける。受け入れと出国の政策、体制ごとの違いはタブ 10 | 決定 | `migration.default_cap` | tests/core/test_migration.py::test_jobs_mode_admits_only_as_many_as_the_vacancies |
| PO-41 | 出国を止められた人のうち国境（`migration.border` × 警察の充足）をすり抜けた人は出ていき、残りは「出られない人」として政情の目標を下げる | 決定 | `migration.border`, `migration.trapped`, `migration.trapped_max` | tests/core/test_migration.py::test_a_ban_traps_people_and_lowers_stability |
| PO-42 | 移った人は行き先の層と空いた町に入り、預金を元の島の通貨のまま持って行く（資本取引が禁止なら政府のもの）。飢えの蓄えと教育水準は人数で混ぜ、出身の島ごとに記録する | 決定 |  | tests/core/test_migration.py::test_closed_capital_controls_leave_the_deposits_to_the_state |
| PO-43 | 移った人のうち働いている人は賃金の `migration.remittance` を元の島の一般の家計へ送る。同郷のつながりは年に `migration.ties_decay` 薄れ、元の島が良くなれば同じ式で帰る | 決定 | `migration.remittance`, `migration.ties_decay` | tests/core/test_migration.py::test_migrants_send_money_home_and_return_when_home_gets_better, ::test_turns_with_open_borders_keep_the_books |
| PO-44 | 二国の間の移動の自由の協定と、難民を受け入れる約束は、条約の命令として結べるようにする | 決定（フェーズ4 で作る） |  |  |
| PO-45 | 長く操作しない島は自動で消さず休止のまま残し、管理者が管理画面で扱う。ゲームが動かす AI 国家は置かない（外の AI が遊ぶ入り口は別） | 決定 |  | （未確認） |
| PO-46 | 飢饉で村へ逃れた人は、町で食べ物が買え、町に人手の足りない仕事があれば、1 ターンに決めた割合ずつ町へ戻る | 決定 | `population.hunger.return_share` | tests/core/test_balance_round7.py::test_people_who_fled_to_villages_return_when_towns_need_workers |
| PO-47 | 標準の記念碑は 10: モノリス・建国記念碑・平和記念碑・戦いの碑・慰霊碑・元首の像・労働者の像・展望塔・帳簿の碑・検証の碑。それぞれ建てられる条件があり（モノリスだけ条件なし）、効果は観光の魅力だけ。碑文は自動の文に遊ぶ人が 1〜2 行足せる（1 行 40 字まで）。モノリスと自作以外は 1 つの国に 1 つまで | 決定（4-1 ④） | `monuments.founding_turns`・`monuments.peace_turns`・`monuments.cenotaph_dead`・`monuments.ledger_turns`・`monuments.verification_turns` | tests/core/test_monuments.py, tests/server/test_monuments.py |
| PO-48 | 自作の記念碑はモノリスと同じ条件で、絵を遊ぶ人が上げる（国旗と同じ守り）。管理者が隠せる。絵は国のページとマスの欄に出る（島の地図の絵はどの自作の碑も共通の石碑） | 決定（4-1 ④） |  | tests/server/test_monuments.py::test_custom_monument_image_is_png_or_provisional_and_can_be_hidden |
| PO-49 | 国の大きさの倍（段6 A3、W-85）: マス1つ・施設1つの表す大きさを `scale.people` 倍（20）にする。定義データと game.yaml は倍 1 の大きさで書き、読み込むときに大きさに比例する数（町に住める人数・初めの人口・施設の働き手と投入と産出と材料・インフラの資材と人手・学校の定員・陸の部隊の兵と装備・輸送船の積める重さ・平均賃金の何倍で書いた額など）だけを掛ける。1 人あたりの量・賃金・値段・率・ターン数・マスの数・軍艦は変えないので、失業・物価・税の割合は倍 1 と同じ形になる。役所の公務員 1 人あたりの行政力は倍で割る。倍は世界ごとに決まり（サーバーの世界の拡張欄 `scale`）、倍を入れる前の世界は倍 1 のまま続く | 決定 | `scale.people` | tests/core/test_scale.py::test_scale_multiplies_sizes_but_not_per_person_amounts, tests/core/test_scale.py::test_founding_population_follows_the_scale, tests/server/test_world_scale.py::test_old_world_without_scale_loads_at_one |
| PO-50 | 家の傷みと手入れ（W-186 の直し 回3）: 町の家は年に `housing.wear` ずつ傷み、傷んだ分の資材（持っている床 × 床 1 つあたりの資材 × 傷んだ割合）を、育つより先に家計の買った資材から使って直す（足りない分は次のターンに預金から買う）。傷みが `housing.livable` を下回った町は、その割合で住める上限が下がる（育つかどうかの目安と画面は元の上限）。家の値打ちは傷みの割合×持っている床の資材の値打ちで、資材の量は前の 5 倍（命令なしの 48 ターンの測りで、家の値打ちが年の GDP の 7〜9 割。前は 2 割足らず） | 決定（回3） | `housing.wear`, `housing.livable`, `settlements.yaml` の materials | tests/core/test_recession_round3.py::test_houses_wear_and_lose_room_only_below_the_livable_line |
| PO-51 | 延べ床（W-190・W-201）: 町のマスは延べ床を持ち、最低の広さ `housing.space.min` で住める人数の単位で数える。人が入れるか・あふれるか（移り住み PO-22、飢饉の逃げと戻り PO-29・PO-46、生まれた人の行き先と過密 PO-32、移民の受け入れ PO-40、村のままでいられる人数 PO-21）は床で見る。床はマスだけが持つ（層は床を持たず、層の 1 人あたりの広さは PO-52 でマスの床から分ける。住宅ローンは今までどおり層の預金・ローンと同じ割合で人と一緒に層を移る）。前からある世界の町の床は今の段階の上限。層ごとの床の持ち分の帳簿（家賃・払い下げの割り振り）は、必要になった回で持つ（W-210） | 決定 | `housing.space.min` | tests/core/test_housing_floor.py::test_floor_defaults_to_the_level_cap_and_materials_follow_the_floor, ::test_the_world_runs_with_floors_and_the_books_balance |
| PO-52 | 望む広さと住み替え（W-201）: 層の望む広さは `housing.space.base` ×（層の実質の所得の倍率）^`housing.space.elasticity`（最低の広さより下げない）。層の 1 人あたりの広さは、マスの床 × 傷みの割合を、そこに住む層の人数 × 望む広さの重みで分けて出す。望む広さに足りない層は、足りない床の `housing.space.move_rate`（毎年引っ越すか建て替える世帯の割合）を毎ターン買って住むマスに床を足す。広すぎても売らず壊さない。建国の町は建国の住民が望む広さで住める床を持つ。失業している家計は住み替えの資材を買わず、広さの足りなさは幸福度に残る | 決定 | `housing.space.base`, `housing.space.elasticity`, `housing.space.move_rate` | tests/core/test_housing_floor.py::test_desired_space_rises_with_real_income_and_never_below_the_minimum, ::test_layers_share_a_tile_by_persons_times_their_desired_space, ::test_layers_short_of_floor_add_it_a_little_each_turn_from_bought_materials, ::test_without_materials_the_need_is_written_per_layer_and_capped_at_a_year |
| PO-53 | 幸福度の住まいの広さ: 層ごとに min(1, 1 人あたりの広さ ÷ 望む広さ) × 重み `population.happiness.housing`。重みは土台から移し、重みの合計は変えない。前の世界は PO-35 と同じく `population.blend_turns` かけて移し、移し始めに知らせる | 決定 | `population.happiness.housing`, `population.happiness.base`, `population.happiness_before_housing` | tests/core/test_housing_floor.py::test_housing_term_lowers_happiness_by_its_weight, ::test_old_worlds_move_to_the_new_happiness_weights_and_say_so_once |
| PO-54 | 高層化（W-190）: 大都市から上（高層都市・超高層）へは、そのマスの通勤圏に新しい町を置ける空いた平地がないとき（土地が足りない）か国の命令（PO-55）のときだけ床を足す。空いた平地があれば近くに村を置いて横に広がる。上下水道の条件は PO-20 と同じ | 決定（仮: 地価の代わり、W-206。命令の道は PO-55 の回で） | `labor.commute_radius` | tests/core/test_high_rise.py::test_a_metropolis_does_not_grow_high_while_there_is_empty_land_to_spread_to, tests/core/test_high_rise.py::test_a_metropolis_grows_high_when_no_empty_land_is_left_and_water_allows, tests/core/test_high_rise.py::test_a_dry_metropolis_waits_for_water_before_growing_high |
| PO-55 | 国の命令「住宅を建てる」（W-190）: 町のマスか空いた平地を選び、足す床（次の段階まで、または床の数）を決めると、国が住宅費（タブ 6 FS-26）で資材を市場で買って床を足す（公営住宅）。国の床は国の持ち分として持ち、所得の低い層から（失業 → 一般）望む広さに足りない分を埋める形で割り当て、住む層は家賃（FS-27）を国庫に払う。手入れは国が住宅費から。開発を止めたマスと指定したマスには建てない。町を取り壊すと（撤去・立ち退き）、そのマスに並んでいた工事は取り下げる（2026-12-21、W-287 のネオンの見直し #9627。残すと同じターンの住宅の段が更地に町を建て直していた） | 決定（W-190 の回2 で作った。家賃を命令で決めることは次の回） | `fiscal.budget.housing`, `housing.public_rent` | tests/core/test_public_housing.py::test_build_housing_checks_the_site_and_the_target, tests/core/test_public_housing.py::test_build_housing_on_empty_land_founds_a_town_of_public_floor, tests/core/test_public_housing.py::test_a_high_rise_order_ignores_the_empty_land_rule_but_still_needs_water, tests/core/test_eviction.py::test_removing_a_town_drops_its_public_housing_works, ::test_demolishing_a_town_drops_its_public_housing_works |
| PO-56 | 計画経済の国営住宅（W-202）: 計画経済の国では家計は住宅の資材を買わず住宅ローンも借りない。町ができる・床を足す・手入れの資材は国が住宅費で買い、床は国の床として層の人数に比例して割り当て、住む層は家賃を払う。住宅費が足りなければ町は育たず、空きがなければ過密になる（ソ連の住宅の待ち列）。体制が変わっても床の持ち主はそのまま（払い下げは後回し W-207）。前からある計画経済の世界の家計の床は家計のまま | 決定（W-190 の回2 で作った。標準の計画の住宅費と、0 のまま町が要るときの知らせは次の回） | `fiscal.budget.housing`, `fiscal.budget_planned.housing`, `housing.public_rent` | tests/core/test_public_housing.py::test_public_builds_use_the_state_stock_and_a_new_village_is_public, tests/core/test_public_housing.py::test_in_a_planned_country_households_buy_no_housing_but_in_a_market_one_they_do |
| PO-57 | 飢えている家計（前のターンに食べきれなかったか飢えの蓄えが残る層）は、売りに出ていない食料のそれぞれを、それだけ売りに出ていれば買った量まで「買いたい量」に出す。一般の層は、食べ物が買えずに畑に戻った働き手とその家族（PO-28）の分も足す。差し押さえ中か閉鎖の途中の施設は、品切れの値段の上がりを止める「作り始める値段」に数えない | 決定（2026-11-02） | `population.food_per_person` | tests/core/test_famine_recovery.py::test_hungry_households_want_any_staple_when_no_food_is_on_sale |
| PO-58 | 飢えの蓄えが、次のターンに全部食べれば 0 に戻る大きさ（`hunger_step(S,0)=0`）なら、知らせ・市場の買い上がり・移民の見方では飢えていないとみなす。幸福度の減点は量のまま | 決定（2026-11-05） | `population.hunger.tolerance`, `population.hunger.recovery` | tests/core/test_famine_recovery.py::test_hunger_stock_controls_market_and_migration, tests/core/test_famine_recovery.py::test_still_hungry_uses_recovery_settings, tests/server/test_codex_turn300_fixes.py::test_hunger_notice_ignores_recovered_stock |
| PO-59 | 幸福度の内訳（W-172）: 式 `happiness` は項目ごとの点を返す式 `happiness_parts` と、点を前から順に足して丸め、0〜体制の上限に収める所に分ける（値は分ける前と同じ）。層とマスの点を幸福度と同じ人数の重みで混ぜ、統計 `happiness_part.<項目>` に書く。上限で切った分（cap）・0 まで補った分（floor）・丸めの端数（rounding）はマスごとに分けて足す（上限のマスと 0 のマスが打ち消し合わない）。内訳を全部足すと幸福度になる | 決定（2026-11-14） | `population.happiness` | tests/core/test_happiness_parts.py |
| PO-60 | 強制移住（W-286）: 権威主義・全体主義の国（体制の特色 `forced_relocation`）は、命令 `force_relocate` で、住める数を超えて住む人（住宅地のないマスは全員）を、指した今ある町へ移せる。自分で選ぶ形は置かない（空きのある町へは人が自分で移る）。住める数を超えて入れてよく、超えた分には過密の決まりがそのまま効く。自給の村へは村のままでいられる人数まで。運ぶ費用は 人数 × 平均賃金 × min(`freight.max_rate`, `freight.per_step` × 道のり) を国庫から運送業へ。命令のターンはどのマスにもいない（働かない）で、消費と人口の段の初めに着く。直近 12 ターンに移した人の住民に対する割合を、出国を止められて出られない人の割合に足して政情の目標から引く（上限は合わせて一度だけ。タブ 10 PL-05）。幸福度には足さない。1 ターンの上限は置かず、新しい死亡の決まりは足さない | 決定（2026-11-16） | `freight.per_step`, `freight.max_rate`, `migration.trapped`, `migration.trapped_max` | tests/core/test_forced_relocation.py, tests/server/test_order_confirm.py::test_forced_relocation_shows_both_towns_cost_and_stability |
| PO-61 | 自給の農業ができる村かを、建った住宅地の段階で決める（W-272。PO-21・LB-26）: マスの人数だけで毎ターン決めると、町の下限の前後のマスは人数のわずかな上下で村と町を行き来し、仕事のない人が自給の農家と失業者を行き来した（LAN の写しを 30 ターン回すと 8001 は 16 マスで 27 回、8003 は 8 マスで 21 回。8003 島 3 の 1 マスは自給 0〜19,352 人・失業者 1〜10,093 人を行き来。quick の 1 本で 111 マス 296 回）。設定が入なら、住宅地の建ったマスは建った段階（床を足す工事でしか変わらない）だけで決め、人数は見ない（2026-11-24 会議 #4109。前は人数が村の住宅地の上限を切った町を村に戻していたが、48,000〜50,000 人の帯で失業が固定し、帰農で 48,000 を割った所でまた一度に数え直すため、人数の幅をやめた。人の減った町の仕事のない人は PO-64 の帰農で村へ移る。建て替え・格上げで段階が変わるときの一度の入れ替わりは意図した動き）。住宅地のないマスは前の印を引き継ぐ（村から町へは人数が町の下限に届いたときだけ移り、町の印は人がいなくなるまで残す。固定の幅は持たない）。印は雇用の段と記録の段の初め（失業者の層の数え直しの前）に書き直す。切なら印を書かず、今までどおりマスの人数で毎ターン決める。現実には、村か町かはその時々の人数ではなく土地の使い方で決まり、市の扱いも人口が下限を一時切っただけでは戻らない | 決定・実装済み（2026-11-19 掲示板 #1653・#1693。設定 `population.farming_by_housing` で切／入。2026-11-22 に既定を入にしたが、同じ日に会議 #2351〜#2369 で、確かめが済むまで切に戻した。2026-11-24 測りの 3 回目と既定入の判定の測り（会議 #4215・#4220）の後、PO-65 と共に既定を入にした（会議 #4567。マスを持たない施設（お店）の倒産の率は種 2 だけでは +0.092 で種の揺れ 0.090 を 0.002 超えたが、2 種の計（+0.025）は揺れの内なので例外として通した（#4393）。入の後の見張りは 13-decisions の同じ日の行）） | `population.farming_by_housing` | tests/core/test_farming_by_housing.py |
| PO-62 | 町のマスでも、仕事のない人が少しずつ自給の農業に戻れる（W-272）: 採らない。町の下限の前後で仕事のない人が自給と失業を行き来する件（PO-61 の代わり）として、町の雇われない人の一部が毎ターン通勤圏の空き地の区画へ畑に戻る形を試した。A/B の線（待ち・残り・往復の固定）は満たしたが、畑の人が賃金も手当もなく食べ物も買わないので、お金の回る経済が縮んだ（none 種 1 の 50%: 仕事のない人の全体 0.44 → 0.57、家計の支出と預金 −30%、町の畑の人 500 万人）。最低限の分だけ作って売る形（PO-63）を足しても緩まず、農場の売れた量が 4 割減った | 採らない（2026-11-23 会議「W-272 PO-62 の A の比べの読み」、期限 11-24 12:00、x870-w272-po62-a-20261123.txt。PR #480 を閉じた） | — | — |
| PO-63 | 村の自給の農家が、食べる分と食べ物以外の最低限を買うお金の分だけ穀物を作って売る: 村の仕事のない働き手は、自分のマスの畑で、食べる分と最低限（衣料の傷んだ分の買い替え: `household.targets.clothing` × `household.clothing.wear` ÷ 12 か月）を買うお金の分だけ作り、一般の層の家計として前の値段の値幅の下端で市場に売る（売る量 = min(作れる量 − 食べる量, 人数 × 最低限の代金 ÷ 穀物の値段)）。作れる量は農場の既定の作り方（手作業）の産出 × 肥沃度 × 気候の倍率 × min(1, 働き手 ÷ 農場の働き手)で、土地で頭打ち。作れる量の残りは作らない（売れ残りを持たない、備えは今は入れない）。代金は一般の層の所得で、家計が作って売った分は GDP の生産の側に数える。現実の小農は作れるだけ作って売るのではなく、要る分が満ちると働く量を減らす（チャヤーノフの労働と消費の釣り合い）。作れるだけ売る形の見積もりは、余りが穀物の市場全体の約 4 倍になった。比べ（12 本）では、出した量の約 9 割が売れ、農場の売れた量 −5%、穀物の値段 −1〜3%、町の食費はほぼ同じ。見直しの合図は、作れる量が食べる量に届かないマスが出たとき、または作れる量 ÷ 食べる量が続けて下がったとき（比べでは 6.8 → 5.5 に下がった） | 実装済み・既定は入（2026-11-23 掲示板 #3309・#3324、2026-11-24 に既定を入: full で崩れ 466→462（帯の内）、食べ物以外の倒産は 4 組とも減、作れる量が食べる量に届かないマスは 0） | `population.subsistence_sales` | tests/core/test_subsistence_sales.py |
| PO-64 | 帰農: 町の仕事のない人が、空きのある村へ移り住んで自給の農業に戻る（W-272 ④）: 採らない。町の住宅地に住む仕事のない人とその家族のうち、働き口の近くの町へ移らずに残った人が、町行きと同じ `population.migration_rate` の枠で近い村へ移り住む形（行き先は、住む所の空き・village_size・村の土地が食べさせられる人数の小さい方まで）を、切り替え `population.return_to_land` で試した。測りの 2 回目で、帰農は村を埋めて町への格上げを呼び、村の農家を町の失業者に数え替えて、自給が 13〜17% 減り町の失業が 9〜10% 増えた（逆効果）。格上げの引き金は PO-65 で直し、村が町に育ったときの失業は PO-71（半農半町）で直したので、帰農は切のまま使っていなかった。元の考えは、人の減った町が町のまま失業者を抱えて縮み、その一部が少しずつ親類の村へ戻る形（2008 年の中国の出稼ぎの帰郷、戦後日本の帰農） | 採らない（2026-11-24 掲示板 #4109・#4164 で切のまま。2026-12-28 にプログラムからも消した。消した物の一覧は docs/plan/default-off-switches.md） | — | — |
| PO-65 | 村→町の格上げを、自給の人を外した望みで決める（W-272 ④）: 村の住宅地が町の段階へ育つ一段だけは、住む人が望む広さで使う床 want を want ×（1 − 自給の人 ÷ 人口）にして決める。空き求人で育つ所（fill_ratio との比べ）と住み替え（足りない床を足して段階をまたぐ所）の両方に同じ形で効く。町→市などほかの段は今のまま。自給の農家（村の仕事のない働き手とその家族）は町の仕事のために床を望むのではないので、帰農などで村に人が増えただけでは町に育てない。測りの 2 回目で、帰農が村を埋めて格上げを呼び、村の農家を町の失業者に数え替えて、自給が 13〜17% 減り町の失業が 9〜10% 増えた（帰農が逆効果）ための直し。戦前の日本や途上国の農村は、人が増えても農地を分けて村のまま暮らし、町になるのは商いと勤め口が集まってから | 実装済み・既定は入（2026-11-24 掲示板 #4164 で作り、測りの 3 回目（#4203。none 種 1・2 で違反・往復 0、格上げで町に移る自給の割合 0.45→0.12、町に残る仕事のない人 −23〜29%）と既定入の判定の測り（#4215・#4220。full の切と入）の後、PO-61 と共に既定を入にした（会議 #4567。マスを持たない施設（お店）の倒産の率は種 2 だけでは +0.092 で種の揺れ 0.090 を 0.002 超えたが、2 種の計（+0.025）は揺れの内なので例外として通した（#4393）。入の後の見張りは 13-decisions の同じ日の行）） | `housing.upgrade_without_subsistence` | tests/core/test_upgrade_without_subsistence.py |
| PO-66 | 計画経済の国の住宅計画: 計画経済の国では、家計の住み替え（PO-52）の代わりに、国が住宅費で、望む広さに足りない町に、住む人みな（失業している家計も）の足りない床の `housing.space.move_rate` を毎年（毎ターンその 12 分の 1）、国の資材から国の床として足す。足りない床の多い町から先に建て、建てられなかった分は年の分までためる。資材の注文はそのターンに建てる分だけ（ためた分をまとめて買わない。標準の計画はその 1 年分を住宅費に入れる）。国の借金の対年収入比が 1 年前より重い間は、国は住宅に新しく投じない（住宅計画の分と、人手の足りない所の建て増し・新しい村を止め、手入れと島からあふれた人の村は続ける。建てられなかった分はためる）。合図は本人の決めた国債の歯止め（財政再建）と同じ。1 回目の形は借金を見ず、1200 ターンの標準の計画で借金の線を越えた。収入の余りで建てる形も試したが、計画経済の島は建国の年から国営工場の分で支出が収入を上回り（plan 種 1 の 36 ターンで毎月の収入 1.7〜2.4 億に対し国営工場だけで 1.8〜3.1 億）、計画が一度も進まなかった。段階をまたぐときの上下水道と、空いた平地があるうちは高層にしない決まり（PO-54）は住み替えと同じ。切では、計画経済の国は人手の足りない所（PO-17）と島からあふれた時（分家と開拓）しか建てず、1200 ターンの標準の計画で計画経済の島の町が建国の数のまま人口が詰め込まれた（失業が 1〜4% 残ると空き求人で育たない） | 実装済み・既定は入（2026-12-02、スレッド「計画の国でも住宅が建つようにする」。測りで確かめる） | `housing.state_plan`, `housing.space.move_rate`, `fiscal.budget.housing` | tests/core/test_public_housing.py::test_the_state_housing_plan_adds_public_floor_where_space_is_short, ::test_the_state_housing_plan_orders_only_this_turns_materials, ::test_the_state_housing_plan_pauses_while_the_debt_grows_heavier |
| PO-67 | 手入れの資材の買い足し: 家の手入れ（PO-50）の注文は、在庫から使えた分も含めて、そのターンに傷んだ分の全部にする（次のターンに買う）。市場は建て増し（人手の足りない所・開拓・命令の工事・国の住宅計画）と住み替えの分と、手入れの分を合わせた量まで在庫をそろえるので、手入れが先に使っても建て増しの分が残る。手入れは前と同じく建て増しより先（家は傷まない）。切では、手入れが毎ターン先に建て増しの資材を使い、市場は建て増しの量までしか買い戻さないので、建て増しはいつも傷みの 1 ターン分だけ足りずに止まった（標準の計画の計画経済の島で、市場に木材と建材が売れ残っているのに資材不足のターンが 7〜8 割、市場・混合の島でも 3〜5 割。housing-1202）。1 回目の形（建て増しの資材を取り置いて手入れが手を付けない `housing.reserve_growth`）は、手入れの資材が買えないターンに家が傷み、命令なしの世界の混合の島で過密が 0 → 4.6〜7.5 万人に増えたので、この形に替えた（housing-plan-1202c） | 実装済み・既定は入（2026-12-02、スレッド「計画の国でも住宅が建つようにする」。測りで確かめる） | `housing.replenish_upkeep`, `housing.wear` | tests/core/test_public_housing.py::test_upkeep_orders_what_it_used_so_growth_materials_are_bought_back, tests/core/test_recession_round3.py::test_houses_wear_and_lose_room_only_below_the_livable_line |
| PO-68 | 空の町のそばに村を建てない: 計画経済の国が人手の足りない所（PO-17）で新しい村を建てるのは、通勤の範囲に誰も住んでいない町がないときだけ（市場・混合の国の村は人口が増えると埋まっていくので見ない。見ると命令なしの世界 600 ターンで市場の島の町が 110 → 87 に減り、1200 ターンで過密が出た。housing-plan-1202d）。切では、島に移れる人がいない（失業が少なく、詰め込みもない）のに大きな空き求人のそばに空の村が 3 ターンおきに並び続けた（plan 種 1 の計画経済の島で 1 か所の空き求人のそばに 10 か所。PO-67 で資材が買えるようになってから表に出た）。空の村は資材と手入れの分を使い、平地をふさぐ | 実装済み・既定は入（2026-12-02、スレッド「計画の国でも住宅が建つようにする」。測りで確かめる） | `housing.skip_beside_empty` | tests/core/test_public_housing.py::test_no_new_village_beside_an_empty_one |
| PO-69 | 村→町の一段を空いた求人に合わせる: 採らない。村の住宅地が町の段階へ育つ一段（空き求人で育つ所と住み替えの両方）は、村で自給の農業をしている働き手（村の仕事のない働き手）の決めた割合（0.5）に、通勤圏の空いた求人（施設の足りない人数 − 近くの町でもう仕事を探している働き手）があるときだけ進む形を、切り替え `housing.urbanize_jobs` で試した（村が町になると自給の農家はみな町の仕事を探すので、建国から 3 年で自給の農家が 9.4 万人から 4.8 万人に減り、仕事は 2 万人分しか増えず失業が 3% から 18% に上がった。NEC の 3 年の試し。町の仕事が見つからない間は村から町への移り住みが遅れるという、ハリス＝トダロの考え方）。測り urbanize-jobs-1206 は線 9 本のうち 8 本に届いた（2〜3 年目の失業 none 9.2→7.9%・plan 3.7→3.0%）が、none の 120 ターン目の実質 GDP が 0.968 倍で線の 0.98 に届かず、建国の 36 ターンだけ効かせる形と割合 0.25 でも戻らなかった。代わりに PO-71（半農半町）を入れた | 採らない（2026-12-06 13:10 本人のカード「別の直し方を探す」、スレッド「Steam を出す前の不具合直し」。2026-12-28 にプログラムからも消した） | — | — |
| PO-70 | 国の住宅の資材も国の倉庫から先に使う: 国の住宅（公営住宅）の次に要る資材（want と repair）のうち国の住宅の在庫に足りない分を、国の工事と同じく市場に出す前に国の倉庫から移す（「備蓄」の目安は残す）。倉庫の物は買ったときに支出に数えてあるので住宅費は払わない。切のままだと、倉庫の決まった売りと国の住宅の買いが同じ市場で政府どうしに約定し、売れた量の多くが自分の国の買いになる（ChatGPT の 36 か月の試しの No.36: 建材の売り 782.95 トンのうち 600 トンが政府の買い） | 実装済み・既定で入（2026-12-06、スレッド「Steam を出す前の不具合直し」。測り public-warehouse-1206 で線 8 本とも合格） | `housing.public_from_warehouse` | tests/core/test_public_housing.py |
| PO-71 | 半農半町: 村の住宅地が町の段階へ育ったとき、村の家はみな畑を持ったまま町になる（そのときのマスの人数を、畑を持っている人として `half_farming` に残す）。畑を持っている人のうち仕事のない人は自給の農家に数え（市場で食料を買わず、失業者に数えず、失業手当も受けない。PO-63 の余りの売りも続ける）、町の仕事を失った人も畑に戻る。毎ターン、仕事のある人とその家族の `give_up_months` 分の 1 が畑を手放し、手放した畑は戻らない（1 か月だけの雇い入れで一度に消えないよう、勤めが続いた分だけ少しずつ）。村に戻ったマスと人のいないマスでは消す。切だと、村が町になったとたんに自給の農家がみな町の仕事を探す失業者になり、町の仕事を失った人も畑に戻れない。建国から 3 年で自給の農家が 4.6 万人減ったのに仕事は 1.9 万人分しか増えず、失業が 3% から 18% に上がった（NEC の 3 年の試し）。現実でも、町になった所の家は畑を手放さず、町の仕事を見つけた人から勤めに出て、勤めが続いた家から畑を手放す（兼業農家・半農半工）。give_up_months は 24 | 実装済み・既定で入（2026-12-06、本人のカード「半農半町にする」。NEC の 3 年の試し、ChatGPT の 36 か月の試しの No.44・45。スレッド「Steam を出す前の不具合直し」。測り half-farming-1206 で線 9 本とも合格） | `population.half_farming` | tests/core/test_half_farming.py |
| PO-72 | 建国の繊維工場（2026-12-06、W-269。本人のカード「建国時の工場だけ（B）」と「寒い島は化学繊維で」）: 建国の初めの施設に繊維工場を 1 つ置く。綿の採れる島（温帯・熱帯）は綿から作る作り方で置き、その工場が全力で使う綿の分だけ綿の農場を `fit: inputs` で置く（1〜3。熱帯の農場 1 つは工場の使う量の倍ほど採れ、0〜3 では四捨五入で 0 になる国があった。12-07 の LAN の確かめ）。綿の採れない寒い島は化学繊維から作る作り方（化学品と電力。化学品は輸入か製油所から）で置く。`start_island.yaml` の施設に `if_climate`（書いた気候帯の島にだけ置く）を足した。工場がないと、建国から 1 年は世界のどこにも衣料の売り手がなく（海外の商人も衣料を売らない）、民営と標準の計画が工場を建てきるまでの 10 年ほど、家計の持つ衣料が目安の半分に落ちていた（測り w269-start-1206: 標準の計画・中銀独立の 1〜120 ターンで充足率 0.44〜0.59、6 割未満の島 25〜35 / 50）。どの国にも初めから服を作る産業はある。海外の商人に衣料を売らせる案（A）は、代金が島の外に消えて失業がやや増えるので採らなかった | 決定 | `founding.fit_share` | tests/core/test_founding.py::test_start_island_has_a_textile_mill, ::test_start_island_climate_must_exist |
| PO-73 | 建国の工場が持つ化学品（2026-12-20、W-200 の残り・台帳 C6）: `founding.carried_inputs` に書いた投入財（財ごとのターン数）を使う初めの施設は、その投入財をそのターン数分、倉庫を通さずに自分の在庫として持って建国する。今は化学品だけで、使うのは寒い島の化学繊維の繊維工場（PO-72）。建国のときは世界のどこでも化学品を作っておらず（製油所は建国の後に原油のある島に建つ。海外の商人も化学品は売らない）、標準の計画の 50 島（plan 種 1）で化学品が圏に初めて売りに出たのは T25。そのため市場経済の寒い島の民営の繊維工場は「原料待ち（化学品）」のまま 12 ターン動けずに T12 に撤退し（plan 種 1 で 9 島とも）、建ち直りは遅いか、96 ターンの内に建たない島もあった（台帳 C6 の調べ c6-dig-1220 の長い品切れのうち、衣料の作り手の撤退 68 件の 62 件が T12 に始まる）。発電所の燃料（`founding.power_fuel_turns`）と同じ、建国の後の世界が投入財を作り出すまでのつなぎ（30 ターンは現実の工場の在庫より多いが、世界の化学品が出るまで 25 ターンほどかかる）。試し（main ee3b9787、標準の計画 種 1〜4・96 ターン、30 ターン分）: 寒い島の衣料の買えた量÷買いたい量 0.59〜0.68 → 0.96〜0.97、96 ターン目に繊維工場のある市場経済の寒い島 7/9〜7/11 → 全島。世界の後半（T73〜96）の実質の産出は 4 本中 3 本で 1〜3% 低く、揺れか仕組みかは測りで確かめる。入にしたので入門の手引き（最初の1年）にも書いた。持って建国した化学品は、使ったターンの時価で在庫の減りとして損益に入るので、利益と法人税は膨らまない（膨らむのは、仕入れの払いがない分の手元の資金と純資産）。倉庫にある財を書いても倉庫からは渡さず（二重に持たない）、電力は書いても持たない。量は在庫の単位の整数に丸める（2026-12-21、ネオンの見直し #9583。今の設定では動きは同じ）。既定を入にする前に見た物（同じ見直し）: ①在庫は 30 ターンでは尽きず、測りの入の 16 本とも T114〜216 まで持った。尽きたときは、寒い島の民営の工場の半分ほどが止まる組もある（independent 種 2 で動く工場が 10/10 → 4/7） ②綿の作り方に替わった工場が手放した化学品は、switches-on2-1221 で T120 までは切と同じくわずか（6,685 → 10,108）、T121 からは切より少ない（438,283 → 279,912） ③手引きに一言（書いた） | 実装済み・既定は入（30 ターン分、2026-12-22 から、13 個を一緒に入にした測り switches-on2-1221 で線 4 本とも合格）。2026-12-20 に既定は切で作った（測り po73-founding-chem-1220（full 16 組 × 切／入、入は 30 ターン分）は線 5 本とも合格: 寒い島の衣料の買えた量が買いたい量の 6 割未満の島×ターン（1〜120）7,863 → 0（121 以降も 8,228 → 4,075）、温帯・熱帯の島 188 → 167、崩れ 381 → 369、実質 GDP 0.989 倍・人口 0.999 倍、物価指数の入÷切の中央値 1.011。市場経済の寒い島の建国の繊維工場は T24 に 0/114 → 114/114 が残った。2026-12-21 にネオンの見直し #9583） | `founding.carried_inputs` | tests/core/test_founding.py::test_cold_mill_carries_chemicals, ::test_carried_inputs_are_held_once_and_never_power |
| PO-74 | 補償つきの立ち退き（W-287）: 切り替えが入のとき、体制の特色 `compensated_eviction` のある国（民主主義）は、人の住む町を撤去（demolish）で取り壊せず、命令 `evict`（行政力 2・議会の過半数）で、国庫から補償を払ってから町と中の店を取り壊す。補償は ①家の補償: 家計の床（国の床を除いた分）の値打ち。床の資材（`settlements.yaml` の materials）を今の島の値段で数え、家の傷みの割合を掛けた額を、層が使う家計の床の割合で層へ ②店の補償: 町の中の民営の店（差し押さえ中を含む）の設備の帳簿の値打ちを、取り壊す前に店の口座へ（差し押さえ中の店は、補償と店のお金を、差し押さえを終えて管財人の運転資金 → 未払いの賃金と税 → 貸し手の順に払い、余りだけを元の持ち主へ。撤去で町と一緒に取り壊すときも同じ。2026-12-21、ネオンの見直し #9627） ③引っ越しの運賃: 強制移住（PO-60）と同じ式で、道のりはいちばん近いほかの町まで、運送業へ。国庫で払えない・首都・人のいない町・ほかに町のない島では断る。人のいない町は撤去できる。権威主義・全体主義の国は撤去も立ち退きも出せる。住んでいた人は今の取り壊しと同じく空きのある町へ移る。政情と幸福度には足さない。地価（W-206）と、借家人・生活の立て直し・営業を休む間・村の畑の補償は持たない（仮） | 実装済み・既定は入（2026-12-22 から、本人 12-21「適切なタイミングでオンにしてください」）。2026-12-20 に既定は切で作った（スレッド「台帳の次の作業を進める」。命令なしの国・NPC ユーザー・標準の計画は撤去も立ち退きも出さないので、測りでは使われない。ネオンの見直し #9627 を直し、確かめ #9646 で PR へ進めてよいとなった） | `housing.eviction.enabled`, `freight.per_step`, `freight.max_rate` | tests/core/test_eviction.py, tests/server/test_order_confirm.py::test_eviction_shows_residents_compensation_and_parliament |
| PO-75 | 貯金の尽きた失業者は、飢える前に村へ帰る（2026-12-30、台帳 W-446。切り替え `population.jobless_go_home`、既定は切）: 入なら、町の仕事のない人とその家族のうち、貯金が 1 か月分の食べ物の代に届かない家の割合の人が、空きのある近い村へ移って自給の農業をする。食べ物の代は、この月の所得（失業手当など。家族の支え合いは数えない）で足りない分だけを数え、足りていれば 0。割合は、層の貯金が足りない分の何か月分あるか m から、家ごとの貯金を平均 m か月の指数分布とみて 1 − exp(−1 ÷ m)（平均で 5 年分なら 1.7%、1 年分なら 8%、0 なら全部）。このターンに仕事の空いた町へ移った人は、次の月の雇い入れを待つので数えない。移る先と移れる人数、町へ戻る決まり（PO-46）は、飢えて逃れる人と同じ。LB-53（`household.food_from_savings`）と組で入にする。切なら、飢えの蓄えが `population.hunger.flee` を超えるまで町に残る | 実装済み・既定は切（切り替え `population.jobless_go_home`） | `population.jobless_go_home` | tests/core/test_jobless_go_home.py |
| PO-76 | 病院（台帳 W-510。本人のカード 2027-01-01 2:03「人口がもう少し増える形を、どれにしますか」→「病院と、子育ての手当」。切り替え `population.health.enabled`、既定は切）: 国が平地に建てる公務の施設を足す（学校と同じ作り。建て増しできる。民営は持てない）。職員（一般の人は島の平均賃金、医者の代わりの技術者はほかの施設が付けている技術者の賃金の平均）の賃金と、薬・包帯・食事の代わりの消費財を、年の予算の新しい項目「医療費」（`health`。建国の値は 0）から払う。病院 1 つ（全力）は住民 `health.capacity` 人までを受け持ち、`health.radius` マスまでのマスに届く。病院ごとに「受け持てる人数 × 稼働率 ÷ 届く範囲に住む人」を出し、マスごとに、届く病院の分を足したもの（1 まで）を医療の届いた割合とする。そのマスの亡くなる割合（食べ物の質・上下水道・混み合い・過密で決まる分。飢えと戦争は別）を、届いた割合 × `population.health.saves` だけ下げる。統計に、医療の届く人の割合と、病院で助かった人を出す | 実装済み・既定は切（切り替え `population.health.enabled`）。ネオンの見直しと測りの後に入にする | `population.health.*`, `fiscal.budget_items`（施設は facilities.yaml の hospital） | tests/core/test_hospital.py, tests/server/test_population_care_screens.py |
| PO-77 | 子育ての手当（台帳 W-510、同じカード。切り替え `population.child_allowance.enabled`、既定は切）: 命令 `set_labor_policy` の `child_allowance` で、子ども 1 人に毎月、平均賃金の何 % を払うかを国が決める（0〜`population.child_allowance.max`。建国の値は `fiscal.child_allowance`、0）。子どもの数は住民の `education.children`。所得の線も税も付けず、どの層の家計にも人数の割で払う。年の予算は持たず、失業手当と同じく要るだけを国庫から払い（タブ 6 FS-34）、国庫が足りなければ払えた分だけ。生まれる割合を（1 ＋ `population.child_allowance.births` × その月に実際に払えた率）倍にする | 実装済み・既定は切（切り替え `population.child_allowance.enabled`）。ネオンの見直しと測りの後に入にする | `population.child_allowance.*`, `fiscal.child_allowance` | tests/core/test_child_allowance.py, tests/server/test_population_care_screens.py |

### 仮の決まり

- 高層化の条件（PO-54）: 大都市から上へは「通勤圏に空いた平地がないとき」だけ育てる。地価と家賃の市場がないので、その代わりの目安（現実は地価が高い所ほど高く建てる）。地価を入れるときに外す（W-206）。
- 医療の薬（PO-76）: 薬の財は持たず、消費財で代える（学校の教材と同じ）。化学品で買う形は、化学品の売りが 1 つも無い国が多く、病院が開けないので採らない。薬を作る工場と貿易を足すときに外す。
- 医者（PO-76）: 技術者で代える。医者を別に育てる道を足すときに外す。
- 医療の効き目（PO-76）と子どもの数（PO-77）: 年齢の層を持たないので、医療はどの人の亡くなる割合も同じだけ下げ、子どもは住民の決まった割合（`education.children`）とみる。年齢の層を入れるときに、乳児と母親に効く形と、本当の子どもの数に替える。
- 立ち退きの補償（PO-74）: 家（建て直す値段から傷みを引いた額）・店の設備・引っ越しの運賃だけで、土地の値段と、借家人の補償・生活の立て直しの補償・営業を休む間の補償・村の畑の補償は持たない。地価と家賃の市場（W-206）を入れるときに土地の補償を足す。

初めの農場の数の仮（PO-14）は、施設の数を要る量に合わせる形と国の穀物の備蓄で外した（2026-10-26、W-186 の直し 回1）。

## 仕組み

### 世界と島

世界マップは区画の格子で、区画の数は島の数（目安 `world.default_islands`）のおよそ `world.cells_per_island` 倍とします。1 区画に 1 島が入り、島どうしの距離は区画の距離で測ります（移民の費用・貿易の航路に使う）。世界マップには島の形を 1 マス 1 ピクセルで描き、気候帯・貿易圏・港・航路を重ねます（タブ 11）。

島は `island.size` 四方のマスの中に描き、縁の 1 マスは海です。陸地のマス数は `island.land_min`〜`island.land_max` で、陸地はつながっていなくてよく、同じ国の離れ小島も描けます。離れ小島には送電線が海を越えないので、自前の発電所が要ります（タブ 8）。マスは地形・指定（工業団地・オフィス街・開発停止）・インフラの整備度・汚染・住民の数を持ちます（表の形は docs/architecture.md）。

1 つのアカウントで持てる島は 1 つです。同じ IP からの重複登録はサーバーの設定に従って止め、止め方の強さも管理者が決めます。IP はそのまま残さず、決めた期間だけハッシュで持ちます。長く操作しない島は自動で消さず休止のまま残し、放置された国は管理画面で命令の途絶えたターン数を見て管理者が休止・無人にします。枠が足りなければ管理者が島の数を増やします。新しい島の保護は管理者の設定で入れられますが、既定では守らず RP に任せます（フェーズ4）。ゲームが動かす AI 国家は置きません。AI が遊ぶ入り口は AI 用の鍵で、国に「AI」の印が付きます（タブ 11）。

### 建国の流れ

1. アカウントを作る。
2. 世界マップで空いている区画を選ぶ。区画の気候帯を画面に見せる。
3. 島の形を描く。陸地のマス数は上限と下限の間。地形は描いた形と種だけから自動で配り（海・陸地に接する浅瀬・平地を土台に、海から遠いマスから山、まとまりで森。割合は `founding.land_terrain`）、その後 `founding.terrain_edits` マスまで描き直せる。画面で見せた地形と建国後の地形は同じになる。
4. 鉱業資源を `founding.max_resources` まで選ぶ（石炭・原油・鉄鉱石・石材・ボーキサイト）。一括シミュレーションとサンプルの島は `world.sample_resources` の重みで選ぶ。
5. 首都のマスを選ぶ。候補は中央省庁を建てられる地形で、周りの陸地が多く、海から `founding.capital_margin` 以上離れたマス。
6. 政治体制（政治の仕組みと国家元首の形の 2 軸）と経済体制（市場・混合・計画）を選ぶ（体制の中身はタブ 10）。
7. 国名・首都名・通貨名と記号・国家元首の名前を入れ（長さの上限は `founding.name_max`）、地名の作風を選ぶ。
8. `start_island.yaml` の経済体制ごとの中身に従い、首都の町・周りの村・初めの施設・送電線・倉庫の資材を置く。

経済体制は初めの施設の持ち主を決めます（`regimes.yaml` の owner と state_owned。計画経済は国営、市場経済は民営、混合経済は基幹産業だけ国営）。政治体制は首都に建つ建物の見た目と、政情・命令の手続き（タブ 10）に効きます。建国の問題（形・資源・体制・名前・首都）は `hakoniwa_core/founding.py` がまとめて返し、建国の画面と試験の島づくりが同じ関数を使います。

### 気候帯と肥沃度

気候帯は世界マップの行を上から `climate.zones` の順（寒冷・温帯・熱帯）に `climate.shares` の割合で分け、島の気候は建国した区画で決まります。気候帯ごとの産出の倍率と家計の電力の倍率は `climate.yaml` にあり、作り方の factors に climate があるとき、作る物の倍率を生産性に掛けます。倍率が 0 の作り方（寒冷の綿など）は、その気候の島では使えません。寒冷の島は家計の電力の要る量が多くなります。前のフェーズから移し替えた島は気候帯を区画から決め、倍率を `climate.blend_turns` かけて効かせます。亜熱帯と季節は入れません。

肥沃度は、島を作るときに平地のマスへ `climate.fertility` の幅で `climate.fertility_cell` マスほどのまとまりで配り、作り方の factors に fertility がある施設（農場・牧場）の産出に掛けます。汚染のあるマスは、汚染のあったターンが 1 年分たまるごとに `climate.fertility_loss` 下がります（下限 `climate.fertility_floor`）。移し替えた島の肥沃度は 1 のままです。浅瀬を埋め立てた平地の肥沃度は `reclamation.fertility`（0.5。塩気のある土。タブ 8 の IN-45）で、戻りません。

### 首都と名前

首都は必ずあり、首都のマスには中央省庁（`government_office`）が建ちます。首都の建物の見た目は政治体制で決まり（`regimes.yaml` の capital_building。6 通りの描き分けはタブ 11）、体制を変えると中央省庁を建てるときの資材で建て替え、そろうまでは前の体制の建物のままです（手順はタブ 10）。首都の町は町の段階から始まり、育つほど公務員を雇いやすくなります。行政力（1 ターンの命令の数）は中央省庁の公務員の数で決まります（タブ 6）。

国名・首都名・通貨名と記号・国家元首の名前は建国でプレイヤーが決めます（通貨名は後から通貨改革として変えられる。タブ 7）。地名は島を `naming.place_block` マス四方の区画に分け、建国で選んだ作風（日本風・イギリス風・アメリカ風・ドイツ風・ロシア風・スペイン風・フランス風・イタリア風・中国風・韓国風・インド風・タイ風・マレー・インドネシア風・トルコ風・アラビア風・ペルシャ風・北欧風・オランダ風・ポーランド風・ギリシャ風・ブラジル・ポルトガル風・スワヒリ風。どれも実在の地名をそのまま使わず、その土地によくある頭と尾をつないで作る。材料は `naming.yaml`。作風ごとに民営の会社の名前の材料（創業者の姓と会社の形）も持つ）で区画ごとに自動で付け、首都のある区画は首都名にします。地名は命令「地名の変更」で付け直せ、名前の変更の命令は行政力を使いません。町（住宅）には名前を付けず、段階の表示名（村・町・都市・大都市）で呼びます。首都の名前はマスを押すと出ます。政府の建物は地名なしの「中央省庁」です。施設の自動の名前の作り方はタブ 5（作り直しはベータ版の前）。

### 建国直後の島と初期値

建国直後の島の中身は `start_island.yaml` にあります。首都のマスに中央省庁、周りに町の段階の住宅、少し離れて村、首都に近い建てられるマスから順に初めの施設（漁港・農場・火力発電所・消費財工場・林業場と、選んだ資源の鉱山や採石場）、倉庫の資材と国の穀物の備蓄（住民の食べる量の `food_reserve.turns` ターン分。タブ 6）、首都とつながる送電線です。初めの施設には、最初のターンに全力で動ける分の投入財を倉庫から渡しておきます。発電所は燃料を `founding.power_fuel_turns` ターン分持って建国します（現実の発電会社も燃料を1〜2か月分持つ。民営の発電所は国の倉庫から直には使えないので、商社の輸入や備蓄の放出（タブ 3 MK-39）までのつなぎ）。人口の規模は初版の 10 倍です（首都の町の人数は `start_island.yaml`）。

初めの施設の数は、決まった数でなく、建国の人口が食べる量・使う量とその島の出来高から決めます（PO-14。`start_island.yaml` の `fit`）。食料の施設（農場）は、漁港の見込みの産出を引いた残りがある間は置き（住民が飢えないように切り上げ。`founding.fit_share.food` 0）、林業場と石炭の鉱山は、それより前に置いた消費財工場と発電所が全力で使う木材・石炭に合わせます（残りが 1 つの産出の半分以上なら置く四捨五入。鉱山は半分の大きさがないので 1 つ）。見込みの生産性には、建国の後に置く道路と教育の初めの値を入れます（入れないと 1〜3 割低く見込み、施設を置きすぎた）。気候の悪い島は農場が多く、魚の多い島は少なくなります。前は農場を 3 つ置いていたので食べ物が 6 割余り、農場は 1 年目から 1〜2 割しか動かず、働き手が余っていました（W-186）。災害で漁港が止まったときの備えは、余分の農場でなく国の穀物の備蓄です（タブ 6 FS-15）。

初めの施設には繊維工場が 1 つあります（PO-72）。綿の採れる温帯・熱帯の島は綿から作り、工場の使う綿の分だけ（少なくとも 1 つ）綿の農場を置きます。綿の採れない寒い島の工場は化学繊維（化学品）から作り、化学品は輸入するか製油所から買います。気候帯で置く施設を分けるのは `start_island.yaml` の `if_climate` です。ただ建国のときは世界のどこでも化学品を作っていない（製油所は建国の後に建ち、海外の商人も売らない）ので、化学繊維の工場は、化学品を `founding.carried_inputs` のターン数分（2026-12-22 から 30、前は 0）、自分の在庫として持って建国します（PO-73）。

初めの施設の産業（農林水産業・消費財・電力・鉱業）は、島で昔から営んできた産業なので、経験の累積 `founding.experience_turns` から始めます（タブ 5 FM-31）。0 から始めると 1 年目に生産性が 15% ほど伸び、費用と値段が下がり続けました。

建国のお金と基盤は、建国と前のフェーズの世界の移し替えで同じ関数が作ります（`hakoniwa_core/economy/start.py`・`groundwork.py`）。初めの残高は仕訳の列として作るので、最初のターンから帳簿の確かめが通ります。順は、政府が建国の国債（期間 `founding.money.bond`）を出して中央銀行が引き受ける → 政府が家計の各層に建国の給付を払う（1 人あたり、一般の層は家計が持っていたい額、資産を持つ層は `founding.money.owner_deposit`、国庫は 1 人 `founding.money.treasury`）→ 銀行と独立採算の施設に持ち主が出資する（施設の手元資金は `founding.money.operating_turns` ターン分の支払い）→ 銀行が中央銀行から国債を買う、です（仕訳の中身と銀行の初めの値はタブ 7）。一般の層の持っていたい額は、使う額 C = c1 × 所得 + c2 × 預金（タブ 4）が所得と釣り合う預金「(1 − c1) ÷ c2 × 所得」で、所得は建国のときの使う額 `household.base_income` とみます（所得の約 10 か月分）。前は約 5 か月分で、1 年目に家計が使わずに貯め込み、需要が落ちました（W-186）。失業手当は建国のときから `fiscal.unemployment_benefit` で払い、年の予算は `fiscal.budget` と `education.start_budget_years` です（タブ 6）。生産の基盤は、教育水準 `education.start`、技術者は一般の労働者の `education.engineer_share`（と建っている施設が要る数の多い方）、首都の近くに `education.start_school` を建てた状態で 1 つ、施設と町のマスに道路 `infrastructure.start_road`、首都の近くのオフィス街に銀行と商社です（タブ 8・7・9）。これで建国直後のインフラと教育の係数はほぼ 1 になります。値段は定義データから「原価 + 1 割」で解き、昔からの産業は建国の経験の生産性で原価を割ります（タブ 3）。

### 町（住宅）の段階と育ち方

町は自動で建つ施設 `housing.facility` で、プレイヤーは施設としては建てられません（国が床を足す命令「住宅を建てる」は下の「高層化と公営住宅」）。段階は `settlements.yaml` の村・町・都市・大都市・高層都市・超高層で、段階ごとに床の上限（capacity。最低の広さ `housing.space.min` で詰めて住める人数で書く）・建物の高さ・床を足すときに使う資材（materials。段階の幅の分）・育つのに要る上下水道の整備度（water。都市から上）・自給の農業ができるか（subsistence。村だけ）を持ちます。マスは 15km 四方ほどで、大都市は 1km² あたりの延べ床が約 3.2 万㎡（神戸市くらい）、高層都市は約 20 万㎡（東京都の平均）、超高層は約 46 万㎡（東京 23 区）です。

町のマスは延べ床を持ちます（PO-51）。床は段階の幅の `housing.floor_step` ずつ足し、段階の上限を超えるときに次の段階へ上がります（見た目の段階は建った段階。人数では決めない）。「都市に発展しました」は段階が上がったターンに出します。人が入れるか・あふれるか（移り住み・移民・飢饉の逃げと戻り・生まれた人の行き先・過密・村のままでいられる人数）は床（最低の広さで住める人数）で見ます。現実でも、人は狭くても仕事のある町へ移り、詰めて住みます。

町ができる・育つのは都市の発展の段で、人手の足りない施設（工事中を含む。店が集落ごとに雇いきれなかった人数も含む）の通勤圏（`labor.commute_radius`）で住む所が足りないときです。足りない人数の多い所から見て、通勤圏の町の「望む広さでの空き」（床 ÷ 住む人の望む広さ − 住む人）と、もう近くに住んでいて仕事のない人で足りれば育てません。足りなければ、通勤圏の中で段階の上限に空きのある町に床を足し、足せる町がなければ空いた平地に村を新しく作ります。大都市から上へは、通勤圏に新しい町を置ける空いた平地がないときだけ床を足します（PO-54。土地が足りない所ほど高く建てる現実の形を、地価を持たない代わりに「空いた平地がない」で見る仮の目安。W-206）。

人手の足りない所がなくても、島の住む所の上限を超えて住む人（過密）が島の空きより多ければ、家計がいちばん過密なマスから `housing.settle_radius` マスの内の空いた平地に新しい村を開きます（分家と開拓。江戸の新田開発や分家に当たる。施設の通勤圏でなくてよい）。資材は村の materials（木材）で、町が育つときと同じく家計が買います。平地も木材もなければ開けず、過密が続きます。1 ターンに育つ数は `housing.max_upgrades_per_turn`、新しくできる数は人手の足りない所の分と開拓の分を合わせて `housing.max_new_per_turn` までです（人手の足りない所が先）。開発を止めたマスと、工業団地・オフィス街に指定したマスには建ちません。

育つ・できるときの資材は、市場・混合の国では家計の層（一般・技術者・資産を持つ層）が市場で買います（住宅への投資として数える）。代金の `housing.ltv` は住宅ローンで借り、頭金と手入れの資材は預金から、合わせて預金の `household.housing_share` まで出します（住宅ローンの借り方と返し方はタブ 7 BK-47）。計画経済の国では国が住宅費で買います（下の「計画経済の国営住宅」）。資材の在庫は持ち主（家計・国）ごとに分けます。売りに出ていない資材にはお金を取り置かず、次のターンに買うのは1か所分までです（育たなかった町の数だけ積み上げない）。

家は年に `housing.wear` ずつ傷みます（回3。日本の木造住宅の値打ちの減りは年 2〜3%）。町は傷みの割合を1つ持ち（書いていなければ新品）、毎ターン、傷んだ分の資材（持っている床 × 床 1 つあたりの資材 × 傷んだ割合）を、育つより先に家計の買った資材から使って直します。手入れの注文は、在庫から使えた分も含めてそのターンに傷んだ分の全部にし、次のターンに買い足します（PO-67。市場は建て増しの分と合わせた量まで在庫をそろえるので、手入れが先に使っても建て増しの分が残る。足りない分だけ買い足すと、建て増しはいつも少しだけ足りずに止まる）。資材のどれかが足りなければ、そろった割合だけ直し、足りない分は次のターンに預金から買います。傷みが `housing.livable` を下回った町は、住める上限が「上限×傷みの割合÷`housing.livable`」に下がります（少しの傷みでは住める。生まれる数・亡くなる数・暮らし向き・移り住み・開拓は下がった上限で見る）。育つかどうかの目安（`housing.fill_ratio`）と画面は元の上限を使います。家の値打ちは「傷みの割合×持っている床の資材の値打ち」で、資材の量は前の 5 倍で、命令なしの 48 ターンの測りでは家の値打ちが年の GDP の 7〜9 割（計画経済の国は 7 割。前はどれも 2 割足らず）です。建国で置く町はただのまま（資材を買わずに建つ）で、建国の住民が望む広さで住める床を持ちます。

買えた資材がそろえば次のターンに育ち、足りなければ要る資材を次のターンの市場で買い、2 ターン続けて足りなければ「町が育たない」と資材の名前を知らせます。都市と大都市に育つには、そのマスの上下水道が `settlements.yaml` の water 以上要り、足りずに育たない町はマスごとに 1 度知らせます（整備度が足りたら印を外す）。道路や送電網が人口に追いつかないときの混雑は入れません。人口がゼロになった町の扱いと、町の中に入る店（回7）はタブ 4 と 5 にあります。

### 住み替え（W-201）

家の広さ（1 人あたりの延べ床）は所得とともに広がります。日本は 1968 年の約 20㎡ から 2018 年の約 40㎡ へ、その間に 1 人あたりの実質の所得は約 3 倍でした（世帯の人数の減りの分を除くと、所得の伸びに対する広さの伸びの比はおよそ 0.5）。アメリカは約 65㎡、ソ連は 1960 年の約 9㎡ から 1990 年の約 16㎡ です。毎年、全世帯の 5〜10% が引っ越すか建て替え・建て増しをし、そのたびに望む広さに近づけます。

層の望む広さは `housing.space.base`（建国のときの一般の層の所得で。日本の 1950 年代末ほど）×（層の実質の所得の倍率 `layer_income`）^`housing.space.elasticity` で、最低の広さ `housing.space.min`（日本の最低居住面積水準ほど）より下げません（PO-52）。層はマスを持たないので、床はマスだけが持ちます（PO-51）。層の 1 人あたりの広さは、マスの床 × 傷みの割合を、そこに住む層の人数 × 望む広さの重みで分けて出します（所得の高い層ほど広く住む。同じマスの層は、広さの望みに対する割合が同じになります）。望む広さに足りない層（失業している家計を除く）は、足りない床の `housing.space.move_rate`（年の割合）の 12 分の 1 を毎ターン、住むマスに足す資材として買います（払い方は上の町の資材と同じ。足りない分は年の分までためる）。広さが望む広さを上回っても売らず、家は壊しません。所得が下がって返済に困ると、住宅ローンの遅れと焦げ付き（タブ 7 BK-47）になります。

広さは幸福度の「住まいの広さ」の項目になり（PO-53）、町が育つかの見立てにも効きます（所得が伸びると望む広さでの空きが減り、人が増えなくても町が育つ）。

### 高層化と公営住宅（W-190）

土地が足りず地価が高い所ほど建物は高くなり（都市経済学の付け値地代。高く建てるほど床 1㎡ あたりの建設費は上がる）、土地に余りのある所は横に広がります（郊外化）。国は公営住宅を建てます（日本の公営住宅・UR、シンガポールの HDB）。

- 大都市から上の段階は、通勤圏に新しい町を置ける空いた平地がないときか、国の命令のときだけ床を足します（PO-54）。資材は鋼鉄と建材が多く、エレベーターの機械も要り、床 1 つあたりの建設費は大都市の約 1.5 倍（高層都市）と約 2 倍（超高層）です。上下水道は高層都市 0.9、超高層 1.0。
- 国の命令「住宅を建てる」（PO-55）は、町のマスか空いた平地を選び、足す床（次の段階まで、または床の数）を決めます。国が予算の住宅費（タブ 6 FS-26）で資材を市場で買い、床を足します。上下水道の条件は同じです。
- 国の床（公営住宅）は国の持ち分として持ち、所得の低い層から（失業 → 一般の順に、望む広さに足りない分を埋める形で）割り当てます。住む層は家賃（タブ 6 FS-27）を国庫に払い、手入れは国が住宅費から払います。

### 計画経済の国営住宅（W-202）

ソ連の住宅は国と国営企業が建てて割り当て、家賃は家計の支出の 3% ほどと安く、建てる量は計画の予算で決まって、待つ人の列がいつもありました（1 人あたり 9〜16㎡）。

計画経済の国では、家計は住宅の資材を買わず、住宅ローンも借りません（PO-56）。町ができる・床を足す・手入れの資材は国が住宅費で買い、人手の足りない施設の近くで町が要るときも住宅費から建てます。床はみな国の床として層の人数に比例して割り当て、住む層は家賃を払います。住宅費が足りないと町は育たず、空きがなければ過密になり、望む広さに届かない分だけ幸福度の住まいの項目が下がります。家計の住み替えの代わりに、国は住宅計画で、望む広さに足りない町に、住む人みな（失業している家計も）の足りない床の `housing.space.move_rate` を毎年、国の床として足します（PO-66。足りない床の多い町から先に、資材はそのターンに建てる分だけ注文する）。ソ連は 1957 年からの住宅建設の計画で毎年住民 1 人あたり約 0.4㎡ を建て、広さは 1 人 9㎡ から 1990 年の 16㎡ へ広がり、それでも待つ人の列は残りました。この道がないと、人手の足りない所と島からあふれた時しか国が建てず、失業が少し残る国では人口が増えても町が育ちません（1200 ターンの標準の計画で、計画経済の島の町が建国の数のまま詰め込みになった）。標準の計画は計画経済の島の住宅費を、育つ町・住宅計画・手入れに要る資材の見込みで決めます。体制が変わっても床の持ち主はそのままで（家計の床は家計、国の床は国。払い下げは W-207）、新しい床は新しい体制の形で建ちます。

### 村の自給と島の中の移り住み

村（`settlements.yaml` で subsistence の段階）の仕事のない住民は、自給の農業で自分の食べる分をまかない、市場で食料を買いません。失業率にも数えません。村のままでいられる人数は、自給できない段階のうちいちばん小さい人数の手前までです。町以上の集落の人は市場で買って暮らします。都市化で村の自給農業が細るのはこの仕組みから出ます。

人は毎ターン少しずつ島の中を移ります。仕事のない人のうち `population.migration_rate` の割合が、人手の足りない施設の通勤圏にある空いた町へ移ります。行き先は、人手の足りない所に近い町から、同じなら幸福度の高い町です。住む所の上限を超えた人（生まれたマスに空きがなかった人も）は、空いている町へ入れ、入れなければ消えずに元のマスに詰めて住みます（過密）。ただし自給の村が村のままでいられる人数を超える分は、いちばん近い町（人数でも町と見られる住宅地。なければ建った段階が町の住宅地）へ出ます（土地の足りない農村からあふれた人が町へ出る。村が人数で町と見られて村じゅうが一度に自給をやめないように）。住む所のないマスの人はいちばん近い住宅地へ移り、島に住宅地が 1 つもなければ国を出ます。町が育つのは、この移り住みで町の人数が上限に近づくからです。

### 強制移住（W-286）

権威主義と全体主義の国は、過密の町の人を、指した町へ強制的に移せます（命令「強制移住」、PO-60）。空きのある町へは人が毎ターン自分で移るので、強制移住が意味を持つのは、島に空きがないのに国が人の置き場所を決めるときです。現実ではソ連の国内旅券で大都市から人を出す動きや特別移住地へ送る動き、中国の上山下郷（町にあふれた若者を村へ送る。1968〜80 年に約 1700 万人）に当たり、着いた先は詰め込みになって亡くなる人が増えました。

- 移せるのは住める数を超えた分（町を潰して人が残っているマスは全員）だけで、働き手の配り直しには使えません。着く所は今ある町で、住める数を超えて入れると、超えた分に今の過密の決まり（亡くなる人が増え、生まれる人が減り、幸福度が下がる）が効きます。自給の村へは、村のままでいられる人数までです（超えた分は今の決まりで町へ押し出されるため）。
- 運ぶ費用は、島の中の運賃の率（道のり × `freight.per_step`、`freight.max_rate` まで）を、移す人の 1 か月の平均賃金に掛けた額で、国庫から島の運送業へ払います。命令のターンは、移る人はどのマスにもいないので働きません（家計の人数は変わらず、食べ物は買います）。
- 政情は、直近 12 ターンに移した人の住民に対する割合を、出国を止められて出られない人の割合に足し、1% あたり `migration.trapped`、合わせて `migration.trapped_max` まで目標から引きます。一度に移しても小分けにしても、12 ターンの内なら下がりは同じです。力で動かされる重さは政情の出来事に置き、幸福度には足しません（政情の式が幸福度を読むので、同じ重さを二度数えないため）。暮らしの落ち（働けない月・着いた先の過密・仕事のなさ）は今の幸福度の項目で出ます。
- 命令の前に、出る所と着く所の人口・住める数・過密の度合いの変わりと、運ぶ費用・政情の下がりの見込みを確かめの文で見せます（画面・JSON API・MCP で同じ）。民主主義の国の補償つきの立ち退きは次の節です（W-287）。

### 補償つきの立ち退き（W-287）

民主主義の国は、開発のために町を空けるとき、住む人に補償を払って立ち退いてもらいます（命令「立ち退き（補償つき）」、PO-74。切り替え `housing.eviction.enabled`、2026-12-22 から既定で入）。現実では、日本の土地収用法と「公共用地の取得に伴う損失補償基準要綱」（建物は移転料か、建て直す値段から傷みを引いた額。動産の移転料などの通常受ける損失）、アメリカの憲法修正 5 条の正当な補償と 1970 年の統一移転援助法（引っ越しの費用）に当たります。ダムや再開発の収用で、国が補償を払わずに人を動かすことはできません。

- 入のとき、体制の特色 `compensated_eviction` のある国（民主主義）は、人の住む町を撤去で取り壊せません（命令「撤去」を断る）。人のいない町は今までどおり撤去できます。権威主義・全体主義の国は今までどおり撤去でき、立ち退きの命令も出せます。
- 命令は行政力 2 で、議会の過半数が要ります（否決されても行政力は使う。タブ 10 PL-14）。首都のマスと、ほかに町のない島では出せません。命令を並べるときと実行のときに、国庫で補償を払えるかを見て、払えなければ断ります。
- 補償は国庫から 3 つ払います。
  - 家: 町の床のうち家計の床（国の床を除いた分）の値打ち。床の資材（`settlements.yaml` の materials）を今の島の値段で数え、家の傷みの割合を掛けた額（建て直す値段から傷みを引いた額）です。そこに住む層へ、層が使う家計の床（望む広さで使う床から、国の床に入る分を所得の低い層から引いた分）の割合で払います。国の床（公営住宅・計画経済の国営住宅）は国の物なので払いません。計画経済の国の町は床がみな国の床なので、引っ越しの運賃だけになります。住宅ローンは層ごとに持つので、そのまま残ります。
  - 店: 町の中の民営の店（差し押さえ中を含む）の設備の帳簿の値打ち（入れたお金から減価償却を引いた額）を、取り壊す前に店の口座へ払います。取り壊しは今と同じで、店の預金は未払いの分と借入の順に払われて残りが持ち主へ戻り、在庫は国が市場の値段で引き取り、働く人には解雇の手当が出ます。国のお金で動く店には払いません。差し押さえ中の店は、補償と店のお金（在庫の代金を含む）を、差し押さえを終えて、管財人の運転資金 → 未払いの賃金 → 未払いの税 → 貸し手の順に払い、余りだけが元の持ち主へ戻ります（差し押さえた施設を取り壊すときの分け方。タブ 5 FM-59）。現実の収用で、担保の付いた物の補償金から債権者に先に払う物上代位に当たります。撤去で町と一緒に取り壊すときも同じです（前は取り壊しの分け方が差し押さえの請求を見ず、預金が丸ごと元の持ち主へ戻っていた。ネオンの見直し #9627）。
  - 引っ越しの運賃: 住む人 × 平均賃金（1 か月）× min(`freight.max_rate`, `freight.per_step` × 道のり)。強制移住（W-286）と同じ式で、道のりはいちばん近いほかの町まで（陸でつながらなければ `freight.max_rate`）。国庫から島の運送業へ払います。
- 住んでいた人は、今の取り壊しと同じく、消費と人口の段で空きのある町へ移り、入れなければ近い町に詰めて住みます。
- 政情には足しません（補償を払い、議会が認めた手続きなので、強制移住の政情の下がりとは分けます）。移った先が過密になれば、今の過密の決まりが効きます。
- 命令の前に、立ち退く人・補償の内わけ（家・店・引っ越しの運賃と道のり）・払わない国の床の分・議会の採決を確かめの文で見せます（画面・JSON API・MCP で同じ）。島の画面では、立ち退きの要る町のマスに「撤去」の代わりに「立ち退き（補償つき）」のボタンを出します。ボタンは補償の要る体制（民主主義）だけで、権威主義・全体主義の国の町は「撤去」のボタンのままです（立ち退きの命令は JSON API と MCP から出せます）。
- 町を取り壊すと（撤去でも立ち退きでも）、そのマスに並んでいた国の住宅の工事（PO-55）は取り下げます。残すと、同じターンの住宅の段が更地に町を建て直していました（ネオンの見直し #9627）。
- 国庫で払えるかは、補償の 3 つの和で見ます。取り壊しで国が引き取る店の在庫の代金はこの確かめに入れず、国庫が足りなければ足りる分だけ払います（今の撤去と同じ）。運送業が国営か島にないときは運賃を払いません（強制移住と同じ）が、確かめと確かめの文には運賃を入れて見ます。どちらも、国庫ぎりぎりのときに、実際に出ていく額と確かめで見る額が少しずれるだけです。
- 立ち退いた人は統計 `population.evicted` に足し、仕訳は `eviction_compensation`（家と店の補償）と `eviction_freight`（引っ越しの運賃）です。
- ダムの湖で沈むマス（W-154 の (1)）は、この命令の補償を使う形であとで作る見込みです。

### 食料と飢えの蓄え

次のターンに全部食べれば飢えの蓄えが 0 に戻る大きさ（`hunger_step(S,0)=0`）なら、知らせ・市場の買い上がり・移民の見方では飢えていないとみなし、幸福度の減点は蓄えの量のまま計算する（PO-58）。

住民は 1 人 1 ターンに `population.food_per_person` の食料（栄養）を要り、家計の層ごとに前のターンの値段と売りに出ていた量を見て市場で買います（買い方・食べ物の質・買い上がりはタブ 3 と 4）。食べられた割合が幸福度と飢えの蓄えに効き、食事の質が幸福度と亡くなる割合に効きます。

飢えは体の蓄えで数えます。家計の層（仕事のある一般の家計・失業している家計・技術者・資本家階級）ごとに「栄養の不足が何か月分たまったか」S を持ち、毎ターン S ← S + 足りなかった割合 − `population.hunger.tolerance` − `population.hunger.recovery` × S（0 未満は 0）です。体は少しの不足なら代謝を落として耐え（tolerance）、食べられれば少しずつ戻ります（recovery）。体の余力（何か月分の不足に耐えられるか）は人によって違い、平均 `population.hunger.reserve`・ばらつき `population.hunger.reserve_spread` の正規分布（下限 `population.hunger.reserve_min`）で、S が自分の余力を超えた人が亡くなります。同じだけ食べられない層でも、弱った人から先に、何か月かに分かれて亡くなります（式 `hunger_deaths`）。

飢えうるのは市場で食料を買って食べている人です。村で自給している人は、一般の層でも市場の食料が足りないことでは飢えません。一般の層の蓄えは、市場で買う人と畑で食べる人とで分けて持ち、行き来した人の分は人数で混ぜます（畑に戻った人の蓄えは食べられた人として戻り、仕事に戻った人が何か月も飢えていた人の蓄えをそのまま負わない）。お金のない家計から飢えるのは、家計を仕事のある家計と失業している家計に分けたことから出ます（タブ 4）。失業手当がこの差を埋めます（タブ 6）。飢えている間は、幸福度が蓄え 1 か月分ごとに `population.happiness.hunger` 下がり（上限 `population.happiness.hunger_max`。食べられるようになっても体が戻るまで残る）、子が生まれにくくなり（下の「生まれる人」）、政情が下がります（タブ 10）。飢えで亡くなった人は別に数え、毎ターン減っても気づけるよう統計とターンログに出します。

### 飢饉のときの動き

- **知らせ**: 飢え始めたら、国の要約と注意に「どの層が、なぜ買えないか（物がないのか、お金がないのか）」と、亡くなるまでの危うさを出し、国が手を打つ間を作ります（Codex の試し遊びの直しの束で作る）。支えるのは国の失業手当と、働く家族が所得の一部を送る支え合い（回7。タブ 4）です。
- **品切れの値段と作り方の見直し**: 買いたい人がいるのに売りに出なかった食料は値段が上がり、作れる民営の施設は見直しの順番を待たずに作り方を見直し、商社は輸入を始めます（タブ 3・5・9）。飢えている家計は、売りに出ていない食料のどれでも、それだけ売りに出ていれば買った量まで買いたい量に出し、畑に戻った人とその家族の分も足します（PO-57。前は預金のある家計の買いたい量が島で作れない加工食品だけになり、漁港と農場が会社ごと倒産した島で、みなが畑に戻ると買いたい人もいなくなって、魚と穀物の値段が上がらず何も建たないまま 100 ターン以上飢えが続いた）。差し押さえ中か閉鎖の途中の施設は作らないので、値段の上がりを止める「作り始める値段」に数えません。
- **村の人は畑に戻る**: 前のターンに一般の家計が食べられなかった割合の村の働き手が、仕事を休んで自分の畑で食べる分を作ります（`population.hunger.tolerance` までの不足なら戻らない）。畑に戻った人も、食べ物を作る施設（農場・漁港・牧場・食品工場）には勤められます。市場に食べ物が出るようになったら、1 ターンに `labor.back_to_work` ずつ仕事に戻ります（蒔いた畑を収穫するまで）。
- **町の人は村へ逃れる**: 家計ごとに、飢えの蓄えが `population.hunger.flee` を超えている間（家の蓄えを食べ尽くすまでは移らない。いちばん弱い人が亡くなり始める前）、そのターンに食べられなかった割合の町の人が、空きのある近い村へ移って自給します。先に飢えるのは仕事のない家計なので、その家計が飢えれば町の仕事のない人とその家族が移ります。移る先は、移った後も村のままでいられる人数までです（人の減った町に移ってそこがまた町になり、市場で買うことにならないように）。ターンログに「食べ物が買えず、町の何人が村へ移りました」と出ます。仕事のない人とその家族が移ったときは、その人数も書きます（村の人は失業者に数えないので、失業者がその分減ります。失業している家計の人数は次の賃金の段で数え直します）。
- **町へ戻る**（回7。W-21）: 村へ逃れた人は、町で食べ物が買えるようになり（どの家計も `population.hunger.tolerance` までの不足）、町に人手の足りない仕事があれば、1 ターンに `population.hunger.return_share` ずつ、人手の足りない所に近い空いた町へ戻ります。村の人は失業者に数えないので、仕事のない人の移り住みでは戻らず、町が空いたままだったためです（現実でも、飢饉や内戦が終わると逃れた人は何年かかけて町へ戻る）。統計に、村へ移った人と町へ戻った人を出します。
- **貯金の尽きた失業者は、飢える前に村へ帰る**（PO-75。切り替え `population.jobless_go_home`、既定は切）: 上の「村へ逃れる」は、食べられない月が続いてから動きます。失業した人が貯金で食べ物を買えるようにすると（タブ 4 LB-53。家計の電気を後回しにするタブ 4 LB-47 でも）、この逃げ道が働かなくなり、仕事のない人が何年も町に残って、支持が下がり、暴動で工場が止まりました（下の「見直しの記録」の 2026-12-30）。入なら、貯金が底をつく家から順に、飢える前に村へ帰ります。
  - 家ごとの貯金は持たないので、層の貯金の平均から割合を出します。平均で何年分もあっても、貯金のほとんどない家は必ずある、という見方です（指数分布）。貯金の多い国ほど、帰る人は少しずつになります。
  - 家族の支え合いは所得に数えません。支え合いは貯金の足りない分だけ届くので、数えると、貯金が 0.1 か月分の月はほぼ全部の家が帰るのに、0 になった月は誰も帰らなくなります。親せきの助けは、村へ帰るまでのつなぎと見ます。
  - このターンに仕事の空いた町へ移った人（町へ戻った人と、仕事を探して移り住んだ人）は、雇われるのが次の月なので、帰る人に数えません。数えると、町へ戻ったばかりの人が同じ月に村へ送り返されます。
  - 帰った人は、飢えて逃れた人と同じ印（`tile.ext["fled"]`）を持ち、町に人手の足りない仕事ができれば、少しずつ戻ります。村に空きがなければ町に残り、貯金が尽きれば家族の支え合いと、上の「村へ逃れる」に進みます。
  - 失業手当で食べ物を買いきれる国では起きません。町に失業者を留めるか、村に帰すかは、手当の高さで国が決めることになります。
  - ターンログに「貯金の尽きた、仕事のない人とその家族 何人が、町から村へ帰りました」と出し、統計は飢えて逃れた人と分けます（`population.went_home`）。
  - 現実との対応: 世界の金融危機で輸出の工場が閉じた 2008〜09 年の中国では、出稼ぎの働き手 1 億 3 千万人の 15.3%、約 2,000 万人が、仕事を失って村へ帰りました（2009 年 2 月 2 日、中国の党の農村を受け持つ部署の責任者の発表。150 の村の調べから）。1997〜98 年のインドネシアの危機でも、農業で働く人の割合が 40.8% から 45% へ上がり、町で仕事を失った人が農業に戻りました。
- **備蓄と外からの食料**（W-239）: 前のターンに飢えた家計があれば、国の倉庫の穀物の備蓄を放出します（タブ 6 FS-25）。穀物を作らない島でも、圏に入っていれば備蓄は商社の輸入で積みます。備蓄を出しても食料が売り切れ、お金のある買いに届かなければ、次のターンから海外の商人が足りない分の穀物を割高で売りに来ます（タブ 9 FX-73。貿易圏に入っていない島にも、商人の去った後にも来る）。商人の値段は高いので、買うお金のない家計は飢えたままで、失業手当と支え合いが埋めます。前は、命令なしの国（貿易圏に入らない）の島でただ 1 つの漁港が火事で 3 ターン止まると、魚の在庫は 1 ターンで尽き、備蓄は空で、外からも何も来ず、9 千〜2 万人が亡くなっていました（2026-11-02 の調べ）。
- **国を出る**: 受け入れている島があれば、飢えている家計から出ます（下の「国をまたぐ移民」）。
- 現実との対応: 飢饉で亡くなるのは多くが食べ物を買って暮らす人で、土地のある農家は自分の畑と蓄えで食いつなぎ、町の人は農村へ逃れました。賃金が食べ物の値段に遅れて追いつくのも現実の動きなので、賃金の上げ方は変えません（タブ 4）。
- 標準の計画が飢饉で打つ手（国営の農場を穀物に替える・急ぎで輸入する・配給する・穀物を蓄える）は回5 で入れます（タブ 12）。

### 生まれる人と亡くなる人

人口は暮らし向きで生まれ、亡くなります（仕事がなくても増える）。どちらも 1 年あたりの割合で、1 ターンにその 12 分の 1 を、マスごとに小数を確率で丸めて増減します。

- 生まれる割合は式 `birth_rate`（`population.births`）で、島の教育水準（働き手のうち学んだ人の割合）と層の実質の可処分所得（`household.base_income` に対する倍率、下限 `population.births.income_floor`）が上がるほど下がります（現実の人口転換。女性の教育と、子にかかる費用）。飢えの蓄えが `population.hunger.reserve_min` に近づくほど減り、そこで市場で食料を買う人は生まれなくなります。国が子育ての手当を払うと、払えた分だけ上がります（下の PO-77。既定は切）。
- 亡くなる割合は式 `death_rate`（`population.deaths`）で、食事の質で下がり、そのマスの上下水道の整備度で下がり、人が密に住むマスほど（マスの人数 ÷ `population.deaths.crowd`、1 まで）汚れた水から病気が広がって上がります（19 世紀の「都市の墓場」。村は町ほど死なない）。病院が届くマスでは、届いた分だけ下がります（下の PO-76。既定は切）。飢えで亡くなる人は別に数えます。
- 生まれたマスに住む所がなければ島の空いた町へ移り、どこにも空きがなければ詰めて住みます（過密。回5、10-19 のカード「分家と開拓」）。過密の度合い c = 人数 ÷ 住める上限 − 1（上限の倍で 1。頭打ちにしない）で、亡くなる割合に `population.overcrowding.deaths` × c を足し（19 世紀の町の裏長屋の死亡率は農村の 1.5 倍ほど）、生まれる割合を (1 − `population.overcrowding.births` × c) 倍にし（土地の足りない農村は結婚が遅れた。マルサスの予防的な抑制）、幸福度を `population.happiness.crowding` × c 点（`crowding_max` まで）下げます。詰めるほど強く効くので、平地の尽きた島の人口は上限の少し上で釣り合います。年齢の層は入れません（Codex E04）。
- 人口の増減は家計の層の人数に比例して割り振り、資本家階級は住民の割合を上限に、財産と所得で暮らせる人数までにします（タブ 4 LB-42）。層を移る人は元の層の 1 人あたりの預金を一緒に持ちます（タブ 4）。住民が減れば技術者も同じ割合で減ります（タブ 8）。
- 経済の画面に、出生数と死亡数のグラフを出します（タブ 11）。標準の計画は、人が密に住むのに上下水道が足りない町に上下水道を引きます（タブ 12）。

#### 病院（PO-76。切り替え `population.health.enabled`、既定は切）

わけ: 国が亡くなる人を減らす道は、食事の質・上下水道・町の混み合いだけで、医療に当たる物がありませんでした。2026-12-31 の公開の世界の写しでは、命令のある 26 か国の平均で、住民 1,000 人あたり 1 年に 27 人が生まれ、14 人が亡くなっていました。同じくらい生まれていた頃の現実の国（1,000 人あたり 25〜30 人）で亡くなった人は、コスタリカ 4.2 人、マレーシア 4.6 人、メキシコ 5.8 人、スリランカ 7.0 人、韓国 7.1 人です（世界銀行の[亡くなる人](https://data.worldbank.org/indicator/SP.DYN.CDRT.IN)・[生まれる人](https://data.worldbank.org/indicator/SP.DYN.CBRT.IN)の数）。

- **形**: 国だけが建てる公務の施設です（学校と同じ作り）。平地に建て、建て増しできます。病院 1 つは、町の病院と、それが束ねるまわりの診療所を合わせた姿です。職員は一般の人と、医者の代わりの技術者（15%）で、技術者が足りなければ、ほかの施設と同じ `labor.engineer_floor` の決まりで小さく動きます。賃金は、一般の人が島の平均賃金（学校と同じ）、技術者が、賃金を自分で決めるほかの施設が付けている技術者の賃金の平均です（技術者を雇うほかの施設が 1 つも無い島では、一般の賃金の `labor.engineer_wage_ratio` 倍）。病院は賃金を上げて人を集めないので、技術者の足りない国では工場に負けます（人を増やす道は大学と移民）。薬・包帯・食事は消費財で代えます（学校の教材と同じ買い方で、`market.public_stock_turns` ターン分を持つ）。電気の要る量は数えません（費用のごく一部で、現実の病院は停電に備えて発電機を持つ）。
- **お金**: 職員の賃金と薬の代金は、年の予算の項目「医療費」（`health`）から払います。建国の値は 0 で、病院を建てる国が額を決めます（足りなければ、建てる前の確かめに、全力で動かすのに要る額を出す）。国庫が足りないときは教育費・治安費と同じ組で、どの項目も同じ割合で減らします（タブ 6 FS-09）。国庫からは、建っている病院を全力で動かす今月の費用（年の額の 12 分の 1 まで）を取り置きます。前の月に払った額だけで見積もると、開いた月と建て増した月は取り置きが足りず、国庫の苦しい国では、後ろの公共事業に先に取られて動けないためです（兵の賃金と同じ。タブ 6 FS-34）。
- **届く所と人数**: 現実に医療の届き具合を測る「二段階の受け持ち範囲の方法」（[2SFCA](https://en.wikipedia.org/wiki/Two-step_floating_catchment_area_method)）と同じ数え方です。①病院ごとに、受け持てる人数（`health.capacity` × 規模 × 稼働率）を、`health.radius` マスまでに住む人の数で割る。②マスごとに、届く病院の分を足す（1 を超えた分は使わない）。遠い町には届かず、人の多い所では 1 つの病院を分け合い、近くにもう 1 つ建てれば足し合わさります。距離の数え方は通勤と同じです。
- **効き目**: そのマスの亡くなる割合（食事の質・上下水道・混み合い・過密で決まる分）を、届いた割合 × `population.health.saves` だけ下げます。飢えで亡くなる人と、戦争で亡くなる人には効きません。食事の質と上下水道の良い国は、もとの割合が小さいので、病院で助かる人も少なくなります。効き目はその月の稼働率で決まり、ためません。医療費・職員・薬のどれかが足りなければ、足りない分だけ、その月から元へ戻ります。
- **人手への効き方**: 公開の世界の写しで、住民の 60% に届けた 4 年目に、病院の職員は働き手の 1.6% でした。人の散った国では受け持てる人数が余ります（受け持てる人数が人口の 76% 分あって、届いた人が 60%）。増えた人口より、病院の職員と、国のお金で増えた買い物の仕事の方が多いので、4 年のうちには人手不足は軽くならず、少し重くなります（埋まらない席 3.6% → 4.3%）。長い世界の測りでも、はじめの 30 年あまりは軽くならず、401〜500 ターン目に軽くなります（4.7% → 病院だけ 3.5%・手当も上限まで払うと 2.9%）。
- **切り替えを切に戻すとき**: 病院の建っている世界では、先に病院を全部取り壊してから切にします（切の世界には病院の定義が無く、建ったままでは世界を読めない。切り替えのある施設に共通）。急いで効き目だけを止めるなら、`population.health.saves` を 0 にします。
- **標準の計画**: 食べ物・電力・資材・学校と、家計の買う物の施設の後に、届く人が 8 割になるまで 1 つずつ建てます。技術者が足りない国と、新しく届く人が少なすぎる所には建てません（タブ 12 GT-61）。8 割は、外科の医療の国際的な目標「2 時間で着ける人を 8 割に」（[ランセットの委員会](https://pmc.ncbi.nlm.nih.gov/articles/PMC7108944/table/tab1)）に合わせます。

現実との対応:

- 受け持つ人数: 病院 1 つの職員 100 人で 1 万人（大きさの倍 1 のとき。`scale.people` を掛けても割合は同じ）。人口 1 万人あたりの保健の働き手は、低所得の国で 49 人、世界の平均で 174 人です（[国際労働機関](https://ilostat.ilo.org/blog/covid-19-are-there-enough-health-workers/)）。
- 距離: 公開の世界の大きさ（`scale.people` 20）ではマス 1 つが 16 km 四方ほどなので、届くのは 50 km ほどまでです。現実でも遠いほど助かりません（タンザニアでは、病院まで 5 km より遠い家の 5 歳未満の子の死亡が [1.17 倍](https://pmc.ncbi.nlm.nih.gov/articles/PMC3495250)）。
- お金: 公開の世界の写しで、住民の 60% に届けた 4 年目に、医療費は GDP の 2.3%（まん中の国）でした。コスタリカは 1970 年代に、医療のお金を GNP の 5.1% から 7.6% に増やしました（[国連大学](https://archive.unu.edu/unupress/food2/UIN05E/UIN05E0G.HTM)。公と民の合計）。薬の割合は費用の 2 割あまりで、現実の平均は医療のお金の 24.9% です（[2005〜06 年](https://gabionline.net/layout/set/print/generics/research/Pharmaceutical-expenditure-as-a-health-expenditure-indicator)）。
- 効き目: 全国に届き、食事の質と上下水道もよい国で、亡くなる人は 1,000 人あたり 4.2 人になり、コスタリカと同じです。コスタリカの 1972〜80 年の乳児の死亡の下がりは、4 割が村の保健所などの一次の医療、3 割が病院、2 割が暮らし向きの良くなった分でした（[ロセロ・ビクスビー](https://www.kerwa.ucr.ac.cr/bitstreams/fc1656bb-ad85-4e4e-817a-b96dff85e729/download)）。発展途上国の 1940〜70 年の寿命の伸びの半分ほどは、公衆衛生と医療の技術によるものです（[プレストン](https://www.nber.org/system/files/chapters/c9667/c9667.pdf)）。

現実とずれる所:

- 年齢の層がないので、乳児と母親をいちばん助ける形にならず、どの人も同じ割合で助かります。助かった子が育って働き、子を産むまでの遅れもありません（助かった人の半分が、すぐ働き手に入る）。
- 子が亡くならなくなると、生む数が減っていく動きは入れていません（生まれる割合を下げるのは教育と所得だけ）。
- 医者のいない病院も 6 割（`labor.engineer_floor`）までは動きます。ほかの施設と同じ決まりのままです。
- 民営の診療所、窓口の払い、医療の保険、病気で仕事を休む人、流行り病、戦争のけが人（タブ 14 の W-110）は扱いません。
- 病院が重なって 1 を超えた分は、近くのマスへ回らず余ります。

採らなかった形:

- 亡くなる割合の数だけを下げる（建物なし）: 本人のカードの 3 つ目の案。国が手を打つ道にならない。
- 島全体で 1 つの割合にする（学校の教育水準と同じ形）: どこに建てても同じになり、町から遠い所の人にも届いてしまう。
- 薬を化学品で買う: 試しの写しでは、命令のある 26 か国のうち 14 か国で化学品の売りが 1 つも無く、そこに建った病院は何か月も開けなかった。
- 電気を使う: 試しの写しで、送電網ごとの値段と国の平均の電気料金の、わずか 1 の差で電気を買えず、丸ごと止まる月が出た（国庫直轄の施設の電気の指値は、今の電気料金ちょうどまでのため）。

#### 子育ての手当（PO-77。切り替え `population.child_allowance.enabled`、既定は切）

- **形**: 国が命令 `set_labor_policy` の `child_allowance` で、子ども 1 人に毎月、平均賃金の何 % を払うかを決めます（0〜`population.child_allowance.max`。建国の値は 0）。子どもの数は住民の `education.children`（学校と同じ数え方）です。所得の線も税も付けず、どの層の家計にも、人数の割で配ります。
- **お金**: 賃金の段で、失業手当の後に、国庫から払います。年の予算は持たず、要るだけ払います（失業手当と同じ）。国庫が足りないときの順番は、昔の未払い賃金の後、公共事業の前です（働いた分の賃金を払い終えてから。タブ 6 FS-34）。払いきれない月は、払えた分だけを配り、残りは借りに残しません。国庫からは、今の率で今月に要る額を取り置きます（前の月に払った額で見積もると、始めた月が 0 なので、国庫の苦しい国では、後ろの公共事業に先に取られて 0 円のまま続く）。費用は賃金と住民の数と一緒に増え、予算の上限も無いので、物価の高い時や国のお金を立て直す時に縮めるには、命令で率を下げます。税を上げずに払うと、国の借金と家計の買い物が増えて、物価が上がります（現実の財政の赤字と同じ向き。公開の世界の写しで上限まで払うと、4 年目に平均 2.1% 高く、病院も全国へ広げながら払うと 4.4% 高い。両方では、26 か国のうち 3 か国で 10% より高くなった。国の借金の額も 8% ほど増えるが、GDP がもっと増えるので、GDP に対する割合は少し下がった（手当だけでは +1 ± 3 ポイント。まん中の国））。
- **効き目**: 生まれる割合を（1 ＋ `population.child_allowance.births` × その月に実際に払えた率）倍にします。上限まで払えば 1 割増えます。手当は家計の所得になるので、買い物が増え、`birth_rate` の所得の項では生まれる割合がわずかに下がります（公開の世界の写しでは、差し引きで 9% ほど増えた）。飢えている家にもお金は届いて食費の足しになりますが、飢えている間は、生まれる割合は上がりません。
- **標準の計画**は使いません（国の選び）。測りでは、建国の値 `fiscal.child_allowance` を変えた腕で見ます。

現実との対応:

- 額: 上限（平均賃金の 1 割）は、現実でいちばん手厚い国に近い額です。ポーランドの手当は子ども 1 人に月 [800 ズウォティ](https://www.gov.pl/web/family/family-800)で、所得の線がなく、2025 年の平均賃金 [8,903.56 ズウォティ](https://stat.gov.pl/sygnalne/komunikaty-i-obwieszczenia/lista-komunikatow-i-obwieszczen/komunikat-w-sprawie-przecietnego-wynagrodzenia-w-gospodarce-narodowej-w-2025-r-,273,13.html)の 9.0% です。日本の児童手当は 1 人目と 2 人目が月 [1 万〜1 万 5 千円](https://www.pref.osaka.lg.jp/o090130/kateishien/teate/jite_202410.html)です。
- 効き目: 現実の調べはばらついています。17 か国の制度の変わり目では、GDP の 0.7% の手当で生まれる数が 9% ほど増え、一生に生む数への効き目はその 3 分の 1 ほどでした（[調べのまとめ](https://ifstudies.org/ifs-admin/resources/briefs/ifsbrief-expand-the-child-tax-credit-2.pdf)。家族を応援する立場の団体のまとめ）。イスラエルでは手当を減らすと生まれる数が 7.8% 減りました（[コーエンら](https://www.nber.org/papers/w13700.pdf)）。ホンジュラスでは増え、メキシコとニカラグアの給付では増えませんでした（[ステックロフら](https://aura.american.edu/articles/report/2006-01_Demographic_externalities_from_poverty_programs_in_developing_countries/23887881)）。上限まで払った時の費用は GDP の 2.8% ほど（公開の世界の写しのまん中の国）、増える割合は 1 割で、ばらつきの中ほどに置きました。

現実とずれる所: 生まれる割合は手当を払った月から動きます（現実は 1 年ほど遅れ、初めは次の子を早めるだけの分も混じる）。子の数は年齢の層でなく住民の決まった割合なので、手当で子が増えても、費用は住民の数でしか増えません。

#### 病院と手当を入にする前に見る線（PO-76・PO-77。2027-01-01、回す前に決めた）

長い世界 16 組（full と同じ形で、使っていない種）を、切・病院だけ・病院と手当の 3 通りで回します（測り population-care-0101）。手当の腕は、どの国も建国から上限まで払う、いちばん重い形です（入にする時の建国の値は 0 で、払うかは国が決める）。

1. 医療が住民の半分より多く届いた島で、自然の増え（出生 − 死亡 − 飢え）が、同じ島の切より年 0.25 ポイント以上増える（201〜300 ターン目）。命令の出る組の平均でも、病院だけで年 0.10 ポイント、手当も入れて 0.35 ポイント以上増える
2. 1 人あたりの食べ物が 0.98 倍以上で、飢えで亡くなる人の割合が増えない
3. 1 人あたりの家計の買った量が、病院だけで 0.97 倍、手当も入れて 0.95 倍以上（増えた人と同じ働き口を分け合うので、少し下がるのは当たり前とみる。どこまで下がってよいかの線）
4. 失業率の増えが 1.5 ポイント以内で、崩れ・国債の不履行と銀行の破綻・物価の上がり方が、決めた幅より増えない
5. 開いて 6 か月を過ぎた病院の稼働率の平均が 80% 以上

全部に合格し、ネオンの見直しが済んだら、新しい控えの公開の世界の写しで切と比べてから、既定を入にします。

結果: 2027-01-01 に、16 本とも合格しました（数・分かった事・集計の直しは、下の見直しの記録の同じ日）。

**回し直し（population-care-0103。2027-01-03、回す前に決めた）**: ネオンの見直しで、手当と医療費の取り置き・建てるマスの勧め・標準の計画が建てない所の線を直したので、上の結果は使わず、直した形で、病院だけ・病院と手当の 32 本を同じ種で回し直します。切の 16 本は、計算が変わっていないので、前の記録を使います。線は上の 16 本に、次の 4 本（それぞれの腕に 2 本）を足します。

6. 401〜500 ターン目の物価の高さが、切の 1.15 倍以内（40 年で 15%、年 0.35% ほど。年の上がり方の線だけでは、この世界の物価の動きに比べてゆるい）
7. 301〜500 ターン目の国債 ÷ GDP の、島のまん中の値が、切の 1.10 倍以内（手当も医療費も毎年続く出費なので、借りが重くなり続けないかを見る）

回し直しの結果: 2027-01-03 に、20 本とも合格しました（数は、下の見直しの記録の同じ日）。直した所のネオンの確かめが済んだら、既定を入にします。

**新しい控えの写しの試し（2027-01-03）**: 直した形で、結果を見る前に決めた目安 7 つに、全部当てはまりました（数は、下の見直しの記録の同じ日）。目安は、①どの走りも 48 か月の終わりまで回る ②飢えが増えない ③1 人あたりの食べ物が 0.5% より下がらない ④病院だけで、自然の増えが年 0.25 ポイント以上増える ⑤物価が、病院だけで 5.0%、手当も入れて 7.5% より高くならない ⑥失業率が 0.5 ポイントより上がらない ⑦国債 ÷ GDP のまん中の国が 10 ポイントより上がらない、です。

### 幸福度

幸福度は 0〜100 で、式 `happiness` で家計の層ごとに出し、島の幸福度は人数で平均します。項目は土台 `population.happiness.base` に、食料（必要な量に対して食べられた割合）・働き口（そのマスの労働者のうち仕事のある割合。仕事のある家計は満点、失業している家計は 0、資本家階級はいつも満点）・電力（届いた割合）・食事の質・衣料・ぜいたく品（種類が多いほど高い）・上下水道（そのマスの整備度）・教育（島の教育水準）・住まいの広さ（1 人あたりの広さの望む広さに対する割合。W-190 の回で作る。重みは土台から移す）を、それぞれ足りている割合 × 重み（`population.happiness` の各項目）で足したものです。減点は、汚染 1 あたり `population.happiness.pollution_per_point`、実質賃金が 1 年前より下がった 1% ごと（上限 `population.happiness.real_wage_max`）、物価上昇率が `population.happiness.inflation_threshold` を超えた 1% ごと（上限 `population.happiness.inflation_max`）、飢えの蓄え、賃金の遅配（払われなかった働き手の割合 × `population.happiness.arrears`）です。上限は体制の happiness_cap（全体主義。タブ 10）。

一般の層はマスごとに出し（働き口・電力・汚染・上下水道はマスの値）、仕事のある家計と失業している家計をマスに住む人数で混ぜた値がマスの幸福度になります（地図・町の育ち・人の移り先に使う）。ほかの層は島全体で出します。前のフェーズから移し替えた島は、重みをその時の重み（`population.happiness_phase1`・`population.happiness_phase2`・`population.happiness_phase3_1`）から `population.blend_turns` かけて移し、移し始めのターンに重みが変わることを知らせます（知らせないと、何もしていないのに幸福度が動いて見える）。幸福度は政情の目標に効きます（タブ 10）。

項目ごとの点は、式 `happiness_parts` が返し、前から順に足して丸め、0〜体制の上限に収めたものが幸福度です（PO-59）。層とマスの点を幸福度と同じ重みで混ぜて統計 `happiness_part.<項目>` に残し、持ち主は経済の画面で前のターン・1 年前からの動きと一緒に見られます（UI-97）。マスごとに収めるので、上限に当たっているマスでは項目を上げても幸福度は上がらず、上げた分は「体制の上限で切った分」の行に消えます。

### 汚染と災害

汚染は、施設が稼働率に応じて `facilities.yaml` の pollution（量と radius）を周りのマスに広げる値で、毎ターン生産の段で計算し直します（ためません）。効き目は、そのマスの幸福度を汚染 1 あたり `population.happiness.pollution_per_point` 下げる、農場と漁港の産出を factors の pollution の分だけ下げる（下限 `infrastructure.pollution_floor`。タブ 8）、汚染の続くマスの肥沃度を下げる（上の「気候帯と肥沃度」）、の 3 つです。工場の隣は汚染で住みにくく、同じ産業を集めると集積で生産性が上がる代わりに汚染も重なります（タブ 5）。

災害は控えめです。1 つの島に 1 ターンで `disasters.rate` の確率で起き（0 で起きない）、住宅でない施設 1 つを選んで、種類（地震・台風・洪水・火事。`disasters.kinds`）ごとの `halt_turns` の幅のターン数だけ止めます。暴動で止まっていた施設は災害で止まった扱いに変わります（もっと長く止まっている施設は、災害で止まる期間が短くならないよう、元の期間と理由のまま。回6）。マスごと消える災害（隕石）は入れません。島にただ 1 つの食料の施設が止まったときは、施設の在庫・国の穀物の備蓄・海外の商人の順に受けます（上の「飢饉のときの動き」。W-239）。マスを持たない施設（運送業など）が止まったときは、座標を出さずに「島の運送業」として知らせます。ミサイルは災害ではなく現実の兵器としてフェーズ4 の軍事に入れます。施設の設備の傷み（回6）はタブ 5、インフラの傷みはタブ 8 にあります。

### 記念碑

記念碑は 4-1 で入れます（2026-10-20 のカード「10 全部」。案は /mnt/project-files/ideas/monuments-and-missiles-20261015.md）。効果は観光の魅力だけで、観光はベータ版の後なので、それまでは見た目と碑文です。費用は資材（石材・建材・鉄鋼）と工事の賃金で、ふつうの施設の工事と同じです。材料の量はバランス調整の建設費に合わせて `facilities.yaml` に置きます。絵は Codex が docs/map-art.md の仕様で描きます。

| 名前 | 建てられる条件 | 記念するもの・碑文の既定 | 現実の例 |
| --- | --- | --- | --- |
| モノリス | いつでも（1 マス 1 つ、数の上限なし） | 何でも。箱庭の原点の記念碑 | オベリスク |
| 建国記念碑 | 建国から 1 年（12 ターン）以上 | 建国の年と建国の元首の名前 | ワシントン記念塔 |
| 平和記念碑 | 暴動も戦争もない期間が決めた年数続いた国。後で戦争をしても碑は残る | 平和の年数 | 平和の塔 |
| 戦いの碑 | 戦争に加わった後（勝ち負けを問わない） | その戦争の相手と年と戦死者の数 | 凱旋門、無名戦士の墓 |
| 慰霊碑 | 飢饉・暴動・災害・戦争で決めた数より多くの人が亡くなった後 | その出来事と亡くなった人の数 | 震災の慰霊碑 |
| 元首の像 | 権威主義と全体主義だけ。体制が民主主義に変わると倒され、ターンログに出る | 元首の名前 | 各国の指導者の像 |
| 労働者の像 | 産業の称号を持っている間（建てた後は称号を失っても残る） | その産業と称号を得た年 | 「労働者とコルホーズの女性」像 |
| 展望塔 | 大都市以上（高層都市・超高層を含む）の町が 1 つ以上ある国 | 繁栄 | 東京タワー |
| 帳簿の碑（Claude） | 建国から 12 ターンの最初の決算を終えた国 | その国の最初の仕訳（建国の月の帳簿の記録から自動で）と「借方と貸方は、いつも等しい」、小さく「設計と実装 Claude」 | |
| 検証の碑（Codex） | 建国から 50 ターン | 「確かめ、記し、次へつなぐ。／開発の検証に協力した Codex に捧ぐ。」と、建国 50 か月目の人口・就業者・月の GDP（その時の通貨名で、記録の段の値） | |

- 碑文は建てるときに自動の文を既定にし、遊ぶ人が 1〜2 行足せます（PO-47）。数字を刻む碑は、建てたときの記録から読み、後で変えません。
- 戦いの碑・慰霊碑・平和記念碑の条件は、軍事の戦死者と難民の記録（タブ 15）と、飢饉・暴動・災害の記録から数えます。
- 自作の記念碑（PO-48）は、モノリスと同じ条件で、絵を遊ぶ人が上げます。国旗と同じく大きさを制限し、管理者が隠せます。
- 実装（4-1 ④）: 条件は国の歴史（`island.ext["history"]`。記念碑の段がターンのログから書き足す。暴動・反乱・災害・戦争の始まりと終わりの最後のターン、飢えで亡くなった人、持っている称号、最初の仕訳）と建国からの年数で見る。歴史は段が入ってから数えるので、すでにある国の平和の年数と亡くなった人の数は、入った時から数え直す。慰霊碑の「亡くなった人」は飢えと戦争（戦死者は 4-3 の戦闘が足す）。元首の像は民主主義の国には建てられず、体制が民主主義に変わると倒れてログに出る。帳簿の碑の最初の仕訳は、最初に見た仕訳（仕訳は 24 ターンで消えるため）を写す。検証の碑の数字は、建国から 50 ターン後の統計から読む。
- 入れないもの: 怪獣記念碑・ロケット台・宗教の建物。Anthropic と OpenAI のロゴは使いません。

### 国をまたぐ移民

人は、ほかの島の暮らしの見込みが今の島よりはっきり良ければ、少しずつ移り住みます。世界の段 `migration` で、都市の発展の段の後、政情の段の前に、貿易の仕組みを置き終えた島（港から船で渡る）のあいだで動きます。

- **見込みと移りたい人**: 暮らしの見込み V = 実質賃金（平均賃金 ÷ 物価指数）× 仕事の見つかる割合 × 食べられた割合。組は仕事のある一般の家計・失業している家計・技術者の家計の 3 つで、仕事のある家計は今の島の仕事の見つかる割合を掛けず、技術者は技術者の賃金と失業率で見ます。資本家階級は動きません。今の島の V は行き先の `migration.floor` 倍を下回らないとします。受け入れてくれる行き先ごとに、良くなる分 w = (ln(V行き先 ÷ V今) − `migration.cost` − `migration.distance_cost` × 区画の距離)+ ×（1 + `migration.ties` × 行き先に住む同郷の人 ÷ 今の島の住民）を出します（費用は旅費・言葉・知り合いのいない不安。先に移った同郷の人がいるほど移りやすい移民の鎖）。1 ターンに移りたい人は、組の人数 × `migration.response` × いちばん大きい w で、行き先には w の比で分かれます（行き先が多くても移る人は増えない）。
- **受け入れの上限**: 行き先ごとに 1 ターンに「住民 × 1 年の上限 ÷ 12」（上限は命令で決め、既定は `migration.default_cap`）と、町の空き（住む所）までです。申し込みが多ければ比例して分けます。受け入れの政策（だれでも・人手の足りない分まで・技術者だけ・飢えている家計だけ・受け入れない。決めていない島と標準の計画は「受け入れない」）と、出国の政策（自由・許可制・禁止）、体制ごとの上限はタブ 10 です。
- **出られない人**: 出国を止められた人のうち、国境の見張り（`migration.border` × 警察の人手の足りている割合）をすり抜けた人は出ていき、残りは「出られない人」として政情の目標を下げます（1 年に住民の 1% あたり `migration.trapped`、上限 `migration.trapped_max`）。どこも受け入れていなければ出られずに留まり、その不満も同じです。
- **着いた人**: 元の島の住むマス（層ごとの見込み）から抜け、行き先の空いた町と層（技術者は技術者）に入り、人口と働き手になります。飢えの蓄えは人数で混ぜ、一般の家計の教育水準は住民の数で混ぜます。移った人の数は出身の国ごとに記録します（行き先の島の同郷の人）。
- **預金**: 移る人は層の 1 人あたりの預金を元の島の通貨のまま持って行き、行き先の家計の外貨になって次のターンの為替の市場で売られます（故郷の通貨が下がる資本の逃避。タブ 9）。元の島の資本取引が禁止なら持ち出せず、国境をすり抜けた人の預金とともに政府のものになります。
- **送金と帰る人**: 移った人のうち働いている人は賃金の `migration.remittance` を元の島の一般の家計へ送ります（住んでいる島の通貨で。どちらかの島の資本取引が禁止なら送れない。国際収支の移転に入り、受け取った家計の所得になる）。同郷の人のつながりは 1 年に `migration.ties_decay` ずつ薄れます。元の島の見込みの方がはっきり良くなれば、同じ式で帰ります（自分の国なので受け入れの政策によらず帰れ、町の空きまで。住んでいる島の出国の政策は効く）。
- **条約**: 二国の間の移動の自由の協定（EU の移動の自由）と、難民を受け入れる約束は、条約の命令として結べるようにします（フェーズ4。それまでは一方的な政策だけ）。
- **画面と統計**: 政治の画面に「移民と出国」の欄、ターンログに出入りの人数、統計に出入りと送金を出します（タブ 11）。人口が減ったとき（飢え・移住）はターンログで分かるようにします。

## 境目の表

| 場面 | 誰が・何を | どれくらいの間に | 元に戻る道 | 現実の例 | 設定の名前 |
| --- | --- | --- | --- | --- | --- |
| 足りない | 食料が足りない: 家計の層ごとに飢えの蓄えがたまり（遅らせる役: 体の蓄え・村の自給）、買い上がり（タブ 3）・村の人は畑へ・町の人は村へ・受け入れる島があれば移民・子が減る・幸福度と政情が下がる（ずらす役）。住む所が足りない: 町が育つか新しくでき（資材がそろえば）、空きがなければ詰めて住み（過密）、島の空きより過密の人が多ければ近くの平地に村を開く（分家と開拓）。開けるまで過密で亡くなる人が増え、生まれる人と幸福度が下がる | 蓄えが体の余力を超えるまで数か月。弱い人から何か月かに分かれて亡くなる。畑へ戻るのは翌ターン、村へ逃れるのは蓄えが flee を超えてから | 食べ物が市場に戻れば蓄えは recovery で戻り、畑の人は back_to_work ずつ仕事に戻る。村へ逃れた人が町へ戻る道は弱い（回7 で見る） | オランダの飢餓の冬は半年で人口の 0.5% ほど、ベンガルは 1 年で 5% ほど、レニングラードの最悪の冬は 1 か月に 4% ほど。飢饉の国からの出国は年に数%、アイルランドの大飢饉は 10 年で 2 割 | `population.hunger.*`, `labor.back_to_work`, `migration.*`, `housing.*` |
| 余る | 食料が余る: 農場が操業目標を下げ、売れ残りは農場の在庫に残り（穀物の日持ちは `shelf_life` 24 ターン）、過ぎれば傷んで捨てられる（タブ 3・5）。国の穀物の備蓄（タブ 6 FS-15）は目安を超えて買わない。建国の施設の数は要る量に合わせる（PO-14）。人が余る（仕事がない）: 失業のまま。村なら自給、町なら店が最後に雇う（回4 の仮。タブ 4）、人手の足りない施設の近くへ移る、受け入れる島があれば移民 | 農場の減産は操業目標の見直しの速さで（タブ 5） | 品切れになれば値段が上がって作り方が戻る（タブ 3）。備蓄は飢えた家計が出るか、値段がいつもの値段の (1 + `food_reserve.release`) 倍まで上がると放出し、放出しないターンに買い足す | 現実の政府は穀物を買い上げて備蓄する（独立後のインド、日本の米は年の消費の約 1.5 か月分） | `food_reserve.*`, `fiscal.budget.warehouse`, `population.migration_rate` |
| 0 になる | 食料が 0: まったく食べられないと数か月で多くが亡くなる（遅らせる役: 蓄えと村の自給。ずらす役: 買い上がり・国の穀物の備蓄の放出・輸入・村へ逃れる・移民。貿易圏に入っていない島にも、飢えた家計が出て食料が売り切れれば次のターンから海外の商人が穀物を運ぶ。タブ 9 FX-73）。人口が 0: 島が空になり、戻る道は受け入れを開いた移民だけ。関門は初めの人口に対する下限と上限、1 ターンの変化の上限で見る（gate.py の固定値。設定にない。タブ 12）。住む所の空きが 0: 詰めて住み、平地と木材があれば村を開く。平地がなければ過密が続き、亡くなる割合が上がり生まれる割合が下がって、上限の少し上で釣り合う | 何も食べられなければ 3 か月目から多く亡くなり、4 か月で 3 分の 2 ほど | 食べ物が戻れば蓄えは戻る。空になった島に人が戻るのは移民の受け入れが要る | 飢えで島じゅうが亡くなる流れは回3・回4 で消えた（10 島で漁港が暴動で止まり島が 3 か月で空になった件は、暴動から農林水産業を外して直した。タブ 10） | `population.hunger.reserve`, `population.hunger.reserve_min` |
| 一部だけ | 層の一部が飢える: 家計を分けて失業している家計から飢える。少しの人が飢えても層の全員が買い物をやめない（タブ 4）。島の 1 か所: 上下水道のない密な町はそのマスの亡くなる割合が上がる（標準の計画が上下水道を引く）、汚染の重なるマスは幸福度と肥沃度が下がる、離れ小島は自前の発電所が要り港が入るまで運賃が高い（タブ 8・3） | 密な町の死亡率はその場で。肥沃度は 1 年分たまるごと | 上下水道を引けば下がる。汚染が消えても肥沃度は戻らない（下限まで下がったまま） | 19 世紀の農村とリバプール・マンチェスターの死亡率の差 | `population.deaths.crowd`, `population.deaths.water`, `climate.fertility_loss` |
| 持ち主・相手がいない | 移民の行き先がない（どの島も閉じている。既定は閉じる）: 出られず留まり、出たい人の不満が政情に効く。町を育てる資材を作る施設が島にない: 育たず「町が育たない」と知らせ続ける。通勤圏に人を雇う施設がない: 町はできず、人は移らない | 2 ターン続けて資材が足りなければ知らせ | 資材を作る施設を建てる・輸入する。移民は受け入れを開く国が出るまで | ベルリンの壁の前の東ドイツは年に 1〜2% を失った | `migration.trapped`, `migration.trapped_max` |
| 時間がたつ（家の傷み） | 町の家は年に `housing.wear` ずつ傷み、家計が資材を買って直す。直せないと傷みがたまり、`housing.livable` を下回ると住める人が減って過密になる（PO-50） | 毎ターン少しずつ。新品から 10 年で 2 割 | 資材が買えれば直す | 手入れされない家の老朽化と空き家 | `housing.wear`, `housing.livable` |
| 時間がたつ | 育ちきった町（超高層の上限）: それ以上育たず、空きがなければ人は他の町へ、どこにも空きがなければ詰めて住む（過密）。教育と所得が上がると生まれる割合は豊かな国の水準まで下がる（人口転換）。同郷のつながりは年に薄れて送金も減る。汚染の続くマスの肥沃度は下限まで下がる | 人口転換は教育の蓄えの速さ（働く期間。タブ 8）で数十年 | 人口が増えると国の借金が膨らむ件は回5 で見る（タブ 7） | 学校に通えた人が 3 割台の国で年 4〜5%、9 割を超える中所得の国で 1.5〜2%、豊かな国で 1% ほど | `population.births.*`, `migration.ties_decay`, `climate.fertility_floor` |

| 足りない（広さが望みに届かない、W-201） | 層が足りない床の一部を毎ターン買う（頭金と住宅ローン）。買えない分は幸福度の住まいの項目が下がる。計画経済の国は国の住宅費しだい | 足りない床の `housing.space.move_rate` ずつ（年に 5〜10%） | 所得と預金が増え、ローンが返ると買える。計画経済は予算を増やす | 戦後の日本の住宅難と建て増し・住み替え、ソ連の住宅の待ち列 | `housing.space.*`, `fiscal.budget.housing` |
| 余る（広すぎる・人が減った） | 床は売らず壊さない。空いた床に新しく来る人が入る。手入れは持ち主が続ける（国の床は国が） | | 人が増えれば埋まる | 空き家、人口の減る町 | |
| 0 になる（住宅費 0・預金も借りられる額も 0） | 床を足さない。傷みが進めば住める人数が減る（PO-50）。計画経済の島で住宅費が 0 のまま町が要るときは知らせる | 傷みの速さ | 予算を付ける・所得が戻る | 荒れた住宅地 | `fiscal.budget.housing` |
| 足りない（土地も床も足りない、W-190） | 通勤圏に空いた平地のない大都市が高層へ床を足す。空いた平地があれば横に広がる。上下水道が足りなければ育たず過密 | 床を足すたび | 上下水道を整える・命令で建てる | 東京・香港の高層化、郊外化 | `housing.floor_step` |
| 層を移る（失業など） | 人と一緒に床の持ち分・預金・住宅ローンが移る。失業の層は広い家に住んだまま返済に困る | 遅れが `loans.arrears_limit` 回続けば焦げ付き | 職に就けば戻る | 失業と住宅ローンの焦げ付き | `loans.arrears_limit` |
| 足りない（島じゅうに空きがない、W-286） | 権威主義・全体主義の国は、過密の分の人を指した町へ強制的に移せる。運ぶ費用（国庫）・移る月は働かない・1 年の政情の下がり。着いた先の過密には今の決まり | 命令のターンに移り、政情の下がりは 12 ターン | 町が育つ・村を開く。空きができれば人は自分で移る（戻る人も出る） | ソ連の特別移住者（1930〜50 年代に約 600 万人）、上山下郷 | `freight.per_step`, `migration.trapped` |
| 開発で町を空ける（民主主義、W-287。切り替えが入） | 人の住む町は撤去できず、国庫から家・店・引っ越しの補償を払う立ち退き（議会の過半数）で取り壊す。払えなければ断る | 命令のターンに払って取り壊し、人は消費と人口の段で移る | 町は戻らない（空いた平地に建て直す） | 日本の土地収用法と損失補償基準要綱、アメリカの統一移転援助法（1970 年） | `housing.eviction.enabled`, `freight.per_step` |
| 足りない（国庫の苦しい国で、病院が開いた月・手当を始めた月、PO-76・PO-77） | 前の月の支出が 0 でも、今月に要る額を見積もって取り置くので、支払いの順番のとおりに、後ろの公共事業より先に払う。国庫がそれにも足りなければ、医療費は教育費・治安費と同じ割合に減り、手当は残った分だけ | その月から | 国庫が戻れば満額に戻る |  | `fiscal.payment_order`, `fiscal.reserve_margin` |
| 足りない（病院の医療費・職員・技術者・薬、PO-76） | 足りない分だけ稼働率が下がり、受け持てる人数が減る。届いていた町の亡くなる割合は、減った分だけ元へ戻る。薬は `market.public_stock_turns` ターン分の手元があり、1〜2 か月の品切れでは止まらない（遅らせる役）。医療費は教育費・治安費と同じ組で、同じ割合に減る | その月から | 医療費を足す・大学で技術者を育てる・消費財を作るか輸入する。戻ればその月から効く | 薬の品切れで開けない低所得の国の診療所 | `fiscal.budget.health`, `labor.engineer_floor`, `market.public_stock_turns` |
| 余る（受け持てる人数が、届く範囲に住む人より多い、PO-76） | 1 を超えた分は使わず、近くのマスへも回らない。職員の賃金はかかり続けるので、画面に「受け持てる人数」と「届いている人数」を並べて出す。標準の計画は、新しく届く人が少なすぎる所には建てない（タブ 12 GT-61） | 毎月 | 休止する・取り壊す・届いていない所に建て直す | 人の減った町の病院の統合 | `facilities.yaml` の `hospital` |
| 0 になる（病院が無い・医療費が 0、PO-76） | 亡くなる割合は、病院の仕組みが無い時と同じ（悪くはならない）。医療費が 0 の病院は人を雇わず薬も買わない。建てる前の確かめに要る額を出し、止まった病院の「できること」に医療費を増やすと出す | その月から | 建てる・医療費を決める |  | `fiscal.budget.health` |
| 0 になる（島に技術者がいない・足りない、PO-76） | 1 人もいなくても `labor.engineer_floor` までは動く（ほかの施設と同じ決まり。看護と診療所の仕事が残る）。止まったわけに技術者と出す。技術者を雇うほかの施設が無くて相場が分からない島では、一般の賃金の `labor.engineer_wage_ratio` 倍を付ける | その月から | 大学で育てる・移民で受け入れる | 医者の足りない国の、保健師の診療所 | `labor.engineer_floor` |
| 一部だけ（届かない町・病院の重なり、PO-76） | 届くマスの人だけ助かる。人の多い所は 1 つの病院を分け合う。地図の重ね表示と、建てる前の「新しく届く人」で、足りない所が分かる（タブ 11 UI-145） | 毎月 | 届いていない所に建てる・建て増す | 医療の届かない村 | `health.radius` |
| 持ち主・相手がいない（占領されたマス・災害と暴動で止まった病院・命令の無い国、PO-76） | 止まっている間は届かない（占領されたマスは、占領されたターンから）。国だけの施設なので、倒産・差し押さえ・売り買いは起きない。命令の無い国に自動では建たない | 直るまで | 直れば、その月から戻る | 戦争で壊れた病院 |  |
| 時間がたつ（人が増えて届く割合が下がる、PO-76） | 受け持てる人数は変わらないので、人が増えるほど届く割合が下がり、亡くなる割合が少しずつ戻る。設備の傷みと直しは学校と同じ | 年に 1〜2% ずつ | 建て増す | 人口の増える国の病院の不足 | `health.capacity` |
| 足りない（国庫が手当を払いきれない、PO-77） | 払えた分だけを、どの層にも同じ割合で配る。生まれる割合も払えた分だけ上がる。残りは借りに残さない（失業手当と同じ） | その月だけ | 国庫が戻れば満額に戻る |  | `fiscal.payment_order` |
| 0 になる・やめる（手当の率を下げる、PO-77） | 次のターンから、生まれる割合が下げた分だけ下がる。生まれた子はそのまま | 次のターン | 率を上げる | イスラエルの手当の引き下げ | `population.child_allowance.births` |
| 時間がたつ（手当で人が増え続ける、賃金が上がる、PO-77） | 費用は住民の数と賃金に合わせて増え、自分からは縮まない。食べ物・住む所・仕事が追いつかなければ、過密と失業と飢えの決まりが、今までどおり人の増え方を抑える | 数年〜数十年 | 率を下げる・仕事と食べ物を増やす | 人口の急に増えた国の失業 |  |
| 体制が変わる | 床の持ち主はそのまま。新しい床は新しい体制の形（計画経済は国、市場・混合は家計）で建つ。払い下げは入れない（W-207） | | | 東欧の住宅の払い下げ | |

## 前提と依存

### この仕組みが前提にしていること

- 食料が市場に出ること（農場・漁港・牧場・食品工場の産出と商社の輸入。タブ 3・5・9）と、家計がそれを買えるお金（賃金・失業手当・送金。タブ 4・6）。
- 人手の足りない施設があること（町が育つ条件。市場で売れ行きが縛りになると人手不足が起きにくく、町が育ちにくい。rework-design.md 3 の表の未解決の行）。
- 町の資材（木材・建材・鋼鉄・機械）が市場に出ること（タブ 5）と、都市から上に要る上下水道（タブ 8）。計画経済の国と公営住宅では国の住宅費（タブ 6）。
- 電力が届くこと（幸福度の項目。タブ 8・3）、島の教育水準（生まれる割合と幸福度。タブ 8）。
- 警察の人手（国境の見張り。タブ 10）、為替の市場（預金の持ち出しと送金。タブ 9）、港と船（移民が動くのは貿易の仕組みを置き終えた島。タブ 9）。
- 移民の受け入れと出国の政策、体制ごとの上限（タブ 10）。
- 病院（PO-76）: 消費財が市場に出ること（タブ 3・5）、年の予算の医療費（タブ 6）、技術者（タブ 8）。子育ての手当（PO-77）: 国庫のお金（タブ 6）。

### この仕組みの結果を前提にしている仕組み

- 雇用（通勤圏の労働者の数・村の自給で働かない人。タブ 4）と、家計の層の人数と預金（タブ 4）。病院と手当で人が増えれば、仕事・食べ物・住む所も同じだけ要る（増えなければ失業が増える）。
- 食料・衣料・消費財・電力の需要（タブ 3）と、家計がサービスに使う額（タブ 4）。
- 政情の目標（幸福度・失業・出られない人・飢え。タブ 10）。
- 自然条件の係数（気候・肥沃度）が農場・牧場などの産出に効く（タブ 5・8）。
- 国際収支の移転と為替の注文（送金・預金の持ち出し。タブ 9）。
- 関門の目安（人口の下限・上限・1 ターンの変化、飢えで亡くなる人、移民の出入り。タブ 12）と、首都の建物・町の段階の絵（タブ 11）。

## 見直しの記録

| 日付 | 見つけた場面 | 設計に足したこと |
| --- | --- | --- |
| 2026-10-17 | 設計書の整理で書き直した。境目の表は rework-design.md 2.2 の分（食料・人口・移民）と本文の「足りないとき」を埋めた | フェーズ1 の人口・町・餓死・消える人の決まりは回3・回4 の後の姿だけにした。建国の初期値の「手元資金 2 ターン分」「失業手当 0」は設定の名前（`founding.money.operating_turns`・`fiscal.unemployment_benefit`）で書いた。初めの農場の数は仮の決まりとして残した |
| 2026-10-26 | W-186 の直し 回1 の読むだけの見直し役: ①施設の数の見込みが道路と教育を 0 で見て低く、施設を置きすぎる ②鉱業などの産業の名前で初めの値段を下げると、その産業の経験のない島の工場（鉄鉱石・建材・水力）が赤字になる ③備蓄の売りを毎ターン出しておくと、穀物の品切れが見えず農場が建たない ④計画経済の公定価格や値段の上限の下では放出が約定しない ⑤建国の備蓄が同じターンの組で、約 20 ターン後に一度に入れ替わる ⑥輸入した穀物を国の倉庫が自分で買う ⑦預金の目安が金利の分の c1 の下げを見ていない ⑧見込みを直すと、四捨五入では食べ物が 1 割足りない島が出る | ①見込みに道路と教育の初めの値を入れた ②値段を下げるのは建国で置く施設の作り方だけにした（タブ 3・5） ③④放出は飢えた家計が出たか値段が上がったときだけにし、飢えた家計があればいつもの値段で出す（タブ 6 FS-25） ⑤建国の備蓄の作られたターンをならした ⑥輸入や命令で倉庫が穀物を売るターンは買わない ⑦c1 は初めの預金金利の分を下げた値で出す（PO-15） ⑧食料の施設は切り上げにした（PO-14）。国債と銀行の自己資本の増え方、在庫を原価で数えることの貸借とのずれ、称号の 1 ターン目の決まり方は、回2〜4 で見る |
| 2026-10-26 | W-186 の直し 回3: 家の値打ちが年の GDP の 2 割ほどしかなく、住宅への投資がほぼ 0 だった（市場経済の国で GDP の 0%） | 資材を 5 倍にし、家の傷みと手入れ・住宅ローンを入れた（PO-19・PO-50、タブ 7 BK-47） |
| 2026-10-26 | W-190・W-201・W-202 の設計（スレッド「町の高層化と住み替えを設計する」）の読むだけの見直し役: ①望む広さを人の入れる上限に使うと、所得が伸びるとどこにも空きがなくなり、移り住み・移民・飢饉の逃げと戻りが止まる ②層はマスを持たないので層ごとの床は持てない ③人数で段階を見る所（fill_ratio・見た目・塔の記念碑ほか）がずれる ④望む広さ 20㎡ では建国の村が村の床に収まらない ⑤住宅の資材の在庫を家計と国が取り合う | ①入れる・あふれるは床（最低の広さ）のまま、望む広さは育つ見立てと幸福度だけ（PO-51・PO-52） ②床はマスだけ、層は持ち分の割合 ③段階は床と建った段階で見る（PO-18）、展望塔は「大都市以上」 ④望む広さの土台を 16㎡ ほど（日本の 1950 年代末）に ⑤在庫は持ち主ごとに分ける（PO-19） |
| 2026-12-21 | PO-73 のネオンの見直し #9583: 設計も測り po73-founding-chem-1220（線 5 本とも合格）もよく、既定は切のまま進めてよい。`_prime_inputs` は、倉庫にある財を書くと倉庫の 1 ターン分と二重に持ち、電力を書くと在庫に入れ、ターン数に小数を書くと在庫の量が整数でなくなる。頼みの文の「初めの 30 ターンの利益が高く出る」は誤り（化学品を使うとそのターンの時価で在庫の減りが損益に入るので、膨らむのは手元の資金と純資産） | 書いた財は倉庫から渡さず、電力は持たず、量を丸めるようにした（今の設定では動きは同じ。試験 1 本）。損益の書き方と、既定を入にする前に見る物 3 つを PO-73 に書き、状態の欄と表 B の行を測りの数に直した |
| 2026-12-21 | ネオンの見直し #9627（W-287 の補償つきの立ち退き）: ①差し押さえ中の店の補償が、取り壊しの預金の分け方で差し押さえの請求（未払い賃金・税・差し押さえた銀行）を通らず、丸ごと元の持ち主へ抜ける ②国の住宅の工事が残った町を取り壊すと、同じターンに更地へ町が建ち直る ③画面の立ち退きのボタンは民主主義だけに出る ④施設への命令の一覧の evict は要らない ⑤国庫ぎりぎりのときの在庫の代金と、国営の運送業の島の運賃のずれ | ①取り壊し（construction.remove）で、差し押さえ中の施設の預金は差し押さえを終えて請求の順に分ける（close_foreclosure。撤去でも） ②町を取り壊すと、そのマスに並んでいた工事を取り下げる（撤去でも。PO-55） ③設計書と画面のコメントに書いた ④外した ⑤直さずに設計書に書いた（補償つきの立ち退き（W-287）の節）。試験 4 本 |
| 2026-12-21 | ネオンの確かめ #9646（W-287 の直した所）: 差し押さえ中の店のお金を `construction.remove` の 1 か所で分けること、解雇手当を差し押さえの請求より先に払う順、その後に `close_accounts` を呼ばないこと、国の住宅の工事の取り下げ（`public_housing.drop_works`）はどれもよく、PR へ進めてよい | 直す所はなし |
| 2026-12-22 | 本人が 12-21 に「適切なタイミングでオンにしてください」、12-22 にカードで「3 本とも main に入れる」とした。測り switches-on2-1221（13 個を一緒に入。FX-102 が入の土台、full 16 組 × 切／入）は線 4 本とも合格: 崩れ 399 → 346、実質 GDP 1.014 倍・人口 1.004 倍、物価の中央値 0.947、飢えで亡くなった人 1,853 → 0。最新の main で 15 個を入にした測り switches-on3b-1222（full 16 組 × 5 つの腕）も線 20 本とも合格: 崩れ 389 → 326、実質 GDP 1.017 倍・人口 1.016 倍、物価の中央値 0.946、飢えで亡くなった人 2,207 → 0。途中のターンから入にしても、切り替えた後だけで崩れ 316 → 282、実質 GDP 1.006 倍（docs/plan/default-off-switches.md）。化学品を持って始まった施設は 16 組で 169（途中から入では 0）、立ち退きは 0 回で測りでは確かめられていない | 建国の工場が持つ化学品（PO-73、30 ターン分）と補償つきの立ち退き（PO-74）を既定で入にした。PO-73 は、化学品が T114〜216 に尽きることを手引きに書いた |
| 2026-12-30 | 失業手当 0 の世界の長い測り w446-w449-scenes-1230（命令の無い 24 島、種 1〜8、300 ターン）で、貯金で食べる決まり（タブ 4 LB-53）を入にすると、飢えて村へ逃れる人が 1 島 1 か月に 1,035 → 63 人へ減り、失業率が 10.1% → 24.5%、支持が 60.1 → 41.1 になり、終わりの 50 ターンの実質 GDP が 0.853 倍になった（台帳 W-446）。小さな試し（12 島 × 240 ターン、種 1〜3）で、貯金の尽きた失業者が村へ帰る形を LB-53 と一緒に入にすると、終わりの 40 ターンの実質 GDP は切の 1.02・0.97・1.03 倍、失業率は切とほぼ同じ（12.8・8.7・16.2% → 14.9・14.4・13.2%）、失業者が 95% を食べられない島×月は 749・700・749 → 24・49・31 | PO-75（切り替え `population.jobless_go_home`、既定は切）を足した。長い測りとネオンの見直しの後に、LB-53 と一緒に入にする |
| 2026-12-30 | PO-75 のネオンの見直し（#10288）: 考え方（貯金が尽きた家から、飢える前に村へ帰る。指数分布・預金の移し方）は賛成。測りの前に直す所が 2 つ。①家族の支え合いを所得に数えているので、貯金 0.1 か月分ではほぼ全部が帰り、0 になると誰も帰らない崖がある ②町へ戻ったばかりの人が、まだ雇われていないので仕事のない人に数えられ、同じターンに村へ送り返される | ①支え合いを所得から除く ②このターンに仕事の空いた町へ移した人数をマスごとに控え、村へ帰る人を数える時だけ除く。飢えて逃れる方は変えない。切の計算は同じ。直す前の形の下調べ w446-home-1230（命令の無い 24 島、失業手当 0、種 1〜8、300 ターン。合否の線なし）では、失業者が 95% を食べられない島×月は 15,579 → 128、終わりの 50 ターンの実質 GDP は 0.983 倍、人口は 1.018 倍、崩れは 183 → 166。家計の電気の段の注文（タブ 4 LB-47）も入の組では、17,022 → 166、1.130 倍、1.017 倍、186 → 170。判定は、直した形を新しい種 9〜16 で回す |
| 2027-01-01 | PO-76・PO-77 を切り替えの裏（既定は切）に作り、公開の世界の写し（2026-12-31 の控え。始まりの値段と在庫を ±2% ばらした 4 組 × 48 か月）で、命令のある 26 か国に、届く人が 8 割になるまで病院を 1 つずつ建てる命令と医療費、手当を上限まで払う命令を足して、足さない写しと比べた。4 年目の平均で、自然の増え（出生 − 死亡）は年 1.27% → 病院だけ 1.62%・手当だけ 1.50%・両方 1.84%（医療の届いた人は 62% と 60% で、まだ増えている途中）。飢えで亡くなる人は 0 のまま、1 人あたりの食べ物は両方で +4.1 ± 0.6%（買いたい量も増えるので、買えない割合は手当だけで +1.0 ± 0.3 ポイント、両方で +0.7 ± 0.4 ポイント）。失業率は 9.6% → 7.6%・7.9%・6.9%。人手不足（埋まらない席）は 3.3% → 4.3%・3.9%・4.7% で、4 年のうちには軽くならない。医療費は GDP の 2.7%、手当は 2.7%（まん中の国）。国債 ÷ GDP のまん中は 194% → 両方で 180%。物価は病院だけで +2.0 ± 0.3%、手当だけで +1.3 ± 0.2%、両方で +4.3 ± 0.4%（両方では 26 か国のうち 3 か国で 10% より高い）。幸福度は病院だけで +0.2 ± 0.1、両方で −1.0 ± 0.6 | 作りながら直した所: ①薬を化学品で、明かりを電気で買う形は、化学品の売りの無い国と、電気の指値が 1 だけ足りない国で開けなかった → 消費財だけにした ②病院が技術者を 1 人も雇わず全力で動いていた → 相場の賃金で雇う席を作った ③標準の計画が食品工場より先に病院を建てて、食べ物の質が落ちた → 家計の買う物の施設の後にした ④標準の計画が、初めの病院の医療費を見直しのターンまで決めなかった → すぐ決める。入にする前に見る線は上の「病院と手当を入にする前に見る線」 |
| 2027-01-01 | 測り population-care-0101（16 組 × 切・病院だけ・病院と手当。手当の腕は、どの国も建国から上限まで払う）は、回す前に決めた線 16 本に全部合格。自然の増え（201〜300 ターン目、命令の出る 14 組の平均）は年 1.14% → 病院だけ 1.39%（+0.25 ± 0.02 ポイント）・病院と手当 1.57%（+0.43 ± 0.02）。医療が住民の半分より多く届いた 200 島では +0.40 ± 0.01 ポイント。401〜500 ターン目の人口は +8.1 ± 0.8%・+15.7 ± 0.7% で、1 人あたりの実質 GDP は変わらない（−1.0 ± 1.5%・−1.1 ± 1.4%）。飢えで亡くなる人はどれも 0、1 人あたりの食べ物は 1.004 倍・1.010 倍、買った量は 0.993 倍・1.019 倍、失業率は +0.02 ± 0.06・−0.30 ± 0.16 ポイント、崩れは 235 → 236・236（うち取引の途絶え 21 → 23・32）、国債の不履行と銀行の破綻は 4 → 3・4 件。病院の稼働率は 96.3% で、全力でない月のほとんどは医療費が足りない月。人手不足（埋まらない席）は、はじめの 30 年ほどは軽くならず（病院と手当では 61〜120 ターン目に +1.5 ± 0.3 ポイント）、401〜500 ターン目に 4.7% → 3.1%・3.3% と軽くなる。物価の上がり方は年 0.55% → 0.61%・0.70%（+0.06 ± 0.06・+0.15 ± 0.06 ポイント）で、物価の高さは 401〜500 ターン目に +4.7 ± 3.3%・+6.4 ± 2.3% | 回した時の集計は、病院と手当の物価の線を +1.80 ± 0.66 ポイントで外れとした。記録の `inflation` は、もう 1 年分の上がり方（12 か月前の物価指数との比）なのに、集計がさらに 12 倍していたため。線は変えず、掛け算だけを直した（物価指数そのものから数えた上がり方と、simulate が自分で出す集計でも確かめた）。物価の線（年 +1 ポイント）は、この世界の物価の動きに比べてゆるかったので、次に作る時は物価の高さの線も一緒に置く |
| 2027-01-03 | ネオンの見直し（計算 #10545・設計書と試し #10547・画面 #10549）: 切のまま main に入れてよいが、先に直す所が 3 つ。①国庫の見積もりが前のターンの支出だけなので、手当を始めた月は取り置きが 0 で、後ろの公共事業が先に全部を取り置き、国庫の苦しい国では 0 円のまま続く（病院が開いた月の医療費も同じ形） ②人のいない遠くに空き地が 1 つでも残っていると、建てる所の勧めが「無い」になり、町の病院の建て増しを見落とす ③切の世界でも、AI の道具の説明に医療の地図の名前が出る。ほかに、工事中の病院の技術者の賃金の見込みが低い・建て増しの画面に見込みと医療費の注意が出ない・大きい国の AI の要約から手当の数が落ちる・人の散った国で標準の計画の病院が余りすぎないか。形と大きさ（医療の効き目、手当の上限、払う順、測りの線と集計の直し）は、そのままでよいとされた | ①手当は今の率で今月に要る額、医療費は建っている病院を全力で動かす費用を下回らない額で見積もる ②新しいマスと建て増しを、新しく届く人の数で一緒に並べる（同じなら新しいマス）。占領されたマスの病院は数えない ③切の世界では名前を出さない（試験も足した）。工事中の病院は開いた月に付く賃金で見込み、建て増しの画面にも見込みを、医療費の注意はどの口から命令しても出し、AI の要約に手当の欄を足した。標準の計画には、新しく届く人の下限を足した（タブ 12 GT-61）。直す前の測りの記録では、国庫が足りずに手当が 1% より多く欠けた国は 540 のうち 1 つだけで（手当の腕は建国から払っていたため）、標準の計画の病院は受け持てる人数の 8〜9 割が使われ、2 割より少ない島は無かった。直した形の写しの試し（2027-01-02 の控え。ほかは 2027-01-01 の行と同じやり方で、病院は標準の計画と同じ決まりで 1 つずつ建てる。目安 7 つは結果を見る前に決めた）: 4 年目の平均で、自然の増えは年 1.28% → 病院だけ 1.61%・手当だけ 1.52%・両方 1.84%（医療の届いた人は 60% と 58%）。飢えは 0 のまま、1 人あたりの食べ物は +3.1%・+1.6%・+3.8%、失業率は 8.9% → 7.3%・8.0%・6.1%、埋まらない席は 3.6% → 4.3%・4.2%・4.6%。医療費は GDP の 2.3%、手当は 2.8%（まん中の国）、国債 ÷ GDP のまん中は 167% → 両方で 161%。物価は +2.2%・+2.1%・+4.4%（両方では 26 か国のうち 3 か国で 10% より高い）。病院の受け持てる人数は、まん中の国で 79% が使われ、2 割より少ない国は無い（いちばん少ない国で 31%）。目安 7 つに全部当てはまった。長い測りも、直した形で回し直した（次の行） |
| 2027-01-03 | 測り population-care-0103（直した形。16 組 × 病院だけ・病院と手当。切は population-care-0101 の記録）は、回す前に決めた線 20 本に全部合格。自然の増え（201〜300 ターン目、命令の出る 14 組の平均）は年 1.14% → 病院だけ 1.39%（+0.25 ± 0.02 ポイント）・病院と手当 1.56%（+0.42 ± 0.02）。医療が住民の半分より多く届いた 200 島では +0.39 ポイント（誤差は 0.01 より小さい）。401〜500 ターン目の人口は +8.1 ± 0.7%・+15.5 ± 0.6%、1 人あたりの実質 GDP は −1.7 ± 0.8%・−2.8 ± 1.5% で、少し下がるか変わらないかの境目。飢えで亡くなる人はどれも 0、1 人あたりの食べ物は 1.001 倍・1.008 倍、買った量は 0.995 倍・1.014 倍、失業率は +0.00 ± 0.07・−0.17 ± 0.14 ポイント（401〜500 ターン目だけなら +0.6 ± 0.4・+0.9 ± 0.2）、崩れは 235 → 209・215（うち取引の途絶え 21 → 24・21）、国債の不履行と銀行の破綻は 4 → 2・3 件。物価の上がり方は年 0.55% → 0.58%・0.66%、401〜500 ターン目の物価の高さは 1.017 倍・1.069 倍、301〜500 ターン目の国債 ÷ GDP（島のまん中）は 208% → 209%・203%。病院の稼働率は 96.4% で、受け持てる人数は 8〜9 割が使われ、2 割より少ない島は無い。国庫が足りずに手当が 1% より多く欠けた島は、540 のうち 0（直す前は 1）。人手不足（埋まらない席）は 401〜500 ターン目に 4.7% → 3.5%・2.9%（10 組のうち 9 組・10 組で下がった）で、その前は軽くならない（病院と手当では 61〜120 ターン目に +1.4 ± 0.3 ポイント） | 前の形とほとんど同じ数になった。病院と手当の取引の途絶えは、前の形の 32 件から、切と同じ 21 件に戻ったので、前の増えは揺れだったとみる。集計は、simulate が自分で出す記録とも突き合わせた（人口そのものから数えた増え方も 1.14% → 1.39%・1.56%、物価の上がり方の差は 2 つの腕とも −0.04 ポイントで 0 と区別できない）。足しの 16 組は、決めた読み方のとおり回さない。残りは、直した所のネオンの確かめ |

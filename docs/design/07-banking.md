# 7 お金と銀行

お金の帳簿（仕訳と確かめ）、市中銀行（預金・融資・体力・参入）、中央銀行（政策金利・銀行間の貸し借り・貸し出し）、国債（発行と入札・利回り・売買の市場と時価・債務不履行）、銀行の破綻と破綻処理を扱います。国庫の支払いの順番と国債の自動の発行の額はタブ 6、施設の倒産と差し押さえはタブ 5、家計が預金から使う割合はタブ 4、外貨・外国の国債・為替介入・資本取引はタブ 9、中央銀行の独立と体制の関わりはタブ 10 を見ます。

## コードの場所と試験

- 帳簿: `hakoniwa_core/ledger.py`（`post`・`pay` と毎ターンの確かめ）、流れの記録は `hakoniwa_core/economy/books.py`
- 市中銀行: `hakoniwa_core/modules/banking/`（段 `banking`、命令 `set_bank_policy`・`grant_bank_license`）、帳簿の見方と融資の部品は `hakoniwa_core/economy/banks.py`、参入は `hakoniwa_core/modules/firms/`
- 国債: `hakoniwa_core/modules/bonds/`（世界の段 `bonds`、命令 `set_bond_policy`・`set_bond_payment`）、残高と時価は `hakoniwa_core/economy/debt.py`、期間は `packs/base/data/finance.yaml` の `bond_term`
- 中央銀行: `hakoniwa_core/modules/central_bank/`（段 `central_bank`、命令 `set_monetary_policy`・`set_independence`・`emergency_loan`）
- 決算（銀行と中央銀行の損益・納付）: `hakoniwa_core/modules/accounts/`、破綻と破綻処理: `hakoniwa_core/modules/failures/`（命令 `resolve_bank`）
- 試験: tests/core/test_economy.py、tests/core/test_finance.py、tests/core/test_bond_gains.py、tests/core/test_shocks.py、tests/core/test_playtest3_fixes.py、tests/server/test_finance.py

## つながり

- 前提にしていること: 施設の利益と在庫（タブ 3・5）、家計の層と預金（タブ 4）、国庫の支払いの見込み（タブ 6）、物価上昇率と失業率（タブ 11 の統計）、経済体制（タブ 10）。
- 前提にされていること: 国庫と自動の発行（タブ 6）、民営工場の建設資金と参入（タブ 5）、運転資金で動く施設（タブ 5）、消費の式の預金（タブ 4）、外国の国債と為替（タブ 9）。
- 詳しくは下の「前提と依存」。

## 決まりの一覧

| 番号 | 決まり（一行） | 状態 | 設定の名前 | 試験 |
| --- | --- | --- | --- | --- |
| BK-01 | お金を持つ主体は、家計の3つの層・独立採算の施設・市中銀行・政府・中央銀行の5種類。国庫直轄の施設は政府の帳簿の中の部門 | 決定 |  | tests/core/test_economy.py::test_ledger_passes_for_proper_payments |
| BK-02 | お金は `ledger.post` と `ledger.pay` だけで動かす。金融の持ち物は「持ち手の資産＝出し手の負債」で、持ち物ごとに勘定の合計がいつも 0 | 決定 |  | tests/core/test_economy.py::test_ledger_catches_entry_between_different_items, ::test_ledger_rejects_malformed_posts |
| BK-03 | お金が生まれ・消えるのは、銀行の貸し出しと返済、中央銀行の国債の売買・引き受け・貸し出し・利子・納付、破綻処理の預金の切り捨てと、海外の商人との売り買い（島の外の相手。売りの代金は消え、買いの代金は生まれる。タブ 9 FX-27・FX-49）だけ | 決定 |  | （未確認） |
| BK-04 | 記録の段の最後に、貸し借りの一致・残高と仕訳の一致・お金の増減・預金と国庫がマイナスでないことを確かめ、崩れたらそのターンを失敗にする | 決定 |  | tests/core/test_economy.py::test_ledger_catches_balance_changed_without_entry, ::test_ledger_catches_negative_deposit, ::test_ledger_catches_unknown_kind_and_bad_amount |
| BK-05 | 金額は通貨の最小単位の整数、金利は年率の1万分の1で持つ。1ターンの利子は「残高×金利÷12」の切り捨て | 決定 |  | （未確認） |
| BK-06 | 市中銀行はオフィス街のマスに入る施設で職員を雇う。預金と融資が少ない銀行は少なく雇う。職員が足りない割合だけ新しい融資を絞る | 決定 | `banking.facility`, `banking.staff_volume`, `banking.staff_floor` | tests/core/test_playtest5_fixes.py::test_small_bank_hires_for_its_business |
| BK-07 | 国営銀行はプレイヤーが建設の命令で建てる。民間銀行は参入の政策（自由・許可制・禁止）に従い、預金と利益の見込みが立てば資本家階級の出資で開業する。計画経済は国営銀行だけ | 決定 | `banking.max_banks`, `banking.entry_capital`, `banking.entry_deposits`, `banking.entry_roe_margin` | tests/core/test_finance.py::test_planned_economy_cannot_privatize_or_license_banks, tests/core/test_playtest5_fixes.py::test_bank_does_not_open_when_it_cannot_raise_its_deposit_rate, tests/core/test_playtest_fixes.py::test_bank_entry_block_names_missing_office |
| BK-08 | 家計の層は毎ターン預金の一部を「預金金利−危なさ」の高い銀行へ移す。規制を下回った銀行からは取り付けで流れ出す（中央銀行から借りているだけでは流れ出さない。2026-11-11） | 決定 | `banking.switch_share`, `banking.run_share`, `banking.risk_buffer`, `banking.risk_weight` | tests/core/test_bank_runs.py::test_borrowing_from_the_central_bank_does_not_start_a_run, ::test_a_bank_below_the_regulatory_ratio_still_sees_a_run |
| BK-09 | 預金金利は「政策金利−差」へ少しずつ近づけ、手元の流動性（準備預金の余りと国債の額面）が足りない銀行と開業して預金を集めている銀行は政策金利へ近づける | 決定 | `banking.deposit_rate`, `banking.deposit_spread`, `banking.liquidity_target`, `banking.rate_step` | tests/core/test_shocks.py::test_rate_hike_raises_deposit_and_lending_rates |
| BK-10 | 融資は建設資金（据え置きの後に均等に返す）と運転資金（短く返し、貸し手と借り手ごとに1本で回す）、家計の住宅ローン（BK-47）、資本家階級の株を担保にした借入（BK-49）。金利は毎ターン式 `loan_rate` で計算し直す変動金利 | 決定 | `loans.construction_turns`, `loans.grace_turns`, `loans.working_turns`, `banking.margin`, `banking.margin_range`, `banking.rho` | tests/core/test_finance.py::test_working_loans_merge_per_lender_and_borrower, ::test_construction_loans_wait_for_grace |
| BK-11 | 審査は、現金で見た営業の利益が返済の決めた倍以上で、借入が資産の決めた割合以下。利益で返せなくても在庫の担保の分は運転資金を貸す | 決定 | `loans.coverage`, `loans.max_leverage`, `loans.inventory_ratio` | （未確認） |
| BK-12 | 銀行が貸せるのは、貸した後も自己資本比率が規制以上で、1つの民営施設への残高が大口融資の規制以内の分。借り手は金利の低い銀行から順に借りる | 決定 | `banking.regulatory_ratio`, `banking.large_exposure` | tests/core/test_finance.py::test_construction_loan_is_split_across_banks_within_the_limit, ::test_large_exposure_applies_to_private_facilities_only, ::test_large_exposure_keeps_but_does_not_grow_a_loan_over_the_limit |
| BK-13 | 運転資金を借りきれない分は、国営施設なら政府が出資し、民営施設なら変動費の利益が出ている間だけ資本家階級が出資する | 決定 |  | （未確認） |
| BK-14 | 返済日に預金が足りなければ払える分だけ払って遅れを数え、続けて決めた回数で倒産。計画経済の島では国営銀行が借り換えさせ、倒産しない（国が休止にした施設は、借り換えではなく国の出資で払う。タブ 5 FM-102） | 決定 | `loans.arrears_limit` | tests/core/test_finance.py::test_arrears_bankrupt_private_facility, tests/core/test_shocks.py::test_planned_economy_never_bankrupts_or_stops |
| BK-15 | 混合経済では国営銀行が基幹産業に利ざやなしで貸す（政策融資）。計画経済では国営銀行が国営施設に審査なしで貸す | 決定 |  | （未確認） |
| BK-16 | 自己資本比率は「自己資本÷融資の残高」。規制を下回った銀行は新しく貸さない | 決定 | `banking.regulatory_ratio` | （未確認） |
| BK-17 | 銀行の損益は利子の差−職員の賃金−貸し倒れ＋国債の実現損益。法人税の後の配当と納付は、自己資本が目安以上に残る分まで | 決定 | `firms.payout`, `banking.capital_floor`, `banking.risk_buffer` | tests/server/test_finance.py::test_bank_books_separate_realized_and_unrealized_bond_gains, tests/core/test_stage7_fixes.py::test_a_bank_pays_no_more_dividend_than_it_holds_in_cash |
| BK-18 | 準備預金は預金の決めた割合を最低限として中央銀行に置き、余りには「政策金利−差」の利子が付く | 決定 | `banking.reserve_ratio`, `central_bank.reserve_spread` | （未確認） |
| BK-19 | 中央銀行は島に1つの帳簿だけの主体。独立していなければ政策金利と国債の売買を命令で決め、独立していれば式 `policy_rate` で決める | 決定 | `central_bank.policy_rate`, `central_bank.natural_rate`, `central_bank.inflation_target`, `central_bank.inflation_weight`, `central_bank.unemployment_weight`, `central_bank.max_step`, `central_bank.rate_range` | tests/core/test_finance.py::test_monetary_policy_and_independence, tests/core/test_phase3_3.py::test_independent_central_bank_stops_steering_the_rate |
| BK-20 | 独立させる・戻すのは命令で、切り替えた後の決めたターン数は戻せない。独立をやめたら売れ残りの扱いを独立の前に戻す | 決定 | `central_bank.switch_lock_turns` | tests/core/test_playtest_fixes.py::test_ending_independence_restores_underwriting, ::test_unsold_choice_made_while_independent_is_kept |
| BK-21 | 銀行間の貸し借りは中央銀行の段で、金利を値段にした板寄せ（政策金利の上下の幅）。破綻した銀行には誰も貸さない | 決定 | `central_bank.corridor`, `central_bank.reserve_spread` | （未確認） |
| BK-22 | 借りきれない銀行には中央銀行が担保を取って上端の金利で貸す。担保も足りなければ資金繰りが破綻する。担保のない緊急の貸し出しは命令（独立なら自己資本がプラスの銀行に自動） | 決定 | `central_bank.collateral_ratio` | （未確認） |
| BK-23 | 中央銀行の利益は決算で全額を国庫に納める。損失は繰り越して後の利益で埋め、自己資本がマイナスでも破綻しない | 決定 |  | （未確認） |
| BK-24 | 国債の期間は3つ（1・5・10年）。自動の発行の期間の割合・売れ残りの扱い・追加の発行・直接の引き受けは命令 `set_bond_policy` で決める | 決定 | `bonds.auto_terms` | tests/core/test_codex_turn300_fixes.py::test_bond_terms_given_with_fractions_become_whole_shares, ::test_bond_terms_refuse_values_that_cannot_be_shares, tests/core/test_playtest4_fixes.py::test_bond_policy_log_names_only_what_changed |
| BK-25 | 発行はすべて市中銀行の入札に出す。各銀行は準備預金のうち、最低限と手元に残す分と借りている額を超えた分を何段かに分け、段ごとにその段まで買ったときの偏りで求める利回りで注文し、発行額が売れるいちばん低い利回りで全員が買う | 決定 | `banking.liquidity_share`, `banking.auction_steps` | tests/core/test_balance_round5.py::test_bank_bids_all_spare_reserves_at_rising_yields |
| BK-26 | 市場の利回りは式 `bond_yield`（政策金利＋期間・返す力・物価・不履行の上乗せ−独立の割引）。返す力は「中央銀行以外に払う利子÷国債と中央銀行からのお金を除く国の収入」（年）で、中央銀行の持ち分は市場の外 | 決定 | `bonds.burden_threshold`, `bonds.burden_sigma`, `bonds.kappa`, `bonds.independence_discount` | tests/core/test_finance.py::test_bond_default_raises_yields_and_hits_bank_capital, tests/core/test_balance_round5.py::test_yield_counts_only_interest_paid_outside_the_central_bank |
| BK-27 | 利回りには上限があり、張り付いても何も起きない（張り付いたことは財政の画面と「注意」で知らせる。タブ 11 UI-67） | 仮 | `bonds.max_yield` | （未確認） |
| BK-28 | 新しい発行の売れ残りは、「引き受ける」の政策で中央銀行が独立していなければ中央銀行が同じ利回りで引き受け、そうでなければ発行せず支出が削られる | 決定 |  | tests/core/test_finance.py::test_unsold_bonds_cut_spending_instead_of_underwriting, tests/core/test_playtest3_fixes.py::test_closed_auction_is_underwritten_or_cut |
| BK-29 | 満期の国債の中央銀行の持ち分は同じ期間の国債に乗り換え、借り換えの売れ残りは独立していても中央銀行が買い支える | 決定 |  | tests/core/test_rules.py::test_central_bank_rolls_over_its_maturing_bonds, ::test_maturing_bonds_are_refinanced_in_their_turn |
| BK-30 | 国債の売買の市場は残りの期間の4区分ごとの、利回りを値段にした板寄せ。銀行は持ち高を、偏りで求める利回りが今の利回りと等しくなる額に近づけ、準備預金の足りない銀行は指値なしで売る。独立していない中央銀行は命令の額を指値なしで出す | 決定 | `bonds.buckets`, `bonds.bucket_terms`, `bonds.trade_band`, `banking.bond_concentration`, `banking.sell_premium` | tests/core/test_playtest_fixes.py::test_central_bank_bond_trade_result_is_logged |
| BK-31 | 国債は時価で持つ。損益に入れるのは売った・償還された・切り下げられた分の実現損益だけで、評価損益は自己資本にだけ数える。評価損で自己資本がマイナスになった銀行は破綻する | 決定 |  | tests/core/test_bond_gains.py::test_selling_a_bond_realizes_the_gain, ::test_unrealized_losses_still_fail_a_bank, tests/core/test_playtest3_fixes.py::test_bonds_issued_after_valuation_are_not_counted_as_gains |
| BK-32 | 資本取引を認めた国の銀行は、外国の利回りが値下がりの見込みを超えて高い通貨の外貨と国債を、預金の決めた割合まで持つ（タブ 9） | 決定 | `banking.foreign_share`, `banking.foreign_step`, `banking.foreign_margin` | tests/core/test_phase3_3.py::test_banks_plan_foreign_currency_only_when_it_pays_and_capital_is_free |
| BK-33 | 債務不履行は命令 `set_bond_payment` で支払いを止めたときだけ、すべての銘柄を一度に。中央銀行以外の額面を決めた割合だけ切り下げ、残りを同じ期間で出し直す。中央銀行の持ち分は残す。実際の切り下げ額が0なら新たな不履行の罰は付けない | 決定 | `bonds.haircut` | tests/core/test_shocks.py::test_bond_default_raises_yields_and_hits_holders, tests/core/test_phase3_3.py::test_default_cuts_foreign_holders_too, tests/server/test_finance.py::test_bond_payment_needs_bonds |
| BK-34 | 不履行の罰は3つ: 利回りの上乗せ（だんだん減る）、決めたターン数は銀行が国債を買わない、損をした銀行は新しい融資を止めて借り換えだけ（計画経済の島と、不履行の後に建った銀行を除く） | 決定 | `bonds.default_premium`, `bonds.default_decay_turns`, `bonds.default_exclusion_turns`, `banking.default_crunch_turns` | tests/core/test_playtest3_fixes.py::test_default_closes_the_bond_market_and_stops_lending, ::test_bond_market_reopens_and_lending_resumes, ::test_stopped_bank_only_rolls_over_principal, ::test_planned_island_banks_keep_lending_after_default, ::test_private_entry_waits_for_lending, tests/server/test_finance.py::test_help_describes_default_penalties |
| BK-35 | 自己資本がマイナスか資金繰りが破綻した銀行は破綻し、新しい融資と預金の受け入れを止める。処理は命令 `resolve_bank` で救済・引き継ぎ・清算から選ぶ（行政力を使わない） | 決定 |  | tests/core/test_finance.py::test_resolve_bank_order_needs_failed_bank, tests/core/test_playtest5_fixes.py::test_failed_bank_keeps_the_reason_it_was_logged_with |
| BK-36 | 次のターンまでに選ばなければ引き継ぎにし、引き継いでも規制を下回らない銀行がなければ救済にする | 決定 |  | tests/core/test_shocks.py::test_bank_failure_is_resolved_without_cascade |
| BK-37 | 引き継ぎと清算の損失は、保護されない預金と銀行間の貸し手が同じ割合で負い、残りを預金保険（政府）が払う。政府も足りなければ国債を出し、それでも足りなければ保護される預金も削る | 決定 | `banking.liquidation_price` | tests/core/test_finance.py::test_bank_resolution_keeps_insured_deposits_and_books, tests/core/test_codex2_fixes.py::test_transfer_logs_deposits_cut_when_the_government_cannot_pay, tests/core/test_playtest4_fixes.py::test_deposit_insurance_is_at_most_the_deposits_left, ::test_liquidating_a_bank_without_deposits_pays_no_deposit_insurance |
| BK-38 | 預金は1人あたり（施設と銀行は1つあたり）上限額まで全額を守る。上限額は命令 `set_bank_policy` で決め、無制限にもできる | 決定 | `banking.deposit_insurance` | （未確認） |
| BK-39 | 引き継ぐ健全な銀行のない島で引き継ぎか清算を選ぶと、政府が銀行を引き取り、出資を消して損失を同じ順番で負わせて立て直す | 決定 |  | tests/core/test_playtest_fixes.py::test_single_bank_transfer_resolves_in_place |
| BK-40 | 救済と預金保護に国庫から出すのは、次のターンの優先の支払いを残した額まで。足りない分は預金の切り捨てで埋め、出したターンは国債で国庫を戻す（タブ 6 FS-13） | 決定 | `fiscal.rescue_after`, `banking.capital_floor` | tests/core/test_playtest_fixes.py::test_bailout_without_money_bails_in_and_leaves_bank_solvent, tests/core/test_codex2_fixes.py::test_bond_stats_include_bonds_issued_to_rescue_a_bank |
| BK-41 | 銀行ごとに求める利回りは、市場の利回りに国債への偏り（国債の額面÷資産が決めた割合を超えた分）の上乗せを足す。計画経済の国営銀行は上乗せしない | 決定 | `banking.bond_concentration` | tests/core/test_balance_round5.py::test_bank_bids_all_spare_reserves_at_rising_yields |
| BK-42 | 刷ったお金が物価に効く経路: 預金から使う割合を実質金利で動かす（タブ 4 LB-18）と、失業の多い島でも物価の分は賃金に追わせる（タブ 4 LB-05）。指値に物価の見通しを足す経路は入れない（2026-11-01 の測りで物価が年 11〜13% 上がり、効かない件は出ないため。台帳 2026-11-01） | 決定 |  | tests/core/test_shocks.py::test_printing_money_raises_prices |
| BK-43 | 計画経済の国は中央銀行を独立させられない（命令は通らない）。独立したまま計画経済に移った国（その命令のとき）と、前の版の世界で独立している計画経済の国（更新の段）は、政府の一部に戻る（プレイヤーの切り替えではないので、切り替えの後の戻せないターン数は見ず、数え始めもしない） | 決定（回5） |  | tests/core/test_balance_round5.py::test_planned_economy_cannot_make_its_central_bank_independent |
| BK-44 | 独立した中央銀行は国債の売買の市場で売り買いする。準備預金の足りない銀行が指値なしで売りに出した国債は、同じ額だけ指値なしで買う（買いオペ）。足りない銀行がなければ、買いオペで買って残っている額まで（独立する前に引き受けた国債は売らない）を、今の利回りか市場が求める利回りの高いほうまでで売りに出し、持ち高の少ない銀行が余りのお金で買う分だけ売れる（売りオペ。買い手がいなければ持ち続け、満期は中央銀行の持ち分と同じく乗り換える）。中央銀行の買いの指値は今の利回りで、買うだけで利回りを動かさない。準備の足りない銀行の売りは、外国の持ち手の売りより先に中央銀行が買う。国が出す国債を入札で買うことはしない | 決定（回5） |  | tests/core/test_balance_round5.py::test_independent_central_bank_buys_from_short_banks_and_sells_back |
| BK-47 | 家計の住宅ローン（W-186 の直し 回3）: 町の床を足す資材の代金の `housing.ltv` を、資材を買う層（W-190 の回から一般・技術者・資産を持つ層。今は一般の層だけ）が借り（頭金は預金から。計画経済の国の家計は借りない、タブ 2 PO-56）、毎ターンの返済が層の所得の `housing.dti` 以内の分まで。銀行と層ごとに1本にまとめ、期間は残高の重みで混ぜ直し、毎ターン「残り÷残りの期間」を返す。使わなかった分は約定の後すぐ返す。層を移る人は預金と同じ割合でローンも持って移り、返済が `loans.arrears_limit` 回続けて遅れた層のローンは残りを銀行の損として消す（家と人はそのまま） | 決定（回3） | `housing.ltv`, `housing.dti`, `housing.mortgage_turns`, `loans.arrears_limit` | tests/core/test_recession_round3.py::test_mortgages_merge_per_bank_and_layer_and_blend_the_term, ::test_people_who_lose_their_jobs_take_their_share_of_the_mortgage, ::test_a_layer_that_cannot_pay_its_mortgage_is_written_off_after_the_limit, ::test_households_borrow_for_new_towns_and_the_books_balance |
| BK-48 | 中央銀行の買いが値幅の中で買いきれなければ、値幅を越えて利回りを下げて買う（W-193。指値オペに近い）。銀行は利回りが準備預金の利回りに近づくほど持ちたい額を減らし、その差を売りに出す。準備預金の利回りより下には下げない | 決定（回3） | `banking.cb_sell_steps`, `central_bank.reserve_spread` | tests/core/test_recession_round3.py::test_banks_hold_fewer_bonds_as_the_yield_nears_the_reserve_rate, ::test_central_bank_buys_beyond_the_band_from_banks_willing_to_sell |
| BK-45 | 直近 1 年の利益がマイナスの銀行は、職員の下限 `banking.staff_floor` を外し、預金と融資の量に見合う人数まで減らす（経費の切り詰め）。利益がプラスのまま `banking.lean_turns` ターン続けば戻す | 決定（回7 後半） | `banking.staff_floor`, `banking.lean_turns` | tests/core/test_balance_round7b.py::test_losing_bank_cuts_staff_below_the_floor_until_it_earns_again, tests/core/test_playtest5_fixes.py::test_small_bank_hires_for_its_business |
| BK-46 | 破綻の前の合併: 直近 1 年の利益がマイナスで、自己資本比率が「規制＋`banking.risk_buffer`」を下回り、危ない融資を安く見た後の自己資本がまだプラスの銀行は、同じ持ち主の区分で直近 1 年の利益がプラスの健全な銀行（引き取った後も「規制＋`banking.risk_buffer`」以上、準備預金が最低限に足りる。預金の多い順）が引き取る。値段（安く見た後の自己資本）を株主に払い、すべてを引き継ぐ。1 ターンに 1 つ、計画経済の島ではしない。合併の後 1 年は新しい銀行が入らない | 決定（回7 後半） | `banking.risk_buffer` | tests/core/test_balance_round7b.py::test_merger_pays_shareholders_and_moves_everything |
| BK-49 | 資本家階級の株を担保にした借入（2026-11-03）: 新しい会社の出資に足りない分を、株の値打ち × 掛け目から今の残高を引いた分まで、金利の低い銀行から自己資本比率の規制（同じ参入の建設資金を貸した後の残り）と大口融資の規制（資本家階級を1つの借り手とみる）の残りずつ借りる。金利は政策金利＋銀行の利ざや、決めたターン数で均等に返す。残高が担保 × 掛け目を超えたら超えた分をその月の返済に足し（追い証）、返済が決めた回数続けて遅れたら残りを銀行の損として消す（担保の株を取って売る道は入れない） | 決定（2026-11-03） | `firms.pledge_ratio`, `firms.pledge_turns`, `loans.arrears_limit`, `banking.large_exposure` | tests/core/test_firm_founding_three.py::test_capitalists_borrow_on_their_shares_to_found_a_firm, ::test_margin_call_and_write_off |
| BK-50 | 管財人の運転資金（2026-11-10、FM-59）: 倒産した施設を動かす支払いに施設の預金が足りなければ、差し押さえた銀行が管財人の運転資金を貸す。ふつうの運転資金と分けた使い道で、分割で返さず、施設が売れたとき・取り壊すとき・国に移るときに一度に、前からの請求（未払い賃金・税・貸し手）より先に返す（遅れにも借り換えにもならない）。審査は「直近の変動費の利益が出ているか」だけで見る。自己資本比率の規制と準備の最低限にはかけ、貸せなければ島のほかの銀行が預金の多い順に貸す。先に返るので大口融資の規制には数えず、破綻処理と自己資本の計算で「返ってこないおそれの大きい融資」にも入れない。破綻処理の引き継ぎでは、差し押さえの記録の銀行と一緒に移す。引き継ぐ銀行がなければ政府が出資で入れ、同じ順で返してもらう。破綻から処理までのターンは新しく貸さない。2026-12-17（W-338）: 切り替え `firms.receiver_limits.enabled`（既定は切）が入のときは、利子・返し方・貸す枠・先の償却を BK-56 に、期限をタブ 5 FM-78 にする。2026-12-19（W-339）: 切り替え `firms.receiver_limits.budget`（既定は切。`enabled` が入のときだけ効く）が入のときは、作り方に産出のある施設の来月の資金計画の全額を貸すか貸さないかを BK-57 に、賃金か税を払えない管財の清算をタブ 5 FM-79 に、清算に移した月の始末をタブ 5 FM-80 にする | 決定（2026-11-10） |  | tests/core/test_receivership.py::test_bankrupt_facility_keeps_working_under_the_receiver, ::test_receivership_repays_its_loan_first_when_sold |
| BK-51 | 商社の輸入の運転資金（貿易金融。2026-11-11、W-269、FX-61）: 商社は利益で返す力（審査の①）が足りなくても、運転資金の残高が担保の値打ち × `loans.trade_ratio` 以内なら借りられる。担保は手元の輸入の荷と運ぶ途中の荷（仕入れ値と島の値段の低い方）、持っている外貨（今のレートと買ったときのレートの低い方）、この借りで買う荷（借りのうち輸入の見込みから持っている外貨を引いた分だけ。前のターンに外貨に換わらずに残った分は外す）。商社の資産と純資産にも外貨の持ち高と運ぶ途中の荷を同じ値打ちで入れる。自己資本比率と大口融資の規制は今どおり。政府が持つ商社でも、借りきれない輸入の分は政府が出資しない | 決定（2026-11-11） | `loans.trade_ratio`, `loans.working_turns`, `banking.large_exposure` | tests/core/test_trade_finance.py::test_trade_finance_lends_up_to_the_collateral, ::test_collateral_takes_the_lower_of_cost_and_island_price, ::test_assets_count_fx_and_cargo_in_transit, ::test_a_state_trader_gets_no_capital_for_imports_it_cannot_borrow |
| BK-56 | 管財人の運転資金の歯止め（2026-12-17、W-338。切り替え `firms.receiver_limits.enabled`、既定は切）: 入のとき、管財人の運転資金（BK-50）を次のとおりにする。法律の上の元金は、銀行は帳簿の残高と④で先に償却した額の和、政府は立替の額とする（部分直接償却は銀行の帳簿の切り下げで、請求を捨てることでも後回しにすることでもない）。①利子: 毎ターンの利子は、施設の預金のうち、次のターンの支払いとこの月の決算で払う法人税の見込みを超えた分（余り。動かさない施設は預金の全部）から、貸し手ごとの利子の割合で払う。払えない分は残高に足さず、銀行の利益にも施設の費用にも数えず、差し押さえの記録に銀行ごとの未収の利子として覚える（未収利息の不計上）。運転資金を貸して利子に回すことはしない。②余りで返す: 利子を払った後の余りで、元金（⑤と同じ分け方）、未収の利子の順に返す（キャッシュスイープ）。③枠: 新しく貸すのは、施設の預金・在庫（島の値段）・今の売り値の和（売れたときと取り壊すときに返す元になる額）から、法律の上の元金を引いた分まで。足りない分は前と同じく借りられないまま。切から入に替えた世界の、前から差し押さえている施設では、入に替えたときに残っていた元金をここで引かず、入に替えてから貸した分だけを引く（経過措置。返した分は、入に替えてから貸した分から先に減らす。前からの元金も請求としては残り、余りと⑤で返してもらう）。④先に償却: 毎ターン、法律の上の元金の合計がこの和を超えていれば、銀行ごとに、和のうち自分の法律の上の元金の割合の分（返ってくる見込み）を超えた帳簿の残高を、その月に貸し手の損として消し（部分直接償却）、消した額を銀行ごとに覚える。政府の立替は消さない。和が変わらなければ次の月は消さない。切から入に替えた世界の、前から差し押さえている施設では、超えた残高を期限（タブ 5 FM-78）までの残りの月で割って消す（経過措置。期限の前に清算に移れば、取り壊すまでの残りの月）。⑤売れたとき・取り壊すとき・国に移るときは、前からの請求（未払い賃金・税・貸し手）より先に、元金を貸し手ごとの法律の上の元金の割合で分けて返し（銀行の分は帳簿の残高を先に、残りを償却した分の戻り＝貸し倒れの戻りにする）、元金を返しきった残りで未収の利子（利子の収入）を銀行ごとの額の割合で返す。返す先の銀行が破綻していれば、償却した分の戻りと利子は政府に払い、破綻処理で引き継いだ銀行は覚えた額も引き継ぐ。この段は決算の後なので、戻りと利子は銀行の次の月の決算の損益に入れる（株の担保の売りの戻りと同じ。返しきれない帳簿の残高を消す損の入れ方は前のまま）。⑥期限はタブ 5 FM-78。統計 `receivership.interest_paid`・`receivership.interest_unpaid`・`receivership.swept`・`receivership.written_down`。切のときは前のまま（利子は残高に足して銀行の収入に数え、枠も期限もなく、売れるか取り壊すまで額面のまま残る） | 実装済み・既定は切（2026-12-27 に入にしようとして、24 島 × 300 ターンの短い回し（測り switches-short-1227・switches-short2-1227、12-27、48 組。どの財も見る品切れの月の線）で、歯止めと資金計画だけ入の腕は、品切れの月が 1 つの世界で 1,632.75 → 1,759.58（差 +126.83 ± 34.87、標準誤差の 3.6 倍）に増えて線を外した（化学品の品切れの月の線も +14.25 ± 6.87、2.1 倍で外した）ので、切のまま残した。わけの見当はタブ 5 FM-79 の説明の終わり。長い測りは線の内だった: 測り switches-on4-1227（full 16 組）で、管財人の歯止めと資金計画だけ入の腕が線 5 本とも合格（崩れ 304 → 326、実質 GDP 1.005 倍・人口 1.000 倍、物価の中央値 1.001、銀行の破綻 2 → 6、返ってくる見込みの 2 倍を超えた貸しの残る施設×ターン 24,743 → 0）。動いている世界で途中から管財人の歯止めと製油所だけを入にする腕（測り switches-mid-1227）も線 7 本とも合格（崩れ 304 → 315、実質 GDP 0.999 倍・人口 1.000 倍、物価の中央値 1.001、化学品の品切れの率の差の中央値 -0.19 ポイント、燃料の品切れの率の差の中央値 +0.07 ポイント、入にしてから 40 ターンの銀行の破綻 0 → 0、入にして 24 ターンたった後の、返ってくる見込みの 2 倍を超えた貸しの残る施設×ターン 16,637 → 0））。2026-12-17 に作った（本人のカード「載せて直す」。ネオンの見直し #9018・#9019 の直しを入れた） | `firms.receiver_limits.enabled`, `firms.receiver_limits.loan_turns` | tests/core/test_receiver_limits.py::test_unpaid_interest_is_kept_off_the_balance_and_profit, ::test_interest_is_paid_from_spare_cash, ::test_interest_is_split_among_lenders_when_cash_is_short, ::test_spare_cash_repays_the_receiver_loan_first, ::test_spare_cash_leaves_the_corporate_tax_of_the_month, ::test_new_receiver_loans_stay_within_the_estate, ::test_lending_from_before_the_switch_does_not_fill_the_room, ::test_written_down_principal_still_counts_against_new_loans, ::test_loan_above_the_estate_is_written_down_and_recovered_when_sold, ::test_excess_from_before_the_switch_is_written_down_over_the_term, ::test_write_down_beside_a_government_advance_happens_once_and_close_splits_by_legal_principal, ::test_close_pays_in_order_when_the_money_runs_out, ::test_term_counts_written_down_and_unpaid_claims, ::test_turns_with_the_limits_keep_the_books, tests/core/test_receiver_budget.py::test_excess_from_before_the_switch_is_gone_before_an_early_demolition |
| BK-57 | 管財人の資金計画（2026-12-19、W-339。切り替え `firms.receiver_limits.budget`、既定は切。BK-56 の切り替え `firms.receiver_limits.enabled` が入のときだけ効く）: 入のとき、作り方に産出のある施設（BK-50 の審査を全力の変動費の利益で見られる施設）の管財人の運転資金（BK-50）は来月の資金計画で貸す。①資金計画: 次の雇用の段の初めに何より先に払う、差し押さえの後の未払い賃金と未払いの税（差し押さえの前の分は差し押さえのときに請求の記録へ移っている）と、この月の決算で払う法人税の見込み（BK-56 の①と同じ）と、次のターンの支払い（賃金・抱えた人の賃金・操業目標の分の原料と電気代と運賃など。運転資金のふつうの見込みと同じ）の和。②全額か、貸さないか: 期限（タブ 5 FM-78）を先に見て、期限の内の施設だけ貸す。資金計画から施設の預金を引いた足りない分は、変動費の利益が出ていて（BK-50 の審査のまま）、BK-56 の③の枠（預金・在庫・今の売り値の和から法律の上の元金を引いた分）に収まり、貸し手（差し押さえた銀行、次に島のほかの銀行の預金の多い順）の自己資本比率の規制と準備の最低限の残りの和が足りない分以上あるときだけ、一度に貸す（貸す前に和を確かめるので、1 行目が貸した後に 2 行目が足りずに一部だけ貸すことはない。前の銀行が貸すと、施設の預金のある銀行の準備は増えるだけなので、後の銀行の残りは減らない）。島に銀行がなければ、政府が国庫の出せる額の内で全額を立て替えるか、立て替えない。島の銀行がみな破綻して処理を待つ月は、銀行も政府も貸さない（BK-50 の「破綻から処理までのターンは新しく貸さない」。政府が立て替えると、処理で切り捨てる破綻した銀行の預金に入る）。どれかが足りなければ何も貸さない（一部だけ貸すと、翌月の初めに未払い賃金を払って消え、原料と電気を買えないまま施設は動かない）。③余り: 動かしている施設が BK-56 の①の利子と②の返済に回す余りは、預金のうち資金計画を超えた分にする（未払いの賃金と税を払う分を返済に回さない）。動かさない施設は BK-56 のまま預金の全部（運転資金を、差し押さえの後の未払いの賃金と税より先に返す）。④期限（タブ 5 FM-78）の「次の支払いに足りない」も資金計画で見る。⑤差し押さえの後の賃金か税を払えずに残し、全額を借りられない月が続いたときはタブ 5 FM-79（清算に移る）。清算に移した月の始末はタブ 5 FM-80（預金の全部で返す・全員を解雇する）。⑥統計 `receivership.unfunded`（資金計画の足りない分を貸さなかった、動かしている管財人の施設の数。毎ターン）と `receivership.relapsed`（資金計画の全額が預金か借入でそろった次の月に、また差し押さえの後の未払いの賃金か税がある施設の数。毎ターン。賃金の段の解雇手当や、見込みを超えた支払いが、資金計画ちょうどの預金を削った分を測りで見る）。作り方に産出のない施設（海運業・商社・港・土木業者・運送業・証券取引所）は、変動費の利益が賃金の分だけ負になって BK-50 の審査にいつも通らず、前から借りないので、入でも前のまま（資金計画に未払いを足さず、FM-79 も数えない。審査と資金計画の見直しは別の項目）。切のときは前のまま（足りない分は次の支払いだけで見て、枠と貸し手の貸せる分だけ貸す） | 実装済み・既定は切（2026-12-19 に作った。12-27 の短い回しで品切れの月の線を外した。数字は BK-56。本人のカード「W-339 を直して測り直す」。ネオンの見直し #9128・#9132・#9133 の直す点を入れた） | `firms.receiver_limits.budget`, `firms.receiver_limits.enabled` | tests/core/test_receiver_budget.py::test_budget_is_off_by_default_and_needs_the_limits, ::test_plan_puts_unpaid_wages_and_taxes_before_next_payments, ::test_receiver_lends_the_whole_plan_at_once, ::test_nothing_is_lent_unless_the_whole_plan_fits, ::test_two_banks_lend_the_whole_plan_together_or_not_at_all, ::test_no_receiver_loan_while_every_bank_awaits_resolution, ::test_facilities_without_outputs_keep_the_old_receivership, ::test_term_looks_at_the_plan, ::test_unpaid_wages_after_a_covered_month_are_counted, ::test_turns_with_the_budget_keep_the_books |
| BK-58 | 株担保の借入の返済で、次のターンの食べ物の額を残す（2026-12-20、W-238 の残り。切り替え `loans.pledge_keep_food`、2026-12-22 から既定で入）: 入のとき、資本家階級の株を担保にした借入（BK-49）の返済は、銀行の段（`loans.pledge_after_dividends` が入なら払えるだけ払う分）・配当の入った後の後払い（参入と退出の段の初め）・追い証（その月の返済に足した分）のどれも、層の食べ物の額（層の人数分のいちばん安い食べ物。消費税と家計の運賃を含む。LB-42 の物差しと同じ `food_cost`）の `loans.pledge_keep_food_turns`（2）ターン分を手元に残して払う。足りない分はこれまでどおり遅れに数え、`loans.arrears_limit` 回続けば残りを銀行の損として消す（上場株なら担保の株を取る。SM-20）。ほかの借り手と、資本家階級のほかの借入（住宅ローン）は変えない。残したために払わなかった額は統計 `loans.pledge_food_kept`（3 版、2026-12-21: 最後の払いでだけ数える。`loans.pledge_after_dividends` が入なら配当の後の後払いで、切なら銀行の段で。借入がいくつあっても、借り手ごとに min(返す額の合計, 初めの使えるお金) − min(返す額の合計, max(0, 初めの使えるお金 − 残す額)) で、手元と残す額を超えない） | 実装済み・既定は入（2026-12-22 から、13 個を一緒に入にした測り switches-on2-1221 で線 4 本とも合格）。2026-12-20 に既定は切で作った（1 回目の測り w238-keep-food-1220・2 回目 w238-keep-food2-1220 は MK-55 と一緒、2 回目は LB-50 も一緒。2 回目は線 1 だけ届かず、測り直した。3 版の測り w238-keep-food3-1221（BK-58・MK-55・LB-50 の 3 版を一緒に入）は線 5 本とも合格（資本家階級がお金で食べきれなかった島×ターン 202 → 4、飢えで亡くなった人 1,903 → 0、崩れ 381 → 406 で線の +30 までの余りは 5、実質 GDP 0.993 倍・人口 0.999 倍、物価の中央値 1.014）。W-288（FM-85）の 5 版と一緒に入にした測り w288-w238v3-combo-1221も線 5 本とも合格（衣料が買いたい量の 6 割未満の島×ターン 0.467 倍、崩れ 356 → 374、飢えで亡くなった人 506 → 0）） | `loans.pledge_keep_food`, `loans.pledge_keep_food_turns`, `loans.pledge_after_dividends`, `loans.arrears_limit` | tests/core/test_pledge_after_dividends.py::test_pledge_paid_after_dividends_keeps_next_turns_food, ::test_banking_stage_keeps_food_for_owners_pledge, ::test_keep_food_leaves_other_borrowers_alone, ::test_pay_loan_leaves_what_it_is_told_to_keep, ::test_keep_food_switch_is_on_by_default, ::test_kept_food_is_not_counted_once_per_loan, ::test_kept_food_is_counted_after_dividends_only, ::test_kept_food_after_dividends_is_counted_once |
| BK-59 | 商社の運転資金の借り換え（輸入ユーザンス、2026-12-23、台帳 W-364 の測りで見つけた黒字なのに倒れる商社から、切り替え `loans.trade_rollover`、2026-12-30 から既定で入）: 入のとき、計画経済でない島の商社が、このターンに払う借入の元金と利子に手元のお金が足りなければ、このターンに返す運転資金の元金の分までを借り直して払う。担保の枠（BK-51。担保の値打ち × `loans.trade_ratio`）と借入の割合の審査（`loans.max_leverage`）は、その元金を引いた残高で見る。担保は手元と運ぶ途中の荷と外貨だけで、これから買う荷（BK-51 の輸入の見込み）は入れない（返すための借りで新しい荷は買わない）。利子と、建設資金など運転資金でない借入の元金の分は、枠に余裕があっても貸さない。返すお金は、運転資金から先に充てる（建て増しの建設資金を先に借りていても、借り換えたお金がその返済に回らないように）。だから、借り直しても運転資金の残高は返す前より増えない。ほかの施設と同じ審査（利益で返す力）に通る商社は、今までどおり足りない額を借りられる。輸入の見込みがないターンも、荷が残っていれば同じ。担保は荷の仕入れ値と島の値段の低い方なので、売れない荷の値段が下がれば枠も縮み、収まらない分は今までどおり遅れに数える。銀行の側の規制（自己資本比率・大口融資）も今どおり。わけ: 運転資金は `loans.working_turns`（6）ターンで均等に返すのに、荷は注文してから着くまでに船の往復で 3〜5 ターン、売り切るまでにさらに在庫の目安の 2 ターンかかる。今の形は枠を返す前の残高で見るので、枠いっぱいに借りた商社は返した分を借り直せず、荷がまだ船の上にある間に手元のお金が尽き、荷などの資産が借りより大きいまま 3 ターン遅れて倒産していた | 実装済み・既定で入（2026-12-30。測り next-fixes-1229 は、W-254 の線 4 本と W-364 の線 5 本とも合格） | `loans.trade_rollover`, `loans.trade_ratio`, `loans.max_leverage`, `loans.working_turns`, `loans.arrears_limit` | tests/core/test_trade_finance.py::test_a_trader_at_its_limit_may_roll_over_what_it_repays, ::test_the_roll_over_shrinks_with_the_collateral, ::test_only_market_traders_roll_over, ::test_the_roll_over_lends_no_more_than_the_principal_it_repays, ::test_interest_and_the_works_loan_are_not_paid_by_a_new_working_loan, ::test_a_solvent_trader_without_cash_does_not_fall_behind |
| BK-60 | 民営の段階工事の融資に感応度分析（値段が下がった時にも返せるかの確かめ）を加える（W-390）。FM-99 が入のとき、売れる量・原料費・燃料費・賃金は見込みのまま、工事後の産出の値段だけを指定の割合（入は 0.3）下げて変動費の利益を出す。工事の借入の利子と元金に今の借りの返済を足した毎ターンの額に届かないと貸さず、`firms.grade_price_refused` に数える。先に通常の見込みで返済の `loans.coverage` 倍があるかを見て、通った工事だけにこの審査をする（数えた件数が、値下がりを見込んだために断った分になる）。返済額が 0 なら値下がりの審査をしない。FM-104 が切でも全量の工事で確かめる。新規参入と建て増しには当てない | 実装済み・既定は切（0） | `loans.grade_price_drop`, `loans.coverage`, `firms.grade_expected_sales` | tests/core/test_grade_by_use.py::test_grade_price_drop_and_service, tests/core/test_grade_by_use.py::test_coverage_still_required_and_exact_service_accepted, tests/core/test_grade_by_use.py::test_entry_and_expansion_do_not_check_price_drop |

### 仮の決まり

| 番号 | 何の代わりか | いつ外すか |
| --- | --- | --- |
| BK-27 | 借金が返せる見込みを失った国の通貨の信用の崩れ（外貨や物への逃避・為替の暴落・買いだめ）。今は利回りが上限に張り付いても、中央銀行が引き受け続けて何も起きない。張り付いたことは画面と「注意」で知らせる（タブ 11 UI-67） | フェーズ4かベータ版の後 |

## 仕組み

### お金と帳簿

- お金を持つ主体は、家計の3つの層（一般の労働者・技術者・資本家階級）、独立採算の施設、市中銀行、政府、中央銀行の5種類。国庫直轄の施設は自分の口座を持たず、政府の帳簿の中の部門。
- 現金はなく、お金はすべて口座。金融の持ち物は「持ち手の資産＝出し手の負債」の1つの残高として持つので、持ち物ごとに勘定を足すといつも 0 になる。

| 持ち物 | 持ち手 | 出し手 |
| --- | --- | --- |
| 預金 | 家計の層・施設 | 市中銀行 |
| 準備預金 | 市中銀行 | 中央銀行 |
| 政府預金（国庫） | 政府 | 中央銀行 |
| 国債 | 市中銀行・中央銀行（外国の持ち手はタブ 9） | 政府 |
| 出資 | 資本家階級・政府 | 施設・銀行 |
| 融資 | 市中銀行 | 独立採算の施設 |
| 銀行間の貸し借り | 市中銀行 | 市中銀行 |
| 中央銀行の貸し出し | 中央銀行 | 市中銀行 |
| 非居住者の預金 | 外国の主体 | 中央銀行 |

- お金を動かすのは `ledger.post`（借り方・貸し方・金額・種類）と、それを使う `ledger.pay` だけ。`pay` は両側の預金を付け替え、取引銀行が違えば準備預金も付け替える。政府が払う・受け取るときは国庫と準備預金を付け替える。仕訳の種類は `packs/base/data/finance.yaml` にあり、施設の収支・財政・統計は仕訳の種類ごとの集計から作る。
- お金が生まれ・消えるのは、市中銀行の貸し出し（預金が生まれる）と返済（消える）、中央銀行の国債の買い入れと引き受け（中央銀行のお金が生まれる）と売り（消える）、中央銀行の貸し出しと返済・利子の受け払い・国庫への納付、破綻処理の預金の切り捨てと、海外の商人との売り買い（売りの代金は島の外に出て消え、買いの代金は島の外から入って生まれる。タブ 9）だけ。ほかの取引はお金を主体の間で移すだけ。
- 金額は通貨の最小単位の整数、金利は年率の1万分の1で持ち、1ターンの利子は「残高×金利÷12」の切り捨て。丸めは `ledger` の1か所だけ。
- 物の値打ちはお金の勘定に入れず、決算で数える（在庫はそのターンの値段、設備は建設費の減価償却の残り。タブ 5）。
- 記録の段の最後に、①仕訳の借り方と貸し方の一致、②前の残高＋仕訳＝今の残高、③お金の増減＝生まれた・消えた仕訳の合計、④預金と国庫がマイナスでない、を確かめ、崩れたらそのターンを失敗にして何も保存しない。島をまたぐお金の確かめはタブ 9。
- 保存のモデル（勘定・融資・国債と持ち高・仕訳・施設の帳簿）は `docs/architecture.md` を見る。

### 市中銀行

- 銀行はオフィス街のマスに入る施設（`banking.facility`）で、職員を雇う。預金と融資の合計が平均賃金の `banking.staff_volume` 倍に届かない小さい銀行は、その割合で少なく雇う（下限 `banking.staff_floor`）。職員が足りない割合だけ新しい融資を絞る。銀行の営業は自動で、行政力を使わない。
- 建国した島は銀行2つで始める（フェーズ2-1 から移し替えた混合経済の島は1つ）。
- 国営銀行はプレイヤーが建設の命令でオフィス街に建て、資本は国庫から出す。名前が重なる銀行には番号を付ける。
- 民間銀行の参入は政策（命令 `set_bank_policy` の参入。決めていなければ経済体制の既定）で決まる。「自由」なら、参入した後の銀行1つあたりの島の預金が `banking.entry_deposits` を超え、今ある銀行の自己資本利益率の平均が「政策金利＋`banking.entry_roe_margin`」を超え、政策金利が今の預金金利より高く、銀行の数が `banking.max_banks` 未満で、空いたオフィス街があれば、島の預金の `banking.entry_capital` を資本家階級が出資して開業する。「許可制」なら免許の命令 `grant_bank_license` を出したときだけ、「禁止」なら作られない。計画経済は国営銀行だけ。建たないわけ（オフィス街がない・出資が足りないなど）は島に残し、金融の画面に出す。
- 開業した銀行は、預金が目安に届くまで預金金利を政策金利まで上げて預金を集める。

### 預金と預金金利

- 家計の各層は預金を銀行ごとに分けて持ち、毎ターン預金の `banking.switch_share` までを「預金金利−危なさ」が高い銀行へ移す。危なさは、自己資本比率が「規制＋`banking.risk_buffer`」を下回った分に `banking.risk_weight` を掛けた値。
- 取り付け: 自己資本比率が規制を下回った銀行からは、毎ターン預金の `banking.run_share` がほかの銀行へ流れ出す。中央銀行から借りているだけでは流れ出さない。日銀や FRB がどの銀行に貸したかは預金者に見えない（公表しないか、ずっと後に出る）。前の決まりは「中央銀行から借りている銀行」からも流れ出すとしていたが、中央銀行からの借り入れは銀行の段の初めに返してから乗り換えを見るので、実際には一度も働いていなかった（X870 の比べで、外す前と後の結果が全く同じ。2026-11-11）。
- 施設の預金は取引銀行（借りている銀行、なければ島でいちばん大きい銀行）に置く。払うときは取引銀行の預金から先に使う。
- 預金金利は銀行ごとに、毎ターン `banking.rate_step` ずつ「政策金利−`banking.deposit_spread`」へ近づける。準備預金の余りと国債の額面（流通市場ですぐ売れるので流動性に数える。回5 から）が `banking.liquidity_target` を下回る銀行と、開業して預金を集めている銀行は政策金利へ近づける。初めの値は `banking.deposit_rate`。島の預金金利は銀行の平均。
- 利子は預金の全部に毎ターン付く。ただし、政府の預金と、口座を使う施設のない名前（国庫直轄の施設、もうない施設）の預金には付けない（後の方は 2026-12-27 から。タブ 9 FX-116）。
- 預金を使う割合と消費の式はタブ 4。

### 融資

- 使い道は2つ。建設資金と設備投資は、工事が済んでから `loans.grace_turns` は利子だけ払い、その後 `loans.construction_turns` で元金を均等に返す。運転資金は `loans.working_turns` で返し、貸し手と借り手ごとに1本にまとめ、返す時期に審査に通る分を借り換える（回転する運転資金）。
- 運転資金は、銀行の段で次のターンの支払い（操業目標の分の賃金・仕入れ・電気代・運賃）に預金が足りない独立採算の施設が、足りない分を借りる。
- 金利は変動金利で、毎ターン名前付きの式 `loan_rate` で計算し直す。m は銀行ごとの利ざや（`banking.margin` から始め、`banking.margin_range` の中で、貸したい額に借り手が足りなければ下げ、多ければ上げる）、ρ は `banking.rho`、D は借り手の借入、A は資産。

```latex
r_L = r_P + m + \rho \cdot \frac{D}{A}
```

- 審査: ①直近の「利払い前の利益＋減価償却−在庫の増加」（現金で見た営業の利益。売れずに積み上がった在庫は返済に使えない）の平均が、借りた後の毎ターンの返済の `loans.coverage` 倍以上（運転資金の元金は数えない）、②借入の合計が資産（設備の値打ち＋預金＋在庫）の `loans.max_leverage` 倍以下。記録のない施設は今の値段の変動費の利益で、据え置きの間の民営工場は全力で動いたときの見込みで見る（立ち上がりの赤字で断らない）。①を満たさなくても、運転資金の残高が在庫の値打ちの `loans.inventory_ratio` 倍以内なら貸す（在庫の担保）。
- 銀行が貸せるのは、③貸した後も自己資本比率が規制の値以上で、④1つの民営施設への残高が銀行の自己資本×`banking.large_exposure` 以下（大口融資の規制。国営施設は対象外）の分。借り手は金利の低い銀行から順に、その銀行が貸せる分ずつ借りる。自己資本が減って上限を超えた残高は、返す元金の借り換えで保てるが増やせない。
- 借りきれない運転資金は、国営施設なら政府が出資し、民営施設なら変動費の利益が出ている間だけ資本家階級が出資する（出ていなければ縮み、続けば撤退。タブ 5）。建設資金を借りきれなければ資本家階級が多く出資し、出資しきれなければ建たない。
- 返済の遅れ: 返済日に預金が足りなければ運転資金を借りて返し、借りきれなければ払える分だけ払い（払えなかった利子は残高に足す）、遅れの回数を1つ増やす。続けて `loans.arrears_limit` 回で倒産（破綻の段。差し押さえと売却はタブ 5）。
- 管財人の運転資金の歯止め（BK-56、2026-12-17、W-338。`firms.receiver_limits.enabled`、既定は切）: 前の管財人の運転資金（BK-50）は、分割で返さず、利子を毎月残高に足して銀行の利益に数え、売れるか取り壊すまで額面のまま帳簿に残る。期限も枠もないので、売れも取り壊されもしない施設があると、残高は返済のないまま利子で膨らみ、銀行は受け取っていない利子を利益に数え、終わる月に一度に貸し倒れになる。W-203 の 2 回目の測り（w203-merchant-fx-2-1216）の入の種 19・島 31 では、21 施設への 2 行の運転資金（1,324.8 億と 1,007.0 億、計 2,331.8 億）が T1098 に一度に償却され、島の銀行の自己資本の合計が 931 億から −1,395 億になり、翌月に 2 行が破綻した（掲示板 #9007。残高は月 0.5〜0.6% の利子だけで増えていた）。現実の DIP ファイナンスは、予算と担保の枠（ボローイングベース）の中で貸し、利子は毎月払ってもらい、余ったお金は返済に回させ（キャッシュスイープ）、期限（今は 1 年以内が多い）が来れば返してもらう。日本の銀行の自己査定では、破綻先・実質破綻先への貸し出しのうち担保や保証で回収できない分（IV 分類）を直接償却し（部分直接償却）、破綻懸念先より下への貸し出しは未収の利子を利益に数えない（米国の non-accrual も同じ考え）。入のときは BK-56 の①〜⑤のとおりにして、残高を返す元になる額の内に保ち、損をその月ごとに数える。先に償却した元金は、現実の会計と同じく帳簿の切り下げで請求は残るので、貸す枠・返す割合・期限の判定では法律の上の元金（帳簿の残高 ＋ 償却した額）で見る（2026-12-17 のネオンの見直し #9018・#9019。前の版は帳簿の残高だけで見ていて、償却の後に同じ枠で貸し直せ、政府の立替と並ぶと毎月銀行の分だけ削り続け、償却した銀行を返すときに後回しにしていた）。取り壊すときに一度に消えるのは、多くてもそのときの売り値の分（帳簿の値打ちの 0.5〜0.1 倍。期限の後は 0.1 倍）と、前の月からの値下がりの分になる。もう動いている世界を途中から入に替えると、前から利子で膨らんだ残高が替えた月に一度に損になり、薄い銀行が破綻しうるので、前から差し押さえている施設の分だけは、期限までの残りの月で割って消す（2026-12-23。期限の前に賃金を払えずに清算へ移れば〔タブ 5 FM-79〕、取り壊すまでの残りの月で割る。期限までで割り続けると、消し残した分が取り壊す月に一度に貸し倒れになる。ネオンの見直し #9892。現実の銀行の規制でも、貸し倒れの見積もり方を変えたとき（米国の CECL・EU の IFRS 9）の初めの損は、自己資本に米国で 3 年、EU で 5 年に分けて入れてよい経過措置が置かれた）。余りには、この月の決算の段で払う法人税の見込みを入れない（2026-12-23。初めは、次の支払いを超えた預金を全部返させていた）。銀行の段は決算の段より前なので、次の支払いちょうどまで返すと、決算で法人税が預金を削る。次の月は賃金を先に払い、残りで電気と原料を買うので、税の分の不足が電気と原料だけに掛かり、もうかっている施設ほど動けなくなる。民営の店の多い島を手元の小さな世界で作り、管財のもとの店 21 軒の計を見ると（売上 3,301 万、次の支払い 2,193 万）、法人税 190 万の不足で翌月の稼働率の平均が 100% から 69% に落ち、売上が減ってさらに動けなくなる輪に入り、5〜7 か月目に 19 軒が清算に移った。税の分を残すと、5〜7 か月目の清算は 0 軒になり、同じ形の 3 つの世界の合計でも、3 年半の清算が 34 軒から 7 軒に減った。現実の融資の契約でも、余ったお金での返済（excess cash flow sweep）の元は、営業の稼ぎから税・利子・運転資金の増えなどを引いた額にする。見込みは、この月の売上から費用と利子と繰り越した赤字を引いた利益 × 法人税率で、決算で決まる在庫の増減と減価償却は入れない（減価償却の分だけ多めに残る。在庫が減価償却より大きく増えた月だけは、払う税が見込みを上回り、差額が次の支払いの分を削る。実害が出れば BK-57 の統計 `receivership.relapsed` に出る）。前から差し押さえている施設の、入に替えたときに残っていた元金は、枠にも数えない（2026-12-23）。歯止めのない間に枠なしで貸し、利子で膨らんだ元金は枠の何倍にもなっていて、数えると、その施設だけ替えた月から 1 円も借りられない。歯止めは入に替えてから貸した分に掛け、前からの元金は請求として残して、余りと売れたお金から返してもらう（期限の数え方と試しの数はタブ 5 FM-78）。現実の会社更生法（平成 14 年法律第 154 号）の附則 2 条も、施行の前に申し立てられた更生事件は前の決まりのまま続けさせた。
- 管財人の資金計画（BK-57、2026-12-19、W-339。`firms.receiver_limits.budget`、既定は切。`enabled` が入のときだけ）: BK-56 の歯止めが入でも、管財人の運転資金は動けない工場の賃金に貸され続けうる。W-203 の 3b（w203-merchant-fx-3b-1217）の入・independent 種 2 の島 50 の消費財工場（施設 18）は、差し押さえ（T73）の後ずっと稼働率 0 のまま、管財人が T78〜83 に計 0.258 億を借り、T92 の取り壊しで 0.217 億が貸し倒れて、立て直した直後の小さい銀行（bank:23）の自己資本が割れた。同じ回を手元で回し、段ごとに施設の預金の出入りを追うと（3 か所。共有フォルダ w339/w339-trace-findings.md）、わけは運転資金の額の見方にあった。運転資金は「次の支払い − 預金」しか貸さないが、差し押さえの後に払えなかった賃金（未払い賃金）は次の雇用の段の初めに何より先に払われる（遅配の決まり。回3）。差し押さえの後しばらくは、抱えた人の賃金が全力の変動費の利益を超えて審査に通らず、その間の賃金が未払い賃金になる。審査に通って貸し始めても、貸した額は翌月の初めにその未払い賃金を払って全部消え、原料と電気を取り置けずに稼働率 0 のまま、その月の賃金がまた未払いになって、翌月の運転資金がそれを払う。施設 18 は 6 か月に借りた 0.258 億が、その月の賃金も原料も払わないまま、全部が翌月の初めの未払い賃金の支払いに消えた。島 14 の食品工場（施設 57）は 7 か月に 0.226 億を借りて 0.195 億が未払い賃金に消え、貸し始めて 8 か月目（T82）にやっと原料を買い、T83 から動き出した。現実の DIP ファイナンスは、資金繰りの予算（多くは 13 週の入りと出の見込み）を貸し手と決め、借り手は貸したお金を予算のとおりにしか使えない（外れれば貸し手は貸すのをやめられる）。開始の後の賃金も管財人の借入も共益債権で、更生計画によらず随時払う（会社更生法 127 条 2 号・5 号、132 条）。入のときは、先に払う未払いの賃金と税を来月の資金計画に入れ、その全額を貸せるときだけ一度に貸し、貸せなければ何も貸さない。資金計画の全額を貸せない月が続く施設はタブ 5 FM-79 で清算に移る。余り（BK-56 の利子と返済の元）も資金計画を超えた分にする（余りを返済に回した後に未払い賃金で預金が尽きれば、同じく原料を買えない）。全額を貸すので、未払い賃金のたまった施設に一度に大きく貸すことがある。その額は BK-56 の③の枠に収まり、枠を超える分は貸さずに FM-79 で清算に移るので、貸し手の損が枠を超えて増えることはない（枠を超えた分を先に償却する BK-56 の④は前のまま）。審査（変動費の利益が出ているか）は前のまま（タブ 5 FM-59。全力で動いたときの見込みで見る）。資金計画を貸せば原料と電気を買えるので、「動けるか」は全額を貸せるかで見る。 ネオンの見直し（掲示板 #9128）で次を足した。貸す前に、貸し手全体の貸せる額（自己資本比率の規制と準備の最低限の残り）の和が足りない分以上あるかを確かめる（1 行目が貸した後に 2 行目が足りずに、一部だけ貸すことをなくす）。政府の立替も、国庫の出せる額で全額か、立て替えないか。島の銀行がみな破綻して処理を待つ月（島の銀行がそろって破綻してから、次の破綻の段で処理するまでの 1 ターン）は、政府も立て替えない（BK-50 のとおり。立て替えると、処理の預金の切り捨てに巻き込まれる）。余りを資金計画で見るのは動かしている施設だけで、動かさない施設は前のまま預金の全部（差し押さえの後の未払いの賃金と税を、運転資金より先に払わせない）。海運業・商社など作り方に産出のない施設は、全力の変動費の利益が賃金の分だけ負になって審査にいつも通らず、前から管財人は貸さない（海運業の次の支払いには燃料が入らず、買いたい船の代金が入る）。この施設まで入にすると、賃金を払えない月が 3 か月続いて FM-79 に当たり、清算に移った海運業は売りの輪にも国の引き取りにも入らないので、前のまま（資金計画に未払いを足さず、FM-79 も数えない）にした。運賃の採算か直近の稼ぎで見る審査と、買いたい船の代金を外した資金計画は、別の項目で直す。全額を借りた次の月に、賃金の段の解雇手当（解雇の決まりがふつうなら賃金の 2 か月分、強いなら 6 か月分）が資金計画ちょうどの預金を削り、また未払い賃金が出ることはありうる。これは `receivership.relapsed` で数え、測りで見る。決算の段の法人税は、初めは同じく測りで見ることにしていたが、もうかっている施設ほど動けなくなると分かったので、資金計画に入れた（2026-12-23。わけは BK-56 の「余り」）。
- 商社の輸入の運転資金（貿易金融。2026-11-11、BK-51）: 商社は次の支払いの見込みに1ターン分の輸入の見込み（持っている外貨を引いた分。タブ 9 FX-61）を入れて運転資金を借りる。審査の①に通らなくても、残高が担保の値打ち × `loans.trade_ratio` 以内なら貸す。担保は手元と運ぶ途中の輸入の荷（仕入れ値と島の値段の低い方。足りない島の高い値段で数えると、仕入れ値より多く借りられて輪が回り、輸入で値段が下がると担保が急に減って倒産が続くため）、持っている外貨（今のレートと買ったときのレートの低い方）、この借りで買う荷（信用状で銀行が荷の書類を持つのと同じ。借りのうち輸入の見込みの分だけで、前のターンに外貨に換わらずに残った分は外す）。だから自己資金は仕入れの `1 − loans.trade_ratio` 要る（信用状の保証金）。商社の資産（審査の②と純資産）に外貨の持ち高と運ぶ途中の荷を同じ値打ちで入れる。政府が持つ商社でも、借りきれない輸入の分は政府が出資しない（国庫が輸入を丸ごと出す形にしない）。回転の運転資金なので、輸入を続ける間は借りが残る（現実の輸入の信用枠と同じ）。
- 商社の運転資金の借り換え（BK-59、`loans.trade_rollover`、2026-12-30 から既定で入）: BK-51 のねらいは「輸入を続ける間は借りが残る、回転の運転資金」だが、枠を返す前の残高で見るため、枠いっぱいに借りた商社だけは回転せず、6 ターンで返し切る借りになっていた。商社が開いて間もない時期は自己資金が薄く、枠いっぱいまで借りて荷を積むので、当たるのは若い商社に偏る（記録だけの長い回し w364-why-1222 で、60 ターン目までに倒れた商社の 48 件のうち 41 件は、荷などの資産が借りより大きかった）。現実の輸入金融は、荷が着いて売れ、代金が入るまで支払いを延ばす（輸入ユーザンス。続けて円で借り直す、はね融資）。銀行は荷の書類を担保に持ち、荷の値打ちを超えて延ばさない。入なら、返す元金の分だけ、同じ担保の枠の中で借り直せる。利子の追い貸しと設備のお金の付け替えはしない: 切のとき（前のまま）は、輸入の見込みがある商社なら、返済の段でも枠に余裕のある分だけ、利子や建て増しの建設資金の元金まで運転資金で借りて払えるが、入では返す運転資金の元金の分までにする（2 版、2026-12-27、ネオン #9857）。返す期間 `loans.working_turns` を商社だけ長くする形は採らない: 売れない荷の借りまで遅く返すことになり、荷の値打ちに合わせて縮まない。借り直したターンは、銀行の貸し足しの今までの決まりで 1 回の返済額を出し直すので、毎ターン借り直す商社の 1 回の返済は、残高の 6 分の 1 から 5 分の 1 へ近づく。50 島 × 60 ターンの世界 4 つ（plan 種 1・4、open 種 1、independent 種 1）で比べた商社の倒産は、1 版（2026-12-23）が切 11 件・`trade.steady_import` だけ入 17 件・`loans.trade_rollover` も入 2 件、2 版（2026-12-27、土台の main も新しい）が切 9 件・10 件・4 件。2 版の実質 GDP と人口の差は 1% まで、物価は切の 0.977〜1.007 倍（下がった世界は、`trade.steady_import` だけでも同じだけ下がる）
- 住宅ローン（回3、BK-47）: 町が育つ資材を一般の層が市場で買うとき（タブ 2）、代金の `housing.ltv` を `housing.mortgage_turns` ターンのローンで借り、頭金は預金から出す。借りられるのは、毎ターンの返済（今の金利の利子＋元金）が層の直近の所得の平均の `housing.dti` 以内の分まで（国全体の住宅ローンの返済は所得の 5〜10%）。金利は政策金利＋銀行の利ざや（借り手は施設でないので ρ の項はない）。借りるのは市場の段で注文を出すときで、約定の後に資材に払った額の `housing.ltv` を超えた分をすぐ返す（借りたお金が預金に残ると消費に回る）。銀行と層ごとに1本にまとめ、新しく借りるたびに残りの期間を残高の重みで混ぜ直し、毎ターン「残り÷残りの期間」を返す。払った利子は層の所得から引く。仕事を失って失業者の層へ移る人は、預金と同じく1人あたりの額でローンも持って移り（職に就けば戻る）、所得の少ない失業者の層は返せなくなりやすい。返済が `loans.arrears_limit` 回続けて遅れた層のローンは、残りを銀行の損（貸し倒れ）として消す。家と人はそのまま（差し押さえて売る道は入れない）。自己資本比率の規制では会社の融資と同じに数え（今の規制はリスクの重みを持たない）、大口融資の規制はかけない。
- 株を担保にした借入（2026-11-03、BK-49）: 資本家階級（hh:owners）が新しい会社の出資に預金で足りないとき（タブ 5 FM-56）、持っている民営の会社の株を担保に借ります。株の値打ちは会社の預金と施設の純資産の和（株の市場がないので非上場の会社と同じく純資産）で、借りられるのはその `firms.pledge_ratio`（掛け目。上場株の担保ローンで 5〜7 割、非上場はそれより低いのが現実）から今の残高を引いた分までです。金利の低い銀行から順に、同じ参入の建設資金を貸した後の自己資本比率の規制の残りと、大口融資の規制（資本家階級を1つの借り手とみる。現実には大勢の資本家なので、ここは現実より厳しい形）の残りずつ借ります。金利は政策金利＋銀行の利ざや（住宅ローンと同じく ρ の項はない）、`firms.pledge_turns` ターンで均等に返し、払った利子は層の所得から引きます。毎ターン、残高が「株の値打ち × 掛け目」を超えたら超えた分をその月の返済に足します（追い証。会社の赤字・倒産・国有化で担保が減ったとき）。返済が `loans.arrears_limit` 回続けて遅れたら、残りを銀行の損（貸し倒れ）として消します。現実では銀行が担保の株を取って売りますが、株の市場がないので、住宅ローンと同じくその道は入れません（現実と違う形）。借りるのは出資の足りない分に、株を担保にした借入の返済の `firms.operating_turns` ターン分を足した額で、その分は手元に残します（配当は銀行の段より後に入るので、預金を全部出資に入れると次の月の返済が遅れる）。資本家階級は配当で預金がたまるので、遅れるのは会社が軒並み倒れたときだけの見込みです。計画経済に移って資本家階級を一般の層にまとめるときは、その前に預金（国有化の代金を含む）で返し、返しきれない分を銀行の損として消します。株の値打ちは、債務超過の施設をマイナスのまま足して会社ごとに 0 で止めます。
- 株担保の借入の後払いと食べ物の額（W-238・BK-58）: 資本家階級の株担保の借入の返済は、銀行の段で払えるだけ払い、足りない分は遅れにせず、配当の入った後（参入と退出の段の初め、出資に回す前）に払います（W-238、`loans.pledge_after_dividends`、既定は入。配当は銀行の段より後に入るので、ターンの終わりには足りるのに銀行の段で遅れ、3 回続いて焦げ付いていたため）。ただ、この後払いは手元を全部使えるので、配当が減ると預金が空になり、資本家階級は次のターンの市場の段で食べ物を買えずに飢えます（買い物は今の預金から払うため）。遅れが `loans.arrears_limit` 回続いて焦げ付くか、配当が返済を上回るまで飢えが続きました（W-288 の測りの命令なしの島。記録だけの回し w288-owners-stage-1220 の 300 ターン 4 本で、資本家階級がお金で食べられなかったターンの前のターンには、95 回のうち 93 回で後払いが銀行の段の後のいちばん大きな出でした。例: 入 種 1 の島 11 は、配当が 1 ターン 840 万から 130 万に減る間も後払いが毎ターン 130 万〜270 万を取り、預金が食べ物の額を下回った次のターンから 5 ターン食べ物が足りず、292 人が亡くなった。記録だけの回し w288-none-starve-1220）。BK-58 が入なら、株担保の借入の返済（銀行の段・後払い・追い証）は層の食べ物の額の `loans.pledge_keep_food_turns`（2）ターン分を残して払い、足りない分は遅れに数えます。現実の家計も借金より先に食べ、払えない分が遅れになります（差し押さえでも、標準的な世帯の 2 か月分の生計費を勘案した 66 万円までのお金は取れない。民事執行法 131 条 3 号・施行令 1 条）。2 ターン分は差し押さえで残す 2 か月分の生計費に合わせた値です。命令なしの 50 島・90 ターン・種 1 と 2 の試し（建国の繊維工場を置かない形）で、資本家階級がお金で食べきれなかった島×ターンは、切 1・2 → 1 ターン分 1・3 → 2 ターン分 0・4 でした。2 ターン分で残った 4 つは、手元に食べ物の額の 2 倍があるのに、市場の段で好みの献立を使える額に合わせて同じ割合で減らして買い、6 割ほどしか食べられない形で、返済の側では直りません。これはタブ 3 MK-55（`household.food_within_budget`）で直し、BK-58 と MK-55 の両方を入にすると 0・0 でした（MK-55 だけなら 1・1）。追い証は、長い回し（full 16 組の切。記録だけの回し w238-margin-long-1220）で株担保の借入のある島×ターン 98,864 のうち 13 回、資本家階級の預金以上は 6 回とまれですが、同じ道で食べ物の額を残します。遅れが続けば焦げ付くのはこれまでと同じなので、銀行の損は増えうると見ていましたが、2 回目の測り（w238-keep-food2-1220、LB-50・MK-55 と一緒、full 16 組）では貸し倒れの額は切の 0.813 倍に減りました（同じ測りで崩れは 381 → 390 で減っておらず、減ったのは資本家階級がお金で食べきれなかった島×ターン 202 → 23 と、飢えで亡くなった人 1,903 → 0 です。貸し倒れが減ったわけの内訳は確かめていません）。BK-58 の残す額は層の食べ物の額（前のターンの値段、売りの量の縛りなし）の 2 ターン分のままなので、LB-50 の 3 版の 1 ターン分（値幅の上端・前のターンの取り分の内の献立）を下回る場面がありえます（ネオンの確かめ #9595。今は変えず、3 版の測りでお金で食べきれない島が残れば、まずここを見ます）。残したために払わなかった額（`loans.pledge_food_kept`）は、最後の払いでだけ数えます（3 版、2026-12-21）。2 版は銀行の段の払いでも数え、配当の後に全部払えたターンにも残り、払えなければ同じ額を 2 回数え、払えない借入がいくつもあると借入ごとに同じ手元で数えて重ねていました（ネオンの見直し #9563。2 回目の測りの参考の 93 億は数えすぎを含む）。
- 経済体制: 混合経済では、国営銀行が基幹産業（体制で国営と決まっている施設）に利ざやなしで貸す（政策融資。`packs/base/data/regimes.yaml` の `policy_loans`）。計画経済では、国営銀行が国営施設に審査なしで貸し、返済が遅れたら借り換えさせるので倒産しない。国が休止にした施設（タブ 5 FM-102）には、どの体制でも貸さず、足りない分は国が出資する。

### 銀行の体力と準備預金

- 銀行の貸借対照表は勘定から計算する（資産は準備預金・融資・国債の時価・銀行間の貸し出し、負債は預金・銀行間の借り入れ・中央銀行からの借り入れ、残りが自己資本。建物は数えない）。
- 自己資本比率＝自己資本÷融資の残高（国債と準備預金は危なさを 0 として数えない）。規制の値 `banking.regulatory_ratio` を下回ると新しく貸さない（貸し渋り）。
- 損益は、融資・国債・準備預金・銀行間の受け取りの利子から、預金・銀行間・中央銀行への利子、職員の賃金、貸し倒れを引き、国債の実現損益を足した額。法人税の後、`firms.payout` を配当（民間）か国庫への納付（国営）にする。払った後も自己資本が目安（「融資×（規制＋`banking.risk_buffer`）」と「預金×`banking.capital_floor`」の大きい方）以上に残る分までしか払わない。自己資本には貸出や国債の値打ちが入っているので、配当は手元の現金（払える額）も超えない。
- 準備預金は預金の `banking.reserve_ratio` を最低限として中央銀行に置く。銀行をまたぐ支払いで準備預金が動き、最低限を下回った銀行は国債を売るか銀行間で借りる。余りには「政策金利−`central_bank.reserve_spread`」の利子が付き、余りの一部で国債を買う。

### 中央銀行

中央銀行は島に1つの、地図に載らない帳簿だけの主体。

| 手段 | 独立していないとき | 独立しているとき |
| --- | --- | --- |
| 政策金利 | 命令 `set_monetary_policy` で決める（`central_bank.rate_range` の中） | 式 `policy_rate` で自動 |
| 国債の売買 | 同じ命令で1ターンに買う・売る額を決め、売買の市場に指値なしで出す | しない |
| 直接の引き受け | 売れ残りを引き受ける政策と、命令で額を決めた引き受け | しない |
| 自分の持ち分の乗り換えと借り換えの買い支え | する | する（中央銀行自身の操作だから） |
| 銀行への貸し出し | 担保を取って自動。担保のない緊急の貸し出しは命令 `emergency_loan` | 自動の貸し出しは同じ。緊急の貸し出しは自己資本がプラスの銀行に自動 |

- 独立した中央銀行の政策金利（名前付きの式 `policy_rate`）。r\* は `central_bank.natural_rate`、π は直近12ターンの物価上昇率、π\* は `central_bank.inflation_target`、u\* はふつうの失業率、a と b は `central_bank.inflation_weight` と `central_bank.unemployment_weight`。1ターンに `central_bank.max_step` まで動かし、`central_bank.rate_range` に収める。

```latex
r_P = r^{*} + \pi + a\,(\pi - \pi^{*}) - b\,(u - u^{*})
```

- 独立させる・戻すのは命令 `set_independence`（行政力2）で、切り替えた後 `central_bank.switch_lock_turns` は戻せない。「独立」は政府が中央銀行に命令できないことを指し、政策の手段とは分ける。独立をやめたら国債の売れ残りの扱いを独立の前に戻す。
- 計画経済の国は独立させられない（BK-43。回5 のカード「両方」）。ソ連の国立銀行（ゴスバンク）や中国の人民銀行のように、計画経済の国立銀行は政府の一部で、お金を国の計画どおりに出す窓口だから。独立したまま計画経済に移ると、国有化の代金を引き受けるため政府の一部に戻る。
- 独立した中央銀行も、市場では国債を売り買いする（BK-44）。独立して禁じられるのは国が出す国債を直接買うことで、市場での売り買いで銀行の準備を整えるのはふつうの仕事（ユーロ圏・日本・アメリカ）。準備預金の足りない銀行が売りに出した国債を買い、足りない銀行がなければ買った国債を売り戻す。入れる前は、銀行が1つの島で国の黒字が準備を吸い上げると、国債を売る相手がなく、銀行が中央銀行から半年以上借り続けた。
- 銀行間の貸し借り: 中央銀行の段で、準備預金が最低限より多い銀行が貸し手、少ない銀行が借り手になり、次のターンの銀行の段で返すお金を、金利を値段にした板寄せで貸し借りする。値幅は「政策金利±`central_bank.corridor`」で、下端は準備預金の余りに付く金利、上端は中央銀行から借りる金利。貸し手は余りを3段に分けて出し、借り手は上端まで借りる。破綻した銀行には誰も貸さない。
- 中央銀行の貸し出し: それでも最低限に足りない銀行に、国債の時価と延滞のない融資を担保に（担保の値打ちの `central_bank.collateral_ratio` まで）上端の金利で貸す。担保も足りず最低限を満たせない銀行は資金繰りが破綻し、破綻の段で破綻する。準備預金がマイナスのままでは払えないので、マイナスの分はいつも貸す。
- 中央銀行の利益（国債と貸し出しの利子と国債の実現損益−準備預金の余りの利子）は、決算の段で全額を国庫に納める。損失は繰り越して後の利益で埋めてから納め、自己資本がマイナスになっても破綻しない。国庫の預金には利子を付けない。
- 中央銀行が持つ国債の利子は納付で国庫に戻るので、中央銀行が多く持つ国では不履行の後の高い利回りが罰としてあまり効かない。現実の仕組みに近いので残す。罰として効くのは、損をした銀行の融資の停止と救済の費用。
- 外貨準備・為替介入・外国の国債の買い入れ・通貨の融通はタブ 9。

### 国債の発行と入札

- 期間は3つ（1・5・10年。`packs/base/data/finance.yaml` の `bond_term`。期間の上乗せもそこにある）。額面で発行し、利率は入札で決まった利回り。利払いは発行の次のターンから毎ターン「額面×利率÷12」、満期に額面を返す。建国の国債の期間は `founding.money.bond`。
- 発行の額は国債の段が決める: 今のターンの利払いと償還に国庫が足りない分（借り換え）と、「次のターンの国債以外の支出の見込み×（1＋`bonds.buffer_turns`）＋次のターンの利払い−国庫の残高」（タブ 6 FS-12。1 回に出す額は OV-31 の限りまで）。期間は政策の割合（`bonds.auto_terms` が既定）で分ける。命令 `set_bond_policy` で、期間の割合・売れ残りの扱い・追加の発行・中央銀行の直接の引き受け（額はそのターンだけ）を決める。
- 入札: 買い手は市中銀行（資本取引を認めた国では外国の買い手も。タブ 9）。各銀行は準備預金のうち「最低限＋預金×`banking.liquidity_share`（決算の支払いと預金の出入りの分。足りなくなれば国債を売るので小さくてよい）」と、中央銀行と銀行間から借りている額（前のターンに借りてこのターンの初めに返した額を含む。返したばかりの分を満期のお金で国債に戻すと、またターンの終わりに中央銀行から借りることになる）と、政府の預金（国がいつでも引き出すので全額を準備のまま持つ。FS-24）を超えた分を `banking.auction_steps` の段に分けて注文し、発行額が売れるいちばん低い利回りで全員が買う。段の指値は、その段まで買ったときに銀行が求める利回り。満期で戻ったお金と増えた預金は、次の入札で国債に戻る（日本の銀行が預金の余りを国債で持つのと同じ）。
- 銀行ごとに求める利回り: 市場の利回りに、国債への偏りの上乗せを足す。偏りは国債の額面÷資産（準備預金・融資・国債・銀行間の貸し）で、`banking.bond_concentration` の `free` を超えた分に `premium` を掛ける（1つの借り手に偏る危うさ）。中央銀行の持ち分は入らない。計画経済の国営銀行は預金を国に貸すのが仕事なので上乗せしない（ソ連の貯蓄銀行の預金は国の借り入れに回った）。
- 市場の利回り（名前付きの式 `bond_yield`）。λ\_T は期間の上乗せ、I/R は返す力の比（中央銀行以外の持ち手に払う利子÷国債と中央銀行からのお金を除く国の収入。どちらも年。収入の記録が12ターンに足りなければ平均の12倍）で、θ（`bonds.burden_threshold`）を超えた分に `bonds.burden_sigma` を掛ける。中央銀行に払う利子は納付で国庫に戻るので数えない（カード「市場の分だけ」、2026-10-15）。σ×（市場の持つ借金÷年の収入）が 1 を超えると、利回りの上がった分の利払いがさらに利回りを上げる雪だるまになり、上限まで上がる（2010年のギリシャ）。外国の持ち手・中央銀行の乗り換えと引き受け・初めの利回りはこの値を使う。κ は `bonds.kappa`、δ は不履行の上乗せ、β は中央銀行が独立していれば `bonds.independence_discount`。上限は `bonds.max_yield`（仮。BK-27）。

```latex
y = r_P + \lambda_T + \sigma \cdot \max\left(0, \frac{I}{R} - \theta\right) + \kappa \cdot \max(0, \pi - \pi^{*}) + \delta - \beta
```

- 新しい発行の売れ残り: 政策（`policy.bond_unsold`）が「引き受ける」で中央銀行が独立していなければ、中央銀行が同じ利回りで引き受ける。「支出を減らす」か独立していれば発行せず、足りない支出は支払いの順番で削られる（タブ 6）。引き受けた額は統計に残す。
- 満期の銘柄のうち中央銀行の持ち分は、同じ期間の新しい国債に乗り換える（独立していても。アメリカの連邦準備制度と同じ）。借り換えの入札で売れ残った分は、独立した中央銀行も政策によらず買い支える（2012年の欧州中央銀行、2022年のイングランド銀行の緊急の買い入れと同じ、金融の安定のための中央銀行自身の判断）。国庫が足りないだけでは不履行にならない。
- 中央銀行の国債の売り買いの結果と償還は、毎ターンログと統計に残す。

### 国債の売買の市場と時価

- 国債の段で発行の入札の後に、残りの期間で分けた4つの区分（境目は `bonds.buckets`）ごとに、利回りを値段にした板寄せで売り買いする（同じ板寄せの関数。値幅は前のターンの利回り±`bonds.trade_band`）。約定した区分の利回りは約定した利回りになり、売買のなかった区分は政策金利の動きだけ動かす。家計は国債を持たない。
- 市中銀行は、国債の額面を目安（偏りで求める利回りが区分の今の利回りと等しくなる持ち高。0 から資産まで）に近づけるように注文する（売りは自分の求める利回り＋`banking.sell_premium` まで受け入れ、買いは自分の求める利回り以上）。準備預金が最低限に足りない銀行は、銀行間で借りる前に足りない分を指値なしで売る。独立していない中央銀行は、命令の額を指値なしで出す。
- 中央銀行の値幅を越えた買い（回3、W-193、BK-48）: 中央銀行の買い注文が値幅の中で買いきれなければ、残りを、区分ごとに今の利回りから準備預金の利回り（政策金利−`central_bank.reserve_spread`）まで `banking.cb_sell_steps` 段に分けた売りの申し出と突き合わせて買う。銀行は利回りが市場の求める利回りより下がるほど、準備預金に置くのと比べて国債を持つ得が減るので、持ちたい額を準備預金の利回りで 0 になるまで直線で減らし、今の持ち高との差を売りに出す（準備預金が足りない銀行は先に売っているので加わらない）。約定した利回りがその区分の利回りになる。融資の金利は政策金利で決まる変動金利なので、長い利回りが下がっても融資の金利は直接は下がらない（銀行の国債の売り代金が準備預金になり、預金と国債の利回りが下がるのが効き目）。
- 時価: 銘柄の値段は、残りの利払いと償還を、残りの期間の利回りで割り引いた額。区分の間は、区分を代表する残りのターン数（`bonds.bucket_terms`）の利回りを直線でつなぐ。
- 評価: 決算の段で銀行と中央銀行の持つ国債を時価に直し、自己資本は時価で数える。損益に入れるのは、売った・償還された・切り下げられた分の「受け取った額−取得原価」（実現損益）だけで、まだ売っていない評価損益は法人税・配当・国庫への納付に回さない（取得原価は持ち手ごと・銘柄ごと）。破綻の段で出した国債は時価の帳簿に直接足し、次のターンの評価益に数えない。
- 金利が上がると国債を多く持つ銀行の自己資本が減り、規制を下回れば貸し渋りと取り付けが起き、マイナスになれば破綻する（2023年の米国の銀行の破綻と同じ筋道。現実に近いので残す）。
- 資本取引を認めた国の銀行は、外国の利回り−値下がりの率が自国の利回りより `banking.foreign_margin` 以上高い通貨だけ、外貨と外国の国債を預金の `banking.foreign_share` まで、1ターンに `banking.foreign_step` ずつ持つ（タブ 9）。国は、市中銀行が国債を新しく買わない国を選べる（FX-120）。

### 債務不履行

- 不履行は、命令 `set_bond_payment` で支払いを止めたときだけで、すべての銘柄を一度に不履行にする。自国通貨の国債の不履行は、発行できないから起きるのではなく、制度と政府の選び方で起きるため。
- 不履行の銘柄は中央銀行以外の持ち分の額面を `bonds.haircut` だけ切り下げ（市中銀行・外国の持ち手の損）、残りを同じ期間で出し直す。中央銀行の持ち分は政府と合わせた財布の内側にあるため切り下げない。ログの金額は実際に切り下げた額だけ。切り下げ額が0の場合は金額0の不履行ログを残し、新たな市場閉鎖・利回り上乗せ・銀行の融資停止を付けず、既存の罰はそのまま期限に従う。区分の利回りが跳ね上がり、時価も下がる。自己資本が尽きた銀行は破綻する。
- 罰は3つ（支払いを止めると借金が減る分だけ得な手になっていたため）。
  - 利回りに上乗せ δ（`bonds.default_premium`。`bonds.default_decay_turns` かけて 0 に減る）。借金の多い国はすぐ上限に届く。
  - 不履行から `bonds.default_exclusion_turns` は、銀行が国債を買わない（入札に来ず、売買の市場でも買わない。売りはする）。新しい発行の売れ残りは政策どおり中央銀行が引き受けるか支出を削る。期間が終わるターンにログで知らせる。
  - 国債で損をした銀行は `banking.default_crunch_turns` のあいだ新しい融資を止め、返す元金の借り換えだけを貸す。断った分は利ざやを上げる。民営工場の参入は止めている銀行からは借りない。計画経済の島の国営銀行と、不履行の後に建った銀行は止めない。止める期間が終わったらログで知らせる。
- 不履行のログ・手引き・国債の命令の欄・金融の画面（止めている銀行）に、罰の中身と終わるターンを出す。政情への効き目はタブ 10。
- 回5 で、国庫が払えないときに国債の支払いを止めるかを、払う順番と借金の重さと一緒に見直す（タブ 6 FS-22）。

### 破綻と破綻処理

- 自己資本がマイナスになった銀行と、資金繰りが破綻した銀行は破綻し、新しい融資と預金の受け入れを止める。破綻したわけはログに出たまま残す。
- プレイヤーは命令 `resolve_bank`（行政力を使わない）で次の3つから選ぶ。次のターンまでに選ばなければ「引き継ぎ」、引き継いでも自己資本比率が規制を下回らない銀行がなければ「救済」にする。
  - 救済: 政府が自己資本を「融資×（規制＋`banking.risk_buffer`）」と「預金×`banking.capital_floor`」の大きい方まで（準備預金が最低限と次のターンの職員の賃金に足りなければその分も）注入し、国営銀行として残す（すぐまた破綻しないように）。
  - 引き継ぎ: 預金・融資・国債・銀行間の貸し借りを、引き継いでも規制を下回らない健全な銀行のうち預金の最も多い銀行に移す。
  - 清算: 融資をすべて額面の `banking.liquidation_price` で健全な銀行に売ったとして損失を数え、引き継ぎと同じく移す（安く買えた分は買った銀行の得）。
- 破綻処理では、返済が遅れているか借り手が倒産した融資を 0、借り手が動いていない融資を額面の `banking.liquidation_price` で見る。安く見た分は預金保険から引き継ぐ銀行に渡る（後で貸し倒れても引き継いだ銀行が倒れないように）。
- 損失（資産が負債に足りない分）は、保護されない預金と、破綻した銀行に貸していた銀行の貸し出しが同じ割合で負う（破綻が連鎖することがある）。足りない分は政府が払い（預金保険）、政府のお金が足りなければ国債を出し、それでも足りなければ保護される預金も削る。削った額はログの「預金の切り捨て」に出す。
- 預金保護: 預金者1人あたり（施設と銀行は1つあたり）上限額（`banking.deposit_insurance`、命令 `set_bank_policy` で変え、無制限にもできる）まで全額を守る（日本のペイオフと同じ形）。家計の層の預金は「人数×上限額」まで守るので、一般と技術者の層はほぼ全額守られ、損は資本家階級と預金の多い施設にかかる。預金保険の額は残った預金を超えない。削られた預金は消費の式の預金を通じて消費を減らす（タブ 4）。
- 引き継ぐ健全な銀行がない島（銀行が1つなど）で引き継ぎか清算を選ぶと、政府が銀行を引き取り、出資を消して、損失を同じ順番で負わせて立て直す（黙って救済にしない。ログにも出す）。
- 救済と預金保護に国庫から出すのは、次のターンの `fiscal.rescue_after` までの支払いを残した額まで。足りない分は預金の切り捨てで埋め、銀行が債務超過のまま残らないようにする。国庫から出したターンは、次のターンの支出の分まで国債を出して国庫を戻す（タブ 6 FS-13）。出した国債は中央銀行の保有と引き受けの統計に入れる。
- 合併（回7 後半。BK-46）: 破綻の段で、破綻を数える前に、弱った銀行（直近 1 年の利益がマイナスで、自己資本比率が「規制＋`banking.risk_buffer`」を下回り、危ない融資を安く見た後の自己資本がまだプラス）を、同じ持ち主の区分（民営どうし・国営どうし）の健全な銀行が引き取ります。引き取る銀行は、直近 1 年の利益がプラスで、引き取った後も自己資本比率が「規制＋`banking.risk_buffer`」以上、株主に払った後の準備預金が合わせた預金の最低限に足りる銀行（預金の多い順）です。安く見た後の自己資本を値段として株主に払い（株を売ったお金なので所得に数えない）、出資を消して、預金・融資・国債・銀行間の貸し借りをすべて引き継ぎます。1 ターンに 1 つまで、計画経済の島ではしません。合併の後 1 年はその島に新しい銀行が入りません（減った分にすぐ入ってまた弱るのを繰り返さないように）。安く見た後の自己資本がマイナスなら合併せず、破綻すれば上の破綻処理の道です（現実の救済合併。日本の地方銀行の再編、米国の当局の仲介する合併）。統計は `banks.merged`、ログは「合併で引き取りました」。
- 経費の切り詰め（回7 後半。BK-45）: 直近 1 年の利益がマイナスになった銀行は、職員の下限（`banking.staff_floor`）を外して預金と融資の量に見合う人数まで減らします（地方銀行の店舗の統合）。直近 1 年の利益がプラスのまま `banking.lean_turns` ターン続いたら下限を戻します。
- 荒れすぎない工夫として、銀行の数・乗り換え・取り付けに上限（`banking.max_banks`・`banking.switch_share`・`banking.run_share`）を置く。
- 閉鎖・倒産・破綻処理で施設がなくなったマスには送電線を残す（タブ 8）。

### 回5 で作り直すこと

- 利回り（カード「市場の分だけ」、2026-10-15）は回5 の前半で入れた（上の「国債の発行と入札」）。日本の形（借金が年GDPの2.5倍でも、日本銀行が半分を持ち残りを国内の貯蓄が持つので利回りが低い）がこの流れから出るかは、回5 の後半の測りで見る。上限は今のまま（BK-27）。
- 使われないお金と物価（「両方入れる」、2026-10-15）: 家計が預金から使う割合を物価上昇率と預金の実質金利で動かす、消費財の指値に直近の物価上昇率を足す、失業が多い島でも物価の上がった分は賃金に追わせる（中身はタブ 3・4）。作られていない物は、お金が増えても商社の輸入か品不足のせり上げでしか値段が付かない。ハイパーインフレ（外貨や物への逃避・為替の暴落・買いだめ）はフェーズ4かベータ版の後。
- 回5 の後半の測りで、中央銀行を独立させた島の銀行の破綻が 0→2 に増えた。金利 0 に近い間に小さな銀行が利ざやの赤字を重ね、そこへ取り付けが来る形（シリコンバレー銀行の型）で、破綻処理の道もあるので数字で抑えない。銀行の経費の切り詰めと合併は回7 後半で入れた（台帳 2026-10-19 03:20。上の「破綻と破綻処理」）。
- 島の国債の銘柄が増え続けるのが、借金の膨らみか経済の動きとして正しいかを確かめる（タブ 14 W-07・W-08）。
- 関門で見ること: 利回りが上限に張り付く島の数、借金／年GDP、利払い／GDP、物価上昇率が目安に入る割合、国債のうち中央銀行の持ち分の割合。揺さぶりの試験（中央銀行が毎ターン GDP と同額を引き受ける）で物価が上がるか（タブ 12）。

## 境目の表

| 場面 | 誰が・何を | どれくらいの間に | 元に戻る道 | 現実の例 | 設定の名前 |
| --- | --- | --- | --- | --- | --- |
| 足りない | 準備預金が足りない銀行: 国債を売る → 銀行間で借りる → 中央銀行が担保で貸す（遅らせる役: 借り）→ 担保もなければ資金繰りの破綻。運転資金が借りられない施設: 政府か資本家階級の出資（遅らせる役）→ 返せなければ遅れを数えて倒産 | 銀行間と中央銀行の借りは次のターンに返す。倒産は遅れが続いて `loans.arrears_limit` 回 | 預金金利を上げて預金を集める。破綻処理で健全な銀行に移す | 最後の貸し手（1866年の恐慌でイングランド銀行が担保を取って貸した。バジョットの原則） | `central_bank.collateral_ratio`, `loans.arrears_limit` |
| 余る | 預金が使われずに積まれる（逃げ先がない。回5 で預金から使う割合を物価と実質金利で動かす）。準備預金の余りは国債の入札と銀行間の貸しに回る | 毎ターン | 回5 | 日本の長い低金利と預金の積み上がり | `banking.auction_share` |
| 0 になる | 自己資本が 0 を割った銀行は破綻し、処理で引き継ぎ・救済・清算。損は保護されない預金と銀行間の貸し手、次に預金保険、最後に保護される預金 | 破綻の次のターンまでに処理 | 救済した銀行は国営銀行として残る | 2023年のシリコンバレー銀行（評価損で自己資本が尽き、取り付け） | `banking.deposit_insurance`, `banking.liquidation_price` |
| 一部だけ（失業した人の住宅ローン） | 仕事を失った人はローンを持って失業者の層へ移り、所得が少ないので返せなくなる。続けて遅れた層のローンは銀行の損として消える（島の住宅ローン全部が一度に消えることはない） | 遅れが `loans.arrears_limit` 回 | 職に就いた人はローンを持って一般の層に戻る | 不況の失業で増える住宅ローンの延滞（2008年のアメリカ） | `housing.dti`, `loans.arrears_limit` |
| 足りない（株を担保にした借入の担保、BK-49） | 担保の株の値打ちが下がり残高が担保 × 掛け目を超えたら、超えた分をその月に返す（追い証）。預金で返せなければ遅れ、`loans.arrears_limit` 回続けば残りを銀行の損として消す。担保がなければ新しく借りられず、新しい会社は建たないか系列などの会社が出す | 毎ターン | 配当で資本家の預金がたまる・会社の純資産が戻る | 株価の下落で追い証、担保割れの貸し倒れ | `firms.pledge_ratio`, `firms.pledge_turns`, `loans.arrears_limit` |
| 持ち主・相手がいない（中央銀行の買いに売り手が来ない） | 値幅の中の買いで買いきれなければ、利回りを準備預金の利回りまで下げて、持ちたい額の減った銀行から買う（BK-48）。それでも売り手がいなければ買いきれずに残す | 毎ターン | 命令の額を変える | 日本銀行の指値オペ（2022年）・量的緩和 | `banking.cb_sell_steps` |
| 一部だけ（層の中の少しの人、島の中の 1 か所） | 大口の貸し先が1つ倒れると小さい銀行が債務超過になる（大口融資の規制で残高を抑える）。損は預金の多い資本家階級と施設に偏る | 倒産のターン | 規制の範囲の残高だけ借り換えで保てる | 大口の取引先の倒産での地方銀行の破綻 | `banking.large_exposure` |
| 一部だけ（小さな銀行が赤字続き） | 人を減らして赤字を小さくし（BK-45）、弱れば健全な銀行が合併で引き取る（BK-46）。引き取る銀行がなければ破綻処理 | 1 年の赤字の後 | 利益が 2 年続けば人を戻す。合併の 1 年後から新しい銀行が入る | 地方銀行の店舗の統合と再編 | `banking.lean_turns`, `banking.risk_buffer` |
| 持ち主・相手がいない | 国債の入札に買い手が来ない: 新しい発行は政策で引き受けか支出を削る、借り換えは中央銀行が買い支える。不履行の後の決めたターン数は銀行が買わない。破綻した銀行には誰も貸さない。引き継ぐ銀行がない島は政府が引き取って立て直す | 不履行の後は `bonds.default_exclusion_turns` | 期間が明けると買い手が戻る | 不履行の後に国債の市場から締め出された国（2001年のアルゼンチン） | `bonds.default_exclusion_turns` |
| 時間がたつ（満期・寿命・一巡・育ちきった後） | 満期の中央銀行の持ち分は乗り換え、市中銀行の分は借り換え。借金が利子で雪だるまになり、利回りが上限に張り付く島が出る（回5 で利回りの決まり方を作り直す。張り付いた後の行き先はフェーズ4かベータ版の後）。不履行の上乗せはだんだん減る | 標準の計画の 300 ターン目に 50 島中 33〜39 島が上限に張り付いた | 回5 | 利払いが税収の大きな割合を占める国の財政再建 | `bonds.max_yield`, `bonds.default_decay_turns` |
| 持ち主・相手がいない（商社の輸入の荷の買い手がいなくなる、BK-51） | 売れ残りは値下げで売り、担保（仕入れ値と島の値段の低い方）が下がる。新しい借りは担保の分まで。担保を超えた分は借り換えられず、遅れが続けば倒産し、管財人が荷と外貨を売る | 数ターン〜 | 荷が売れる | 輸入在庫の焦げ付き | `loans.arrears_limit` |
| 足りない（商社の借りがほかの借り手を押し出す、BK-51） | 商社の輸入の借りが銀行の自己資本の余裕を使い、ほかの施設の借りが断られる。断った分で利ざやが上がり、参入の線も上がる | 数ターン | 輸入で値段が下がれば商社の見込みと借りが減る | 輸入金融と設備金融の取り合い | `banking.margin_range` |
| 足りない（商社の手元のお金、BK-59） | 切り替えが入のとき: 返す運転資金の元金の分は、荷と外貨の値打ちの 8 割までなら借り直して払う。荷の値段が下がって枠を超えた分と、手元のお金で払えない利子と建設資金の元金は（枠に余裕があっても）遅れに数え、`loans.arrears_limit` 回続けば倒産する | 毎ターン | 荷が売れる・荷の値段が戻る | 輸入ユーザンスの期限の延長と、担保割れでの打ち切り | `loans.trade_rollover`, `loans.trade_ratio` |
| 0 になる（荷も外貨もない商社、BK-59） | 担保が 0 なので借り直せない。今までどおり手元のお金で返し、足りなければ遅れる | 3 ターンの遅れで倒産 | 次の輸入の見込みが立てば、その荷を担保に借りる（BK-51） | 荷のない輸入金融はない | `loans.trade_ratio` |
| 足りない（銀行の自己資本、BK-59） | 銀行の自己資本比率に余裕がなければ借り直せず、遅れる。元金を返した分は、同じ銀行の大口融資の規制を超えていても借り直せる（ほかの施設の借り換えと同じ） | そのターン | 銀行の利益がたまる | 貸し渋りでの黒字倒産 | `banking.large_exposure` |
| 時間がたつ（途中から入や切にする、BK-59） | 覚える記録はないので、入にした次の返済から借り直せる。切に戻せば、残っている運転資金を 6 ターンで返す前の形に戻る | そのターン | — | — | `loans.trade_rollover` |
| 時間がたつ（管財人の運転資金、BK-56） | 切り替えが入のとき: 利子は余り（次の支払いとこの月の法人税の見込みを超えた預金）から払い、払えなければ未収の利子として覚えるだけで残高は増えない。法律の上の元金（残高 ＋ 先に償却した額）が返す元になる額（預金・在庫・今の売り値）を超えれば、銀行ごとの返ってくる見込みを超えた残高をその月に損にする（返す元になる額が変わらなければ次の月は消さない）。期限（タブ 5 FM-78）で清算に移り、売れなければ取り壊して残りを消す | 毎ターン。期限 24 ターン | 売れる・余りで返す | DIP ファイナンスのボローイングベースとキャッシュスイープ、自己査定の部分直接償却と未収利息の不計上 | `firms.receiver_limits.enabled`, `firms.receiver_limits.loan_turns` |
| 足りない（管財人の資金計画、BK-57） | 切り替えが入のとき（作り方に産出のある施設）: 期限の内なら、先に払う差し押さえの後の未払いの賃金と税、この月の法人税の見込み、次の支払いの和（来月の資金計画）の足りない分を、変動費の利益が出ていて、BK-56 の枠に収まり、貸し手全体の貸せる額の和が足りるときだけ一度に貸す。一部しか貸せなければ貸さない。島の銀行がみな破綻して処理を待つ月は、政府も立て替えない。差し押さえの後の賃金か税を払えずに残し、全額を借りられない月が `firms.receiver_limits.unpaid_turns` 続けば清算に移る（タブ 5 FM-79） | 毎ターン。清算まで 3 か月 | 資金計画の全額を借りる・自分の稼ぎで払う | DIP ファイナンスの予算（資金繰りの見込み）と、予算の外に使わせない決まり。共益債権を払えない会社更生の廃止 | `firms.receiver_limits.budget`, `firms.receiver_limits.unpaid_turns` |
| 足りない（資本家階級の手元のお金、BK-58） | 切り替えが入のとき: 資本家階級の株担保の借入の返済（銀行の段・配当の後の後払い・追い証）は、次のターンの食べ物の額の 2 ターン分を手元に残して払い、足りない分を遅れに数える。食べ物は次のターンの市場の段でその額から買う（タブ 4 LB-50 の電気代の前の残し、タブ 3 MK-55 の安い食料への寄せと続く道） | 毎ターン。遅れが `loans.arrears_limit` 回続けば焦げ付く | 配当・利子が入る、担保の株を売る（SM-20）、返済が終わる | 差し押さえでも 2 か月分の生計費を残す決まり（民事執行法 131 条 3 号・施行令 1 条）。借金より先に食べる家計 | `loans.pledge_keep_food`, `loans.pledge_keep_food_turns`, `loans.arrears_limit` |
| 足りない（産出の値下がりで返済が難しい、BK-60） | 値下がり後の利益が返済額ちょうどなら通し、下回れば断る。新しい借入がなくても今の借りの返済があれば見る | 段階工事を決めるたび | 売れ行き・利幅が戻るか、借りが減れば再び審査する | 銀行が融資前に販売価格の下落を見込む | `loans.grade_price_drop` |

## 前提と依存

### この仕組みが前提にしていること

- 施設の利益・在庫・設備の値打ち（審査と担保。タブ 3・5）。
- 家計の層と預金の持ち方（タブ 4）。
- 国庫の支払いの見込みと支払いの順番（自動の発行の額と、売れ残りで削る支出。タブ 6）。
- 物価上昇率・失業率・年GDP（政策金利と利回りの式。タブ 11 の統計）。
- 経済体制（計画経済の国営銀行・政策融資・参入の既定。タブ 10）。
- 計算がつまずいて、ひと月休ませる国（タブ 12 GT-54）。その国の国債は、発行も利払いも償還も次の月になる。

### この仕組みの結果を前提にしている仕組み

- 国庫と国債の自動の発行、救済の費用（タブ 6）。
- 民営工場の建設資金と参入、運転資金で動く独立採算の施設、倒産と差し押さえ（タブ 5）。
- 預金と預金金利から決まる家計の消費（タブ 4）。
- 外貨・外国の国債・為替介入・非居住者の預金（タブ 9）。
- かみ合い: 中央銀行の独立 × 建国の国債 × 自動の不履行（回1 の前に 60 ターン目の崩れ）。国債 → 銀行 → 国庫 → 発電所 → 食品工場 → 餓死の連鎖（つなぎ目に緩め役がなかった。回1・回3 で遅らせる役を入れた）。人口 × 公共事業費 × 借金（回5）。

## 見直しの記録

| 日付 | 見つけた場面 | 設計に足したこと |
| --- | --- | --- |
| 2026-10-14 | 国債の利払いを止めると次のターンに利回り9%ほどで売れ、借金が減る分だけ得な手になっていた | 不履行の罰を3つ（上乗せ・入札の締め出し・損をした銀行の融資の停止）（BK-34） |
| 2026-10-15 | 中央銀行を独立させた国が建国の5年国債の満期で自動の不履行になり、銀行の破綻から島が崩れた（回1） | 中央銀行の持ち分の乗り換えと借り換えの買い支え、不履行は命令だけ（BK-29・BK-33） |
| 2026-10-18 | 設計書の整理で書き直した。境目の表は rework-design.md 2.2 と本文の分だけ埋めた | 不履行の条件を回1 の形に、破綻処理を選ばなかったときの既定をコードの形（引き継ぎ、だめなら救済）に合わせた。数字は設定の名前で書いた |
| 2026-10-26 | 試し遊び2回目: 不況の国が中央銀行で 20 億の国債を買う注文を出しても 0〜3 億しか買えなかった（W-193）。家計は借りずに家を建て、住宅への投資が 0 だった（W-186） | 値幅を越えた中央銀行の買い（BK-48）、家計の住宅ローン（BK-47）。融資は政策金利の変動金利なので、長い利回りを融資の金利に届かせる案は入れなかった |
| 2026-12-17 | W-203 の 2 回目の測り（w203-merchant-fx-2-1216）の入の種 19・島 31: 管財人の施設 21 か所への 2 行の運転資金（計 2,331.8 億）が利子だけで膨らみ、T1098 に一度に貸し倒れて、島の銀行の自己資本の合計が 931 億 → −1,395 億、翌月に 2 行が破綻した（W-338、掲示板 #9007） | 管財人の運転資金の歯止め（BK-56）と管財人の期限（タブ 5 FM-78）。切り替え `firms.receiver_limits.enabled`、既定は切 |
| 2026-12-17 | ネオンの見直し（掲示板 #9018・#9019）: 入にすると、償却の後に同じ枠で貸し直せる・政府の立替と並ぶと毎月銀行の分だけ削り続ける・返すときに償却した銀行を後回しにする・複数行の利子を番号の順の先着で払う、などの穴があった | BK-56 を法律の上の元金（帳簿の残高 ＋ 償却した額）で見る形に直し、利子は貸し手の割合で、余りでは元金の後に未収の利子も返し、売れたときの戻りは次の月の決算に入れる |
| 2026-12-19 | W-203 の 3b（w203-merchant-fx-3b-1217）の入・independent 種 2 の島 50: 管財人が、稼働率 0 のままの消費財工場（施設 18）に T78〜83 に計 0.258 億を貸し、T92 の取り壊しで 0.217 億が貸し倒れて、小さい銀行の自己資本が割れた。手元の追跡で、貸した額が翌月の初めに差し押さえの後の未払い賃金を払って全部消え、原料と電気を買えないくり返しと分かった（W-339） | 管財人の資金計画（BK-57。作り方に産出のある施設は、先に払う未払いの賃金と税を入れた全額を貸すか、貸さないか）と、賃金を払えない管財の清算（タブ 5 FM-79）と、清算に移した月の始末（タブ 5 FM-80）。ネオンの見直し（#9128）で、貸し手全体の和を先に確かめる・政府の立替も全額か立て替えない・銀行がみな破綻して処理を待つ月は貸さない・動かさない施設の余りは預金の全部・作り方に産出のない施設は前のまま、を足した。切り替え `firms.receiver_limits.budget`、既定は切 |
| 2026-12-20 | W-288 の測りの命令なしの島で資本家階級が飢えた（記録だけの回し w288-owners-stage-1220: お金で食べられなかったターンの前のターンに、95 回のうち 93 回で配当の後の株担保の後払いがいちばん大きな出だった。W-238） | 株担保の返済で次のターンの食べ物の額を 2 ターン分残す（BK-58、既定は切）。2 ターン分は差し押さえで残す 2 か月分の生計費に合わせた |
| 2026-12-21 | ネオンの見直し #9563・#9565: 統計 `loans.pledge_food_kept` が銀行の段と後払いで 2 回数え、払えない借入の数だけ重ねていた。BK-58 の境目の表と見直しの記録が抜けていた。「銀行の損は増えうる」が測りの前の書き方のまま | 統計を最後の払いでだけ、借り手ごとに手元と残す額を超えない形で数える（3 版）。境目の表と見直しの記録を足し、2 回目の測りの貸し倒れ 0.813 倍を書いた |
| 2026-12-21 | ネオンの確かめ #9597: BK-58 の統計の式の書き方に max(0, …) が抜けていた（初めの使えるお金が残す額より少ないと、式の上では手元を超える）。本文の「島の崩れが減ったため」が 2 回目の測りの数（崩れ 381 → 390）と合わなかった | 式と本文を直した（コードは前から max(0, …) で数えている）。減ったのは資本家階級の飢えで、貸し倒れが減ったわけの内訳は確かめていないと書いた |
| 2026-12-22 | 本人が 12-21 に「適切なタイミングでオンにしてください」、12-22 にカードで「3 本とも main に入れる」とした。測り switches-on2-1221（13 個を一緒に入。FX-102 が入の土台、full 16 組 × 切／入）は線 4 本とも合格: 崩れ 399 → 346、実質 GDP 1.014 倍・人口 1.004 倍、物価の中央値 0.947、飢えで亡くなった人 1,853 → 0。最新の main で 15 個を入にした測り switches-on3b-1222（full 16 組 × 5 つの腕）も線 20 本とも合格: 崩れ 389 → 326、実質 GDP 1.017 倍・人口 1.016 倍、物価の中央値 0.946、飢えで亡くなった人 2,207 → 0。途中のターンから入にしても、切り替えた後だけで崩れ 316 → 282、実質 GDP 1.006 倍（docs/plan/default-off-switches.md）。返済の前に食べ物の額を残した島×ターンは 16 組で 177 | BK-58 を MK-55・LB-50・FM-85 と一緒に既定で入にした |
| 2026-12-23 | W-364 の測りで、`trade.steady_import` を入にすると商社の倒産が増えた（48 → 63 件、線は 66）。倒れた商社の記録を見ると、60 ターン目までの 48 件のうち 41 件は荷などの資産が借りより大きく、直前の 1 年の利益も黒字が多い。運転資金の返済（6 ターンで均等）が荷の回転より速く、枠いっぱいに借りた商社は返した分を借り直せない（枠を返す前の残高で見る）のがわけだった | 返す元金の分を引いた残高で枠を見る借り換え（BK-59、`loans.trade_rollover`、既定は切）を足した。50 島 × 60 ターンの世界 4 つで、商社の倒産は 17 → 2 件（切は 11 件） |
| 2026-12-23 | 既定で入にする前の見直し: 管財人の運転資金の先の償却（BK-56 の④）は、動いている世界を途中から入に替えた月に、前からの利子で膨らんだ残高を一度に損にする | 切のときに差し押さえた施設の分は、期限（タブ 5 FM-78）までの残りの月で割って消す（切から入に替えた世界だけの経過措置。初めから入の世界では変わらない）。ネオンの見直し（掲示板 #9892）で、期限の前に清算へ移った施設は取り壊すまでの月で割り、清算に移った月に 2 か月分を消さないようにした |
| 2026-12-23 | 民営の店の多い島を小さな世界で作った試し: 余りで返すときに次の支払いちょうどしか残さないので、決算の段の法人税の分が足りず、もうかっている施設ほど翌月に電気と原料を買えない | 余りと資金計画に、この月の決算で払う法人税の見込みを入れた（BK-56 の①・②、BK-57 の①・③） |
| 2026-12-23 | 同じ試し: 前から差し押さえている施設は、前からの元金が枠を超えていて、入に替えた月から 1 円も借りられない | 入に替えたときに残っていた元金は、請求として残し、枠（BK-56 の③）と期限（タブ 5 FM-78）に数えない（切から入に替えた世界だけの経過措置） |
| 2026-12-27 | ネオンが、商社の運転資金の借り換え（BK-59）を見直した（掲示板 #9857）: 借り換えの額を返す元金で切っておらず、担保にこれから買う荷も入れていたので、枠に余裕のある商社や輸入の見込みのある商社は、利子や建て増し（W-308）の建設資金の元金まで、運転資金に付け替えて払えた。足した試験は枠いっぱいの商社しか見ていなかった | 2 版: 返済の段の借り換えは、返す運転資金の元金までを、手元と運ぶ途中の荷と外貨だけの担保で貸す。枠に余裕のある商社と、建設資金を返す商社の試験を足した。50 島 × 60 ターンの世界 4 つで、商社の倒産は `trade.steady_import` だけ入の 10 件が 4 件になった。長い回しでの残高の動きは、記録だけの w364-form4-1227 で見る |
| 2026-12-27 | ネオンの見直し #10053 の BK-59 の分: 建て増しの建設資金を、運転資金より先に借りた商社では、借り換えたお金が番号の小さい建設資金に先に充てられ、運転資金の残高が増えることがある（長い回しで建て増した商社の返済の遅れは 0 件） | 入のとき、商社の返済は運転資金から先に充てる |
| 2026-12-27 | ネオンの見直し #9931（法人税の見込みと、前からの元金の扱い）: 2 つとも妥当で、このまま長い測りを置いてよい。補足: 在庫が積み上がった月は、払う税が見込みを上回りうる | 形はこのまま。見込みの説明に、在庫が増えた月の事を足した |
| 2026-12-27 | 測り switches-on4-1227（full 16 組 × 切・管財人だけ入）が線 5 本とも合格（崩れ 304 → 326、実質 GDP 1.005 倍・人口 1.000 倍、物価の中央値 1.001、銀行の破綻 2 → 6、返ってくる見込みの 2 倍を超えた貸しの残る施設×ターン 24,743 → 0）。動いている世界で途中から管財人の歯止めと製油所だけを入にする腕（測り switches-mid-1227）も線 7 本とも合格（崩れ 304 → 315、実質 GDP 0.999 倍・人口 1.000 倍、物価の中央値 1.001、化学品の品切れの率の差の中央値 -0.19 ポイント、燃料の品切れの率の差の中央値 +0.07 ポイント、入にしてから 40 ターンの銀行の破綻 0 → 0、入にして 24 ターンたった後の、返ってくる見込みの 2 倍を超えた貸しの残る施設×ターン 16,637 → 0）。ただし、24 島 × 300 ターンの短い回し（測り switches-short-1227・switches-short2-1227、12-27、48 組。どの財も見る品切れの月の線）で、歯止めと資金計画だけ入の腕は、品切れの月が 1 つの世界で 1,632.75 → 1,759.58（差 +126.83 ± 34.87、標準誤差の 3.6 倍）に増えて線を外した（化学品の品切れの月の線も +14.25 ± 6.87、2.1 倍で外した） | 管財人の運転資金の歯止め・期限（BK-56・FM-78）と、資金計画・賃金を払えない管財の清算（BK-57・FM-79・FM-80）は切のまま残した。わけを直して、見ていない種で測り直してから入にする（2026-12-28 に、直す形も回す前に決めた条件に当たらなかったので、測り直しへは進まず切のまま残すと決めた。タブ 13 の 2026-12-28 02:20 の行） |
| 2026-12-30 | 測り next-fixes-1229（full 16 組）で、商社の倒産が 44 → 10 件に減った（BK-59 と、FX-111・W-308 などを一緒に入。線とほかの数はタブ 9 の同じ日の行）。銀行の破綻は 3 → 4 件 | BK-59 を、停電の直しと商社の直しと一緒に既定で入にした |
| 2026-12-30 | W-390。機械を使う分だけそろえると着工が戻る一方、早い倒産が増えた。試作 8 組・360 ターンで 2 割の値下がりをみても早い倒産は 157 件で線を超えた | BK-60 は 3 割に決めた。FM-104 まで入 → BK-60 も入で早い倒産 183 → 100 件、着工 2,331 → 1,779 件、36 ターン持った工事 1,194 → 1,143 件、最も値上がりした財の比 0.938 → 0.999。試作では 7 本とも線の内。返済がないときは除き、通常の審査も残す。FM-99・FM-104 と一緒に入にする |
| 2026-12-31 | W-390 の実装の見直し（ネオン #10470）。値下がりの審査を先にすると、通常の審査でも落ちる工事まで値下がりで断った件数に入り、測りで読み違える | 通常の審査（`loans.coverage`）を先、値下がりの審査を後にする。貸すか断るかは変わらず、断ったわけと件数だけが変わる。新規参入や建て増しへ広げる時は、画面のわけの文も足す |

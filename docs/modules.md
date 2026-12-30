# モジュールの作り方

ルールの計算は「モジュール」に分かれています。モジュールは次のものを登録します。

- **段**: ターン処理の中で実行されるもの。並びは `game.yaml` の `stages:` で決めます。
- **命令**: 命令の種類ごとの処理関数。命令の中身の形は `orders.yaml` に書きます。
- **式**: 「行政力の計算」のように名前が付いた差し替え口。`game.yaml` の `formulas:` で別の関数に替えられます。

標準のモジュールは `hakoniwa_core/modules/` に、パックのモジュールは `packs/<パック>/modules/` にあります。
どちらも `register(registry)` 関数を持つ Python のパッケージです。

## 標準のモジュール（フェーズ3-4）

1ターンは `game.yaml` の `stages:` の順に、次の段を実行します。フェーズ2から、物はお金で売り買いし、
お金はすべて帳簿（`ledger.py`）の仕訳で動きます。フェーズ3-1 から、島と島をまたぐ貿易と為替を全島の段
`trade` が受け持ち、島の通貨は島ごとに1つ（通貨の番号は島の番号）です。フェーズ3-3 から、国債の段
`bonds` も全島の段になり（外国の政府・中央銀行・銀行が、出した国の入札と売買の市場にその国の通貨で
加わるため）、記録の段の後の全島の段 `rankings` が産業ごとの称号を決めます。フェーズ3-4 で、島ごとの段
`politics` が政情・選挙・デモと暴動を受け持ち、計画経済の島の市場は公定価格で動きます。

| 段 | モジュール | すること |
|---|---|---|
| `upgrade` | `upgrade` | 前のフェーズから続く島に、フェーズ2-3 の基盤（インフラの整備度・学校・技術者・教育水準）と、フェーズ3-1 の貿易の仕組み（港・海運業と輸送船・商社。海外の商人の来る期間の始まり）を1度だけ置く（`economy/groundwork.py`・`trade/setup.py`） |
| `execute_orders` | `planning` | 行政力の範囲で、並んだ命令を上から実行する（足りない分は次のターンへ）。税率・予算などの政策もここで変わる |
| `diplomacy` | `diplomacy`（全島の段。フェーズ4-1） | 宣戦布告と条約（提案・署名・断り・取り下げ・予告つきの破棄）の命令を島の番号の順に決め、流れた提案・予告のターンがたった破棄・講和の賠償の期日・経済の条項（貿易圏・契約・固定相場・援助・移民の受け入れ）の約束を見張る。戦争の状態（平時・戦争・停戦）と条約を世界の状態に持つ。条約の違反は当事国のログと信用の傷（国債の利回りの上乗せ）に残す（`hakoniwa_core/diplomacy/`） |
| `budget` | `fiscal` | 国庫のお金を、支出の項目ごとに支払いの順番で取り置く |
| `military` | `military`（島の段。フェーズ4-2 の②） | 兵の賃金を国防費（`defense_personnel`）から払い（払えない分は未払い賃金に残す）、食べ物を国の倉庫から食べ、士気と練度を更新し、士気の低い兵を家計に戻し、次のターンの食べ物を国として市場で買う注文を出す。兵はマスの人口の外に島の `ext["military"]` で持つ（`hakoniwa_core/military/forces.py`） |
| `employment` | `employment` | 技術者を席に割り当て、町から通勤圏の施設へ、賃金の高い施設（並べば優先度の高い施設）から労働者を割り当てる。余った技術者は島のどこの一般の席にも就く。公共事業の作業員を店より先に雇う（足りなければ店から引き抜く）。計画経済の島は店の後に残った失業者を国営の施設の空いた席に配る（雇用の保障 LB-46） |
| `production` | `production` | 送電網ごとに電力を板寄せして電気代を払い、労働者・投入財・電力の足りた割合で生産する（生産性に、産業の経験と同じ産業の工場の集積の係数が掛かる。フェーズ3-3）。産出は施設の在庫に入り、産業の経験に足す（年の終わりに、動かさなかった産業の経験を減らす。`economy/experience.py`） |
| `construction` | `construction` | 資材と人手のそろった工事を進め、終わった施設を動かし始める。インフラの維持と工事を進める |
| `payroll` | `labor` | 賃金・所得税・失業手当を払い、施設ごとの賃金を見直す |
| `market` | `market` | 財ごとの板寄せ（施設・家計・工事・国の倉庫・商社・海運業・海外の商人。契約で売る国の政府が足りない分を買う。船で国の倉庫に届いた腐る物は、欲しい量と売りの量で決めた指値で、売り切れるまで売る。`market.landed_ask_by_demand` が切なら指値なし）、代金・運賃・消費税の支払い、傷んだ物を捨てる、希望価格と操業目標の見直し。計画経済の財は公定価格（`economy/plan.py`。原則据え置き、原価との差が幅を超えた財だけ見直し、据え置く財の原価との差は補助金）で値幅 0 にし、足りなければ重点産業 → ほかの国営施設と国の工事 → 家計（1人あたり同じ量の配給）→ 輸出の順に配る。混合経済は値段の上限と下限で値幅を止める。体制を変えた後の首都の建物の建て替えの資材を、公共事業費でほかの工事より先に買う。品物の市場の後に、家計が品物と一緒に買う小売りを商店・百貨店から買い、買いきれない分を小さな店と屋台から割高に買う（回7。`economy/retail.py`） |
| `exploration` | `exploration` | 探鉱隊の進みに稼働率を足し、全力で `explore.turns` ターン分たまったら、島の地質に鉱床があれば鉱業資源に足し、なければ見つからなかったと覚えて、探鉱隊を取り壊す（その月の賃金と仕入れを払った後。MI-68） |
| `clearing` | `clearing` | 伐採の現場（命令 `clear_forest`）の工事の進んだ分だけ木材を国の倉庫に入れ、工事が済んだらマスを平地（`clearing.to`）にして現場を取り除く（その月の賃金と資材を払った後。IN-44） |
| `reclamation` | `reclamation` | 埋め立ての現場（命令 `reclaim`）の工事が済んだら、浅瀬のマスを平地（`reclamation.to`）にして肥沃度を `reclamation.fertility` にし、現場を取り除く（その月の賃金と資材を払った後。IN-45） |
| `operations` | `operations`（全島の段。フェーズ4-2 の③） | 部隊の編成・解散・動き・陣地の命令を島の番号の順に決め、島の兵に合わせて部隊の兵を整え、編成中の部隊に兵と国の倉庫の装備を集め（そろったら使える）、動きの命令の部隊を進め（車両は燃料を使う）、陣地を掘り進める。部隊は世界の状態 `world.ext["military"]` に持つ（`hakoniwa_core/military/army.py`）。艦隊（フェーズ4-2 の③'）の編成・航海（直線の道を速さの区画ずつ。燃料を使い、港では少し）・輸送船団への部隊の載せ降ろしを同じ段で決め、最後に全国の見える範囲を計算し直す（`military/sea.py`・`vision.py`）。戦闘・揚陸・占領・ミサイルは 4-3 でこの段に足す |
| `trade` | `trade`（全島の段） | 届いた荷を下ろす（関税を払う）、船の解体と就航、貿易圏と契約と援助の命令を決める、為替の板寄せ（島の中央銀行と、相手の通貨を発行した島の中央銀行の受け身の注文つき。介入と固定相場の注文、外国の国債を買う政府と銀行の外貨の買いも）、二国間契約の履行、貿易圏×財の板寄せ（禁輸の組を外し、輸入の割り当てまで。圏の固定価格）と船出、契約の荷の残りを空いたほかの国の船と外国の船に載せる 2 回目（`carriage.py`。`trade.contract_carriage` が入の時だけ。切なら履行の時に外国の船まで決める）、輸出補助、圏から抜ける島と終わった契約の始末、運賃と商社の狙う量の見直し（`hakoniwa_core/trade/`） |
| `banking` | `banking` | 銀行間と中央銀行への返済、融資の利払いと返済、預金の利子、運転資金の融資（審査・大口融資の規制）、預金の乗り換えと取り付け |
| `bonds` | `bonds`（全島の段。フェーズ3-3） | 国債の利払いと償還（不履行と、その後しばらく入札で売れない・損をした銀行が融資を止める罰）。国庫が足りない分を入札で発行し、売れ残りは政策に従って中央銀行が引き受けるか支出を減らす。国債の売買の市場。外国の持ち手（政府・中央銀行の命令と、資本取引が自由な国の銀行）は、段の初めに全部の島の分の注文を決めてから、島ごとに入札と売買の市場に加わる。利子と償還はその国の通貨で外国の持ち高に入る（`trade/abroad.py`） |
| `accounts` | `accounts` | 決算: 損益（国債と外貨は売った・償還された分の損益。まだ売っていない評価損益は入れない）、減価償却、補助金、法人税、配当と国庫への納付、中央銀行の納付 |
| `central_bank` | `central_bank` | 政策金利（独立のとき）、銀行間の貸し借り、中央銀行の貸し出し |
| `failures` | `failures` | 返済の遅れが続いた施設の倒産と差し押さえ、銀行の破綻と破綻処理 |
| `firms_funds` | `companies` | 企業の資金（回7）: 企業に入っていない施設を入れ、施設の余りを企業に上げて足りない施設に回し、連結の法人税と配当、赤字の続く企業の立て直し（一番悪い施設を閉める）、施設のなくなった企業を消す |
| `stocks` | `stocks`（全島の段） | 株式市場（設計書 16）: 条件を満たす企業の上場と上場をやめる決まり、銘柄ごとに月 1 回の板寄せ、代金と株と手数料の受け渡し。`stocks.enabled` が切なら何もしない |
| `entry_exit` | `firms` | 民営工場と民間銀行と商社の参入（商社がなくなった島には開き直す）、民営工場の撤退、差し押さえた施設の売却 |
| `population` | `population` | 食べる、増える・減る、幸福度、島を出て行く人 |
| `housing` | `population` | 働き口の近くに町を作り、人が増えた町を育てる（資材は市場で買う。都市と大都市は上下水道が要る） |
| `migration` | `migration`（全島の段。バランス調整の回3） | 国をまたぐ移民。暮らしの見込み（実質賃金 × 仕事の見つかる割合 × 食べられた割合）の差から移りたい人を出し、行き先の受け入れの政策と上限・町の空き、元の島の出国の政策と国境の見張りで絞って、預金を持たせて移す（資本取引を禁止した島からは持ち出せない）。良くなった元の島へ帰る人、移った人の仕送り（国際収支の移転）、出たいのに出られない人（政情の出来事の補正）も受け持つ |
| `politics` | `politics`（フェーズ3-4） | 政情を目標（式 `stability`）に近づけ、段階（落ち着き・デモ・暴動・反乱の前触れ）を決める。暴動で都市の施設を止め・まれに壊す（警察で減る）。支持率と選挙、報道の統制でたまった不満、体制を変えた後の混乱期間と首都の建物の建て替え（`hakoniwa_core/politics.py`） |
| `infrastructure` | `infrastructure` | インフラの整備度を傷みの分だけ下げ、統計を残す。役所の決まった事業（公共事業費の残りで上下水道と道路の工事を並べる） |
| `education` | `education` | 教育水準（働き手のうち学校で学んだ人の割合）を、学校に通えた子どもが働き手に加わる分と引退する分だけ入れ替え（回3。上がるのも下がるのも同じ速さ）、大学で技術者を育て、技術者の引退を進める |
| `events` | `events` | まれな災害で施設をしばらく止める |
| `records` | `records` | 物価指数・GDP・貿易収支・国際収支などの統計を残し、帳簿の確かめ（合わなければその場で止める） |
| `rankings` | `experience`（全島の段。フェーズ3-3） | 各産業の建国の後に積んだ経験（累積 − 建国のときの経験の残り）が世界で1位の国に称号を付け（得た国と失った国のログに知らせる）、島ごとに称号の数と産業ごとの世界の順位を統計に残す |
| `monuments` | `monuments`（全島の段。フェーズ4-1） | 記念碑の条件が読む国の歴史（暴動・災害・戦争の最後のターン、飢えで亡くなった人、持っている称号）をそのターンのログから書き足し、民主主義になった国の元首の像を倒す |
| `trade_check` | `trade`（全島の段） | 世界の確かめ: 外貨の持ち高と発行した島の非居住者の預金、外国の国債の持ち高と発行した島の帳簿、運ぶ途中の荷（積んだ量 − 下ろした量）が合うか（合わなければその場で止める） |

命令は次のモジュールが登録します。

| モジュール | 命令 |
|---|---|
| `basics` | `rename_island`・`rename_place`・`rename_facility`（名前の変更） |
| `construction` | `build`・`demolish`（建設・取り壊し） |
| `production` | `change_recipe`（国営の施設の作り方の変更）・`pause_facility`（国営の施設の休止と再開。FM-102） |
| `exploration` | `explore`（探鉱。MI-68） |
| `clearing` | `clear_forest`（森の伐採。IN-44） |
| `reclamation` | `reclaim`（浅瀬の埋め立て。IN-45） |
| `population` | `build_housing`（国の床を足す工事を列に並べる。資材は住宅費で買う） |
| `land` | `build_power_line`・`set_no_development`（送電網の工事・開発禁止） |
| `infrastructure` | `build_infrastructure`（インフラの工事を列に並べる）・`set_public_works`（役所の決まった事業を始める・止める） |
| `fiscal` | `set_taxes`（税率）・`set_budget`（年の予算） |
| `labor` | `set_labor_policy`（失業手当・最低賃金） |
| `accounts` | `set_accounting`（国営施設の会計の形） |
| `market` | `set_priority`（優先度）・`warehouse_trade`（国の倉庫の売り買い）・`set_price_cap`（値段の上限。市場経済は電気料金だけ、混合経済はどの財も） |
| `politics` | `set_press`（報道と集会の統制）・`dissolve_parliament`（議会の解散）・`rename_leader`（元首の名前。共和制）・`mobilize_labor`（労働の動員。全体主義）・`amend_constitution`（憲法改正）・`change_economy`（経済体制の変更）。議会の要る命令（`orders.yaml` の `parliament`）は、実行の前に命令の関門（`add_order_gate`）で採決する |
| `migration` | `set_immigration`（移民の受け入れ: だれでも・人手の足りない分まで・技術者だけ・難民だけ・受け入れない、と1年の上限）・`set_emigration`（出国の扱い: 自由・許可制・禁止。政治の仕組みの `exit_control` まで）。バランス調整の回3 |
| `plan` | `set_official_price`（公定価格の上書き。計画経済）・`review_official_prices`（公定価格の改定。計画経済。行政力 2、議会のある体制は採決）・`set_official_price_rules`（公定価格の決まり: 見直す幅と、小売の値段を据え置く財。計画経済）・`set_retail_price`（小売の値段の上書き。計画経済。行政力 2、据え置く財の小売を上げるときは採決。PL-60）・`set_priority_industries`（重点産業。計画経済）・`set_staff_plan`（人員計画。計画経済。PL-59）・`set_export_plan`（輸出の計画の名指し。計画経済。PL-62）・`set_price_floor`（値段の下限。混合経済） |
| `banking` | `set_bank_policy`（民間銀行の参入・預金保護）・`grant_bank_license`（銀行の免許） |
| `stocks` | `open_stock_exchange`（国営の証券取引所を開く）・`grant_exchange_license`（混合経済で民間の証券取引所を許す・取り消す）。株式市場のある世界だけ（`stocks.enabled`）。設計書 16 SM-04 |
| `bonds` | `set_bond_policy`（期間の割合・売れ残りの扱い・追加の発行・直接の引き受け）・`set_bond_payment`（国債の利払いを止める） |
| `central_bank` | `set_monetary_policy`（政策金利・国債の売買）・`set_central_bank_independence`（中央銀行の独立。独立すると介入・固定相場・中央銀行の外国の国債の命令をやめる）・`emergency_loan`（銀行への緊急の貸し出し） |
| `failures` | `resolve_bank`（破綻した銀行の処理） |
| `firms` | `set_zone`（工業団地・オフィス街・商業地）・`nationalize`・`privatize`（国有化・民営化）・`nationalize_firm`・`privatize_firm`（企業を丸ごと国有化・国営企業を丸ごと民営化。回7）・`set_subsidy`（補助金）・`set_retail_policy`（百貨店の出店の規制と申請の許可。回7） |
| `diplomacy` | `declare_war`（宣戦布告。戦争は次のターンから。民主主義は議会の採決）・`propose_treaty`（条約の提案。条項は停戦・講和・不可侵・同盟と、貿易圏・契約・固定相場・通貨の融通・援助・人の行き来・難民）・`sign_treaty`（相手の出した条約に署名。署名がそろうと効く。民主主義は議会の採決）・`refuse_treaty`・`withdraw_treaty`・`denounce_treaty`（予告つきの破棄。民主主義は議会の採決）。命令の段では申し送りに積むだけで、外交の段で島の番号の順に決める。フェーズ4-1 |
| `military` | `set_defense`（国防費の年の額と分け方・志願の賃金）・`recruit`（志願兵。失業者から先に）・`conscript`（徴兵。人口に比例してくじ。政情が下がる。民主主義は議会の採決）・`discharge`（除隊）。フェーズ4-2 の② |
| `operations` | `form_unit`（部隊の編成。兵舎のマスに置く）・`disband_unit`（解散）・`move_unit`（移動。続く命令）・`dig_trench`（陣地を掘る）・`stop_unit`（続く命令を止める）・`form_fleet`（艦隊の編成。軍港のある島の区画）・`sail_fleet`（航海。続く命令）・`load_unit`／`unload_unit`（輸送船団への載せ降ろし）。軍の命令はどれも `secret: always`。命令の段では申し送りに積むだけで、動きの段で島の番号の順に決める。フェーズ4-2 の③ |
| `trade` | `create_bloc`・`join_bloc`・`leave_bloc`・`bloc_settings`・`transfer_bloc`・`take_over_bloc`（貿易圏）・`propose_contract`・`accept_contract`・`cancel_contract`・`set_contract_delivery`（受け取り方の切り替え、FX-69）・`propose_contract_change`・`accept_contract_change`・`refuse_contract_change`（条件の変更とその返事、FX-70・FX-119）（二国間契約）・`send_aid`（お金と物の援助）。命令の段では申し送りに積むだけで、貿易の段で島の番号の順に決める。フェーズ3-3 の政策（`trade/policy.py`）: `set_tariff`（関税）・`set_export_subsidy`（輸出補助）・`set_import_quota`（輸入の割り当て）・`set_export_cap`（輸出の上限、W-348）・`set_embargo`（禁輸）・`set_capital_controls`（資本取引の制限）・`set_bank_bond_ban`（市中銀行の国債の購入停止、FX-120）・`set_fx_intervention`（為替の介入）・`set_fx_peg`（固定相場）・`set_foreign_bonds`（外国の国債の売り買い）。命令の段で政策を変え、同じターンの貿易の段と国債の段から効く |

差し替えられる式は次のとおりです。

| 式 | モジュール | 中身 |
|---|---|---|
| `admin_power` | `planning` | 行政力 |
| `output_rate` | `production` | 稼働率 |
| `power_target` | `production` | 発電所の操業目標（送電網の買いたい量に合わせる） |
| `food_need` | `population` | 食料の必要量 |
| `happiness` | `population` | 幸福度 |
| `wage_update` | `labor` | 賃金の見直し（人手の足りなさと物価上昇率で動く） |
| `price_update` | `market` | 売り手の希望価格の見直し（企画書の式） |
| `operating_target` | `market` | 施設の操業目標（売れ行きの見込みと在庫の目安から） |
| `consumption` | `market` | 家計の層の使う額（所得と預金から） |
| `bond_yield` | `bonds` | 国債の利回り |
| `loan_rate` | `banking` | 融資の金利 |
| `policy_rate` | `central_bank` | 独立した中央銀行の政策金利 |
| `entry_return` | `firms` | 民営工場の見込みの年の利益率 |
| `engineer_wage_update` | `labor` | 技術者の賃金の見直し（技術者の席の埋まり方と技術者の失業率で動く） |
| `education_level` | `education` | 次のターンの教育水準（子どもたちの学んだ割合を通う年数で、働き手の学んだ割合を働く年数で入れ替える2つの蓄え。回3） |
| `stability` | `politics` | 政情の目標とその内訳（フェーズ3-4） |

モジュールが共通で使う道具はコアの直下にあります。

| 場所 | 中身 |
|---|---|
| `ledger.py` | お金の帳簿。お金はここの `post` と `pay` を通してだけ動く。毎ターンの4つの確かめ |
| `market/auction.py` | 板寄せ（値幅の中で約定する量が最も多い値段を決め、有利な注文から配る） |
| `trade/` | 貿易と為替の部品（フェーズ3-1）: 貿易圏（`blocs.py`）、二国間契約（`contracts.py`）、為替（`fx.py`）、島をまたぐお金（`money.py`。外貨の持ち高と非居住者の預金）、海外の商人（`merchant.py`）、港・船・運賃（`ships.py`）、契約の荷の運賃の目安（`freight.py`）、商社（`traders.py`）、移し替えと商社の開業（`setup.py`） |
| `economy/` | お金の経済の部品: 初めの値段と変動費（`prices.py`）、払えるお金の取り置き（`funds.py`）、国債（`debt.py`）、銀行と融資（`banks.py`）、運賃の率（`freight.py`）、家計の層（`households.py`）、収支の記録（`books.py`）、物価指数と物価の高さ（`stats.py`）、経済の始まりと移し替え（`start.py`）、生産の基盤の初めの値（`groundwork.py`）、施設の生産性（`productivity.py`）、計画経済の公定価格・生産目標・割当と配給（`plan.py`。フェーズ3-4） |
| `politics.py` | 政治の状態の読み書き（フェーズ3-4）: 政情の段階、体制の特色、報道と集会の扱い、首都の建物、建て替えの資材 |
| `infra.py` | マスのインフラの整備度と工事の列の読み書き |
| `units.py` | 量・お金・率の単位と丸め（丸めはここの関数だけで行う） |
| `allocation.py` | 限りのある物を優先順位の順に配る `by_priority` |
| `stock.py` | 在庫（作られたターンごとの束で持ち、古い物から使う。傷む財の計算） |
| `facilities.py` | 施設の定義の読み出し、優先度、置ける場所と数の上限、町の施設 |
| `geo.py` | 距離、隣のマス、つながった塊、最短の道 |
| `naming.py` | 地名と、施設に自動で付く名前 |
| `founding.py` | 建国（形と地形の検査、自動の地形、最初の中身の配置） |
| `autoplan.py` | 試験用の「標準の計画」（ゲームのルールではない） |
| `gate.py` | フェーズ2・3の関門の目安（ゲームのルールではない） |
| `measure.py` | バランス調整の測り方（場面ごとの一括シミュレーションと失業の内わけ。ゲームのルールではない） |

## 例: 毎ターン少し人が増える段

```python
# packs/example/modules/growth/__init__.py
from hakoniwa_core.registry import IslandStage, Registry


class Growth(IslandStage):
    name = "growth"

    def run_island(self, island, ctx):
        rng = ctx.rng(island.id)  # この島・この段・このターンの乱数
        rate = ctx.config.get("growth.rate")  # 数値は game.yaml に置く
        for tile in island.tiles:
            if tile.population and rng.random() < rate:
                tile.population += 1


def register(registry: Registry) -> None:
    registry.add_stage(Growth())
```

```yaml
# game.yaml
stages:
  - execute_orders
  - growth
growth:
  rate: 0.1
```

## 島の順番に結果が左右されないための決まり

- **島ごとの段**（`IslandStage`）は `run_island(island, ctx)` の中で、その島の状態だけを書き換えます。
  他の島を読むときは `reads_other_islands = True` にして `ctx.other_island(id)` を使います。
  返ってくるのは「この段が始まる前の写し」なので、どの島から処理しても結果は同じです。
- **全島の段**（`WorldStage`）は「`collect` で各島の注文を集める → `resolve` で一度に決める →
  `apply` で各島に結果を書く」の3つに分けて書きます。
- **乱数**は必ず `ctx.rng(island.id)`（全島の段では `ctx.rng()`）から取ります。
  世界の種・ターン・段の名前・島の番号から作るので、同じ入力から必ず同じ結果が出ます。
  `random.random()` のようなグローバルな乱数は使いません。
- 同じものを取り合うときは、定義データの優先順位と番号で順を決め、それでも並ぶときだけ乱数を使います。
- **お金**は `ledger.py` の `post`・`pay`（とそれを包む `economy/funds.py`）を通してだけ動かし、
  `IslandState.accounts` を直接書き換えません。記録の段が毎ターン帳簿を確かめ、合わなければ例外で
  止まります（サーバーは、つまずいた所を外して計算し直します。次の節）。
- **丸め**は `units.py` の関数（`round_money`・`money_of`・`part`・`scale_price` など）だけで行います。
  量は 1000 分の 1 単位、お金は整数、率は 1 万分の 1 の整数で持ちます。
- 板寄せの注文は、施設は番号の順、家計は層の順に出し、同じ値段の注文は優先順位と出した順で配ります。
- **島をまたぐ処理**（フェーズ3-1 の `trade`）は、全島の段の `resolve` で世界をまとめて書き換えます。
  島は番号の順、圏・契約・運ぶ途中の荷は番号の順、圏の市場の約定は近い島の組から割り当てるので、島の
  並び順は結果に効きません。島をまたぐお金は `trade/money.py` の `transfer` を通してだけ動かします
  （通貨の島の帳簿の上で払い、外の島の主体の分は外貨の持ち高として持つ）。

## 計算がつまずいたときのための決まり

サーバーのターン更新は、段が例外で落ちると、途中まで動いた世界を捨て、つまずいた命令・国・段を外して
ターンの初めから計算し直します（[設計書 12](design/12-checks.md) の「つまずいたターンの守り」）。段の側は、
例外を自分で飲み込まずに投げ、次の印を付けます。

- 帳簿や世界の確かめをする段は `checks = True`（計算し直しでも飛ばしません）。
- 島をまたいでお金か荷を動かす全島の段は `moves = True`（世界の確かめが合わないときに閉じる段です）。
- 命令の段から申し送り（`orders.defer`）を受け取る全島の段は、その置き場の名前を `requests` に書き、断った
  ときのログの種類を `refused_log` で返します。書き忘れは試験が見つけます。
- 受け取った申し送りは `for req, order_id in ctx.each_request(島の番号, 申し送り)` で 1 つずつ扱います。
  扱っている間だけ命令の印（`ctx.handling`）が付くので、落ちたときに、その命令 1 つだけを外せます。
- ひと月休ませる島でも動かす物があれば、島ごとの段の `rest_island` に書きます（ふつうは何もしません）。
- 貿易と国債の段は、外した島を `ctx.relief` で見て、ほかの島とお金や荷をやり取りする口を閉じ、外した島の
  その月の市場の記録も読みません。口や読む所を足すときは、設計書の「外した国の境目」の表にも足します。
- その月に起きた事の数を書く統計（倒産の数など。起きない月は書かない物）を足したら、`turn/aftercare.py` の
  `NOT_CARRIED` にも足します（ひと月休んだ島に、前の月の数をもう一度入れないため）。1 つずつ数える書き方
  （`stats["x"] = stats.get("x", 0) + 1`）なら、足し忘れは試験が見つけます。

## 命令

```python
from hakoniwa_core.registry import OrderFailed, OrderHandler


def check(island, payload, defs):
    # 受付時と実行時に呼ばれる。できないときは OrderFailed を投げる
    if ...:
        raise OrderFailed("reason_something")  # 文面は locale/ja/messages.yaml に書く


def execute(island, payload, ctx): ...


def register(registry):
    registry.add_order(OrderHandler("my_order", execute=execute, check=check))
```

命令の中身の形（JSON Schema）と要る行政力は `orders.yaml` に書きます。形の検査はコアが済ませてから
`check` と `execute` を呼ぶので、関数の中で形を確かめ直す必要はありません。

## 式の差し替え

```python
# 標準の式（hakoniwa_core/modules/planning/__init__.py）
def admin_power(island, ctx) -> int: ...


registry.add_formula("admin_power", admin_power)
```

```yaml
# game.yaml で別の関数に替える
formulas:
  admin_power: "my_package.formulas:admin_power"
```

## 状態の持ち方

モジュール固有の状態は、島やマスの `ext`（拡張欄、JSON にできる値）に入れます。世界全体の状態は
`WorldState.ext` に入れます（フェーズ3-1 の貿易圏・契約・運ぶ途中の荷は `world.ext["trade"]`、島ごとの
レート・外貨の持ち高・圏と契約の見え方は `island.ext["trade"]`）。
フェーズ2の経済の状態は、島の `economy`（値段・賃金・物価の履歴、家計の層など）と `policy`（税率・
予算・政策金利など）、施設の `economy`（賃金・希望価格・操業目標など）に型付きで持ちます。
お金の残高（勘定）と国債の銘柄、帳簿の記録は、サーバーでは `server/economy` のアプリの表に入ります。
表が必要な大きいモジュールだけ、Django のアプリを対にして持ちます。

## 試す

```sh
python -m hakoniwa_core.simulate --islands 50 --turns 300             # 命令なし
python -m hakoniwa_core.simulate --islands 50 --turns 300 --autoplan  # 標準の計画で命令を並べる
python -m hakoniwa_core.simulate --islands 50 --turns 300 --autoplan --gate  # 関門の目安も見る（フェーズ2・3）
```

バランス調整では、場面を選んで回し、結果を同じ物差しで比べます（`hakoniwa_core/measure.py`）。

```sh
# 場面: plan（標準の計画）・none（命令なし）・independent（中央銀行を独立させた国）・small（4島の世界）・
#       open（どの島も移民を受け入れる世界。回3）
python -m hakoniwa_core.simulate --scenario plan --seed 1 --turns 300 --gate \
    --out runs/plan-s1.json --series runs/plan-s1.jsonl
python -m hakoniwa_core.measure batch --set quick --out-dir runs/new   # 回ごとの比べ（種1・2、300ターン）
python -m hakoniwa_core.measure batch --set full --out-dir runs/full   # 回の終わりに一度（種1〜4、500ターン）
# full まで回す版は、quick の代わりに quick-for-full を full と同じ置き場で先に回す（full は残りの 200 ターンだけで済む）
python -m hakoniwa_core.measure batch --set quick-for-full --out-dir runs/new --store <置き場>
python -m hakoniwa_core.measure batch --set full --out-dir runs/full --store <置き場>
python -m hakoniwa_core.measure batch --set quick --out-dir runs/new --reuse runs/main  # 計算の中身が runs/main と同じ組は回さず写す
python -m hakoniwa_core.measure compare runs/base runs/new            # 2つの結果を表に並べる
python -m hakoniwa_core.measure show runs/new                         # 要点（失業の内わけなど）
```

- 場面ごとに、関門に数える目安の種類（`gate.KINDS`）が決まっています。命令なしの場面は「崩れないか」
  （GDP の差・値段・金利・人口・銀行の連鎖）だけを数え、失業率や物価は見るだけにします。目安の値は
  どの場面でも同じです。
- `--out` の JSON には、目安を見る期間（120〜300ターン目と、最後まで）ごとの関門の結果と、働き手の
  行き先（仕事・村の自給・失業）、埋まらなかった席とそのうち場所のずれの分、施設が全力で動かなかった
  理由（売れ行き・原料・電力・資金・働き手・技術者・止まっている）、GDP の支出の内わけ、民営が参入
  しなかった理由、機械や鋼材を誰が買ったか、施設の種類ごとの稼働、最初の1年の縮み、300ターン目の
  輸送船が入ります。
- `--series` の JSON Lines は島×ターンの1行ずつで、`--zones-every` ターンごとに町と村ごとの内わけも
  付きます（50島×500ターンで 60MB ほど）。
- `--out` の JSON には、回したときの計算の中身の指紋（`code_fingerprint`。hakoniwa_core・game.yaml・
  packs・schemas の中身）も入ります。`batch --reuse` は、同じ組で指紋が今と同じ結果を回さずに写すので、
  main の結果は計算の中身が変わるまで回し直しません。指紋が違う・書いていないものは回します。
- 測りは状態を読むだけで、同じ種なら `--out` を付けても付けなくても「状態の指紋」は同じです。
- 崩れの見張り（設計書 12 確かめ方の「崩れの見張り」）: `--out` の JSON の `collapse` に、1ターン目から
  数えた崩れ（飢饉・人口の大きな減り・品切れなど。`gate.COLLAPSE_KINDS`）が島ごとに入ります。
  `measure compare` は頭に崩れの表（main より増えた組と新しく崩れた島）と、目安の外れの種の平均を出します。
  崩れごとの写しの命令（`simulate --save`）で崩れの少し前の世界を書き、`simulate --load` で続けられます。

最後に出る「状態の指紋」は、同じ種なら何度回しても同じになります。
`tests/core/test_gate.py` は標準の計画で 300 ターン回し、鉄鉱石 → 鋼材 → 機械 → 新しい工場の連鎖が
回ること、在庫が尽きないこと、人口が急に増えたり消えたりしないこと、毎ターン帳簿が合うこと、
GDP の生産の側と支出の側が合うこと、島の順番や保存と読み込みで結果が変わらないことを確かめます。
50島の関門（`test_phase2_gate_50_islands`）は時間がかかるので、環境変数 `HAKONIWA_FULL_GATE=1`
のときだけ回します。
`tests/core/test_trade.py` は、標準の計画の貿易圏で島どうしが売り買いし荷が届くこと、為替が1ターンに
値幅より動かないこと、島をまたぐお金と運ぶ途中の荷が毎ターン合うこと、契約と海外の商人を確かめます。

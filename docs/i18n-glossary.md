# 英語の訳語表（i18n glossary for English）

英語カタログ（`server/locale/en/LC_MESSAGES/django.po`）の訳で使う用語の決め。
画面・計算の両方の文を訳すときは、ここにある用語はこの表の訳語を使うこと。

- 出どころ: `packs/base/locale/glossary.yaml`（2026-11-26 作成）の `en` 列。
  あちらでは「下訳（未検証）」扱いだったが、英語カタログについては
  2026-12-02 の全件投入でこの表を正として採用した。食い違う場合はこちらを優先する。
- 表にない語は通常の英訳でよい。新しい核になる語が出たら、この表に足してから訳す。

## 方針

- **固有名詞は訳さない**: 国名・島名・首都名・人名・会社名・通貨名など、
  定義データやプレイヤーの入力に由来する名前は原文のまま。文の中では
  `{name}` のような置き場で渡されるので、そのまま置く。
- **定義データの表示名**（施設名・品目名・体制名など）はこの表の訳語を使う。
- **断片の文言**（単位・助数詞・文の途中から始まる続き）は、使う所で英語として
  読めるように、訳の前後の空白と句読点を決める。日本語で数や文に続けて書く物は、
  訳の頭に空白を置く（例: 「人」→ " people"、「 トン」→ " tons"）。つなぎ方の
  決まりは docs/i18n.md の「文のつなぎ方と区切り」。
- **数**は、1 のときも読める形にする（"There are {n} other stopped facilities" でなく
  "Other stopped facilities: {n}"）。
- **数の書式指定は文言に入れない**: `{x:,}` のような桁区切り指定は置き場に
  付けない（値は整形済みで渡される）。「万」は前例どおり
  `{n} 万` → `{n}0 thousand` の形にする。
- **置き場は壊さない**: `{name}` などの名前付き置き場は、名前も含めて
  原文とまったく同じものを訳文にも入れる。
- **文体**: 簡潔で平易な英語。手引きの文は短く、知らせ・記録の文は
  事実をそのまま。原文の「です・ます」は訳に持ち込まない。

## 核になる言葉

| 日本語 | English |
|---|---|
| ターン | Turn |
| マス | Tile |
| 島 | Island |
| 国 | Country |
| 首都 | Capital |
| 人口 | Population |
| 資金 | Funds |
| 予算 | Budget |
| 税率 | Tax Rate |
| 国債 | Government Bond |
| 債務 | Debt |
| 行政力 | Administrative Power |
| 規模 | Scale |
| 在庫 | Stock |
| 倉庫 | Warehouse |
| 備蓄 | Reserves |
| 輸出 | Export |
| 輸入 | Import |
| 貿易 | Trade |
| 貿易圏 | Trade Bloc |
| 契約 | Contract |
| 関税 | Tariff |
| 価格 | Price |
| 公定価格 | Official Price |
| 賃金 | Wage |
| 最低賃金 | Minimum Wage |
| 失業 | Unemployment |
| 労働者 | Worker |
| 建設 | Construction |
| 建て増し | Expansion |
| 設備の保守 | Equipment Maintenance |
| 定価 | List Price |
| 撤去 | Demolition |
| 電力 | Electric Power |
| 生産 | Production |
| 消費 | Consumption |
| 不足 | Shortage |
| 破綻 | Bankruptcy |
| 銀行 | Bank |
| 中央銀行 | Central Bank |
| 預金 | Deposit |
| 融資 | Loan |
| 金利 | Interest Rate |
| 為替 | Foreign Exchange |
| 通貨 | Currency |
| 物価 | Price Level |
| 補助金 | Subsidy |
| 国有化 | Nationalization |
| 民営化 | Privatization |
| 移民 | Immigration |
| 戦争 | War |
| 条約 | Treaty |
| 艦隊 | Fleet |
| 部隊 | Unit |
| 運賃 | Freight Charge |
| 商人 | Merchant |
| 政府 | Government |
| 役所 | Government Office |
| 命令 | Order |
| 体制 | Regime |
| 元首 | Head of State |
| 議会 | Parliament |
| 選挙 | Election |
| 幸福 | Happiness |
| 利益 | Profit |
| 企業 | Firm |
| 会社 | Company |
| 小売 | Retail |
| インフラ | Infrastructure |
| 資源 | Resources |
| 原料 | Raw Materials |
| 食料 | Food |
| 占領 | Occupation |
| 発行 | Issuance |
| 償還 | Redemption |
| 市場 | Market |
| 上限 | Cap |
| 下限 | Floor |
| 割合 | Ratio |
| 制限 | Restriction |
| 優先度 | Priority |
| 暦 | Calendar |
| 年（暦の） | Year |
| 月（暦の） | Month |
| 箱庭暦 | Hakoniwa Calendar（暦の名前は世界のデータとして原文のまま出す） |
| 住民 | Resident |

## 施設

| 日本語 | English |
|---|---|
| 農場 | Farm |
| 林業場 | Lumber Camp |
| 採石場 | Quarry |
| 鉱山 | Mine |
| 漁港 | Fishing Port |
| 製鉄所 | Steel Mill |
| 建材工場 | Building Materials Plant |
| 機械工場 | Machinery Plant |
| 食品工場 | Food Factory |
| 消費財工場 | Consumer Goods Factory |
| 火力発電所 | Thermal Power Plant |
| 水力発電所 | Hydroelectric Power Plant |
| 中央省庁 | Central Government Office |
| 警察署 | Police Station |
| 兵舎 | Barracks |
| 軍港 | Naval Base |
| レーダー | Radar |
| 要塞 | Fortress |
| ミサイル基地 | Missile Base |
| 防空陣地 | Air Defense Position |
| ミサイル工場 | Missile Plant |
| 核施設 | Nuclear Facility |
| 探鉱隊 | Prospecting Team |
| 銀行 | Bank |
| 学校 | School |
| 大学 | University |
| 運送会社 | Transport Company |
| サービス事業所 | Business Services Office |
| 土木業者 | Civil Engineering Contractor |
| 港 | Port |
| 海運会社 | Shipping Company |
| 造船所 | Shipyard |
| 商社 | Trading Company |
| 油井 | Oil Well |
| 製油所 | Refinery |
| アルミ精錬所 | Aluminium Smelter |
| 銅の精錬所 | Copper Smelter |
| 電子機器工場 | Electronics Plant |
| 兵器工場 | Arms Plant |
| 繊維工場 | Textile Mill |
| 牧場 | Ranch |
| 自動車工場 | Automobile Plant |
| 自動車部品工場 | Auto Parts Plant |
| 商業・サービス業 | Commerce & Services |
| 商店 | Shop |
| 百貨店 | Department Store |
| モノリス | Monolith |
| 自作の記念碑 | Custom Monument |
| 建国記念碑 | Founding Monument |
| 平和記念碑 | Peace Monument |
| 戦いの碑 | Battle Memorial |
| 慰霊碑 | Cenotaph |
| 元首の像 | Statue of the Leader |
| 労働者の像 | Statue of the Worker |
| 展望塔 | Observation Tower |
| 帳簿の碑 | Ledger Monument |
| 検証の碑 | Verification Monument |

## 品目（資源・商品）

| 日本語 | English |
|---|---|
| 穀物 | Grain |
| 魚 | Fish |
| 木材 | Wood |
| 石材 | Stone |
| 鉄鉱石 | Iron Ore |
| 石炭 | Coal |
| 鋼鉄 | Steel |
| 建材 | Building Materials |
| 食品 | Food |
| 機械 | Machinery |
| 消費財 | Consumer Goods |
| 電力 | Electricity |
| 輸送船 | Transport Ship |
| 原油 | Crude Oil |
| ボーキサイト | Bauxite |
| 綿 | Cotton |
| 嗜好品 | Luxury Crop |
| 石油燃料 | Petroleum Fuel |
| 化学品 | Chemicals |
| アルミ | Aluminium |
| 肉 | Meat |
| 衣料 | Clothing |
| 自動車 | Automobile |
| 自動車部品 | Auto Parts |
| サービス | Services |
| 企業向けサービス | Business Services |
| 小売り | Retail |
| 銅鉱石 | Copper Ore |
| ウラン鉱石 | Uranium Ore |
| 核弾頭 | Nuclear Warhead |
| 銅 | Copper |
| 電子機器 | Electronics |
| 武器 | Weapons |
| 弾薬 | Ammunition |
| 軍用車両 | Military Vehicle |
| ミサイル | Missile |
| 迎撃ミサイル | Interceptor Missile |
| 軍艦 | Warship |
| フリゲート | Frigate |
| 潜水艦 | Submarine |

## 生産工程（レシピ）

| 日本語 | English |
|---|---|
| 鉄鉱石採掘 | Iron Ore Mining |
| 石炭採掘 | Coal Mining |
| 石材から製造 | Made from Stone |
| 木材から製造 | Made from Wood |
| 鋼鉄と木材から製造 | Made from Steel & Wood |
| 木材から製造 | Made from Wood |
| ボーキサイト採掘 | Bauxite Mining |
| 化学品から製造 | Made from Chemicals |
| 穀物 | Grain |
| 穀物（肥料あり） | Grain (Fertilized) |
| 綿 | Cotton |
| 綿（肥料あり） | Cotton (Fertilized) |
| 嗜好品 | Luxury Crop |
| 嗜好品（肥料あり） | Luxury Crop (Fertilized) |
| 穀物（機械化） | Grain (Mechanized) |
| 穀物（肥料あり・機械化） | Grain (Fertilized, Mechanized) |
| 綿（機械化） | Cotton (Mechanized) |
| 綿（肥料あり・機械化） | Cotton (Fertilized, Mechanized) |
| 嗜好品（機械化） | Luxury Crop (Mechanized) |
| 嗜好品（肥料あり・機械化） | Luxury Crop (Fertilized, Mechanized) |
| 穀物（近代化） | Grain (Modernized) |
| 綿（近代化） | Cotton (Modernized) |
| 嗜好品（近代化） | Luxury Crop (Modernized) |
| 石炭で発電 | Coal-Fired Generation |
| 石油燃料で発電 | Oil-Fired Generation |
| 部品を組み立て | Assembling Parts |
| 鋼鉄から製造 | Made from Steel |
| 鋼鉄とアルミから製造 | Made from Steel & Aluminium |
| 銅の代わりにアルミで製造 | Made with Aluminium Instead of Copper |
| 鋼鉄から建造 | Built from Steel |
| 鋼鉄とアルミから建造 | Built from Steel & Aluminium |
| 銅鉱石採掘 | Copper Ore Mining |
| ウラン鉱石採掘 | Uranium Ore Mining |
| 軍用車両を製造 | Producing Military Vehicles |
| 軍艦を建造 | Building Warships |
| フリゲートを建造 | Building Frigates |
| 潜水艦を建造 | Building Submarines |
| 武器を製造 | Producing Weapons |
| 弾薬を製造 | Producing Ammunition |
| ミサイルを製造 | Producing Missiles |
| 迎撃ミサイルを製造 | Producing Interceptor Missiles |
| 核弾頭を製造 | Producing Nuclear Warheads |
| 電子機器で自動化して製造 | Automated Production with Electronics |
| 電子機器で自動化して製造 | Automated Production with Electronics |
| 電子機器で自動化して製造 | Automated Production with Electronics |
| 電子機器で自動化して製造 | Automated Production with Electronics |
| 穀物から製造 | Made from Grain |
| 魚から製造 | Made from Fish |
| 電子機器で自動化して製造 | Automated Production with Electronics |
| 電子機器で自動化して精製 | Automated Refining with Electronics |
| 電子機器で自動化して精錬 | Automated Smelting with Electronics |
| 電子機器で自動化して精錬 | Automated Smelting with Electronics |
| 電子機器で自動化して製造 | Automated Production with Electronics |
| 電子機器で自動化して製造 | Automated Production with Electronics |
| 電子機器で自動化して製造 | Automated Production with Electronics |
| 電子機器で自動化して組み立て | Automated Assembly with Electronics |
| 電子機器で自動化して建造 | Automated Shipbuilding with Electronics |
| 鋼鉄とアルミから電子機器で自動化して製造 | Automated Production from Steel & Aluminium with Electronics |
| 鋼鉄とアルミから電子機器で自動化して建造 | Automated Shipbuilding from Steel & Aluminium with Electronics |
| 紙と人手の事務 | Paper & Manual Office Work |
| 人手の窓口と帳簿 | Manual Counters & Ledgers |
| 教科書と黒板 | Textbooks & Blackboard |
| 電子機器を教材に | Electronics as Teaching Material |
| 教科書と黒板 | Textbooks & Blackboard |
| 電子機器を教材に | Electronics as Teaching Material |

## 産業

| 日本語 | English |
|---|---|
| 農業 | Agriculture |
| 鉱業 | Mining |
| 鉄鋼業 | Steel Industry |
| 非鉄 | Nonferrous Metals |
| 機械 | Machinery |
| 自動車 | Automobile |
| 繊維 | Textiles |
| 石油 | Petroleum |
| 食品 | Food |
| 消費財 | Consumer Goods |
| 造船 | Shipbuilding |
| エネルギー | Energy |
| 電子機器 | Electronics |
| 兵器 | Arms |

## インフラ

| 日本語 | English |
|---|---|
| 道路 | Road |
| 鉄道 | Railway |
| 上下水道 | Water & Sewage |
| 送電網 | Power Grid |

## 地形

| 日本語 | English |
|---|---|
| 海 | Sea |
| 浅瀬 | Shallows |
| 平地 | Plain |
| 森 | Forest |
| 山 | Mountain |

## 気候

| 日本語 | English |
|---|---|
| 寒冷 | Cold |
| 温帯 | Temperate |
| 熱帯 | Tropical |

## 居住地

| 日本語 | English |
|---|---|
| 村 | Village |
| 町 | Town |
| 都市 | City |
| 大都市 | Metropolis |
| 高層都市 | High-Rise City |
| 超高層都市 | Skyscraper City |

## 体制・制度

| 日本語 | English |
|---|---|
| 民主主義 | Democracy |
| 権威主義 | Authoritarianism |
| 全体主義 | Totalitarianism |
| 君主制 | Monarchy |
| 共和制 | Republic |
| 市場経済 | Market Economy |
| 混合経済 | Mixed Economy |
| 計画経済 | Planned Economy |

## 金融

| 日本語 | English |
|---|---|
| 建国の給付 | Founding Grant |
| 出資 | Capital Injection |
| 出資の払い戻し | Return of Capital |
| 代金 | Sales Proceeds |
| 船の前注文の代金 | Ship Pre-Order Payment |
| 船の前注文の返金 | Ship Pre-Order Refund |
| 倉庫の船の買い取り | Purchase of Warehoused Ship |
| 電気代 | Electricity Bill |
| 運賃 | Freight |
| 強制移住の運賃 | Forced Relocation Freight |
| 二国間契約の代金 | Bilateral Contract Payment |
| 賃金 | Wages |
| 失業手当 | Unemployment Benefit |
| 解雇手当 | Severance Pay |
| 家計の支え合い | Household Mutual Support |
| 所得税 | Income Tax |
| 消費税 | Consumption Tax |
| 法人税 | Corporate Tax |
| 配当・納付 | Dividends & Payments to State |
| 預金の利子 | Deposit Interest |
| 準備預金の利子 | Reserve Deposit Interest |
| 中央銀行の納付 | Central Bank Remittance |
| 預金の預け替え | Deposit Transfer |
| 政府の預金への預け入れ | Deposit into Government Account |
| 政府の預金の引き出し | Withdrawal from Government Account |
| 融資 | Loan |
| 融資の利子 | Loan Interest |
| 融資の返済 | Loan Repayment |
| 貸し倒れ | Loan Write-Off |
| 銀行間の貸し借り | Interbank Lending |
| 銀行間の利子 | Interbank Interest |
| 中央銀行の貸し出し | Central Bank Lending |
| 中央銀行への利子 | Interest to Central Bank |
| 出資の取り消し | Cancellation of Capital Contribution |
| 出資の付け替え | Transfer of Capital Contribution |
| 差し押さえ施設の売却 | Sale of Seized Facility |
| 差し押さえ施設の残り | Remainder from Seized Facility |
| 管財人の運転資金（政府） | Receiver's Working Capital (Government) |
| 管財人の運転資金の返済 | Repayment of Receiver's Working Capital |
| 銀行の引き継ぎ | Bank Takeover Transfer |
| 銀行の合併の代金 | Bank Merger Payment |
| 公的資金 | Public Funds (Bank Bailout) |
| 預金保護 | Deposit Insurance |
| 預金の切り捨て | Deposit Haircut |
| 銀行間の貸し倒れ | Interbank Bad Debt |
| 補助金 | Subsidy |
| 補助金の返還 | Subsidy Refund |
| 国有化の買い取り | Nationalization Buyout |
| 民営化の売却 | Privatization Sale |
| 国債の発行 | Government Bond Issuance |
| 国債の買い入れ | Government Bond Purchase |
| 国債の利払い | Government Bond Interest |
| 国債の償還 | Government Bond Redemption |
| 国債の売買 | Government Bond Trading |
| 国債の不履行 | Government Bond Default |
| 賃金の未払い | Wage Arrears |
| 未払い賃金の支払い | Payment of Wage Arrears |
| 未払い賃金の切り捨て | Write-Off of Wage Arrears |
| 税の未払い | Tax Arrears |
| 未払いの税の支払い | Payment of Tax Arrears |
| 未払いの税の切り捨て | Write-Off of Tax Arrears |
| 貿易圏の市場の代金 | Trade Bloc Market Proceeds |
| 為替の売り買い | Foreign Exchange Trading |
| 港の使用料 | Port Fee |
| 船の運賃 | Shipping Freight |
| 海外の商人への代金 | Payment to Foreign Merchant |
| 海外の商人が買った物の代金 | Proceeds from Foreign Merchant Purchases |
| 関税 | Tariff |
| 輸出補助金 | Export Subsidy |
| 価格差の補給金 | Price Gap Subsidy |
| 為替の介入 | FX Intervention |
| 援助 | Aid |
| 仕送り | Remittance |
| 移民の持ち出した預金 | Deposits Taken Out by Emigrants |
| 出国した人の預金の引き取り | Collection of Departed Persons' Deposits |
| 中央銀行どうしの融通 | Central Bank Swap |
| 中央銀行どうしの融通の利子 | Central Bank Swap Interest |
| 外貨の預け入れと引き出し（計画経済） | Foreign Currency Deposits & Withdrawals (Planned Economy) |
| 融通で借りた外貨の受け渡し（計画経済） | Delivery of Swap-Borrowed Foreign Currency (Planned Economy) |
| 1年国債 | 1-Year Government Bond |
| 5年国債 | 5-Year Government Bond |
| 10年国債 | 10-Year Government Bond |
| 企業への資金の吸い上げ | Fund Sweep from Firms |
| 企業からの資金の支え | Fund Support from Firms |

## 命令

| 日本語 | English |
|---|---|
| 国名の変更 | Rename Country |
| 地名の変更 | Rename Place |
| 施設名の変更 | Rename Facility |
| 施設の建設 | Build Facility |
| 撤去 | Demolish |
| 強制移住 | Forced Relocation |
| 探鉱 | Prospecting |
| 送電線の敷設 | Build Power Lines |
| インフラの工事 | Infrastructure Works |
| 開発禁止区域の指定 | Designate No-Development Zone |
| 優先度の変更 | Change Priority |
| 生産方式の変更 | Change Production Method |
| 国営施設の休止・再開 | Suspend/Resume State Facility |
| 税率の変更 | Change Tax Rates |
| 予算の変更 | Change Budget |
| 公共事業の決まり（役所の決まった事業と優先度） | Public Works Rules (Standing Works & Priorities) |
| 最低賃金・失業手当・解雇の決まりの変更 | Change Labor Rules (Minimum Wage, Benefits, Dismissal) |
| 小売りの政策の変更 | Change Retail Policy |
| 値段の上限（公共料金など）の変更 | Change Price Caps (Utilities etc.) |
| 国の倉庫のこのターンの売り買い | State Warehouse Trading (This Turn) |
| 国の倉庫の決まった売り買い | State Warehouse Standing Orders |
| 備蓄の放出の決まり | Reserve Release Rules |
| 国営施設の会計方式の変更 | Change Accounting Method of State Facilities |
| 工業団地・オフィス街の指定 | Designate Industrial Park / Office District |
| 補助金の変更 | Change Subsidies |
| 国有化 | Nationalize |
| 民営化 | Privatize |
| 企業の国有化 | Nationalize Firm |
| 国営企業の民営化 | Privatize State Firm |
| 金融政策の変更 | Change Monetary Policy |
| 中央銀行の独立 | Central Bank Independence |
| 国債の政策の変更 | Change Bond Policy |
| 国債の利払いの停止・再開 | Suspend/Resume Bond Interest Payments |
| 銀行の政策の変更 | Change Bank Policy |
| 銀行の免許 | Grant Bank License |
| 国営の証券取引所を開く | Open State Stock Exchange |
| 民間の証券取引所の許可 | License Private Stock Exchange |
| 銀行への緊急の貸し出し | Emergency Loan to Bank |
| 破綻した銀行の処理 | Resolve Failed Bank |
| 貿易圏を作る | Create Trade Bloc |
| 貿易圏に入る | Join Trade Bloc |
| 貿易圏を抜ける | Leave Trade Bloc |
| 貿易圏の設定 | Trade Bloc Settings |
| 貿易圏の代表を譲る | Transfer Bloc Leadership |
| 貿易圏の代表を引き継ぐ | Take Over Bloc Leadership |
| 二国間契約の申し込み | Propose Bilateral Contract |
| 二国間契約を受ける | Accept Bilateral Contract |
| 二国間契約をやめる | Cancel Bilateral Contract |
| 契約で届いた物の行き先を替える | Change Destination of Contract Deliveries |
| 二国間契約の条件の変更を申し込む | Propose Bilateral Contract Change |
| 二国間契約の条件の変更を受ける | Accept Bilateral Contract Change |
| 二国間契約の条件の変更を断る | Refuse Bilateral Contract Change |
| 関税 | Set Tariff |
| 輸出補助 | Set Export Subsidy |
| 輸入の割り当て | Set Import Quota |
| 禁輸 | Set Embargo |
| 船の貸し出し | Ship Lending |
| 援助 | Send Aid |
| 資本取引の制限 | Capital Controls |
| 市中銀行の国債の購入停止 | Bank Bond Purchase Ban |
| 為替の介入 | FX Intervention |
| 固定相場 | Fixed Exchange Rate |
| 外国の国債の売り買い | Trade Foreign Government Bonds |
| 報道と集会の扱い | Press & Assembly Policy |
| 移民の受け入れ | Immigration Policy |
| 出国の扱い | Emigration Policy |
| 議会の解散 | Dissolve Parliament |
| 憲法改正 | Amend Constitution |
| 経済体制の変更 | Change Economic System |
| 労働の動員 | Labor Mobilization |
| 国家元首の名前 | Rename Head of State |
| 公定価格の変更 | Change Official Prices |
| 公定価格の改定 | Revise Official Prices |
| 公定価格の決まりの変更 | Change Official Price Rules |
| 小売の値段の変更 | Change Retail Prices |
| 重点産業の変更 | Change Priority Industries |
| 人員計画 | Staffing Plan |
| 輸出の計画 | Export Plan |
| 値段の下限の変更 | Change Price Floors |
| 宣戦布告 | Declare War |
| 条約の提案 | Propose Treaty |
| 条約への署名 | Sign Treaty |
| 条約を断る | Refuse Treaty |
| 条約の提案の取り下げ | Withdraw Treaty Proposal |
| 条約の破棄 | Denounce Treaty |
| 国防費の変更 | Change Defense Spending |
| 志願兵の募集 | Recruit Volunteers |
| 徴兵 | Conscription |
| 除隊 | Discharge |
| 部隊の編成 | Form Unit |
| 部隊の解散 | Disband Unit |
| 部隊の移動 | Move Unit |
| 陣地を掘る | Dig Trenches |
| 部隊の命令を止める | Stop Unit Orders |
| 艦隊の編成 | Form Fleet |
| 艦隊の航海 | Sail Fleet |
| 艦隊の務め（護衛・見張り・封鎖） | Fleet Duties (Escort, Patrol, Blockade) |
| 中立国の船の扱い | Neutral Ships Policy |
| ミサイル攻撃 | Missile Attack |
| 部隊を船に載せる | Embark Unit |
| 部隊を船から降ろす | Disembark Unit |
| 輸送船団に補給を積む | Load Supplies onto Convoy |
| 占領地の取り立てを切り替える | Toggle Requisition in Occupied Territory |
| 体制を選び直す | Re-Choose Regime |

## 軍

| 日本語 | English |
|---|---|
| 歩兵部隊 | Infantry Unit |
| 機甲部隊 | Armored Unit |
| 小さな軍艦の艦隊 | Corvette Fleet |
| フリゲートの艦隊 | Frigate Fleet |
| 潜水艦の艦隊 | Submarine Fleet |
| 輸送船団 | Transport Convoy |

## 労働者

| 日本語 | English |
|---|---|
| 一般労働者 | General Worker |
| 技術者 | Engineer |

## 単位

単位は数の後ろに付くので、小文字の複数形で書く（366 tons）。1 単位の値段は、単位の名前を使わず
「per unit」と書く（per tons にならないように）。

| 日本語 | English |
|---|---|
| トン | tons |
| m³ | m³ |
| 台 | units |
| 隻 | ships |
| 個 | items |
| MWh | MWh |
| 組 | sets |
| ガロン | gallons |
| バレル | barrels |
| 人月 | person-months |

## 建国の型

| 日本語 | English |
|---|---|
| 標準 | Standard |

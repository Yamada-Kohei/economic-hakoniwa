# AI 用の命令例と確認の手順（W-37）

命令の形は `GET /api/defs/orders` の `orders.<kind>.payload` が正本です。
`GET /api/defs` には命令の表示名・行政力と、施設・財・生産方式の名前があります。
この文書は 2026-10-26 の定義と API の単位変換に合わせています。
例の島番号・座標・部隊番号・契約番号・金額は、今の世界の値に替えてください。
JSON としてそのまま読み込めますが、どの国でも実行できるという意味ではありません。

## 列を確認してから置き換える

1. `me`・`summary`・`orders <島>` で、操作する国、行政力、現在の列を確認します。
2. `get api/defs/orders` と `get api/defs` で命令と施設の定義を確認します。
3. 残したい既存命令も含めた **列全体** を UTF-8 の JSON ファイルに書きます。UTF-8 BOM も読めます。
4. `check <島> @orders.json` で全件を確認し、終了コードが 0 の場合だけ置き換えます。
5. `orders <島>` で保存結果を読み、更新後は `changes` と命令の結果を確認します。

PowerShell（`python` がない環境では、その環境の Python の実行ファイルを指定）:

```powershell
python tools/playtest/hk.py me
python tools/playtest/hk.py orders 4
python tools/playtest/hk.py get api/defs/orders
python tools/playtest/hk.py get api/defs
python tools/playtest/hk.py check 4 '@orders.json'
if ($LASTEXITCODE -eq 0) {
    python tools/playtest/hk.py orders 4 '@orders.json'
}
python tools/playtest/hk.py orders 4
```

POSIX シェル:

```sh
python tools/playtest/hk.py check 4 @orders.json &&
  python tools/playtest/hk.py orders 4 @orders.json
```

`check` は、1件の `{kind, payload}`、その配列、`{"orders": [...]}` を受け取ります。
列の場合は配列の順に、既存の `POST /api/islands/<島>/orders/check` を1件ずつ呼び、
`results` に1から始まる `index` と `ok`・理由・注意・解釈した命令を返します。
HTTP が成功しても、1件でも `ok: false` なら終了コードは 1 です。通信・権限の失敗時も置き換えません。
空配列は確認する命令がないので成功します。`orders` に空配列を送ると待ち命令がすべて消えます。

確認は **同じ現在の状態に対する個別確認** です。前の命令の効果を反映した予行演習ではありません。
同じマスへの二重建設、同じ資材や資金の取り合い、前の命令で新しく作る契約への承認などは保証しません。
行政力の合計、列の順序、更新までの状態の変化と実行時の議会の採決も別に確認します。
確認中にターンが進んだら、新しい状態で確認し直してください。
列は自動で分割・保存しません。API の呼び出し数は命令の数だけ増えるため、429 のときは
`Retry-After` の期間を待って読み直します。

JSON API からは同じ単体確認の後、`PUT /api/islands/<島>/orders` に `{"orders": [...]}` を送ります。
MCP では `defs(section="orders")` で定義を読み、`check_order` で各命令を確認してから `set_orders` で列全体を送ります。
新しく足す命令が打ち間違いに見えるとき（買う指値が相場の 2 倍以上・売る指値が半分以下・量が 1 ターンの生産と売買の量や
倉庫の在庫より多いなど）と、取り壊し・宣戦などの戻せない命令は、並べずに確かめの文 `confirm` を返します（API は 428、
MCP は `saved: false`）。読んでよければ、同じ列に `"confirm": true`（MCP は `confirm=true`）を付けて送り直します。
1 つだけ足す・消すときは、`POST /api/islands/<島>/orders/items`（`{kind, payload}`）と
`DELETE /api/islands/<島>/orders/items/<番号>`、MCP では `add_order` と `remove_order`（番号は `summary` の
`orders.pending` の `id`）が使えます。列を読み直して丸ごと送らなくてよいので、画面で同時に足した命令を消しません。
丸ごと送るときは、読んだ列の `version` を付けると、その後に列が変わっていれば 409 で断られます。
MCP の `summary` は、答えが大きい国では列の頭の 30 件だけを入れ、残りの数を `orders.pending_more` に書きます。
その国で `set_orders` を使う前には、`report`（`page=orders`）で列の全部を読んでください（頭だけを送ると、残りは消えます）。
最新の道具名と引数は `tools/list` を参照してください。

## よく使う命令

以下の JSON はそれぞれ **別のファイル** として保存し、`check 4 '@build.json'` のように確認できます。
命令の列にするときは、選んだオブジェクトを `[` と `]` で囲み、カンマで区切ります。
座標は0から始まります。番号・座標・額などの整数は `5` のように書きます（`5.0` も `5` と読みますが、`5.5` は断られます）。
ありえない大きさの数（10 の 15 乗より上など）は断られます。財の量・値段は、画面と同じ表示単位で指定し、内部の1000分の1単位や
表示倍率を掛け直しません。税率・割合は %、予算は年額（1ターンはその12分の1）です。

以下の量・単価の固定値は、命令の形を示すための少量の例です。国全体を賄う量や適正価格の目安ではありません。
国の大きさの倍が違う世界へ、予算・購入量・徴兵数・援助額などの固定値を流用しないでください。
今の国の予算・消費量・在庫・不足量から決めます。API に出た量はすでに表示単位なので、
国の大きさの倍や財の表示倍率（重さの財のおよそ25倍）をさらに掛けません。
一方、単価は国の大きさに合わせて倍にせず、今の市場価格や契約条件を読みます。
`check` の成功は、予算や購入量が十分という意味ではありません。

### 建設・撤去・作り方・送電線

農場の穀物の基本方式は `default`。候補のマスが平地で空いているか、建設の人手と資材があるかを確かめます。

```json
{"kind":"build","payload":{"facility":"farm","recipe":"default","x":14,"y":12}}
```

農場のマスにもう一度 `build` を出すと、次の段階（機械化 → 近代化）への工事になります。工事の間も農場は今の段階で動き、資材・人手・お金は新しく建てるときと同じです。機械化は働き手を約3分の1に減らして燃料を毎ターン使い、機械は傷みます（傷んだ分の畑は手作業に戻るので、国は傷んだ機械を買って直します）。近代化は肥料ありの機械化の上に化学品を2倍使います。人手が余っている国では機械化すると失業が増えるので、人手が足りないときに使います。農場の段階は国勢の `farm.grade`（0 手作業・1 機械化・2 近代化の平均）で見られます。ほかの国営の施設に同じマスへ `build` を出すと、規模を1つ上げる建て増しの工事になります。

```json
{"kind":"build","payload":{"facility":"farm","x":14,"y":12}}
```

牧場・漁港・林業場も、`GET /api/defs` のその施設の生産方式に `default_mechanized` があれば（世界の設定で入るときだけ）、同じ命令で段階が上がります。どれも機械化で働き手が 4 割になります。漁港は機械化だけで、魚が 1.2 倍になります。牧場の近代化は肉が 1.5 倍、林業場の近代化は働き手が 12% になり、燃料は機械化の 2 倍です（林業場の産出は変わりません）。段階の平均は `ranch.grade`・`fishing_port.grade`・`lumber_camp.grade` です。

撤去は首都などの保護された施設ではできません。

```json
{"kind":"demolish","payload":{"x":14,"y":12}}
```

国営の農場を綿に替える例です。民営施設の方式は企業が決めます。作物は蒔き直して育つまで待ちます。

```json
{"kind":"change_recipe","payload":{"x":14,"y":12,"recipe":"cotton"}}
```

国営の施設は、壊さずに休止できます（農林水産業・鉱業・工業の施設と、発電所・中央省庁・警察署・学校・大学）。休止の間は、作ることも原料や電気を買うこともやめ、見回りの人だけを残して、ほかの人はそのターンに離れます（解雇の決まりの段のとおりに手当を払います）。見回りの人の賃金と、設備の直しと保守の代金はかかり続けます（独立採算の施設の預金で足りない分は、国が国営施設の運転資金から出します）。残る人・離れる人・手当の見込みは、施設（`GET /api/islands/{id}/facilities/{番号}`）の `facility.pause` にあります。離れた人は再開してもすぐには戻らないので、並べるときに確かめの文が返ります（`confirm: true` を付けて送り直す）。

```json
{"kind":"pause_facility","payload":{"x":14,"y":12}}
```

再開は、同じ命令に `resume` を付けます（確かめはありません）。休止の前の操業目標に合わせて、そのターンから人を雇います。独立採算の施設の預金が、払い残しと次のターンの支払いに足りなければ、足りない分を国が出します。

```json
{"kind":"pause_facility","payload":{"x":14,"y":12,"resume":true}}
```

```json
{"kind":"build_power_line","payload":{"tiles":[[13,12],[14,12],[15,12]]}}
```

探鉱（MI-68）は、島にない鉱業資源（ウラン鉱石を除く）を 1 つ選び、それを掘る施設（鉱山・採石場・油井）の建つ地形の空いたマスに探鉱隊を置きます。探せる資源と置ける地形は、国の要約の `island.exploration.explorable` にあります。賃金と機械・燃料は公共事業費（予算の `construction`）から払い、全力で動いて `island.exploration.turns` ターンで終わります。島の地質に鉱床があれば資源に加わり、なければその資源はもう探せません。やめるときは探鉱隊のマスに `demolish` を出します（払ったお金は戻りません）。

```json
{"kind":"explore","payload":{"resource":"bauxite","x":20,"y":9}}
```

森の伐採は、何も建っていない森のマスを国の工事で平地にします（工期は全力で約半年。賃金と燃料・機械は公共事業費から）。伐り出した木材は国の倉庫に入ります。平地になった森は戻らず、林業場は建てられなくなり、近くの水力発電所に集まる水も減ります。戻せない命令なので、並べるときに確かめの文が返ります（`confirm: true` を付けて送り直す）。やめるときは伐採の現場のマスに `demolish` を出します（マスは森のまま）。

```json
{"kind":"clear_forest","payload":{"x":11,"y":7}}
```

浅瀬の埋め立ては、陸に上下左右で接した、何も建っていない浅瀬のマスを国の大工事で平地にします（工期は全力で 36 ターン。権威主義の国は 4 分の 3）。賃金と燃料・機械・建材は公共事業費から払い、費用は今の値段で島の 1 年の GDP ほどです。人手や物が足りない月は遅れます。港・漁港・造船所・軍港が海に出られなくなる埋め立ては断られます。自分の島のマスの情報（`GET /api/islands/{id}/tiles/{x},{y}`）の `reclaim` に、工期・人手・今の値段の費用と、埋め立てられないわけ（`reason`）があります。平地になった浅瀬は海に戻らず、埋め立てた土地は肥沃度が低い（塩気がある）ので畑には向きません。戻せない命令なので、並べるときに確かめの文が返ります（`confirm: true` を付けて送り直す）。やめるときは埋め立ての現場のマスに `demolish` を出します（払ったお金は戻らず、マスは浅瀬のまま）。

```json
{"kind":"reclaim","payload":{"x":5,"y":12}}
```

町（住宅地）は自動でできますが、国の命令で国の床（公営住宅）を足せます。町のマスか、町を置ける空いた平地を選び、足す床の数 `floors`（最低の広さで住める人数）か、床を届かせる段階 `level`（その段階の上限まで）のどちらか1つを書きます。国が予算の `housing`（住宅費）で資材を市場で買い、1ターンに床を少しずつ足します。通勤圏に空いた平地があっても、高層の段階まで育てられます（上下水道の条件は同じ）。住む人は、国の床の家賃を国庫に払います。

```json
{"kind":"build_housing","payload":{"x":14,"y":12,"floors":5000}}
```

```json
{"kind":"build_housing","payload":{"x":14,"y":12,"level":"high_rise"}}
```

### 税・予算・失業手当

書いた税だけを変更します。大きな変更には議会の採決があります。

```json
{"kind":"set_taxes","payload":{"income_tax":15,"corporate_tax":20,"consumption_tax":5}}
```

予算は固定額を写さず、今の年額から増減します。たとえば公共事業費・教育費・倉庫の買い入れを
それぞれ1割増やす場合は、次の手順です。

1. `summary 4` で国の状態と不足を読みます。要約には通常予算の一覧がないので、
   `get api/islands/4/orders` の `policy.budget` で現在の年額を読みます。
2. 変更する項目（`construction`・`education`・`warehouse`）ごとに、
   `policy.budget.<項目>.amount` × 1.1 を整数に切り上げ、`set_budget` の `payload` に入れます。
   変更しない項目は省きます。0 の予算は割合では増えないので、財政の目安・必要な購入費から年額を決めます。
3. 財政の予算の目安、月割りの枠、国庫、今後の支払いを確かめ、既存の命令も含めた列を `check` します。

現在予算を基準にするため、国の大きさの倍が20でも、すでにその国に合った桁から増減できます。
1割増やせば十分とは限りません。更新後の実際の支出・工事・不足を確かめて調整します。

```json
{"kind":"set_labor_policy","payload":{"unemployment_benefit":40}}
```

### 公定価格・公共料金・倉庫の売買

公定価格は計画経済だけです。`price: 0` で上書きを解除します。穀物1トンの値段を指定する例です。

```json
{"kind":"set_official_price","payload":{"good":"grain","price":100}}
```

計画経済では、家計が払う小売の値段も上書きできます（PL-60。`price: 0` で上書きを解除。卸の値段の `planning.retail.floor` より安くはできず、据え置く財の小売を上げるときは議会の採決が要ります。行政力 2）。

```json
{"kind":"set_retail_price","payload":{"good":"grain","price":110}}
```

電力1 MWh の料金の上限を指定する例です。`price: 0` で上限をなくします。

```json
{"kind":"set_price_cap","payload":{"good":"electricity","price":100}}
```

倉庫の穀物10トンを指値なしで売ります。国の工事などに先に使う分があるため、売りの成立量は更新後に確認します。契約で「市場に出す」にして届いた物は、売り切れるまで毎ターン島の今の値段で売りに出ています。傷まない物なら、`limit` を島の今の値段より安くすると（または省くと）、その分からもこの値段で売ります（`set_warehouse_standing` の `sell` と `reserve` の `release` も同じです）。

```json
{"kind":"warehouse_trade","payload":{"good":"grain","side":"sell","quantity":10}}
```

買う場合は指値と倉庫の買い入れ予算が必要です。

```json
{"kind":"warehouse_trade","payload":{"good":"grain","side":"buy","quantity":10,"limit":100}}
```

### 証券取引所（株式市場のある世界だけ）

株式市場の様子は `report` の `page=stocks` で読みます。`enabled` が偽の世界には株式市場がありません。命令を出せるかとそのわけは `policy.open`・`policy.license`・`policy.revoke`（許可の取り消し）にあります。

国営の証券取引所を開きます（中身なし。場所は首都に近い空いたオフィス街から自動で決まり、運転資金は国庫から出資します。島に 1 つまで、計画経済では開けません。国庫のいま使えるお金が運転資金に足りないときも開けません）。

```json
{"kind":"open_stock_exchange","payload":{}}
```

混合経済で、民間の証券取引所を許します（市場経済では要りません。`{"revoke": true}` で取り消します。もう許しているのにまた許す・許していないのに取り消す命令は断ります）。

```json
{"kind":"grant_exchange_license","payload":{}}
```

### 貿易・契約

島5から毎ターン穀物10トンを12ターン買い、届いた荷を国内の市場に出します。
通貨の番号は島番号です。`currency: 5` は相手の通貨建てで、外貨が必要です。
貿易の画面の `partners` で相手の行の `currencies` に出ている通貨（両国が入っている貿易圏の決済通貨）も、その番号で選べます。何も出ていなければ選べません。
中央銀行の手持ちと為替市場から用意する処理がありますが、決済時に足りない分は購入できません。
港・船・相手の供給と承諾も確認します。市場へ出すことは家計が無料で受け取ることではありません。

```json
{"kind":"propose_contract","payload":{"partner":5,"side":"buy","good":"grain","quantity":10,"price":100,"currency":5,"turns":12,"delivery":"market"}}
```

期間の代わりに `"indefinite": true` を書くと無期限の契約になります（`turns` は書きません）。
満期がなく、どちらかが `cancel_contract` を出してから `trade.contract_cancel_turns` ターン後に終わります。

相手の提案を買い手として受ける例です。契約番号は `get api/islands/4/trade` で確認します。
提案した命令と同時に、まだ存在しない契約番号を指定してはいけません。

```json
{"kind":"accept_contract","payload":{"contract":7,"delivery":"market"}}
```

結んだままの契約は、届いた物の行き先だけなら買い手が相手の承諾なしに替えられます（海の上の荷の行き先も替わります）。

```json
{"kind":"set_contract_delivery","payload":{"contract":7,"delivery":"warehouse"}}
```

量・値段・期間を変えたいときは、変更を申し込み、相手が申し込みの番号を名指しして受けると、受けたターンの次のターンから新しい条件になります。受けるまでは前の条件が続きます。変えたい項目だけ書きます（何も書かずに出すと自分の申し込みの取り下げ）。相手から届いた変更は、番号を名指しして受けるか断ります。断ると申し込みはすぐ消え、前の条件のまま続きます（返事をしなければ 12 ターンで消えます）。行き先の切り替え（`set_contract_delivery`）と変更の申し込みは、それぞれ行政力 1 を使います。受けるのと断るのは行政力を使いません。

```json
{"kind":"propose_contract_change","payload":{"contract":7,"quantity":12,"price":110}}
{"kind":"accept_contract_change","payload":{"change":3}}
{"kind":"refuse_contract_change","payload":{"change":4,"note":"今の値段のままでお願いします"}}
```

荷を運ぶ船と運賃は、契約ごとに、どちらの国が用意するかを `"carriage"` で選べます（`"buyer"` は買う国が用意し、値段に運賃は入りません。`"seller"` は売る国が用意し、値段は買う国の港まで届ける運賃込みです。書かなければ買う国）。用意する国の船に載りきらない荷は、ほかの国の空いた船、外国の船の順に載ります。書けるのは `propose_contract`・`propose_contract_change`・`open_tender` と、`propose_treaty` の契約の条項です。1 単位の運賃の目安は、`get api/islands/4/trade` の `partners` の `freight`（荷 1 トン分）に `goods` の `weight` を掛けた額です。売る国が運ぶ契約を申し込む例です。

```json
{"kind":"propose_contract","payload":{"partner":5,"side":"sell","good":"grain","quantity":10,"price":120,"currency":4,"turns":12,"carriage":"seller"}}
```

世界の設定 `trade.contract_carriage` を切に戻した世界では選べず、いつも買う国が用意します。選べる世界かどうかは、`get api/defs/orders` の命令の形に `carriage` があるかで分かります（ない世界で `"seller"` と書いた命令は断られます）。

契約で届いて市場に出す物は、同じ品の決まった買い（国の倉庫の決まった買い）と先に差し引かれます。受け取った量が買いの量より少なければ足りない分だけ買い、多ければ残りだけ市場に出します。内訳はターンログに「契約で受け取った X／決まった買いへ充てた Y／市場に出した Z」で残ります。

商社の貿易を始める入口の一つは、開放された貿易圏への加入です。番号は貿易の API で読みます。

```json
{"kind":"join_bloc","payload":{"bloc":2}}
```

### 条約

島5と不可侵・中央銀行の融通を約束する例です。戦争中の相手には使えません。
融通（スワップ）は外貨の貸し借りで、通貨の交換ではありません。返済と利払いが必要です。
相手の署名がそろってから効きます。議会のある国は提案・署名にも採決が必要です。

```json
{"kind":"propose_treaty","payload":{"partner":5,"title":"友好と決済の協力","clauses":[{"type":"non_aggression"},{"type":"swap"}]}}
```

```json
{"kind":"sign_treaty","payload":{"treaty":3}}
```

条約番号は `diplomacy` または `get api/islands/4/diplomacy` で読みます。

条約の契約も、`clauses` 内の `quantity` は表示単位、`price` は表示単位1つの値段です。
`currency` に書ける通貨は、二国間契約と同じです。
次は穀物10トンの例で、内部単位や表示倍率を掛け直しません。必要量は買う国の消費と不足から決めます。
`delivery: "market"` は届いた物を市場で売りに出す指定です。倉庫に備える通常の契約とは区別してください。

```json
{"kind":"propose_treaty","payload":{"partner":5,"clauses":[{"type":"contract","seller":5,"good":"grain","quantity":10,"price":100,"currency":5,"turns":12,"delivery":"market"}]}}
```

### 部隊の編成・移動

自国の兵舎の座標に歩兵を編成します。兵・装備・予算が必要です。

```json
{"kind":"form_unit","payload":{"army":"infantry","x":14,"y":12}}
```

`military` で番号と編成完了を確かめた後、部隊2の行き先を指定します。

```json
{"kind":"move_unit","payload":{"unit":2,"x":15,"y":12}}
```

部隊への命令は実行後も持ち主だけに見えます。移動は到着まで続き、燃料・地形・戦争や停戦の状態に左右されます。

### 軍の補給の目標

`military`（または `summary` の `military`）の `reserve`・`warehouse`・`formation`・`purchases` で、
今の目標・在庫・編成の不足・買い入れの結果を読みます。`set_defense.reserve` も表示単位のトンです。
次は各1トンという命令の形の例で、軍全体を養える量ではありません。実際には今の目標と消費に合わせて決めます。
3種類をまとめて指定し、変更しない財も今の目標を写します。0 はその目標による買い足しを止めます。
編成や移動などで必要な分の自動買い入れは別にあります。

```json
{"kind":"set_defense","payload":{"reserve":{"food":1,"ammunition":1,"fuel":1}}}
```

国防費の「装備の買い入れと編成」は、備蓄と部隊の装備で共通です。目標を大きくしても、
予算・国庫・売り手が足りなければ買えません。表示された量を25倍して指定しないでください。

## アカウントの切り替えと短い一覧

`hk.py --profile <名前>` は、その呼び出しだけ接続先・鍵のファイル・cookie・差分の記録を切り替えます。
設定はホームの `.hk-profiles.json`（`--profiles <絶対パス>` で変更）に置きます。
例の接続先はローカル開発用です。実際の LAN の接続先や保存ファイルはリポジトリへ写しません。

```json
{
  "player1": {"base":"http://127.0.0.1:8000"},
  "player2": {"base":"http://127.0.0.1:8000"}
}
```

指定を省いた保存先はホームの `.hk/<名前>/key.txt`・`cookies.txt`・`state.json` です。
既存のファイルを使う場合だけ `key_file`・`cookies`・`state` にパスを書きます。
相対パスは設定ファイルのある場所から解決します。`base` に資格情報は含めません。
名前は英数字・`_`・`-` だけです。設定へ鍵やログイン情報そのものを書ける項目はありません。
既存ファイルの移動・コピーは行いません。

```sh
python tools/playtest/hk.py profiles
python tools/playtest/hk.py --profile player1 key
python tools/playtest/hk.py --profile player1 me
python tools/playtest/hk.py --profile player1 facilities
python tools/playtest/hk.py --profile player1 facilities --status 電力不足
python tools/playtest/hk.py --profile player2 summary
python tools/playtest/hk.py --profile player2 check 5 @orders.json
```

プロファイル選択時は環境変数の `HK_KEY`・`HK_KEY_FILE`・`HK_COOKIES`・`HK_STATE` と
ログイン用の `HK_USER`・`HK_PASSWORD` を引き継ぎません。別の国の鍵と混ざるのを避けるためです。
選択していない呼び出しは従来の環境変数と保存先を使います。`--base` の明示指定はプロファイルより優先します。
MCP の stdio の引数にも `--profile player1 mcp` と書けます。

`facilities [島]` は施設番号・座標・表示名・状態・稼働率・従業者・損益・預金を1施設1行で出します。
`--status` は状態の表示名との完全一致です。`--json` はフィルター前の API の JSON を返します。
他国の施設の非公開情報を補いません。`map` の文字の地図も引き続き使えます。
標準出力・標準エラーは UTF-8 です。Windows の端末・読み取るプログラムも UTF-8 に合わせてください。

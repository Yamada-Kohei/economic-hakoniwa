# w254-power-1228: 停電（W-254）の残りのわけの直しを入れた形を、長い世界で数える記録（28 本）

置いた所: スレッド「台帳の次の作業を進める」、2026-12-28 JST。**合格線は無い**（数えるだけ）。集計は要りません。**生の zip を共有
フォルダに置いてもらえれば足ります**（読むのはこのスレッドがする）。

## なぜ回すか

- 前の記録（w364-rec8-1227・w364-fam-1227）では、直しを全部入れた形 `all` の停電は、16 組の見積もりで切の 0.563 倍（線は 0.5 倍以下）
  だった。残った 3,094 島×ターンのわけの大きい物は、石炭が発電所に届かない 1,187 と、発電所の技術者の席の空き 487。
- この 2 つを直した。長い世界で、見積もりが線に届くかを見る。

## 腕

| 腕 | 中身（どれも今は切の切り替え。書いていない物は切のまま） |
|---|---|
| `off` | 切 |
| `power` | w364-judge-1228 の `all`（`trade.steady_import`・`steady_keep_cut`・`steady_home_cover` 1.0・`trade.trader_expand`・`loans.trade_rollover`・`autoplan.power_cap_review`・`power.staffing.enabled`・`firms.entry_counts_imports`）に、`power.staffing.engineers`（技術者の空いた発電所へ、ほかの施設の技術者が移る）・`power.fuel_reserve_in_demand`（発電所の燃料の備えの買いを、商社と新しい工場に見せる）・`power.fuel_reserve_prepay`（2 か月目の燃料の代金を備えの買いに使える）を足した形 |

- 見た 8 組（plan 1〜4・open 1〜2・independent 1〜2）は `power` だけを回す。切は、同じ土台（main bae574952）の w364-judge-1228 の `off` を使う。
- none 3〜6・war 3〜4・small 5〜8 の 10 組は、`off` と `power` の両方を回す（判定に使う種は見ない）。

## この結果で決めること（結果を見る前に書く）

/mnt/project-files/w254/judge-1227/choice-rule.md の 7 節のとおり。形も線も選び直さない。変えてよいのは「W-254 の判定の回し（16 組）を
置くか、置かずに残りのわけを直すか」だけ。

## 中身

- `w254_power.py`（1 番目に回す物。腕を決めて w364_judge.py を呼ぶ）、`w364_judge.py`・`w364_dig.py`・`stockwhy.py`・`planwatch.py`・`foodwatch.py`（前の回しと同じ記録）、
  `fuelwatch.py`（発電所の備えの月数・買い足せなかったわけ・国の倉庫の燃料・技術者の席の空き）、`power.diff`（土台の main に当てる差分。コードと game.yaml だけ）
- 出る物は 1 本に 3 つ: `<名>.json`・`<名>.dig.json`・`<名>.why.json`
- 世界の広さはふだんのまま（HK_SCALE は決めない）。どの本も別々に走るので、順は問わない。500 ターンの本と 300 ターンの本がある

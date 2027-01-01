# next2-look-0103: 測りに合格した切り替えを、まとめて入にした時の下見（32 本、合否なし）

土台は main 1500e6394。相手は release-cand-0101 の 32 本（同じ場面と種。もう回してある）。

入にする物（どれも 1 つずつの長い測りには合格していて、見直しを待っている。一緒に入れた時の効き合いを見るための下見）:

- FM-108 `equipment.judge_as_repaired`（台帳 W-476）
- FM-99・FM-104・BK-60 `grade_expected_sales`・`grade_by_use`・`grade_price_drop` 0.3（W-390）
- FX-137 `plan_trader_expand`（W-482）
- MK-71 `ask_follows_stock`（W-477。PR #1072 の形。コードの差分も入る）
- MK-73 `input_adjust` 0.25 → 0.5（W-479。PR #1069）
- FM-112 `firms.group_project`（W-505。group-project-0101 の fm112.diff。コードの差分も入る）
- BK-62 `firms.state_funds_at_traded`（W-529。w529-state-funds-0101 の直し。コードの差分も入る）
- MI-75 `military.hold_on_sale`（W-489）
- MI-72 `automation.return_when_short`（share 0.1）と MI-74 `automation.pays_ask`（W-474。入にするかは、見直しで聞いて決める）

W-390・W-505・W-529 は、ほかの切り替えと一緒に長く回した事がまだ無い。ほかは pending6-look-0101 と pending11-look-0101 で一緒に回した。

## 読み方（回す前に決めた。1 月 1 日 10:25 JST。前の下見と同じ 8 つの所）

崩れ +60 件まで、飢え 1.1 倍まで、倒産と閉鎖 1.25 倍まで、計画経済でない国の停電 1.05 倍まで、失業率 20% 超 1.25 倍まで、実質 GDP（最後の
50 ターン）と人口 0.98 倍以上、物価の比の中央値 1.05 まで、計画経済の国の停電と魚の 1 年以上の売り切れ（増えていれば書く）。

1 つでも外れたら、1 つずつの測りの数（足し算）と比べ、効き合いで悪くなった所のわけを調べる。全部内でも、入にする事はこの下見では決めない。

合わせて数だけを見る物（線は無い）: 木材の値段が初めの 0.25 倍より低い島×ターン。release-cand-0101 で 2,182、pending6-look-0101 で 5,554、
pending11-look-0101 で 14,953 と増えている。

**集計は要らない。生の zip を共有フォルダに置いてもらえれば足りる。**

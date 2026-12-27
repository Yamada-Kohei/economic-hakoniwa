# w364-judge-1228: 商社の仕入れ（W-364）・国の倉庫の備え（W-420）・国の工事の買い値（W-403）・足りない食料の値段（W-362）を 1 回で判定する回し

スレッド「台帳の次の作業を進める」。形と決まりは、結果を見る前に書いた choice-rule.md（6 節は 2026-12-28 02:07 JST）のとおり。線は前の測りから動かしていない。

## 腕（6 つ × full 16 組 = 96 本）と線（23 本）

| 腕 | 中身（どれも今は切の切り替え。書いていない物は切のまま） | 判定 |
|---|---|---|
| `off` | 切 | 比べる元 |
| `all` | 商社が、売れている財の仕入れを続ける（`trade.steady_import`・`steady_keep_cut`・`steady_home_cover` 1.0）、商社の建て増し（`trade.trader_expand`）、仕入れの借りの借り換え（`loans.trade_rollover`）、発電所の直し 2 つ（`autoplan.power_cap_review`・`power.staffing.enabled`）、参入の見込みに輸入も数える（`firms.entry_counts_imports`） | W-364 の線 5 本 |
| `works` | 国の倉庫の備え（`market.works_keep_needed`）だけ | W-420 の線 4 本 |
| `slide` | 国の工事の買い値（`market.works_price_slide` 0.01）だけ | W-403 の線 5 本 |
| `food` | 足りない食料の値段（`market.food_ask_by_demand`）だけ | W-362 の線 6 本 |
| `every` | 上の 4 つをみな入 | 害がない事の線 3 本（崩れ +30、実質 GDP と人口 98%、物価の中央値 1.05） |

- 線は tally.json。電気の足りない島×ターン（W-254）は参考の欄に出すだけで、この回しでは判定しない（記録の回しの見積もりで切の 0.563 倍。線の半分に届かないので、残りのわけを先に直す）
- 形を選ぶ回しで見た 8 組（plan 1–4・open 1–2・independent 1–2）と、見ていない 8 組は、表を分けて出す
- 世界の広さはふだんのまま（HK_SCALE は決めない）。1 本は 500 ターンか 300 ターン

## 中身

- `w364_judge.py`（1 番目に回す物）、`w364_dig.py`・`stockwhy.py`・`planwatch.py`・`foodwatch.py`（記録）、`judge.diff`（土台の main に当てる差分。コードと game.yaml だけ）
- 出る物は 1 本に 3 つ: `<名>.json`・`<名>.dig.json`・`<名>.why.json`。集計は `tally.py`（manifest を読んで table.md と tally-result.json を書く）
- 土台の main で入のはずの切り替えが入でない時は、`w364_dig.py` の `EXPECTED` の確かめで、始まってすぐ止まる

## 置く前に確かめた事

- 切なら、3 つの世界の計算が土台と同じ
- 6 つの腕を小さな世界 8 本（12 島 × 40 ターンか 30 ターン）で通した。集計も、その出力を 16 組に見立てて通し、線 23 本と参考の欄が全部埋まった

# gdp-reread-plan-1203: plan 種 2 の実質 GDP が 3 割低い件の読み直し（切／入）

**次にまとめて回す長い測りに足す物です（これだけで枠を取らない）。**

W-325 の止まった工場の直し（`autoplan.stalled_inputs`・`stalled_power`、PR #713、既定は切）で、plan 種 2 の
1200 ターンの実質 GDP が切より約 3 割低かった（autoplan-restrain-1202・1202b・1202c、726 億 → 505・513・485 億）。
同じ測りの plan 種 1 の 1202b は 475 億 → 990 億と 2 倍に跳ねていて、1 島の跳ね（plan 種 17 の島 22 と同じ形）が
合計を動かした疑いがある。元の測りは島×ターンの記録を出していないので、取り直して
`tools/measure/real_gdp.py`（島ごとの中央値・同じ島どうしの比）で読み直す。

- 版 931c31f（main。#762 の公定価格の 30 年おきの改定が入っている。切・入とも同じ）
- 腕: off ＝ 4 つとも切、on ＝ 1202b の 2 回目の形（stalled_inputs・stalled_power が入、unsold_stop・power_room は切）
- 組: plan × 種 2・1 × 1200 ターン × 切／入（4 本）
- 出す物: `<run>.jsonl.gz`（simulate --series の島×ターンから t・island・gdp・cpi・population だけ。1 本 1MB ほど）
- 集計: `tally.py` が今までの合計と新しい数え方を並べた表を出す。合格線は無い（読み直しだけ）

# w203-dig-1219: W-203 の 4 回目の入で増えた件を 1 件ずつ見るための記録だけの回し

W-338・W-339（管財人の運転資金の直し、PR #888・#890）のスレッドから。W-203（C13、海外の商人の為替連動
`foreign_merchant.fx_linked`）の 4 回目（`w203-merchant-fx-4-1219`）で落ちた 3 線（安全線①銀行・④品切れと小売・
⑤為替）を、2026-12-19 の会議（掲示板 #9162〜#9166）で決めた調べ方で 1 件ずつ分けるための記録を取る。
合否の線はない（集計の台本もない）。

## 回す物

- 版・差分・台本・引数は 4 回目と同じ（`8842e77a` ＋ `receiver-limits-w339-8842e77a.diff`、`w203_probe.py` は
  4 回目の写し、組ごとの引数も 4 回目のまま。違いは `--name` と、記録の種類を決める `--dig-key`・
  `--dig-island-all`・`--banks` だけ）。
- `w203_dig.py` が `w203_probe.py` をそのまま回し、記録だけを書き足す。`bank_dig.py` は 12-17 の銀行の追跡
  （`w203-bank-dig-1217`）の写しで、銀行の記録の部品として読むだけ。
- none の 2 組（種 1・2）は、4 回目で切と入の digest が同じだった（W-203 が効かない）ので回さない。全部で 20 本。

## 結果が変わっていないかの確かめ

各 run の `<name>.json` の `digest` が下の 4 回目の組と同じなら、記録のための差で結果は変わっていない。
手元の短い回し（independent 種 1 の入 40 ターン `--banks --dig-island-all` つき、plan 種 17 の切 30 ターン
`--island-monthly --dig-island-all` つき）では、記録ありと無しで digest も `.w203.json` も同じだった。

| run | 4 回目の仕事 | 期待する digest |
|---|---|---|
| dig-off-long-plan-s17 | 8109 | 09894672f62c0f3435611137e9f2a88cae7ddbc86fd02972dbe74fe4a6f63e35 |
| dig-on-long-plan-s17 | 8110 | 6760e96843702dcb81a864034cb5d3c02a5479b2d5d8cf752c377975395ed7bd |
| dig-off-long-plan-s18 | 8111 | 2eacaa40ef54665a35b0ab4defa98debfa5dde55279a5a67c458bdd3c92a0632 |
| dig-on-long-plan-s18 | 8112 | 072a05228979210cb885fdd35079da9034736b3be6223a1e4582e4529ac00ffe |
| dig-off-long-plan-s19 | 8113 | ef3b6a3560c360f4602268519d198c14fcfbc16a52fa450196879f0555e1f20e |
| dig-on-long-plan-s19 | 8114 | bce4dda453209c00b60abe5b496899fe83e62fd1c034fdb56120472595ccb09b |
| dig-off-full-plan-s1 | 8115 | 4aeb74f5b03c86b4ead94021d0c85bb76574d3a0b3d1f8b9504b90baad8859f7 |
| dig-on-full-plan-s1 | 8116 | 8e0c4e9bcd9d3deae7ca7e3c727fd8ba76e0f798be4aaa6c96e013214778cb9e |
| dig-off-full-plan-s2 | 8117 | 41658be2e7356a90e98d0205f8c3cb4f295a0cf557712c58539cdf6041ec18e4 |
| dig-on-full-plan-s2 | 8118 | 5d1b876b8e72289ecc43a0b71529744e5ce2aae2a8a47c02097578a8e0b23d9a |
| dig-off-full-plan-s3 | 8119 | 70d1dc1da97b4176c2ce4024486f541e2537dccb155f6463cb366bdd4dfab98b |
| dig-on-full-plan-s3 | 8120 | 9fb4f0bc508755c71b692f9c269949dcc4fb1ce32c4737dc4428b6caba0610ca |
| dig-off-full-independent-s1 | 8121 | b9c833bf571111ef16484c8c42e4d717a0a3eacece2e1e042015a1767d6e0e9c |
| dig-on-full-independent-s1 | 8122 | 26d4b7ab3644870590b2b860f9542c72aa7d848243ffaabeb5354c1fa072dfd4 |
| dig-off-full-independent-s2 | 8123 | a73936b818e695f037c91207b37a8cbfc5fae64deca99a29d1c7d140b4654cbe |
| dig-on-full-independent-s2 | 8124 | 84935fe5e4ab5c0f71d6ad83954ac558494bfd2e3fe9bebe5fcf338936b9dc04 |
| dig-off-full-open-s1 | 8125 | de17515a813e9960a1d3fc7349c48c3587bbc60a7bd2164a8932ae2265192b1e |
| dig-on-full-open-s1 | 8126 | 235c253027fb1210667e2e7c8514df987297f37642601eb4d9b71aae42452474 |
| dig-off-full-small-s1 | 8131 | 4f0eb2725507eaeb67be77f5fe8d66e4e41225ffa92d1f1890d4a1eb2844f9f6 |
| dig-on-full-small-s1 | 8132 | 61d9b00b2fc3489a6f32b2b297cdd6ede6578bfb3c0aca78c41af4d9a9a16f03 |

## 出す物（summary。共有フォルダへ写してください）

- `<name>.json`: 4 回目と同じ出力（digest の確かめ用）。
- `<name>.dig-fac.json`: 店（小売りの財を作る施設）・民営の企業の施設・差し押さえになった施設のうち、一度でも
  動いている以外の様子（差し押さえ・閉鎖・なくなった）になった施設の移り変わり（ターン・様子・持ち主の企業）と、
  倒産・取り壊しのログの行。④の小売の倒産を店ごとに突き合わせ、firm_cascade の発端の企業を見る。
- `<name>.dig-target.json`: 4 回目で入だけ・切だけ品切れになった島（`dig-targets.json`、10 組で 113 島）の、
  月ごとの島の数え（物価・連鎖為替指数・外貨と貿易）と品ごとの市場・生産・作り手の様子、輸入を断られた試み。
- `<name>.dig-island.json`（long-plan 種 17 の 2 本だけ）: 全部の島の月ごとの外貨と貿易の数え（⑤）。
- `<name>.bankdig-summary.json`・`<name>.bankdig.jsonl`（independent の 4 本だけ）: 銀行ごとの記録（①）。
- `<name>.w203.json` は 4 回目と同じなので large（計算機の手元）に置く。

## かかる時間

4 回目と同じくらい（long の 1 本が 2 時間 20 分ほど、全体でおよそ 2 時間半）。記録の分で少し延びるかもしれない。

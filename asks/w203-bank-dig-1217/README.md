# w203-bank-dig-1217: W-203 の 3b で落ちた安全線①（銀行）の追跡

W-338（管財人の運転資金の歯止め、PR #888）のスレッドから。W-203 の 3b（`w203-merchant-fx-3b-1217`）で
落ちた安全線①（銀行の自己資本割れ 2 → 3 か月、不足額 0.059 → 0.379 億）が、自然な動きか不具合かを
1 件ずつ確かめるための記録だけの回し。合否の線はない（集計の台本もない）。

## 回す物

版・差分・台本は 3b と同じ（8842e77a ＋ `receiver-limits-v2-8842e77a.diff`、`w203_probe.py` は 3b の写し）。
`bank_dig.py` が `w203_probe.py` をそのまま回し、記録だけを書き足す。`--limits on|off` で
`firms.receiver_limits.enabled` を決める（3b は両方の側で on）。

| run | 側 | 種 | 歯止め | 同じ結果になるはずの組 | 期待する digest |
|---|---|---|---|---|---|
| bankdig-on-s2-limits | 入 | independent 2 | on | 3b の仕事 8090 | 4bac0a1bc9a2373c8a7a9a5ff98f5247451435d74c0efa75e3ad1d07c7dd2aaa |
| bankdig-on-s2-nolimits | 入 | independent 2 | off | 2 回目の仕事 8042 | 60fac838b6f825ab9e95c51c5984ffeb78cae8de76356e8de76ba47717448ccd |
| bankdig-off-s2-limits | 切 | independent 2 | on | 3b の仕事 8089 | 3c41c88ec5593d218fa2ef3316a986694cc4340af69aacdb8a995796c1a0d3f3 |
| bankdig-on-s1-limits | 入 | independent 1 | on | 3b の仕事 8088 | 61418735ae3431ecb56bfeb691369b3e903cb10f132f93031d08f23b0ef2ebcf |
| bankdig-off-s1-limits | 切 | independent 1 | on | 3b の仕事 8087 | b1738fa3f4cd50188a37548ccdd64153f6eb392149173341bb73085708a44985 |

各 run の `<name>.json` の `digest` が右の値と同じなら、記録のための差で結果が変わっていない。
2 本目（歯止め off）が 2 回目の 8042 と同じなら、差分を当てても切のときは前と同じ動きだという確かめにもなる。
3b の 1 本は 300 ターンでおよそ 27 分だった。

## 出す物（どれも小さい。共有フォルダへ写してください）

- `<name>.bankdig-summary.json`: 自己資本がマイナスになった銀行（島・銀行・ターン・額）、破綻した銀行、
  その前 36 ターンの貸し倒れを呼んだ場所・用途ごとに足した物
- `<name>.bankdig.jsonl`: 全部の島の銀行ごとの毎ターン末の自己資本（`nw`）、割れた島の前 36・後 12 ターンの
  貸借の内訳と損益の項目（`detail`）、全部の島の貸し倒れ（`write_off`）
- `<name>.json`・`<name>.w203.json`: 3b と同じ出力

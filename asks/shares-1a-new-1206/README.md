# 株数と株主の名簿（株式市場の段 1 の 1a）で結果が 1 字も変わらないかの確かめ（新版 = 名簿を足した枝 0f145a5、PR #835）

PR #835 は、民営の企業の持ち分を株数で持つ土台（株主の名簿）だけを入れ、動きは変えない。旧版（main）と
新版（名簿を足した枝）で同じ台本を回し、1 本ごとの指紋のファイル（`<名前>.fp.json`）を比べる。包みは
`shares-1a-old-1206`（旧版）と `shares-1a-new-1206`（新版）の 2 つで、run の名前は頭の old / new だけが違う。

- 8 本ずつ、どれも 300 ターン: plan 種 1・2、none 種 1、small 種 1、independent 種 1、open 種 1、war 種 1、
  共同出資（firms.pool_equity）を入にした plan 種 3（`--pool`）
- 新版は企業の記録に名簿の欄（shares・issued・listed）が増えるので、その欄だけ外してから指紋を取る

## 合格の線（結果を見る前に固定）

1. 8 本とも、旧版と新版で world・stats・markets・trades・result・series・series_lines・simulate_exit がみな同じ
   （株主が資本家階級 1 人の世界で、名簿の欄のほか 1 字も変わらない）
2. 新版の 8 本とも、register の other_holders が 0（株主が資本家階級だけ。比べの前提）、broken が 0
   （出した株 = 名簿の株数の和）、with_register が private_firms と同じ（民営の企業はみな名簿を持つ）

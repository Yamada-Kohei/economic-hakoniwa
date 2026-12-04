# npc-power-1205: NPC ユーザーの電気と燃料の見通しの係

版 8465b77（枝 claude/project-thread-ppbd9l、hakoniwa_core/npc/power.py と性格 steam）。
standard はどの島も標準の計画（今の測りと同じ）、steam はどの島も NPC ユーザーの性格 steam
（電気の係 → 標準の計画）。台本は作業ツリーの tools/npc/power_trial.py（run.py が呼ぶだけ）。

組: small（4 島）種 1〜8 を 480 ターン（40 年）、plan（50 島）種 1・2 を 300 ターン。どちらの側も同じ種。

## 合格線（結果を見る前に決めた。tally.json と同じ文）
1. 石炭を持たない島（建国のとき）の、後半の年（small は 21〜40 年目、plan は 13〜25 年目）の停電の割合の平均（全組）が、steam で standard 以下
2. 全島の、全部の年の停電の割合の平均（全組）が、steam で standard の 1.05 倍以内
3. 同じ組・同じ島どうしの実質 GDP（GDP÷物価、最後の 10 年の平均）の steam÷standard の中央値と、組ごとの最後の年の人口の steam÷standard の中央値が、どちらも 0.98 以上
4. 関門の外れの数の合計（全組）が、steam で standard の 1.1 倍以内（差 5 以内なら可）

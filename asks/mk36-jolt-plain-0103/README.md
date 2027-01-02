# mk36-jolt-plain-0103: 「ほかの国の食べ物の足りない割合が増えた」のは本物かの確かめ（ふだんの世界 32 本）

置いた所: スレッド「食べ物の品不足が続く不具合を直す」、2027-01-03 02:43 JST。
わけ・版・線・結果の扱いは、同じ日の mk36-jolt-0103 の README.md に、両方の分をまとめて書いた（線は置く前に決めた）。ここで読むのは線 B と、ほかの害の線。

- **ふだんの世界 8 組 × 2 腕（off・all）× 揺らし 2 回 = 32 本**: mk36j-<腕>-open-s<721〜726>-j<1・2>・mk36j-<腕>-plan-s<721・722>-j<1・2>（500 ターン。1 本 60〜90 分）
- 版: main 1500e6394 に mk36.diff を当てた物。台本は mk36_jolt.py（同じ物）
- 出力: <名前>.w55.json と <名前>.json（simulate --gate --out）。大きい物なし
- 読む台本: mk36-jolt-0103 の judge_jolt.py（`python3 -I judge_jolt.py plain <by-run> --first <w55-flight-0101 の by-run> <mk36-print-0101 の by-run>`）

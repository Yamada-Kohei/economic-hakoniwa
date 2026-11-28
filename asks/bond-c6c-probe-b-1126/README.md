# c6c の種 3〜5 の足し（G3 の締めの表の判定足し）

`bond-c6c-probe4-1125` と同じ版・同じ台本で、種だけを変えた写し。independent の種 3・4・5 を
500 ターン回す。G3 の締めの表（#6454）で、G3 切の基準 c6c の種 3〜5 の記録が無く、種 3・4 で
出た「1 続きに 2 回の組み替え」（条件 2）と比べる元が無かった分を足すためのもの。

- 版: `cfcb8f10332ef7f8b698bab0fd1c1722972760c2`（元の包みと同じ）
- 切り替え: patch `bonds-ca-on.diff`（元の包みと同じ）。引数は `--pricing --crisis --exchange`
- run: `c6c-ind-s3`・`c6c-ind-s4`・`c6c-ind-s5`。summary には gate と quick-check も
  run ごとの名前で入れる（probe4 と同じ形）
- 集計は元の包みの台本（`bond_c_probe.py --report`）でそのまま読める

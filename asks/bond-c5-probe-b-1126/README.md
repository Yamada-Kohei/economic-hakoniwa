# c5 の種 3〜5 の足し（G3 の締めの表の判定足し）

`bond-c5-ca-1125` と同じ版・同じ台本で、種だけを変えた写し。independent の種 3・4・5 を
500 ターン回す。G3 の締めの表（#6454）で、比べ元 c5 の種 3〜5 の記録が無く条件 1 の判定が
できなかった分を足すためのもの。

- 版: `90d8f95bc2efe9ad5a9c1b0d3f9c49bb535efc9c`（元の包みと同じ）
- 切り替え: patch `bonds-ca-on.diff`（元の包みと同じ）。引数は `--pricing --crisis`
- run: `c5-ind-s3`・`c5-ind-s4`・`c5-ind-s5`
- 集計は元の包みの台本（`bond_c_probe.py --report`）でそのまま読める

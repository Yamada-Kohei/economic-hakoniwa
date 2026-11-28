# c6b の種 3〜5 の足し（G3 の締めの表の判定足し）

`bond-c6b-g2-1125` と同じ版・同じ台本で、種だけを変えた写し。independent の種 3・4・5 を
500 ターン回す。G3 の締めの表（#6454）で、比べ元 c6b の種 3〜5 の記録が無く条件 4 の判定が
できなかった分を足すためのもの。

- 版: `07177d00e603a1a09665098cc5baaea6bc4e2f54`（元の包みと同じ）
- 切り替え: patch `bonds-ca-on.diff`（元の包みと同じ）。引数は `--pricing --crisis --exchange`
- run: `c6b-ind-s3`・`c6b-ind-s4`・`c6b-ind-s5`
- 集計は元の包みの台本（`bond_c_probe.py --report`）でそのまま読める

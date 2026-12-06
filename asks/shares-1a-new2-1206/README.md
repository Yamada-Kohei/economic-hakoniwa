# shares-1a-new2-1206

株数と株主の名簿（株式市場の段 1 の 1a、PR #835）の 2 回目の比べ。1 回目（shares-1a-old-1206・shares-1a-new-1206、
8 組とも合格）の後に、コードの見直しで見つかった「株主が複数のときの穴」を塞いだので、株主が資本家階級 1 人の
世界で結果が 1 字も変わらないことをもう 1 度確かめる。旧版は今の main（89de0b0）、新版は直した枝（8f99cad）。
plan s1・none s1・war s1・open s1 の 4 本ずつ、300 ターン。

## 合格の線（測る前に決めた）

1. 4 組（old2-<名前> と new2-<名前>）とも、`.fp.json` の world・stats・markets・trades・result・series・
   series_lines・simulate_exit が同じ（series は改行を LF にそろえた指紋）。
2. 新版の 4 本とも register の other_holders が 0・broken が 0・with_register が private_firms と同じ。

1 つでも違えば不合格で、PR の直しに戻す。自動の集計はなく、頼んだスレッドが見比べる。

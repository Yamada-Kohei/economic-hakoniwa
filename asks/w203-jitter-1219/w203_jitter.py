"""W-203 の 4 回目で増えた件の「揺らしの回し」（w203-jitter-1219）。

2026-12-19 の会議の結論（掲示板 #9189）の 1: 切の側（W-203 は切）の値段の動きやすさ `market.price_speed`
だけを 0.199・0.201・0.202 にして、4 回目と同じ版・差分・引数で回す（game.yaml の値は 0.2）。意味のない
小さな設定の違いで 2 つの走りの道筋が分かれた時に、銀行の不足額・小売の倒産・firm_cascade・品切れの崩れ・
外貨の持ち高がどれだけ動くかを、W-203 の切と入の差と並べるための回し。

w203_dig.py（12-19 の記録だけの回し w203-dig-1219 の台本の写し）をそのまま回し、読み込んだゲームの設定の
market.price_speed だけを書き換える。それ以外の記録・出力は w203_dig.py・w203_probe.py と同じ。

使い方（作業ツリーの直下で）:
    python w203_jitter.py --price-speed 0.201 --dig-key full-independent-s1 [--dig-island-all] [--banks] \\
        --arm off --scenario independent --seed 1 --turns 300 --name NAME [--island-monthly]
"""

from __future__ import annotations

import sys
from pathlib import Path

# 受付は台本を runpy.run_path で回すので、隣の w203_dig.py・w203_probe.py・bank_dig.py を読めるように足す
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import w203_dig as dig  # noqa: E402

from hakoniwa_core import simulate  # noqa: E402

ALLOWED = (0.199, 0.201, 0.202)  # 会議で決めた 3 通り（0.200 は 4 回目と w203-dig-1219 の切を使う）


def _pop_speed(argv: list[str]) -> tuple[list[str], float]:
    if "--price-speed" not in argv:
        raise SystemExit("--price-speed が要る（0.199・0.201・0.202 のどれか）")
    i = argv.index("--price-speed")
    value = float(argv[i + 1])
    if value not in ALLOWED:
        raise SystemExit(f"--price-speed は 0.199・0.201・0.202 のどれか（{value} は決めていない）")
    return argv[:i] + argv[i + 2 :], value


def main(argv: list[str]) -> int:
    argv, speed = _pop_speed(list(argv))
    if argv[argv.index("--arm") + 1] != "off":
        raise SystemExit("揺らしの回しは切（--arm off）だけ")
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        before = game.config.raw["market"]["price_speed"]
        game.config.raw["market"]["price_speed"] = speed
        print(f"w203_jitter: market.price_speed {before} -> {speed}", flush=True)
        return game

    simulate.load_game = load_game
    try:
        code = dig.main(argv)
    finally:
        simulate.load_game = original
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

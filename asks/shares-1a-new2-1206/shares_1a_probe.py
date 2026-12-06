"""株数と株主の名簿（株式市場の段 1 の 1a、PR #835）で、結果が 1 字も変わらないかの確かめの台本。

同じ台本を旧版（main）と新版（名簿を足した枝）で回し、1 本ごとに小さな指紋のファイルを残す。
新版は企業の記録に名簿の欄（shares・issued・listed）が増えるので、その欄だけ外してから指紋を取る。
旧版と新版で次がみな同じなら「1 字も変わらない」:

- world: 最後の世界の状態（名簿の欄を外した物）の指紋
- stats・markets・trades: 最後のターンの統計・市場・約定の指紋
- result: 結果のまとめの JSON（世界の指紋・計算の中身の指紋・秒数の欄を外した物）の指紋
- series: 島×ターンの時系列（全ターンの統計）のファイルの指紋と行数

新版では、名簿の様子（民営の企業の数、名簿のある数、株主が資本家階級だけでない企業の数、出した株と
名簿の株数の和が違う企業の数）も残す。

使い方:
    python shares_1a_probe.py --scenario plan --seed 1 --turns 300 --name old-plan-s1
    python shares_1a_probe.py --scenario plan --seed 3 --turns 300 --name old-pool-s3 --pool
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time

from hakoniwa_core import simulate

REGISTER_KEYS = ("shares", "issued", "listed")
RESULT_SKIP = ("digest", "code_fingerprint", "seconds")
POOL_OFF = "pool_equity: {enabled: false, share: 0.5}"
POOL_ON = "pool_equity: {enabled: true, share: 0.5}"


def sha(data) -> str:
    text = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def file_sha(path: str) -> tuple[str, int]:
    digest = hashlib.sha256()
    lines = 0
    with open(path, "rb") as fh:
        for line in fh:
            # 改行は LF にそろえる（旧と新が別の OS で回っても同じ指紋になるように）
            digest.update(line.replace(b"\r\n", b"\n"))
            lines += 1
    return digest.hexdigest(), lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--turns", type=int, required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--pool", action="store_true", help="共同出資 firms.pool_equity を入にして回す")
    args = parser.parse_args(argv)

    started = time.time()
    raw = f"raw-{args.name}"
    os.makedirs(raw, exist_ok=True)
    snap, out, series = (f"{raw}/{args.name}.{ext}" for ext in ("snap.json", "json", "jsonl"))
    command = ["--scenario", args.scenario, "--seed", str(args.seed), "--turns", str(args.turns)]
    command += ["--save", snap, "--out", out, "--series", series]
    if args.pool:
        with open("game.yaml", encoding="utf-8") as fh:
            text = fh.read()
        if text.count(POOL_OFF) != 1:
            raise SystemExit("game.yaml に共同出資の切り替えの行が見つからない")
        config = f"game-pool-{args.name}.yaml"
        with open(config, "w", encoding="utf-8") as fh:
            fh.write(text.replace(POOL_OFF, POOL_ON))
        command += ["--config", config]
    code = simulate.main(command)

    with open(snap, encoding="utf-8") as fh:
        data = json.load(fh)
    private = with_register = others = broken = total = 0
    for island in data["world"]["islands"]:
        for rec in island["economy"].get("firms", {}).values():
            table = rec.get("shares") or {}
            if rec.get("owner") == "private":
                private += 1
                if table:
                    with_register += 1
                    total += sum(table.values())
                    others += set(table) != {"hh:owners"}
                    broken += sum(table.values()) != rec.get("issued")
            for key in REGISTER_KEYS:
                rec.pop(key, None)
    with open(out, encoding="utf-8") as fh:
        result = json.load(fh)
    for key in RESULT_SKIP:
        result.pop(key, None)
    series_sha, series_lines = file_sha(series)
    found = {
        "scenario": args.scenario,
        "seed": args.seed,
        "turns": args.turns,
        "pool": args.pool,
        "simulate_exit": code,
        "world": sha(data["world"]),
        "stats": sha(data["stats"]),
        "markets": sha(data["markets"]),
        "trades": sha(data.get("trades")),
        "result": sha(result),
        "series": series_sha,
        "series_lines": series_lines,
        "register": {
            "private_firms": private,
            "with_register": with_register,
            "shares_total": total,
            "other_holders": int(others),
            "broken": int(broken),
        },
        "seconds": round(time.time() - started),
    }
    with open(f"{args.name}.fp.json", "w", encoding="utf-8") as fh:
        json.dump(found, fh, ensure_ascii=False, indent=1)
    print(json.dumps(found, ensure_ascii=False))
    return 0  # 受付には必ず 0 を返す（simulate の戻り値は simulate_exit に残す）


if __name__ == "__main__":
    raise SystemExit(main())

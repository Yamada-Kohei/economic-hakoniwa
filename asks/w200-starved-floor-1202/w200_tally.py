"""W-200 直し 1 の測りの集計（受付の自動集計の台本）。

python3 w200_tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path

PATTERN = re.compile(r"^w200-(?P<arm>off|on)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
FOODS = ("grain", "fish", "food", "meat")


def _load(base: Path, manifest: dict) -> dict[tuple[str, int, str], dict]:
    """manifest["runs"]（run 名 → 情報。artifacts は 成果物 → 作業フォルダからの相対パス）。"""
    out = {}
    runs = manifest.get("runs", {})
    items = runs.items() if isinstance(runs, dict) else ((r.get("name"), r) for r in runs)
    for name, info in items:
        m = PATTERN.match(name or "")
        if not m:
            continue
        artifacts = info.get("artifacts", {})
        paths = artifacts.values() if isinstance(artifacts, dict) else artifacts
        found = [base / p for p in paths if str(p).endswith(".w200.json")]
        if not found:
            guess = base / "artifacts" / name / f"{name}.w200.json"
            found = [guess] if guess.exists() else []
        if found:
            data = json.loads(found[0].read_text("utf-8"))
            out[(m["scenario"], int(m["seed"]), m["arm"])] = data
    return out


def _sum(d: dict, cls: str, key: str, goods=FOODS) -> int:
    per = d["classes"].get(cls, {})
    return sum(per.get(g, {}).get(key, 0) for g in goods)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    manifest_path = Path(args.manifest)
    manifest = json.loads(manifest_path.read_text("utf-8"))
    base = Path(manifest.get("work_dir") or manifest_path.parent)
    data = _load(base, manifest)
    pairs = sorted({(s, seed) for s, seed, _ in data if (s, seed, "off") in data and (s, seed, "on") in data})
    rows = [
        "| 組 | 長い品切れ 切→入（市場・混合、島×財×ターン） | うち肉 | 外した場面 切/入 | 品切れの島に建った作り手 切→入 | 値段÷参入の値段の中央値（肉） 切→入 | 崩れ 切→入 | 物価の上がり 切→入 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    tot = {"long": [0, 0], "meat": [0, 0], "makers": [0, 0], "collapse": [0, 0]}
    infl: dict[str, dict[str, list[float]]] = {}
    for s, seed in pairs:
        off, on = data[(s, seed, "off")], data[(s, seed, "on")]
        long_ = [_sum(x, "market", "long") for x in (off, on)]
        meat = [_sum(x, "market", "long", ("meat",)) for x in (off, on)]
        trig = [_sum(x, "market", "trigger") for x in (off, on)]
        makers = [_sum(x, "market", "new_makers_in_stockout") for x in (off, on)]
        col = [sum(x["collapse"].values()) for x in (off, on)]
        med = [x["classes"].get("market", {}).get("meat", {}).get("ratio_median") for x in (off, on)]
        inf = [x.get("inflation_mean") for x in (off, on)]
        for k, v in (("long", long_), ("meat", meat), ("makers", makers), ("collapse", col)):
            tot[k][0] += v[0]
            tot[k][1] += v[1]
        for arm, value in zip(("off", "on"), inf, strict=True):
            if value is not None:
                infl.setdefault(s, {}).setdefault(arm, []).append(value)

        def f(v):
            return "-" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))

        rows.append(
            f"| {s} 種{seed} | {long_[0]}→{long_[1]} | {meat[0]}→{meat[1]} | {trig[0]}/{trig[1]} | "
            f"{makers[0]}→{makers[1]} | {f(med[0])}→{f(med[1])} | {col[0]}→{col[1]} | "
            f"{f(inf[0])}→{f(inf[1])} |"
        )
    rows.append(
        f"| 合計 | {tot['long'][0]}→{tot['long'][1]} | {tot['meat'][0]}→{tot['meat'][1]} | | "
        f"{tot['makers'][0]}→{tot['makers'][1]} | | {tot['collapse'][0]}→{tot['collapse'][1]} | |"
    )
    spreads = [max(v["off"]) - min(v["off"]) for v in infl.values() if len(v.get("off", [])) >= 2]
    band = statistics.mean(spreads) if spreads else None
    offs = [x for v in infl.values() for x in v.get("off", [])]
    ons = [x for v in infl.values() for x in v.get("on", [])]
    gap = statistics.mean(ons) - statistics.mean(offs) if offs and ons else None
    lines = []
    if not pairs:
        lines = [{"id": i, "verdict": "hold", "note": "組がそろわない"} for i in
                 ("long-stockout", "makers", "collapse", "inflation")]
    else:
        lines.append({"id": "long-stockout", "verdict": "pass" if tot["long"][1] < tot["long"][0] else "fail",
                      "note": f"{tot['long'][0]}→{tot['long'][1]}（肉 {tot['meat'][0]}→{tot['meat'][1]}）"})
        lines.append({"id": "makers", "verdict": "pass" if tot["makers"][1] >= tot["makers"][0] else "fail",
                      "note": f"{tot['makers'][0]}→{tot['makers'][1]}"})
        lines.append({"id": "collapse", "verdict": "pass" if tot["collapse"][1] - tot["collapse"][0] <= 30 else "fail",
                      "note": f"{tot['collapse'][0]}→{tot['collapse'][1]}"})
        if gap is None or band is None:
            lines.append({"id": "inflation", "verdict": "hold", "note": "物価の値がない"})
        else:
            lines.append({"id": "inflation", "verdict": "pass" if abs(gap) <= band else "fail",
                          "note": f"差 {gap:+.4f}、種のゆらぎ {band:.4f}"})
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    text = "\n".join(rows) + "\n\n外した場面 = 品切れの間に、輸入が引き合う値段が今の値段より安く、前のターンに島の商社が輸入の注文を出せなかった島×ターン（切では数えるだけ、入で輸入の値段の上げ止めを外す）。\n"
    (out / "table.md").write_text(text, "utf-8")
    (out / "tally-result.json").write_text(json.dumps({"lines": lines}, ensure_ascii=False, indent=1), "utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

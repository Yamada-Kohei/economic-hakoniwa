"""npc-replies-1205b の集計: NPC ユーザーの性格 steam（返事の係あり）を standard（標準の計画だけ）と並べ、
合格線（tally.json・README と同じ文）を判定する。実質 GDP は合計で見ず、同じ種・同じ島どうしの比の中央値で
見る（物価指数の跳ねた島 1 つで合計が壊れるため。w329-cap-1204 と同じ見方）。"""

import argparse
import json
import os
import re
import statistics

NAME = re.compile(r"^nr-(?P<arm>standard|steam)-s(?P<seed>[0-9]+)$")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    man = json.load(open(a.manifest, encoding="utf-8"))
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    runs = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        for p in info.get("artifacts", {}).values():
            if p.endswith(".json"):
                with open(os.path.join(base, p), encoding="utf-8") as fh:
                    d = json.load(fh)
                if "error" not in d:
                    runs[(m["arm"], int(m["seed"]))] = d
    seeds = sorted(s for arm, s in runs if arm == "steam" and ("standard", s) in runs)

    def last5(d):
        out = {}
        for y in d["years"][-5:]:
            for k, v in y["islands"].items():
                out.setdefault(k, []).append(v["real_gdp"])
        return {k: statistics.fmean(v) for k, v in out.items()}

    ratios, food_drop, unanswered, failed, rows = [], [], 0, 0, []
    for s in seeds:
        o, b = runs[("standard", s)], runs[("steam", s)]
        lo, lb = last5(o), last5(b)
        rs = [lb[k] / lo[k] for k in lo if k in lb and lo[k] > 0 and lb[k] > 0]
        ratios += rs
        fd = o["summary"]["food_min_40y"] - b["summary"]["food_min_40y"]
        food_drop.append(fd)
        unanswered = max(unanswered, b["summary"]["unanswered_max"])
        failed += b["summary"]["reply_orders_failed"]
        ro = b["summary"]["reply_orders"]
        rows.append(
            f"| {s} | {statistics.median(rs):.3f} | {o['summary']['food_min_40y']:.3f} | "
            f"{b['summary']['food_min_40y']:.3f} | {o['summary']['unemployment_last5']:.3f} | "
            f"{b['summary']['unemployment_last5']:.3f} | {ro.get('accept_contract', 0)} | "
            f"{ro.get('cancel_contract', 0)} | {ro.get('propose_contract', 0)} | "
            f"{ro.get('bid_tender', 0)} | {b['summary']['contracts_active_end']} | "
            f"{b['summary']['unanswered_max']} |"
        )
    med_ratio = statistics.median(ratios) if ratios else None
    med_food = statistics.median(food_drop) if food_drop else None
    lines = [
        f"組の数: {len(seeds)}（種 {seeds}）", "",
        "| 種 | 実質 GDP 比（島の中央値、steam÷standard） | 食べ物の最低 standard | steam | "
        "失業率（最後の 5 年）standard | steam | 受けた | 断った・返した | 申し込んだ | 札 | "
        "40 年目の有効な契約 | 返事のない申し込みの最大 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
        *rows, "",
        f"- 実質 GDP 比の中央値（全種・全島）: {med_ratio}",
        f"- 食べ物の最低の下がり（standard − steam）の中央値: {med_food}",
        f"- 返事の命令の失敗の合計: {failed}",
    ]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    def verdict(ok, note):
        if ok is None:
            return {"verdict": "hold", "note": "組がそろっていない"}
        return {"verdict": "pass" if ok else "fail", "note": note}

    res = [
        {"id": "nr-answer", **verdict(None if not seeds else unanswered == 0,
                                      f"返事のない申し込みの最大 {unanswered}")},
        {"id": "nr-growth", **verdict(None if med_ratio is None else med_ratio >= 0.95,
                                      f"中央値 {med_ratio}")},
        {"id": "nr-food", **verdict(None if med_food is None else med_food <= 0.05,
                                    f"中央値 {med_food}")},
    ]
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": res}, fh, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

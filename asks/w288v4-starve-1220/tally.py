"""w288v4-starve-1220 の集計（読むだけの記録）: 測り w288-small-entry4-1220 の入で飢えで亡くなった人が増えた 3 組を、
切／入／入＋W-238 の 2 版で並べる。

線は「切と入が測りと同じ世界（指紋と飢えで亡くなった人が同じ）」の 1 本（expected.json）。ほかは参考:
- 組 × 腕ごとの、層ごとの飢えで亡くなった人と、食べきれなかった島×ターン（うちお金のわけ）
- 亡くなった人の出た島×ターンと、お金のわけで食べきれなかった島×ターンの分け:
  P 市場の段の前（賃金の段の後）の預金が 1 ターン分の食べ物の額（ターンの初めの値段）に届かない
     P1 ターンの初めには届いていた（生産の段の電気代などで割った）／P0 初めから届かない
  Q 市場の段の前に 1 ターン分以上あった（Q1 飢えた家計の買い方のターン／Q0 ふだんの買い方）
  S 買えなかったわけがお金でない（品不足など）
"""

import argparse
import gzip
import json
import os
import re

NAME = re.compile(r"^sv-(?P<arm>off|on|on238)-(?P<group>[a-z]+-s[0-9]+)$")
LAYERS = ("owners", "general", "jobless", "engineers")
LABEL = {"owners": "資本家階級", "general": "一般", "jobless": "失業", "engineers": "技術者"}
ARMS = ("off", "on", "on238")
ARM_LABEL = {"off": "切", "on": "入", "on238": "入＋W-238"}


def here(*parts):
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)


def classify(r):
    if r.get("short") != "money":
        return "S"
    fc = r.get("fc0") or 0
    pre = r.get("ay")
    if pre is None:
        pre = r.get("ap", r.get("m0", 0))
    if fc > 0 and pre < fc:
        return "P1" if (r.get("m0") or 0) >= fc else "P0"
    hungry = (r.get("fed0") is not None and r["fed0"] < 990) or (r.get("hun0") or 0) > 0
    return "Q1" if hungry else "Q0"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    with open(here("expected.json"), encoding="utf-8") as fh:
        expected = json.load(fh)
    data = {}
    for name, info in sorted(man["runs"].items()):
        out = {}
        for p in info.get("artifacts", {}).values():
            full = os.path.join(base, p)
            if p.endswith(".starve.json"):
                out["starve"] = json.load(open(full, encoding="utf-8"))
            elif p.endswith(".rows.jsonl.gz"):
                with gzip.open(full, "rt", encoding="utf-8") as fh:
                    out["rows"] = [json.loads(x) for x in fh]
            elif p.endswith(".json"):
                out["summary"] = json.load(open(full, encoding="utf-8"))
        data[name] = out

    lines = ["## 世界が変わっていないか（線。切と入が測りと同じ）", "", "| 回し | 同じ | 中身 |", "|---|---|---|"]
    same_all = True
    for name, exp in sorted(expected.items()):
        d = data.get(name, {})
        if "summary" not in d or "starve" not in d:
            lines.append(f"| {name} | 出力なし | |")
            same_all = None if same_all is not False else False
            continue
        dig = d["summary"].get("digest", "")
        st = d["starve"]["starved"]
        ok = dig == exp["digest"] and st == exp["starved"]
        if not ok:
            same_all = False
        lines.append(f"| {name} | {'はい' if ok else 'いいえ'} | 指紋 {dig[:8]}（測り {exp['digest'][:8]}）・亡くなった {st}（測り {exp['starved']}） |")

    groups = sorted({m["group"] for n in data if (m := NAME.match(n))})
    lines += ["", "## 層ごとの飢えで亡くなった人（組 × 腕）", "",
              "| 組 | 腕 | 合計 | " + " | ".join(LABEL[x] for x in LAYERS) + " |",
              "|---|---|---|" + "---|" * len(LAYERS)]
    for g in groups:
        for arm in ARMS:
            d = data.get(f"sv-{arm}-{g}", {})
            if "starve" not in d:
                continue
            st = d["starve"]
            lines.append(f"| {g} | {ARM_LABEL[arm]} | {st['starved']:,} | "
                         + " | ".join(f"{st['starved_by'].get(x, 0):,}" for x in LAYERS) + " |")
    lines += ["", "## 層ごとの食べきれなかった島×ターン（うちお金のわけ）", "",
              "| 組 | 腕 | " + " | ".join(LABEL[x] for x in LAYERS) + " |", "|---|---|" + "---|" * len(LAYERS)]
    for g in groups:
        for arm in ARMS:
            d = data.get(f"sv-{arm}-{g}", {})
            if "starve" not in d:
                continue
            st = d["starve"]
            lines.append(f"| {g} | {ARM_LABEL[arm]} | "
                         + " | ".join(f"{st['short_by'].get(x, 0):,}（{st['money_by'].get(x, 0):,}）" for x in LAYERS) + " |")

    lines += ["", "## 亡くなった人の出た島×ターンの分け（亡くなった人の数。組 × 腕 × 層）", "",
              "P1 市場の前に 1 ターン分を割った（初めは届いていた）・P0 初めから届かない・Q1 市場の前に 1 ターン分あって飢えた"
              "家計の買い方・Q0 同じくふだんの買い方・S お金でないわけ", "",
              "| 組 | 腕 | 層 | P1 | P0 | Q1 | Q0 | S |", "|---|---|---|---|---|---|---|---|"]
    for g in groups:
        for arm in ARMS:
            d = data.get(f"sv-{arm}-{g}", {})
            rows = d.get("rows") or []
            for layer in LAYERS:
                dead = [r for r in rows if r["layer"] == layer and r.get("starved", 0) > 0]
                if not dead:
                    continue
                cnt = {k: 0 for k in ("P1", "P0", "Q1", "Q0", "S")}
                for r in dead:
                    cnt[classify(r)] += r["starved"]
                lines.append(f"| {g} | {ARM_LABEL[arm]} | {LABEL[layer]} | " + " | ".join(f"{cnt[k]:,}" for k in cnt) + " |")

    lines += ["", "## お金のわけで食べきれなかった島×ターンの分け（島×ターンの数。組 × 腕 × 層）", "",
              "| 組 | 腕 | 層 | P1 | P0 | Q1 | Q0 |", "|---|---|---|---|---|---|---|"]
    for g in groups:
        for arm in ARMS:
            d = data.get(f"sv-{arm}-{g}", {})
            rows = d.get("rows") or []
            for layer in LAYERS:
                money = [r for r in rows if r["layer"] == layer and r.get("short") == "money"
                         and r.get("food") is not None and r["food"] < 0.99]
                if not money:
                    continue
                cnt = {k: 0 for k in ("P1", "P0", "Q1", "Q0")}
                for r in money:
                    cnt[classify(r)] += 1
                lines.append(f"| {g} | {ARM_LABEL[arm]} | {LABEL[layer]} | " + " | ".join(f"{cnt[k]:,}" for k in cnt) + " |")

    lines += ["", "## 亡くなった人の多い島×ターン（入、上から 15。額はターンの初めの 1 ターン分の食べ物の額で割った値）", "",
              "| 組 | ターン | 島 | 体制 | 層 | 亡くなった | 食べた | わけ | 分け | 初め | 電気の後 | 賃金の後 | 市場の後 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    top = []
    for g in groups:
        for r in data.get(f"sv-on-{g}", {}).get("rows") or []:
            if r.get("starved", 0) > 0:
                top.append((r["starved"], g, r))
    for n, g, r in sorted(top, key=lambda x: -x[0])[:15]:
        fc = r.get("fc0") or 0

        def f(v):
            return f"{v / fc:.2f}" if fc and v is not None else "-"

        lines.append(f"| {g} | {r['t']} | {r['i']} | {r.get('eco')} | {LABEL.get(r['layer'], r['layer'])} | {n:,} | "
                     f"{r.get('food')} | {r.get('short')} | {classify(r)} | {f(r.get('m0'))} | {f(r.get('ap'))} | "
                     f"{f(r.get('ay'))} | {f(r.get('am'))} |")

    verdict = "hold" if same_all is None else ("pass" if same_all else "fail")
    result = {"lines": [{"id": "same-world", "verdict": verdict,
                         "note": "6 本とも同じ" if same_all else "違う回しがある（上の表）"}]}
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()

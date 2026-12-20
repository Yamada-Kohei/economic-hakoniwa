"""mi70-ship-dig-1220 の集計（記録だけの回し）: MI-70 の 2 回目の測り（mi70-alu-elec-1220）で入の輸送船の産出が
減ったわけを見るため、輸送船の市場・海運業の船・輸入の額・造船所と部品工場の作り方を 50 ターンごとに切／入で並べる。
線は 1 本だけ: 最後のターンの状態の指紋が、2 回目の測りの同じ組と同じ（同じ世界を回した）こと。"""

import argparse
import json
import os
import re

NAME = re.compile(r"^sd-(?P<arm>off|on)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
# 2 回目の測り（mi70-alu-elec-1220）の同じ組の最後のターンの状態の指紋
DIGESTS = {
    "sd-off-independent-s2": "7dd6d5e95a60138b308e05f821a0913c7b8b2f20c9b221f9184d7158bc006a64",
    "sd-on-independent-s2": "a844aace0c0b20080d62c164a78f9ce4372dfd20ffd52f28dfc6a871410d4ff0",
    "sd-off-plan-s1": "acd2c4d00fbc7d3f55f5d2837d02f6c95ad78f6b3738291f2dbf1e249b235571",
    "sd-on-plan-s1": "45306091b6d31f9dba3dacfc41d12aec532e3627e3779e26f4f8ed0462f6796c",
    "sd-off-open-s1": "0c4df0d156905dd7c7f481e83a62b3c1e5e85f0d7916f3a0f0f1b17d6ad05b22",
    "sd-on-open-s1": "95b00c6c38b34b0c1a3ac0e74851e59abcdbaa3c2e20614f876f9261384cf9ef",
}
ROWS = (
    ("ship_prod", "輸送船の産出（内部の値）"),
    ("ship_demand", "輸送船の買いたかった量"),
    ("ship_supply", "輸送船の売りたかった量"),
    ("ship_volume", "輸送船の売買の量"),
    ("wanted", "海運業が市場で買いたい船の和（島×ターン）"),
    ("ships_short_turns", "海運業が船が足りずに荷を残した島×ターン"),
    ("fleet", "海運業の船団の船の和（島×ターン）"),
    ("busy", "航海に出ている船の和（島×ターン）"),
    ("imports", "輸入の額の和"),
    ("import.steel", "鋼鉄の輸入の額"),
    ("import.aluminium", "アルミの輸入の額"),
    ("import.iron_ore", "鉄鉱石の輸入の額"),
    ("import.bauxite", "ボーキサイトの輸入の額"),
    ("import.auto_parts", "自動車部品の輸入の額"),
    ("steel_demand", "鋼鉄の買いたかった量"),
    ("steel_volume", "鋼鉄の売買の量"),
    ("aluminium_demand", "アルミの買いたかった量"),
    ("aluminium_volume", "アルミの売買の量"),
    ("rate", "運賃の率の和（島×ターン）"),
)


def load(base, art):
    with open(os.path.join(base, art), encoding="utf-8") as fh:
        return json.load(fh)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data = {}
    for name, info in sorted(man["runs"].items()):
        d = {}
        for p in info.get("artifacts", {}).values():
            if p.endswith(".ship.json"):
                d["ship"] = load(base, p)
            elif p.endswith(".json"):
                d["summary"] = load(base, p)
        data[name] = d
    same = []
    lines = ["## 指紋（2 回目の測りの同じ組と同じか）", "", "| run | 同じ |", "|---|---|"]
    for name, want in sorted(DIGESTS.items()):
        got = ((data.get(name) or {}).get("summary") or {}).get("digest")
        ok = got == want
        same.append(ok)
        lines.append(f"| {name} | {'同じ' if ok else ('違う' if got else '無い')} |")
    pairs = sorted(
        {(m["scenario"], m["seed"]) for n in data if (m := NAME.match(n))},
    )
    bins = sorted(
        {k.split("|")[-1] for d in data.values() for k in ((d.get("ship") or {}).get("v") or {})}
    )
    for grp, label in (("other", "市場経済・混合経済の島"), ("planned", "計画経済の島")):
        lines += ["", f"## {label}（50 ターンごと、切 → 入。3 組の和）", ""]
        head = "| | " + " | ".join(f"{b}〜" for b in bins) + " |"
        lines += [head, "|---|" + "---|" * len(bins)]

        def cell(key, b):
            o = n_ = 0.0
            for sc, sd in pairs:
                vo = ((data.get(f"sd-off-{sc}-s{sd}") or {}).get("ship") or {}).get("v") or {}
                vn = ((data.get(f"sd-on-{sc}-s{sd}") or {}).get("ship") or {}).get("v") or {}
                o += vo.get(f"{key}|{grp}|{b}", 0)
                n_ += vn.get(f"{key}|{grp}|{b}", 0)
            if not o and not n_:
                return "-"
            return f"{o:,.0f} → {n_:,.0f}"

        for key, text in ROWS:
            lines.append(f"| {text} | " + " | ".join(cell(key, b) for b in bins) + " |")
        extra = sorted(
            {
                k.rsplit("|", 2)[0]
                for d in data.values()
                for k in ((d.get("ship") or {}).get("v") or {})
                if k.split("|")[0] in ("yard", "yard_workers", "yard_status", "parts")
                or k.startswith("ship_buy_") or k.startswith("ship_sell_")
            }
        )
        for key in extra:
            if not any(f"{key}|{grp}|" in k for d in data.values() for k in ((d.get("ship") or {}).get("v") or {})):
                continue
            lines.append(f"| {key} | " + " | ".join(cell(key, b) for b in bins) + " |")
    lines += ["", "## 組ごと（101 ターンから。50 ターンの区切り、切 → 入）", "", "| 組 | 輸送船の産出 | 輸送船の買いたかった量 | 航海に出ている船の和 | 輸入の額の和 |", "|---|---|---|---|---|"]
    for sc, sd in pairs:
        vo = ((data.get(f"sd-off-{sc}-s{sd}") or {}).get("ship") or {}).get("v") or {}
        vn = ((data.get(f"sd-on-{sc}-s{sd}") or {}).get("ship") or {}).get("v") or {}

        def late(vv, key):
            return sum(x for k, x in vv.items() if k.startswith(key + "|") and int(k.split("|")[-1]) >= 101)

        lines.append(
            f"| {sc}-s{sd} | " + " | ".join(
                f"{late(vo, key):,.0f} → {late(vn, key):,.0f}" for key in ("ship_prod", "ship_demand", "busy", "imports")
            ) + " |"
        )
    ok = bool(same) and all(same) and len(same) == len(DIGESTS)
    result = {
        "lines": [
            {
                "id": "same",
                "verdict": "pass" if ok else ("fail" if all(((data.get(n) or {}).get("summary")) for n in DIGESTS) else "hold"),
                "note": f"{sum(same)} / {len(DIGESTS)} 本が 2 回目の測りの同じ組と同じ指紋",
            }
        ]
    }
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()

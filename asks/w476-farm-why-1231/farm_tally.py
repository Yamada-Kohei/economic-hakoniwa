"""farm_why.py の結果を読む（表を出すだけ）: python -I farm_tally.py <結果の所> [前の測り w476-repair-0102 の結果の所]

結果の所の下のどこにあっても、名前で探す。前の結果の所を渡すと、指紋（計算が同じか）も確かめる。"""

from __future__ import annotations

import collections
import json
import math
import re
import statistics as st
import sys
from pathlib import Path

LATE = 201
FROM = 101


def load(root: str, prefix: str) -> dict[tuple[str, int, str], Path]:
    found = {}
    for p in sorted(Path(root).rglob(f"{prefix}-*-full-*-s*.json")):
        m = re.fullmatch(rf"{prefix}-(off|fix)-full-(\w+)-s(\d+)\.json", p.name)
        if m:
            found[m[2], int(m[3]), m[1]] = p
    return found


def main(argv: list[str]) -> int:
    runs = load(argv[0], "w476y")
    pairs = sorted(
        {k[:2] for k in runs if (*k[:2], "off") in runs and (*k[:2], "fix") in runs}
    )
    print("そろった組", len(pairs), "/ 16")
    if len(argv) > 1:
        old = load(argv[1], "w476b")
        same = [
            json.loads(runs[k].read_text())["digest"]
            == json.loads(old[k].read_text())["digest"]
            for k in runs
            if k in old
        ]
        print("前の測りと計算が同じ走り", sum(same), "/", len(same))
    data = {
        (*p, a): json.loads(Path(str(runs[(*p, a)])[:-5] + ".farm.json").read_text())
        for p in pairs
        for a in ("off", "fix")
    }
    fields = data[(*pairs[0], "off")]["欄"]
    mi = {n: i for i, n in enumerate(fields["months"])}
    ci = {n: i for i, n in enumerate(fields["cases"])}

    def table(name, f, ratio=True):
        x = [f(data[(*p, "off")]) for p in pairs]
        y = [f(data[(*p, "fix")]) for p in pairs]
        d = [b - a for a, b in zip(x, y, strict=True)]
        e = st.stdev(d) * math.sqrt(len(d)) if len(d) > 1 else 0
        r = f"{sum(y) / sum(x):.3f} 倍" if sum(x) else "-"
        print(
            f"  {name}: {sum(x):,.0f} → {sum(y):,.0f}（{r}、差 {sum(d):+,.0f} ± {e:,.0f}、"
            f"増えた組 {sum(v > 0 for v in d)}・減った組 {sum(v < 0 for v in d)}）"
        )

    def of(row_kind, eco, t0, t1):
        def pick(key):
            k, e, _, t = key.split("|")
            return (
                (k == row_kind or row_kind == "farm" and k.startswith("farm:"))
                and (e != "planned" if eco is None else e == eco)
                and t0 <= int(t) <= t1
            )

        return pick

    def total(v, pick, column):
        return sum(r[mi[column]] for k, r in v["months"].items() if pick(k))

    kinds = (
        "farm",
        "farm:穀物",
        "farm:綿花",
        "farm:嗜好",
        "fishing_port",
        "ranch",
        "lumber_camp",
    )

    def closed(kind, t0=LATE, t1=10**6, test=lambda c: True):
        def count(v):
            return sum(
                1
                for c in v["cases"]
                if c[ci["閉じるか"]]
                and (
                    c[ci["種類"]] == kind
                    or kind == "farm"
                    and c[ci["種類"]].startswith("farm:")
                )
                and c[ci["体制"]] != "planned"
                and t0 <= c[ci["ターン"]] <= t1
                and test(c)
            )

        return count

    print("\n1. 赤字が続いて閉じると決めた施設（計画経済でない国）")
    for k in kinds:
        table(f"{k} 〜200", closed(k, 1, 200))
        table(f"{k} 201〜", closed(k))
    for eco in ("mixed", "market"):
        table(
            f"farm {eco} 201〜",
            closed("farm", test=lambda c, eco=eco: c[ci["体制"]] == eco),
        )
    for g in (0, 1, 2):
        table(
            f"farm 段階 {g} 201〜",
            closed("farm", test=lambda c, g=g: c[ci["段階"]] == g),
        )
    table(
        "farm その月の見通しも赤字",
        closed("farm", test=lambda c: c[ci["この月の値段の見通しも赤字か"]]),
    )
    table(
        "farm 見通しは黒字だが、次の支払いのお金が無い",
        closed("farm", test=lambda c: not c[ci["この月の値段の見通しも赤字か"]]),
    )
    table(
        "farm 同、12 か月の保守と直しの代金があれば払えた",
        closed(
            "farm",
            test=lambda c: (
                not c[ci["この月の値段の見通しも赤字か"]]
                and c[ci["預金"]]
                + c[ci["12 か月の保守の料金"]]
                + c[ci["12 か月の直す代金"]]
                >= c[ci["次の支払い"]]
            ),
        ),
    )
    table("farm 借りがある", closed("farm", test=lambda c: c[ci["借り"]] > 0))
    table(
        "farm 12 か月に 1 度でも直した",
        closed("farm", test=lambda c: c[ci["12 か月の直す代金"]] > 0),
    )
    table(
        "farm 12 か月に 1 度でも保守を買った",
        closed("farm", test=lambda c: c[ci["12 か月の保守の料金"]] > 0),
    )
    table(
        "farm 保守の料金が無ければ、12 か月の営業収支は赤字でない",
        closed(
            "farm",
            test=lambda c: (
                c[ci["12 か月の営業収支"]] + c[ci["12 か月の保守の料金"]]
                >= -0.01 * c[ci["12 か月の売上"]]
            ),
        ),
    )

    print(
        "\n2. 月の帳簿（201 ターン目から、計画経済でない国。率は施設×月か売上に対して）"
    )
    for k in kinds:
        pick = of(k, None, LATE, 10**6)
        table(f"{k} 施設×月", lambda v, pick=pick: total(v, pick, "施設×月"))
        for column in (
            "赤字の月",
            "赤字の月のうち、保守の料金が無ければ赤字でない月",
            "赤字が 12 か月以上続いている月",
        ):
            table(f"{k} {column}", lambda v, pick=pick, c=column: total(v, pick, c))
        table(
            f"{k} 赤字が 12 か月に届いた回数",
            lambda v, k=k: sum(
                1
                for c in v["cases"]
                if c[ci["赤字の続いた月"]] == 12
                and c[ci["ターン"]] >= LATE
                and c[ci["体制"]] != "planned"
                and (
                    c[ci["種類"]] == k
                    or k == "farm"
                    and c[ci["種類"]].startswith("farm:")
                )
            ),
        )
        for a in ("off", "fix"):
            z = collections.Counter()
            for p in pairs:
                for key, r in data[(*p, a)]["months"].items():
                    if pick(key):
                        for n, i in mi.items():
                            z[n] += r[i]
            n, s = max(1, z["施設×月"]), max(1, z["売上"])
            print(
                f"    {a}: 売上に対する 営業収支 {z['営業収支'] / s:.4f}・賃金 {z['賃金'] / s:.4f}・仕入れ "
                f"{z['仕入れ（保守も含む）'] / s:.4f}・電気 {z['電気'] / s:.4f}・運賃 {z['運賃'] / s:.4f}・保守 "
                f"{z['保守の料金'] / s:.4f}・直し {z['直す代金'] / s:.4f}、1 か所の 売上 {z['売上'] / n:,.0f}・預金 "
                f"{z['預金'] / n:,.0f}・働き手 {z['働き手'] / n:,.0f}、設備 {z['設備の残り'] / n:.3f}・稼働 "
                f"{z['稼働'] / n:.3f}・燃料 0 の月 {z['燃料の手元が 0 の月'] / n:.4f}"
            )
    print("\n3. 段階ごとの畑の施設×月と赤字の月（201 ターン目から）")
    for g in ("0", "1", "2"):
        for k in kinds[1:4]:

            def pick(key, k=k, g=g):
                a, e, grade, t = key.split("|")
                return a == k and grade == g and e != "planned" and int(t) >= LATE

            table(
                f"{k} 段階 {g} 施設×月", lambda v, pick=pick: total(v, pick, "施設×月")
            )
            table(
                f"{k} 段階 {g} 赤字の月",
                lambda v, pick=pick: total(v, pick, "赤字の月"),
            )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

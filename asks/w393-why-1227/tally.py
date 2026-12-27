"""w393-why-1227 の集計: MK-60（market.food_share_sold_out、台帳 W-393）を入にすると、食品工場と農場の倒産・計画経済の
島の燃料待ちが増えたわけを、前の測り w393-share-sold-out-1227 と同じ世界で見る。

判定は 1 つだけ（切と入の最後の指紋が、前の測りの同じ組と同じ）。わけの読み方は README に、回す前に書いた。
"""

import argparse
import collections
import gzip
import json
import math
import os
import re
import statistics

RUN = re.compile(r"^why-(?P<arm>off|on|fish|food)-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$")
ARMS = ("off", "on", "fish", "food")
NAMES = {"off": "切", "on": "入", "fish": "魚だけ", "food": "加工食品だけ"}
PERIODS = ("t1_60", "t61_120", "t121_180", "t181_300", "t301_end")
LABELS = {
    "t1_60": "1〜60",
    "t61_120": "61〜120",
    "t121_180": "121〜180",
    "t181_300": "181〜300",
    "t301_end": "301〜",
}
ENDS = (60, 120, 180, 300, 10**9)
KINDS = {"food_factory": "食品工場", "farm": "農場", "fishing_port": "漁港", "ranch": "牧場"}
CLASSES = ("売れない", "原料が無い・高い", "人手", "設備", "ほか")
STATES = {
    "target": "売れない",
    "input": "原料が無い・高い",
    "input_price": "原料が無い・高い",
    "workers": "人手",
    "equipment": "設備",
}
# 前の測り w393-share-sold-out-1227 の、最後のターンの状態の指紋（腕-場面-種）
DIGESTS = {
    "off-independent-10": "ceb102b09cc4356ed7474fc68ca5745b0604481d1c6c54134027f8d647711515",
    "off-independent-7": "5fd8bbb10980c544e65f4ea40850c4176db7bdbe72f28edbfe0d0b014767d6f5",
    "off-independent-8": "730cd0443a0932b699355361895c4636c358aec314f42ce0f5a0b49621816bc1",
    "off-independent-9": "2c8df5a3d8a31f87db9667e8b3eb9982e6d4402835d92018671a0b4f0ef696e9",
    "off-none-10": "b21ce183f8a7be18f336ab1340509b87df25d31a363cbfec18fd2043bed92549",
    "off-none-7": "955bd3490bc761f3a0d2d5028bdf675af20207e4c69c4316fb69084bf07ea33b",
    "off-none-8": "30539f5afc5880612b31d773a2dd0223fed7342f5fc7f133642056a6e83fa9f7",
    "off-none-9": "774a1bedb7a689ba6092e40c3c698899d15d7182001578c1289b7b546656bda5",
    "off-open-10": "a1fcc22a31cac5c2bb2f80d77de62ca943c7dfa9d96d9a91e5049094a872ef83",
    "off-open-7": "216024a6b29dcfcd3f1a1995d2833ab7427ace77244edc039d7cf8b165321d5c",
    "off-open-8": "d0e18ec41d14988926ca8a4d94ac328bd27d51b2718da1b099e9236a0d23120a",
    "off-open-9": "9d7814e9ede87fca7eb8155183c5a0a34b4abab6bfc49a5e1bc70246a4cd296a",
    "off-plan-13": "f1e92fbfc7fd527716ed51eb84091d478ca6e67fc2669b8439169560f4353b16",
    "off-plan-14": "98f3f278c28d847d66cf7c12f4565842f1edaac094bf80854fec953f18dd431e",
    "off-plan-15": "933e535b211213b8e90fefc381f759600228b472b24739291c6f148ad6fac10d",
    "off-plan-16": "924e6baf714da02447661e19b81a80d7e0024d80608fcb765967c284207d569d",
    "off-plan-17": "da4aa4839fb1793c3ce21b10ed666d6996e2f53df6eb36779f76eb646f1465a7",
    "off-plan-18": "70f8f44fbfe9bf70965837a6acabbc08e0dccaae48768468d359ea8e82afd5fc",
    "off-plan-19": "a329ed6e854ceeac83fa90e4395b39bf3c81afb961a8d405f6e39793eab33919",
    "off-plan-20": "501f76bf54fb56e4552d29ead531d4f6a5447251881b3483815fbdf0221a8aa6",
    "on-independent-10": "89b67836330b7e8bc15c3a135bf7dbecf6d3780507885fabc43d24338d35b1e2",
    "on-independent-7": "8b211bf50fd1907f266a4cbc7c013279bc974f5fde962391c52cad5106174a98",
    "on-independent-8": "34e0c623cc39b41bd690c64017edbf86ef551ee3e33b74d94d7eeafc20a3e879",
    "on-independent-9": "bf02304b56ef522e1a55e3e6fc267b2e1308069d71543fb6014d094c9c1fbfb0",
    "on-none-10": "190022700c0114de9bd6a26aa0649e53f8d3236dd39145b3412970bf8590aa83",
    "on-none-7": "2eb38a4c10beabc6f835a8dfd0fbf78af62196e07060c7a495192ea64391c30b",
    "on-none-8": "5e01def7cce5f9284c1798ee5f13bf164e9c8b4f1f49b674df9c26d03cf110b1",
    "on-none-9": "c6eb3c0aed68580cb67495d7b6b35fa72dfa25d2bedbc33f3bd0f2e5669b2b51",
    "on-open-10": "5d71e8643c4b250027da32f275902c8eccb4b303a64bb7b485d8c66e0aaf619e",
    "on-open-7": "66c45aa560e4a1de779cbd1fef9bb257429f460bda19b1234463bc440fc88e44",
    "on-open-8": "90a34fc7be0cc061a1e3c7ab3e6baa3b90f5d0017f52b2a6ca26806a1243b8d2",
    "on-open-9": "9cec56451415df83d0878afcc3224ccec66418bdd0bafa08475fb39ef3fb85b4",
    "on-plan-13": "cf86699b432d2a2a75199a238b41c3af651d1ce2bfa8b0fcc19bedcbda5fe7d2",
    "on-plan-14": "7f1f32fb4f0623fc1a61f3f7bc73e00dbd2729f01bf758f7f6b53505a36d6cad",
    "on-plan-15": "105ade4caf00eafcaae8afcba14a91d4ba9d3df58f3ad6cb1e1941b228ceaf10",
    "on-plan-16": "1c885d262ea5a94583f3aca6035de772eee4dc1839305131b6a28fb47194a3f6",
    "on-plan-17": "e954566ae87b9b4fac076897e3ef66652352e451029a3b474ec50e5d5d43f730",
    "on-plan-18": "a94d0675aff2938c846d8a64825a9185e3ac8b273bcc7750bda2d5bc75966c27",
    "on-plan-19": "2dbc37f0a22f916e74e5c92dfbe8bf2ac186c827bd25e5579a4b7d4e26f8c776",
    "on-plan-20": "31a9560046767d0de5d313c1679a286adeed0ffa71b1c7e3e7fd158dc3d50332",
}
MONEY = ("funds", "wages")  # お金が無いのは結果なので、わけの分けには使わない


def load(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def cause(event, col):
    """倒産までの 24 か月で一番多い状態（お金が無い月は除く。同じ数なら後の月の多い方）。"""
    count = collections.Counter()
    for k, row in enumerate(event["rows"]):
        state = row[col["status"]].split(":")[0]
        if state and state not in MONEY:
            count[STATES.get(state, "ほか")] += 1 + k / 1000
    return count.most_common(1)[0][0] if count else "ほか"


class Runs:
    def __init__(self, data):
        self.data = data  # (場面, 種, 腕) → (gate の JSON, 記録)

    def pairs(self, arms, scenario=None):
        keys = sorted({(s, n) for s, n, _ in self.data if scenario in (None, s)})
        return [k for k in keys if all((*k, a) in self.data for a in arms)]

    def line(self, label, arms, fn, digits=0, scenario=None):
        """腕ごとの合計と、切との差（± は組ごとの差から）。"""
        pairs = self.pairs(arms, scenario)
        got = {a: [fn(self.data[(*k, a)][1]) for k in pairs] for a in arms}
        cells = []
        for a in arms:
            total = sum(got[a])
            text = f"{total:,.{digits}f}"
            if a != "off" and "off" in arms:
                gap = [x - y for x, y in zip(got[a], got["off"], strict=True)]
                spread = statistics.stdev(gap) * math.sqrt(len(gap)) if len(gap) > 1 else 0.0
                base = sum(got["off"])
                ratio = f"{total / base:.3f} 倍、" if base else ""
                text += f"（{ratio}{sum(gap):+,.{digits}f} ± {spread:,.{digits}f}）"
            cells.append(text)
        return f"| {label} | " + " | ".join(cells) + " |"

    def share(self, label, arms, top, bottom, digits=4, scenario=None):
        """腕ごとの、合計どうしの割合と、切との差（± は 1 組ずつ抜いた値の揺れ）。"""
        pairs = self.pairs(arms, scenario)

        def value(arm, skip=None):
            use = [self.data[(*k, arm)][1] for k in pairs if k != skip]
            low = sum(bottom(x) for x in use)
            return sum(top(x) for x in use) / low if low else 0.0

        cells = []
        for a in arms:
            now = value(a)
            text = f"{now:,.{digits}f}"
            if a != "off" and "off" in arms and len(pairs) > 1:
                n = len(pairs)
                jack = [value(a, k) - value("off", k) for k in pairs]
                mean = sum(jack) / n
                spread = math.sqrt((n - 1) / n * sum((v - mean) ** 2 for v in jack))
                text += f"（{now - value('off'):+,.{digits}f} ± {spread:,.{digits}f}）"
            cells.append(text)
        return f"| {label} | " + " | ".join(cells) + " |"


def head(title, arms, first=""):
    return ["", f"### {title}", "", f"| {first} | " + " | ".join(NAMES[a] for a in arms) + " |"] + [
        "|---|" + "---:|" * len(arms)
    ]


def fac_sum(item, keep):
    return lambda x: sum(v.get(item, 0) for k, v in x["fac"].items() if keep(k.split("|")))


def deaths(kind, keep=lambda e, col: True):
    def count(x):
        col = {name: i for i, name in enumerate(x["row"])}
        return sum(1 for e in x["bank"] if e["kind"] == kind and keep(e, col))

    return count


def market(good, grp, item, periods=PERIODS):
    return lambda x: sum(x["mkt"].get(f"{good}|{grp}|{p}", {}).get(item, 0) for p in periods)


def side(table, good, grp, who, item="got", periods=PERIODS):
    return lambda x: sum(x[table].get(f"{good}|{grp}|{p}|{who}", {}).get(item, 0) for p in periods)


def before(kind, item, last=12):
    """倒産した kind の、倒産の前の last か月の item の平均の和（件数で割るために使う）。"""

    def total(x):
        i = x["row"].index(item)
        out = 0.0
        for e in x["bank"]:
            if e["kind"] == kind:
                rows = e["rows"][-last:]
                out += sum(r[i] for r in rows) / len(rows)
        return out

    return total


def section(runs, arms, title, scenario=None):
    lines = [f"## {title}（{len(runs.pairs(arms, scenario))} 組）"]
    kw = {"scenario": scenario}
    for kind, name in KINDS.items():
        own = lambda k, kind=kind: k[0] == kind and k[3] == "private" and k[4] == "other"  # noqa: E731
        lines += head(f"{name}（計画経済でない島）", arms)
        lines.append(runs.line("倒産", arms, deaths(kind), **kw))
        for start, end, p in zip((0, *ENDS), ENDS, PERIODS, strict=False):
            lines.append(
                runs.line(
                    f"倒産 {LABELS[p]}",
                    arms,
                    deaths(kind, lambda e, col, a=start, b=end: a < e["t"] <= b),
                    **kw,
                )
            )
        for c in CLASSES:
            lines.append(
                runs.line(
                    f"倒産のわけ: {c}",
                    arms,
                    deaths(kind, lambda e, col, c=c: cause(e, col) == c),
                    **kw,
                )
            )
        for low, high in ((0, 36), (37, 72), (73, 144), (145, 10**9)):
            lines.append(
                runs.line(
                    f"倒産 建って {low}〜{high if high < 10**9 else ''} か月",
                    arms,
                    deaths(kind, lambda e, col, a=low, b=high: a <= e["t"] - e["built"] <= b),
                    **kw,
                )
            )
        lines.append(
            runs.line(
                "倒産のうち、24 か月の内に作り方を替えた物",
                arms,
                deaths(
                    kind,
                    lambda e, col: (
                        len(
                            {
                                r[col["recipe"]].split("_mech")[0].split("_fert")[0]
                                for r in e["rows"]
                            }
                        )
                        > 1
                    ),
                ),
                **kw,
            )
        )
        lines.append(
            runs.line(
                "倒産のうち、閉鎖の途中の物", arms, deaths(kind, lambda e, col: not e["run"]), **kw
            )
        )
        lines.append(
            runs.line(
                "建った数（2 ターン目から）",
                arms,
                lambda x, kind=kind: sum(
                    1 for e in x["entry"] if e[3] == kind and e[5] == "private"
                ),
                **kw,
            )
        )
        lines.append(runs.line("施設×ターン", arms, fac_sum("n", own), **kw))
        for item, label in (
            ("sales", "1 か月の売上"),
            ("purchases", "1 か月の仕入れ"),
            ("wages", "1 か月の賃金"),
            ("profit", "1 か月の損益"),
        ):
            lines.append(runs.share(label, arms, fac_sum(item, own), fac_sum("n", own), 0, **kw))
        lines.append(
            runs.share(
                "稼働率（1000 分の 1）", arms, fac_sum("rate", own), fac_sum("n", own), 1, **kw
            )
        )
        lines.append(
            runs.share(
                "売れた量 ÷ 売りに出した量",
                arms,
                fac_sum("sold", own),
                fac_sum("offered", own),
                **kw,
            )
        )
        for state, label in (
            ("st_target", "売れない"),
            ("st_input", "原料が無い"),
            ("st_input_price", "原料が高い"),
            ("st_workers", "人手"),
            ("st_equipment", "設備"),
        ):
            lines.append(
                runs.share(
                    f"状態の割合: {label}", arms, fac_sum(state, own), fac_sum("n", own), **kw
                )
            )
        for item, label in (
            ("sales", "売上"),
            ("purchases", "仕入れ"),
            ("wages", "賃金"),
            ("profit", "損益"),
            ("target", "目標"),
            ("tag", "売り切れの印の割合"),
            ("makers", "島の同じ施設の数"),
            ("young", "そのうち建って 2 年の内の数"),
        ):
            lines.append(
                runs.share(
                    f"倒産の前の 12 か月の{label}", arms, before(kind, item), deaths(kind), 3, **kw
                )
            )
    lines += head("農場の倒産（作物ごと、計画経済でない島）", arms)
    crops = sorted(
        {
            m
            for _, x in runs.data.values()
            for e in x["bank"]
            if e["kind"] == "farm"
            for m in e["makes"]
        }
    )
    for crop in crops:
        lines.append(
            runs.line(crop, arms, deaths("farm", lambda e, col, c=crop: c in e["makes"]), **kw)
        )
        own = lambda k, c=crop: (
            k[0] == "farm" and k[1] == c and k[3] == "private" and k[4] == "other"
        )  # noqa: E731
        lines.append(runs.line(f"{crop} の施設×ターン", arms, fac_sum("n", own), **kw))
        lines.append(
            runs.share(
                f"{crop} の売れた割合", arms, fac_sum("sold", own), fac_sum("offered", own), **kw
            )
        )
    lines += head("市場（計画経済でない島）", arms)
    for good, name in (
        ("grain", "穀物"),
        ("fish", "魚"),
        ("meat", "肉"),
        ("food", "加工食品"),
        ("luxury_crop", "嗜好作物"),
        ("cotton", "綿花"),
    ):
        n = market(good, "other", "n")
        lines.append(
            runs.share(f"{name} の実質の値段", arms, market(good, "other", "real"), n, **kw)
        )
        lines.append(
            runs.share(f"{name} の足りない割合", arms, market(good, "other", "lack"), n, **kw)
        )
        lines.append(runs.line(f"{name} の売買", arms, market(good, "other", "volume"), **kw))
        for who, label in (("household", "家計"), ("private", "民営の施設"), ("trader", "商社")):
            lines.append(
                runs.line(
                    f"{name} を{label}が買った量", arms, side("buy", good, "other", who), **kw
                )
            )
    lines += head("燃料と原油（計画経済の島）", arms)
    for good, name in (("fuel", "燃料"), ("crude_oil", "原油")):
        n = market(good, "planned", "n")
        for p in PERIODS:
            top, low = market(good, "planned", "lack", (p,)), market(good, "planned", "n", (p,))
            lines.append(runs.share(f"{name} の足りない割合 {LABELS[p]}", arms, top, low, **kw))
        lines.append(
            runs.share(f"{name} の実質の値段", arms, market(good, "planned", "real"), n, **kw)
        )
        late = PERIODS[3:]
        for who, label in (
            ("state", "国営の施設"),
            ("trader", "商社"),
            ("warehouse", "国の倉庫"),
            ("merchant", "海外の商人"),
        ):
            lines.append(
                runs.line(
                    f"{name}（181〜）を{label}が買った量",
                    arms,
                    side("buy", good, "planned", who, "got", late),
                    **kw,
                )
            )
            lines.append(
                runs.line(
                    f"{name}（181〜）を{label}が売った量",
                    arms,
                    side("sell", good, "planned", who, "got", late),
                    **kw,
                )
            )
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        manifest = json.load(fh)
    base = manifest.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    data, lost, wrong = {}, [], []
    for name, info in sorted(manifest["runs"].items()):
        m = RUN.match(name)
        paths = list(info.get("artifacts", {}).values())
        gate = next((p for p in paths if p.endswith(f"{name}.json")), None)
        why = next((p for p in paths if p.endswith(".why.json.gz")), None)
        if not m or not gate or not why:
            lost.append(name)
            continue
        summary, record = load(os.path.join(base, gate)), load(os.path.join(base, why))
        data[(m["scenario"], int(m["seed"]), m["arm"])] = (summary, record)
        want = DIGESTS.get(f"{m['arm']}-{m['scenario']}-{m['seed']}")
        if want is not None and summary.get("digest") != want:
            wrong.append(name)
    runs = Runs(data)
    checked = sum(1 for s, n, arm in data if f"{arm}-{s}-{n}" in DIGESTS)
    text = [f"読めた回し {len(data)} 本、読めない回し {len(lost)} 本 {' '.join(lost[:5])}", ""]
    text.append(
        f"前の測りと指紋を比べた回し {checked} 本のうち、違う物 {len(wrong)} 本 {' '.join(wrong[:5])}"
    )
    text.append("")
    if runs.pairs(("off", "on")):
        text += section(runs, ("off", "on"), "切と入（前の測りと同じ世界）")
    if runs.pairs(ARMS, "plan"):
        text += [
            "",
            *section(runs, ARMS, "標準の計画の世界で、印を付ける財を分けた 4 つの腕", "plan"),
        ]
    ok = not lost and not wrong and checked == len(DIGESTS)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(text) + "\n")
    note = f"{checked} / {len(DIGESTS)} 本を比べ、違う物 {len(wrong)} 本"
    verdict = "pass" if ok else "fail" if wrong else "hold"
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {"lines": [{"id": "same-worlds", "verdict": verdict, "note": note}]},
            fh,
            ensure_ascii=False,
        )


if __name__ == "__main__":
    main()

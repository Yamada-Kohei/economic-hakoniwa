"""w393-push-1227 の集計: MK-60（market.food_share_sold_out、台帳 W-393）の売り切れの印が、
食品工場の利益を減らし、倒産を増やす元を、印の使い道を分けた腕で見る（ネオンの見直し #10057 の
記録 A〜C）。

合否の線は 1 つだけ（切と今の形の最後の指紋が、前の回し w393-why-1227 の同じ組と同じ）。わけの
読み方と、形の選び方は README に、回す前に決めて書いた。表の「切」と「今の形」のうち、この包みで
回さない組（開かれた世界・独立採算・計画なし）と、標準の計画の「魚だけ」の数は、前の回しの記録から
数えた base.json を使う（同じ版・同じ差分・同じ種）。
"""

from __future__ import annotations

import argparse
import collections
import gzip
import json
import math
import os
import re
import statistics

RUN = re.compile(
    r"^push-(?P<arm>off|on|stuckm|stuck|target|missed|small|fish)"
    r"-full-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
ARMS = ("on", "stuck", "stuckm", "target", "missed", "small", "fish")
NAMES = {
    "off": "切",
    "on": "今の形",
    "stuck": "上がらない物だけ",
    "stuckm": "上がらない物だけ＋合図",
    "target": "操業目標だけ",
    "missed": "建て増しの合図だけ",
    "small": "端数だけ",
    "fish": "魚だけ",
}
LATE = ("t121_180", "t181_300", "t301_end")
FOODS = (("fish", "魚"), ("meat", "肉"), ("food", "加工食品"), ("grain", "穀物"))
SIZES = {
    "a": "0.1% まで",
    "b": "1% まで",
    "c": "3% まで",
    "d": "10% まで",
    "e": "30% まで",
    "f": "30% より多い",
}


def load(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def measure(summary: dict, record: dict) -> dict[str, float]:
    """1 本の回しの、表に使う数（計画経済でない島の、民営の施設）。"""
    out: dict[str, float] = collections.defaultdict(float)
    for key, row in record["fac"].items():
        kind, _, _, owner, grp, per = key.split("|")
        if grp != "other" or owner != "private" or kind not in ("food_factory", "fishing_port"):
            continue
        for item in ("n", "sales", "purchases", "wages", "profit", "offered", "sold", "tag"):
            out[f"{kind}.{item}"] += row.get(item, 0)
        if per in LATE:
            out[f"{kind}.profit_late"] += row.get("profit", 0)
    for e in record["bank"]:
        out[f"dead.{e['kind']}"] += 1
    for key, row in record["mkt"].items():
        good, grp, per = key.split("|")
        if grp != "other" or good not in dict(FOODS):
            continue
        for item in ("lack", "real", "volume", "supply"):
            out[f"{good}.{item}"] += row.get(item, 0)
            if per in LATE:
                out[f"{good}.{item}_late"] += row.get(item, 0)
    for item in ("real_gdp", "population"):
        if isinstance(summary.get(item), int | float):
            out[item] = summary[item]
    out["digest"] = summary.get("digest", "")
    return dict(out)


class Table:
    def __init__(self, rows: dict[tuple[str, int, str], dict]) -> None:
        self.rows = rows
        self.arms = [a for a in ARMS if any(k[2] == a for k in rows)]
        self.lines: list[str] = []

    def pairs(self, arm: str, scenario: str | None = None) -> list[tuple[str, int]]:
        return sorted(
            k[:2]
            for k in self.rows
            if k[2] == arm and (*k[:2], "off") in self.rows and scenario in (None, k[0])
        )

    def head(self, title: str, scenario: str | None = None) -> None:
        self.lines += ["", f"## {title}", ""]
        cells = [f"{NAMES[a]}（{len(self.pairs(a, scenario))} 組）" for a in self.arms]
        self.lines.append("| 見た物 | 切の合計 | " + " | ".join(cells) + " |")
        self.lines.append("|---|---:|" + "---:|" * len(self.arms))

    def row(self, label, item, scale=1.0, digits=0, scenario=None) -> None:
        cells = []
        for arm in self.arms:
            keys = self.pairs(arm, scenario)
            off = [self.rows[(*k, "off")].get(item, 0) / scale for k in keys]
            now = [self.rows[(*k, arm)].get(item, 0) / scale for k in keys]
            gap = [b - a for a, b in zip(off, now, strict=True)]
            if not gap:
                cells.append("—")
                continue
            spread = statistics.stdev(gap) * math.sqrt(len(gap)) if len(gap) > 1 else 0.0
            ratio = f"{sum(now) / sum(off):.3f} 倍、" if sum(off) else ""
            cells.append(f"{ratio}{sum(gap):+,.{digits}f} ± {spread:,.{digits}f}")
        base = [
            v.get(item, 0) / scale
            for k, v in self.rows.items()
            if k[2] == "off" and scenario in (None, k[0])
        ]
        self.lines.append(f"| {label} | {sum(base):,.{digits}f} | " + " | ".join(cells) + " |")

    def ratio(self, label, item, scenario=None) -> None:
        cells = []
        for arm in self.arms:
            logs = [
                math.log(self.rows[(*k, arm)][item] / self.rows[(*k, "off")][item])
                for k in self.pairs(arm, scenario)
                if self.rows[(*k, arm)].get(item) and self.rows[(*k, "off")].get(item)
            ]
            spread = statistics.stdev(logs) / math.sqrt(len(logs)) if len(logs) > 1 else 0.0
            cells.append(f"{math.exp(statistics.mean(logs)):.4f} ± {spread:.4f}" if logs else "—")
        self.lines.append(f"| {label} | 1 | " + " | ".join(cells) + " |")

    def all_rows(self, scenario=None) -> None:
        self.row("食品工場の倒産", "dead.food_factory", scenario=scenario)
        for label, item in (
            ("食品工場の利益（十億）", "profit"),
            ("同 121 ターン目から（十億）", "profit_late"),
            ("食品工場の売上（十億）", "sales"),
            ("食品工場の賃金（十億）", "wages"),
            ("食品工場の仕入れ（十億）", "purchases"),
        ):
            self.row(label, f"food_factory.{item}", 1e9, 1, scenario)
        self.row("食品工場の施設×ターン", "food_factory.n", scenario=scenario)
        self.row("食品工場が売りに出した量（百万）", "food_factory.offered", 1e6, 1, scenario)
        self.row("食品工場が売った量（百万）", "food_factory.sold", 1e6, 1, scenario)
        self.row("加工食品の実質の値段の和", "food.real", 1, 0, scenario)
        for kind, name in (("farm", "農場"), ("ranch", "牧場"), ("fishing_port", "漁港")):
            self.row(f"{name}の倒産", f"dead.{kind}", scenario=scenario)
        for good, name in FOODS:
            self.row(f"{name}の足りない割合の和", f"{good}.lack", scenario=scenario)
            self.row("同 121 ターン目から", f"{good}.lack_late", scenario=scenario)
        self.row("魚の売買（百万）", "fish.volume", 1e6, 1, scenario)
        self.ratio("実質 GDP", "real_gdp", scenario)
        self.ratio("人口", "population", scenario)


def spread_table(records: dict, lines: list[str]) -> None:
    """記録 C: 印の付いた施設×ターンを、残り ÷ 売りに出した量で分けた数と、上乗せ。"""
    lines += ["", "## 印の付いた時の、残りの大きさ（計画経済でない島。標準の計画の組）", ""]
    lines.append(
        "| 腕・財 | 残りの割合 | 施設×ターン | もう増やしていた | もう全力 | 目標が変わった "
        "| 印の上乗せ（百万） | そのうち使った（百万） |"
    )
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
    for arm in ("on", "stuck"):
        total: dict[tuple[str, str], collections.Counter] = {}
        for (_, _, a), d in records.items():
            if a != arm:
                continue
            for key, row in d["push"].items():
                _, good, grp, _, size = key.split("|")
                if grp == "other":
                    total.setdefault((good, size), collections.Counter()).update(row)
        for (good, size), row in sorted(total.items()):
            lines.append(
                f"| {NAMES[arm]}・{good} | {SIZES[size[0]]} | {row['n']:,} | {row['rising']:,} "
                f"| {row['top']:,} | {row['differs']:,} | {row['extra'] / 1e6:,.1f} "
                f"| {row['used'] / 1e6:,.1f} |"
            )


def island_table(records: dict, lines: list[str]) -> None:
    """記録 A: 加工食品の島 × 年。次の年に食品工場が倒産した島 × 年と、しなかった島 × 年。"""
    lines += ["", "## 食品工場が倒産した前の年の、その島（標準の計画の組。島 × 12 ターン）", ""]
    lines.append(
        "| 腕・次の年 | 島×年 | 印の付いた工場の割合 | 印の上乗せ ÷ 作った量 | 残り ÷ 売り "
        "| 値引き ÷ 売り | 利益 ÷ 売上 | 実質の値段 |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for arm in ("off", "on", "stuck"):
        groups: dict[bool, list[dict]] = {True: [], False: []}
        for (_, _, a), d in records.items():
            if a != arm:
                continue
            names = d["food_row"]
            rows = {
                tuple(map(int, k.split("|"))): dict(zip(names, v, strict=True))
                for k, v in d["food"].items()
            }
            for (i, y), row in rows.items():
                after = rows.get((i, y + 1))
                if y >= 1 and after and row["makers"] and row["supply"]:
                    groups[after["out"] > 0].append(row)
        for fell in (True, False):
            use = groups[fell]
            if not use:
                continue
            tot = {k: sum(r[k] for r in use) for k in use[0]}
            lines.append(
                f"| {NAMES[arm]}・倒産{'あり' if fell else 'なし'} | {len(use):,} "
                f"| {tot['tagged'] / tot['makers']:.4f} | {tot['used'] / max(1, tot['made']):.4f} "
                f"| {tot['left'] / tot['supply']:.4f} | {tot['clear_offered'] / tot['supply']:.4f} "
                f"| {tot['profit'] / max(1, tot['sales']):+.4f} | {tot['price'] / tot['n']:.4f} |"
            )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    manifest = load(a.manifest)
    base_dir = manifest.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    old = load(os.path.join(os.path.dirname(os.path.abspath(__file__)), "base.json"))
    rows = {}
    for key, row in old.items():
        arm, scenario, seed = key.split("|")
        rows[(scenario, int(seed), arm)] = row
    records, lost, wrong, checked = {}, [], [], 0
    for name, info in sorted(manifest["runs"].items()):
        m = RUN.match(name)
        paths = list(info.get("artifacts", {}).values())
        gate = next((p for p in paths if p.endswith(f"{name}.json")), None)
        why = next((p for p in paths if p.endswith(".why.json.gz")), None)
        if not m or not gate or not why:
            lost.append(name)
            continue
        summary = load(os.path.join(base_dir, gate))
        record = load(os.path.join(base_dir, why))
        key = (m["scenario"], int(m["seed"]), m["arm"])
        now = measure(summary, record)
        if m["arm"] in ("off", "on"):
            checked += 1
            if rows.get(key, {}).get("digest") != now["digest"]:
                wrong.append(name)
        rows[key] = now
        if m["scenario"] == "plan":
            records[key] = {k: record[k] for k in ("push", "food", "food_row")}
    table = Table(rows)
    table.head("20 組（標準の計画 8・開かれた世界 4・独立採算 4・計画なし 4）")
    table.all_rows()
    table.head("標準の計画の 8 組だけ", "plan")
    table.all_rows("plan")
    spread_table(records, table.lines)
    island_table(records, table.lines)
    note = f"{checked} 本を比べ、違う物 {len(wrong)} 本 {' '.join(wrong[:5])}".strip()
    top = [
        f"読めた回し {len(manifest['runs']) - len(lost)} 本、読めない回し {len(lost)} 本",
        "",
        note,
    ]
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(top + table.lines) + "\n")
    verdict = "fail" if wrong else "pass" if checked == 16 and not lost else "hold"
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {"lines": [{"id": "same-worlds", "verdict": verdict, "note": note}]},
            fh,
            ensure_ascii=False,
        )


if __name__ == "__main__":
    main()

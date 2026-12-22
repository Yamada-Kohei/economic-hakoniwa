"""w330-midway3-1223 の集計。manifest の run ごとの <名前>.json を読み、table.md と tally-result.json を書く。

    python tally.py --manifest manifest.json --out out/

揺れの大きさは、何も直さず運賃だけ 0.1% 動かした 2 つの腕（j1・j2）と切の差から出す。入の腕は capgdp と capall の
2 つで、どの線も 2 つとも満たした時だけ合格にする（cap は参考）。

- m3_money（外貨が足りずに止まった輸入の割合）は、増えが +2 ポイントまでなら合格、+2 ポイントと揺れの標準誤差の 2 倍の
  大きいほうを超えたら不合格、その間は決めない。標準誤差の 2 倍が 3 ポイントを超えたら決めない。
- ほかの上げ止めの線は、決めた幅と標準誤差の 2 倍の大きいほうの内なら合格。標準誤差の 2 倍が線ごとの限りより
  大きければ決めない。
- 荷の数え方の 4 本は、荷の数え方のスレッドの部品（下の LINES・judge・table）のまま。
"""

import argparse
import json
import math
import os
from typing import Any

RUNS, POINTS = 12, ("240", "360")
ARMS = ("stay", "cap", "capgdp", "capall", "j1", "j2")
ON = ("capgdp", "capall")
LABEL = {
    "stay": "切のまま",
    "cap": "上げ止めだけ入（参考）",
    "capgdp": "上げ止め＋GDP の数え方を入",
    "capall": "3 つとも入",
    "j1": "切で揺らす（＋）",
    "j2": "切で揺らす（−）",
}
MONEY, MONEY_LIMIT = 0.02, 0.03
# --- 荷の数え方（FX-106）の部品。/mnt/project-files/cargo-at-cost/measure3/cargo_tally.py の写し ------------

LAST = 50  # 実質の産出を足す、最後のターンの数
GAP = 0.001  # GDP の 2 つの側の食い違いの、関門の線（hakoniwa_core/gate.py の GDP_GAP）

LINES = (
    (
        "cargo_gap",
        "GDP の生産の側と支出の側の食い違い（gdp.gap のいちばん大きい値）が、荷を買った値段で数える腕のどれでも、関門の線"
        " 0.001 と切の値の大きいほう以下",
    ),
    (
        "cargo_jump",
        "月の GDP（その腕の統計の値）が前の 6 か月の中央値の 1.5 倍を超えた島×ターン（全部の組の合計）が、荷を買った値段で"
        "数える腕のどれでも、切の 110% と +30 の大きいほうの内",
    ),
    (
        "cargo_cliff",
        "月の GDP（その腕の統計の値）が前の 6 か月の中央値の半分を下回った島×ターン（全部の組の合計）が、荷を買った値段で"
        "数える腕のどれでも、同じ世界を島の値段で数え直した時の 110% と +3 の大きいほうの内",
    ),
    (
        "cargo_negative",
        "GDP（その腕の統計の値）がマイナスの島×ターン（全部の組の合計）が、荷を買った値段で数える腕のどれでも 0 件",
    ),
)

VIEWS = (
    ("price", "島の値段で数えた GDP"),
    ("cost", "買った値段で数えた GDP（処分の損は引かない）"),
    ("plain", "買った値段で、処分の損も引いた GDP（前の版）"),
)


def _sum(d: dict, prefix: str = "") -> float:
    return sum(v for k, v in d.items() if k.startswith(prefix))


def _last(cargo: dict) -> float:
    rows = cargo["real_output"]
    turns = sorted(int(t) for t in rows)[-LAST:]
    return sum(rows[str(t)] for t in turns)


def _own(run: dict) -> str:
    """その腕の統計の GDP が、どの数え方か（gdp が入の腕は買った値段、切の腕は島の値段）。"""
    return "cost" if run.get("at_cost") else "price"


def judge(data: dict, lines: tuple = LINES, *, off: str, arms: tuple[str, ...], whole: bool) -> list[dict]:
    """線の判定（tally-result.json の lines の形）。"""
    needs = (off, *arms)
    rows = [v for _, v in sorted(data.items()) if all(a in v for a in needs)]

    def count(arm: str, field: str, view: str, line: float) -> int:
        return sum(r[arm]["cargo"][field].get(f"{view or _own(r[arm])}|{line}", 0) for r in rows)

    def gap(arm: str) -> float:
        return max((r[arm]["cargo"]["gap_max"] for r in rows), default=0.0)

    def notes(pick: Any) -> str:
        return "・".join(f"{a} {pick(a)}" for a in arms)

    jumps = {a: count(a, "jumps", "", 1.5) for a in needs}
    top = max(1.1 * jumps[off], jumps[off] + 30)
    falls = {a: count(a, "drops", "", 2.0) for a in arms}
    price = {a: count(a, "drops", "price", 2.0) for a in arms}
    floor = {a: max(1.1 * price[a], price[a] + 3) for a in arms}
    below = {a: sum(r[a]["cargo"]["negative"].get("reported", 0) for r in rows) for a in needs}
    wrong = sum(r[a]["cargo"]["disposed_wrong"] for r in rows for a in arms)
    checks = {
        "cargo_gap": (
            all(gap(a) <= max(gap(off), GAP) for a in arms),
            f"切 {gap(off):.6f} → {notes(lambda a: f'{gap(a):.6f}')}",
        ),
        "cargo_jump": (
            all(jumps[a] <= top for a in arms),
            f"切 {jumps[off]:,} → {notes(lambda a: f'{jumps[a]:,}')}（内に収める上限 {top:,.0f}）",
        ),
        "cargo_cliff": (
            all(falls[a] <= floor[a] for a in arms),
            notes(lambda a: f"{price[a]:,} → {falls[a]:,}（内に収める上限 {floor[a]:,.0f}）"),
        ),
        "cargo_negative": (
            not any(below[a] for a in arms),
            f"切 {below[off]:,} → {notes(lambda a: f'{below[a]:,}')}",
        ),
    }
    out = []
    for name, _label in lines:
        ok, note = checks[name]
        held = not whole or not rows
        if name == "cargo_cliff" and wrong:
            held, note = True, f"{note}。記録の処分の損がゲームの覚えた額と合わない島×ターンが {wrong:,}（決めない）"
        out.append({"id": name, "verdict": "hold" if held else "pass" if ok else "fail", "note": note})
    return out


def table(data: dict, arms: tuple[str, ...]) -> list[str]:
    """参考の表（線の外）。腕ごとの合計を並べる。額は物価指数 100 に直した物、中身は台本の部品の説明を見る。"""
    whole = {k: v for k, v in sorted(data.items()) if all(a in v for a in arms)}
    head = "| | " + " | ".join(arms) + " |"
    lines = [f"### 商社の荷の数え方（FX-106）の参考（{len(whole)} 組の合計）", "", head, "|---|" + "---|" * len(arms)]

    def row(label: str, pick: Any, fmt: str = "{:,.0f}") -> None:
        lines.append(f"| {label} | " + " | ".join(fmt.format(pick(a)) for a in arms) + " |")

    def over(a: str, field: str, prefix: str = "") -> float:
        return sum(_sum(v[a]["cargo"][field], prefix) for v in whole.values())

    def flat(a: str, field: str) -> float:
        return sum(v[a]["cargo"][field] for v in whole.values())

    row("島×ターン", lambda a: over(a, "island_turns"))
    for view, label in VIEWS:
        for line in (1.3, 1.5, 2.0):
            row(f"{label}が、前の 6 か月の中央値の {line} 倍を超えた島×ターン", lambda a, k=f"{view}|{line}": over(a, "jumps", k))
            if view != "plain":
                row("　うち輸送船の分が半分以上", lambda a, k=f"{view}|{line}": over(a, "jumps_ship", k))
        for line in (1.3, 1.5, 2.0):
            row(f"{label}が、同じ中央値の 1/{line} を下回った島×ターン", lambda a, k=f"{view}|{line}": over(a, "drops", k))
        row(
            f"{label}のいちばん大きい跳ね（倍）",
            lambda a, w=view: max((v[a]["cargo"]["largest"][w] for v in whole.values()), default=0.0),
            "{:,.2f}",
        )
        row(f"{label}がマイナスの島×ターン", lambda a, w=view: over(a, "negative", w))
    for line in (1.5, 2.0):
        for why, label in (("price", "島の値段で数えても落ちた"), ("sale", "おもにふだんの売りの損"), ("other", "そのほか")):
            row(
                f"買った値段で 1/{line} を下回ったわけ: {label}",
                lambda a, k=f"{line}|{why}": over(a, "drops_why", k),
            )
    for why in ("ふだんの売り", "値下げの段の売り", "廃棄"):
        row(f"商社の損: {why}（物価指数 100 に直した額、百万）", lambda a, w=why: over(a, "losses", f"{w}|") / 1e6, "{:,.1f}")
    for share in (1, 5, 10, 50):
        row(f"島の値段と買った値段の差が GDP の {share}% 以上の島×ターン", lambda a, s=share: over(a, "diff_share", f"{s}|"))
        row("　うち輸送船だけで", lambda a, s=share: over(a, "diff_ship_share", f"{s}|"))
    row("GDP の順位が数え方で変わる島×ターン", lambda a: flat(a, "rank_moved"))
    row("　3 位以上", lambda a: flat(a, "rank_moved3"))
    for item, label in (
        ("tax", "商社の法人税"),
        ("dividend", "商社の配当（国営は国庫への納付）"),
        ("profit", "商社の税の前の損益"),
        ("sales", "商社の売上"),
        ("debt", "商社の借金（島×ターンの和）"),
        ("arrears", "商社の税の未払い（島×ターンの和）"),
    ):
        row(f"{label}（物価指数 100 に直した額、百万）", lambda a, i=item: over(a, "trader", f"{i}|") / 1e6)
    for item, label in (
        ("loss_turns", "商社の合計が赤字の島×ターン"),
        ("stopped_turns", "働く人のいない商社の施設×ターン"),
        ("arrears_turns", "商社に税の未払いがある島×ターン"),
    ):
        row(label, lambda a, i=item: over(a, "trader", f"{i}|"))
    for item, label in (("taxes", "国の税収"), ("imports", "輸入"), ("exports", "輸出")):
        row(f"{label}（物価指数 100 に直した額、百万）", lambda a, i=item: over(a, "sums", f"{i}|") / 1e6)
    row(
        "失業率の平均（%）",
        lambda a: 100 * over(a, "sums", "unemployment|") / max(1.0, over(a, "island_turns")),
        "{:.3f}",
    )
    row(f"実質の産出（最後の {LAST} ターンの合計、百万）", lambda a: sum(_last(v[a]["cargo"]) for v in whole.values()) / 1e6)
    row("人口（最後のターン）", lambda a: flat(a, "population"))
    row("物価指数（最後のターンの島の平均の、組の平均）", lambda a: flat(a, "cpi_mean") / max(1, len(whole)), "{:,.2f}")
    row("崩れ", lambda a: sum(v[a].get("collapse", 0) for v in whole.values()))
    row("記録の処分の損が、ゲームの覚えた額と合わない島×ターン（0 のはず）", lambda a: flat(a, "disposed_wrong"))
    lines += ["", *_lows(whole, arms)]
    return lines


def _lows(whole: dict, arms: tuple[str, ...]) -> list[str]:
    """マイナスの島×ターンと、買った値段で数えた時だけ普段の半分を下回った島×ターンの一覧（腕ごとに 20 件まで）。"""
    lines = ["GDP がマイナスか、買った値段で数えた時だけ普段（前の 6 か月の中央値）の半分を下回った島×ターン（百万 D）", ""]
    lines += ["| 組 | 腕 | 島 | ターン | 普段 | 島の値段で | 買った値段で | 処分の損も引くと | 大きい損（財・道すじ・額） |"]
    lines += ["|---|---|---|---|---|---|---|---|---|"]
    for arm in arms:
        shown = 0
        for key, runs in whole.items():
            for x in runs[arm]["cargo"]["low"]:
                half = x["normal"] / 2
                if min(x["price"], x["cost"]) >= 0 and not (x["cost"] < half <= x["price"]):
                    continue
                shown += 1
                if shown > 20:
                    break
                lost = "、".join(f"{good}・{why}・{v / 1e6:,.0f}" for good, why, v in x["lost"])
                name = "-s".join(map(str, key)) if isinstance(key, tuple) else key
                cells = [f"{x[k] / 1e6:,.0f}" for k in ("normal", "price", "cost", "plain")]
                lines.append(f"| {name} | {arm} | {x['island']} | {x['turn']} | " + " | ".join(cells) + f" | {lost} |")
    return [*lines, ""]


# --- 上げ止め（FX-110）の側 ------------------------------------------------------------------------------


def ratio(a, b):
    return a / b if b else 0.0


def numbers(rows, goods):
    """1 つの続き（120 ターンの行）の数。"""
    tail = rows[-max(1, len(rows) // 4) :]

    def add(key, part=rows):
        return sum(r[key] for r in part)

    moved = add("own") + add("lent") + add("foreign")
    return {
        "flow": add("flow"),
        "got": add("got"),
        "money": add("money"),
        "money_share": ratio(add("money"), add("flow")),
        "short": add("short"),
        "short_flag": add("short_flag"),
        "no_shipping": add("no_shipping"),
        "share": ratio(add("foreign"), moved),
        "lent_share": ratio(add("lent"), moved),
        "cargo": moved,
        "arrived": add("arrived"),
        "fleet": rows[-1]["fleet"],
        "fleet_mean": add("fleet") / len(rows),
        "output": add("output", tail) / len(tail),
        "population": rows[-1]["population"],
        "paid": add("paid_foreign") + add("paid_lent"),
        "watched": add("watched"),
        "over": add("over"),
        "wanting": add("wanting"),
        "wanting_over": add("wanting_over"),
        "seized": rows[-1]["seized"],
        "seized_all": rows[-1]["seized_all"],
        "yards": add("yards"),
        "yards_idle": add("yards_idle"),
        "yards_seized": add("yards_seized"),
        "ships_made": add("ships_made"),
        "bloc_cargo": add("bloc_cargo"),
        "bloc_ships": add("bloc_ships"),
        "goods": goods,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    with open(a.manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(a.manifest))
    pairs, cargo = {}, {}  # (世界, 分かれ目) → 腕 → 数・荷の数え方の記録
    for _name, info in sorted(man["runs"].items()):
        for path in info.get("artifacts", {}).values():
            if not path.endswith(".json"):
                continue
            with open(os.path.join(base, path), encoding="utf-8") as fh:
                d = json.load(fh)
            for t, arms in d.get("branches", {}).items():
                counted = d.get("cargo", {}).get(t, {})
                if not all(len(arms.get(arm, [])) == d["window"] and arm in counted for arm in ARMS):
                    continue
                key = (f"{d['scenario']}-s{d['seed']}", t)
                pairs[key] = {arm: numbers(arms[arm], d["goods"][t].get(arm, {})) for arm in ARMS}
                cargo[f"{key[0]} T{t}"] = {arm: {"cargo": counted[arm], "at_cost": arm in ON} for arm in ARMS}
    n = len(pairs)
    whole = n == RUNS * len(POINTS)

    def total(key, arm):
        return sum(p[arm][key] for p in pairs.values())

    def gap(key, arm, plain=False):
        """arm − 切 の大きさと、揺れの標準誤差。plain なら組ごとの差の平均、そうでなければ合計の比 − 1。"""
        scale = 1.0 if plain else ratio(total(key, "stay"), n)
        if not n or not scale:
            return 0.0, 0.0
        mean = sum(p[arm][key] - p["stay"][key] for p in pairs.values()) / n / scale
        noise = [(p[j][key] - p["stay"][key]) / scale for p in pairs.values() for j in ("j1", "j2")]
        return mean, math.sqrt(sum(x * x for x in noise) / len(noise)) / math.sqrt(n)

    verdicts = []

    def put(key, found, note):
        """found は腕ごとの pass・fail・hold。1 つでも fail なら fail、なければ 1 つでも hold なら hold。"""
        worst = "hold" if not whole else next((x for x in ("fail", "hold") if x in found), "pass")
        verdicts.append({"id": key, "verdict": worst, "note": note})

    found, notes = [], []
    for arm in ON:
        mean, error = gap("money_share", arm, plain=True)
        top = max(MONEY, 2 * error)
        found.append("hold" if 2 * error > MONEY_LIMIT else "pass" if mean <= MONEY else "fail" if mean > top else "hold")
        notes.append(f"{arm} {mean * 100:+.2f}")
    error = gap("money_share", "stay", plain=True)[1]
    notes = "・".join(notes)
    put("m3_money", found, f"{notes} ポイント（揺れの標準誤差 {error * 100:.2f}、合格は +2 まで、不合格は {max(MONEY, 2 * error) * 100:+.2f} から）")

    def line(field, sign, width, limit, plain=False):
        """sign = +1 なら増えすぎ、-1 なら減りすぎを見る。返すのは腕ごとの判定と、短い文。"""
        found, cells = [], []
        for arm in ON:
            mean, error = gap(field, arm, plain)
            band = max(width, 2 * error)
            found.append("hold" if 2 * error > limit else "pass" if sign * mean <= band else "fail")
            cells.append(f"{arm} {mean * 100:+.2f}")
        unit = "ポイント" if plain else "%"
        return found, f"{'・'.join(cells)} {unit}（揺れの標準誤差 {error * 100:.2f}、許す幅 {band * 100:.2f}）"

    for key, field, sign, width, limit, plain in (
        ("m3_short", "short", 1, 0.05, 0.20, False),
        ("m3_share", "share", 1, 0.02, 0.06, True),
        ("m3_imports", "arrived", -1, 0.02, 0.04, False),
    ):
        put(key, *line(field, sign, width, limit, plain))
    grown, people = line("output", -1, 0.02, 0.04), line("population", -1, 0.01, 0.02)
    put("m3_growth", grown[0] + people[0], f"実質の産出 {grown[1]}、人口 {people[1]}")
    verdicts += judge(cargo, off="stay", arms=ON, whole=whole)

    head = " | ".join(LABEL[arm] for arm in ARMS)
    text = [f"腕の順は {'・'.join(ARMS)}（{'／'.join(LABEL[arm] for arm in ARMS)}）。", "", "## 組ごと", ""]
    text += ["| 世界と分かれ目 | 外貨で止まった輸入の割合 | 外国の船に回した島×ターン | 外国の船の割合（重さ × 区画） | 船団（最後） |"]
    text += ["|---|---|---|---|---|"]
    for (world, t), p in sorted(pairs.items()):
        cells = [
            "・".join(f"{p[arm]['money_share']:.1%}" for arm in ARMS),
            "・".join(f"{p[arm]['short']:,.0f}" for arm in ARMS),
            "・".join(f"{p[arm]['share']:.1%}" for arm in ARMS),
            "・".join(f"{p[arm]['fleet']:.1f}" for arm in ARMS),
        ]
        text.append(f"| {world} T{t} | " + " | ".join(cells) + " |")
    text += ["", f"## 合計（{n} 組）", "", f"| 数えた物 | {head} |", "|---|" + "---|" * len(ARMS)]
    for label, key, fmt in (
        ("商社が流そうとした輸入（決まった値段）", "flow", "{:,.0f}"),
        ("　うち圏の市場に出せた", "got", "{:,.0f}"),
        ("　うち外貨が足りずに止まった", "money", "{:,.0f}"),
        ("外国の船に荷を回した島×ターン（海運業のない島も数える）", "short", "{:,.0f}"),
        ("自分の船が足りなかった島×ターン（w330-ship-cap2-1222 の cap_short と同じ数え方）", "short_flag", "{:,.0f}"),
        ("海運業のない島×ターン", "no_shipping", "{:,.0f}"),
        ("運んだ荷（トン × 区画）", "cargo", "{:,.0f}"),
        ("届いた輸入（決まった値段）", "arrived", "{:,.0f}"),
        ("圏の市場で買った荷（決まった値段）", "bloc_cargo", "{:,.0f}"),
        ("　うち輸送船", "bloc_ships", "{:,.0f}"),
        ("船団の隻数（続きの最後）", "fleet", "{:,.1f}"),
        ("船団の隻数（続きの平均）", "fleet_mean", "{:,.1f}"),
        ("外国の船と借りた船に払った運賃 ÷ 物価", "paid", "{:,.0f}"),
        ("船の値段を見た島×ターン", "watched", "{:,.0f}"),
        ("　うち上限の 1.5 倍を超えた", "over", "{:,.0f}"),
        ("船を買いに出ていた島×ターン", "wanting", "{:,.0f}"),
        ("　うち値段が上限の 1.5 倍を超えた", "wanting_over", "{:,.0f}"),
        ("実質の産出（続きの後ろ 4 分の 1 の平均）", "output", "{:,.0f}"),
        ("人口（続きの最後）", "population", "{:,.0f}"),
        ("差し押さえ中の海運業・商社・造船所（続きの最後）", "seized", "{:,.0f}"),
        ("差し押さえ中の施設の全部（続きの最後）", "seized_all", "{:,.0f}"),
        ("動いている造船所（造船所×ターン）", "yards", "{:,.0f}"),
        ("　うち前注文を持たない", "yards_idle", "{:,.0f}"),
        ("差し押さえ中の造船所（造船所×ターン）", "yards_seized", "{:,.0f}"),
        ("造った輸送船（隻）", "ships_made", "{:,.1f}"),
    ):
        text.append(f"| {label} | " + " | ".join(fmt.format(total(key, arm)) for arm in ARMS) + " |")
    text.append(
        "| 外貨で止まった割合（全部の組の合計で。w330-ship-cap2-1222 の cap_money と同じ数え方） | "
        + " | ".join(f"{ratio(total('money', arm), total('flow', arm)):.2%}" for arm in ARMS)
        + " |"
    )
    for label, key in (
        ("外貨で止まった割合（組の平均）", "money_share"),
        ("外国の船の割合（組の平均）", "share"),
        ("ほかの国の船の割合（組の平均）", "lent_share"),
    ):
        text.append(f"| {label} | " + " | ".join(f"{ratio(total(key, arm), n):.2%}" for arm in ARMS) + " |")
    text += ["", "## 切との差（組ごとの差の平均。割合はポイント、ほかは切の合計に対する %）", ""]
    text += ["| 数えた物 | 揺れの標準誤差 | " + " | ".join(LABEL[arm] for arm in ARMS[1:]) + " |", "|---|---|" + "---|" * (len(ARMS) - 1)]
    for label, key, plain in (
        ("外貨で止まった割合", "money_share", True),
        ("外国の船に荷を回した島×ターン", "short", False),
        ("外国の船の割合", "share", True),
        ("届いた輸入", "arrived", False),
        ("船団の隻数（続きの平均）", "fleet_mean", False),
        ("払った運賃 ÷ 物価", "paid", False),
        ("実質の産出", "output", False),
        ("人口", "population", False),
    ):
        cells = " | ".join(f"{gap(key, arm, plain)[0] * 100:+.2f}" for arm in ARMS[1:])
        text.append(f"| {label} | {gap(key, 'stay', plain)[1] * 100:.2f} | {cells} |")
    text += ["", "## 外貨で止まった輸入の品ごと（決まった値段、百万。切との差の大きい順に 15 品）", ""]
    text += [f"| 品 | {head} |", "|---|" + "---|" * len(ARMS)]
    why = "money"
    stopped = {arm: {} for arm in ARMS}
    for p in pairs.values():
        for arm in ARMS:
            for good, row in p[arm]["goods"].items():
                stopped[arm][good] = stopped[arm].get(good, 0) + row.get(why, 0)
    names = {g for arm in ARMS for g in stopped[arm]}
    order = sorted(names, key=lambda g: (-abs(stopped["capall"].get(g, 0) - stopped["stay"].get(g, 0)), g))
    for good in order[:15]:
        text.append(f"| {good} | " + " | ".join(f"{stopped[arm].get(good, 0) / 1e6:,.0f}" for arm in ARMS) + " |")
    if cargo:
        # 「崩れ」はこの台本では数えていないので、部品の表からその行を外す
        text += ["", *(x for x in table(cargo, ARMS) if not x.startswith("| 崩れ |"))]

    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(text) + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump({"lines": verdicts}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()

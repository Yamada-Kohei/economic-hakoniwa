"""契約の荷の船（trade.contract_carriage、設計書 19 の段 1）と、造船所の直し（trade.order_price、FX-117）の測りの集計。

今のまま（now）・造船所の直しだけ（yard）・直しと段 1 を建国から（on）・段 1 だけを 150 ターン目の後から（late）・今の
ままを揺らした物（jit）を、full 16 組で比べ、回す前に決めた合格線（tally.json）を判定する。

- 数える物は carriage_probe.py の <名前>.sh2.json（毎ターンの数と、造船所の記録）と、simulate の --out（崩れの数）
- 造船所の直しの線（yard_*）は、yard を now と比べる。契約を足した後（first の次）から最後まで
- 段 1 の線は、on と late を yard と比べる（どれも造船所の直しは入）。on は契約を足した後から、late は切り替えの次の
  ターンから最後まで（同じターンの yard と比べる）
- 線 10 は T201 から後（どの腕も同じ）、線 11 は on なら契約を足した後、late なら切り替えの後から見る
- 線 1 は、どちらも切の指紋（契約を足した世界は now、足さない世界は zero）を、差分を当てない土台で回した
  main-digests.json と比べる
- 揺れの幅は、jit と now の組ごとの差から出す（yard を元にした段 1 の線を読む時も、同じ幅を使う）
- 16 組のうち 1 つでも、その線で比べる腕の出力がなければ、保留（hold）にする
- 「揺れとの比べ」の表は、線が不合格の時に、差が揺れの内かを読むため（README「読み方」。合否は替えない）"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = re.compile(r"^sh4-(?P<arm>now|yard|on|late|jit|sell|zero)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)(?P<plain>-plain)?$")
ARMS = ("now", "yard", "on", "late", "jit")
BASE = "yard"  # 段 1 の線で比べる元
LABEL = {"now": "今のまま", "yard": "直しだけ", "on": "＋段 1", "late": "＋段 1 を途中から", "jit": "今のままの揺らし"}
PAIRS = 16
LAST = 50  # 「最後」に平均するターン数
WHO = ("own", "lent", "foreign")
UNDER = tuple(f"_{w}" for w in WHO)
CONTRACT, BLOC, FLEET, OUTPUT = "contract", "bloc", "fleet", "output"
FULL = 1600  # 船 1 隻が、往復を休まず走って 1 ターンに運べる重さ × 区画（800 トン × 4 区画 ÷ 2）
BUSY = "busy"
OUT_FROM, OUT_TURNS, OUT_SHIPS, OUT_SHARE = 200, 36, 10, 0.95  # 線 10: 見始め・続いてよいターン・船の数・出払い
STRANDED_TURNS = 24  # 線 11: 燃料切れが続いてよいターン
MIN_ORDERS = 100  # 造船所の直しの線: 今のままで頼んだ船がこれより少なければ決めない（隻）
SPANS = ((60, 150), (150, 300), (300, 500))  # 造船所の表の時期
GAP = 3  # 造船所を避けた月の続き: 間がこの月数までなら 1 つに数え、終わった後もこの月数まで、入った船と頼み直しを見る
AVOID = {"late": "期日", "input": "原料", "cost": "費用"}  # 造船所を避けたわけ
WHY = {
    "input_price": "材料が割高", "input": "材料が品切れ", "funds": "お金", "workers": "人", "engineers": "技術者", "no_grid": "送電網の外",
    "power": "停電", "electricity": "停電", "target": "操業目標", "starting": "動き出し", "equipment": "設備の傷み",
}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def ratio(a: float, b: float) -> float:
    return a / b if b else (1.0 if not a else math.inf)


class Run:
    """1 本の走り。"""

    def __init__(self, probe: dict, summary: dict) -> None:
        self.rows = probe["rows"]
        self.first, self.switch = probe["first"], probe["switch"]
        self.digests = probe["digests"]
        self.collapse = sum(((summary.get("collapse") or {}).get("counts") or {}).values())
        self.end = int(self.rows[-1]["t"])
        self.yards = [r for r in probe.get("yards", ()) if any(o[1] < o[0] for o in r[17])]  # 作り終えていない注文のある月
        self.avoided = [r for r in probe.get("avoided", ()) if r[0] > self.first]  # 造船所を避けた月
        self.events = probe.get("events", ())

    def halted(self, after: int, until: int | None = None) -> tuple[int, Counter]:
        """作り終えていない注文のある造船所の月と、止まった月のわけ。"""
        rows = [r for r in self.yards if after < r[0] <= (until or self.end)]
        return len(rows), Counter(halt_reason(r) for r in rows if r[4] <= 0)

    def add(self, key: str, after: int, until: int | None = None) -> float:
        until = until or self.end
        return sum(r.get(key, 0.0) for r in self.rows if after < r["t"] <= until)

    def last(self, key: str) -> float:
        """最後の LAST ターンの平均。"""
        return self.add(key, self.end - LAST) / LAST

    def cpi(self) -> float:
        row = self.rows[-1]
        return ratio(row.get("cpi", 0.0), row.get("cpi_n", 0.0))

    def share(self, kind: str, after: int) -> float:
        """荷（重さ × 区画）のうち外国の船の割合。"""
        return ratio_or_zero(self.add(f"{kind}_foreign", after), sum(self.add(f"{kind}_{w}", after) for w in WHO))


def ratio_or_zero(a: float, b: float) -> float:
    return a / b if b else 0.0


def halt_reason(row: list) -> str:
    """造船所の止まったわけ（画面のわけの頭）。"""
    if any(row[18]):
        return "差し押さえ・閉鎖"
    head = str(row[5] or "").split(":")[0]
    return WHY.get(head, head or "そのほか")


def longest(run: Run, after: int, test) -> tuple[int, int]:
    """after より後で、test を満たすターンが続いた一番長い数と、その最後のターン。"""
    best = streak = end = 0
    for r in run.rows:
        if r["t"] <= after:
            continue
        streak = streak + 1 if test(r) else 0
        if streak > best:
            best, end = streak, int(r["t"])
    return best, end


def all_out(run: Run) -> tuple[int, int]:
    """線 10: 世界の船が OUT_SHIPS 隻以上あり、その OUT_SHARE 以上が出払ったターンの一番長い続き。"""
    return longest(run, OUT_FROM, lambda r: r.get(FLEET, 0) >= OUT_SHIPS and r.get(BUSY, 0) >= OUT_SHARE * r[FLEET])


def stranded(run: Run, after: int) -> tuple[int, int]:
    """線 11: 安い売れ残りがあるのに燃料切れの船が 1 隻以上あるターンの一番長い続き。"""
    return longest(run, after, lambda r: r.get("stuck_cheap", 0) >= 1)


def start(run: Run) -> int:
    return run.first


def total(runs: list[Run], key: str, after) -> float:
    return sum(r.add(key, after(r)) for r in runs)


def foreign_share(runs: list[Run], kind: str, after) -> float:
    moved = {w: total(runs, f"{kind}_{w}", after) for w in WHO}
    return ratio_or_zero(moved["foreign"], sum(moved.values()))


def filled(runs: list[Run], after) -> float:
    return ratio_or_zero(total(runs, "filled", after), total(runs, "deals", after))


def unpaid(runs: list[Run], after) -> float:
    lost = total(runs, "contract_unpaid", after)
    paid = total(runs, "contract_foreign_paid", after) + total(runs, "contract_lent_paid", after)
    return ratio_or_zero(lost, lost + paid)


def wobble(pairs: list[tuple[Run, Run]], after) -> float:
    """何も直さずに揺らした時の、圏の荷の外国の船の割合の差（組ごと）の標準誤差。"""
    gaps = [j.share("bloc", after(j)) - o.share("bloc", after(o)) for o, j in pairs]
    return statistics.stdev(gaps) / math.sqrt(len(gaps)) if len(gaps) > 1 else math.inf


def grown(off: list[Run], new: list[Run]) -> tuple[bool, str]:
    """線 7 と、造船所の直しの同じ線: 崩れ・産出・人口・物価。"""
    collapse = sum(n.collapse for n in new) - sum(o.collapse for o in off)
    output = ratio(sum(n.last("output") for n in new), sum(o.last("output") for o in off))
    people = ratio(sum(n.rows[-1]["population"] for n in new), sum(o.rows[-1]["population"] for o in off))
    cpi = statistics.median(ratio(n.cpi(), o.cpi()) for o, n in zip(off, new, strict=True))
    return (
        collapse <= 30 and output >= 0.98 and people >= 0.98 and cpi <= 1.05,
        f"崩れ {collapse:+d}・実質の産出 {output:.4f} 倍・人口 {people:.4f} 倍・物価の中央の値 {cpi:.4f} 倍",
    )


def yard_lines(verdicts: dict, now: list[Run], new: list[Run]) -> None:
    """造船所の直し（FX-117）の線。"""
    placed, late = ([total(rs, f"ev_{k}", start) for rs in (now, new)] for k in ("placed", "late"))
    a, b = (ratio_or_zero(late[i], placed[i]) for i in (0, 1))
    enough = placed[0] >= MIN_ORDERS
    note = f"期日に届かず取り消した船 {late[0]:.0f}/{placed[0]:.0f} 隻（{a:.1%}）→ {late[1]:.0f}/{placed[1]:.0f} 隻（{b:.1%}）"
    verdicts["yard_late"] = (b <= a / 2 if enough else None, note)
    found = [[r.halted(r.first) for r in rs] for rs in (now, new)]
    months = [sum(n for n, _ in rows) for rows in found]
    dear = [sum(c["材料が割高"] for _, c in rows) for rows in found]
    a, b = (ratio_or_zero(dear[i], months[i]) for i in (0, 1))
    note = f"注文のある造船所の月のうち、材料が割高で止まった月 {dear[0]}/{months[0]}（{a:.1%}）→ {dear[1]}/{months[1]}（{b:.1%}）"
    verdicts["yard_dear"] = (b <= a / 2 if enough else None, note)
    verdicts["yard_growth"] = grown(now, new)


def common(
    verdicts: dict, prefix: str, keys: list[str], off: list[Run], new: list[Run], shaken: list[tuple[Run, Run]], after
) -> None:
    """建国から入と途中から入で共通の線（3・5・7・8a・8b・10・11）。"""
    a, b = filled(off, after), filled(new, after)
    verdicts[f"{prefix}filled"] = (b - a >= -0.02, f"達成率 {a:.2%} → {b:.2%}（差 {100 * (b - a):+.2f} ポイント）")
    gap = statistics.mean(n.share("bloc", after(n)) - o.share("bloc", after(o)) for o, n in zip(off, new, strict=True))
    se = wobble(shaken, after)
    limit = max(0.01, 2 * se)
    verdicts[f"{prefix}bloc"] = (
        gap <= limit,
        f"圏の荷の外国の船の割合の差の平均 {100 * gap:+.2f} ポイント（許す幅 {100 * limit:.2f}。揺れの標準誤差 {100 * se:.2f}）",
    )
    verdicts[f"{prefix}growth"] = grown(off, new)
    for name, key, least, what in (("sailing", BUSY, 0.9, "海に出ている船"), ("fleet", FLEET, 0.7, "船の数")):
        was, got = sum(o.last(key) for o in off), sum(n.last(key) for n in new)
        verdicts[f"{prefix}{name}"] = (
            ratio(got, was) >= least,
            f"最後の {LAST} ターンの{what} {was:.1f} → {got:.1f}（{ratio(got, was):.3f} 倍）",
        )
    rows = [(all_out(n)[0], all_out(o)[0], k) for k, o, n in zip(keys, off, new, strict=True)]
    bad = [k for n, o, k in rows if n > OUT_TURNS >= o]
    ordered = total(new, "call_orders", after)
    top = "・".join(f"{k} {n}（直しだけ {o}）" for n, o, k in sorted(rows, reverse=True)[:3])
    verdicts[f"{prefix}allout"] = (
        None if ordered <= 0 else not bad,
        f"一番長い続き {top}。SH-24 で数えた国が頼んだ船 {ordered:.0f} 隻" + (f"。線を超えた組 {'・'.join(bad)}" if bad else ""),
    )
    rows = [(stranded(n, after(n))[0], stranded(o, after(o))[0], k) for k, o, n in zip(keys, off, new, strict=True)]
    top = "・".join(f"{k} {n}（直しだけ {o}）" for n, o, k in sorted(rows, reverse=True)[:3])
    verdicts[f"{prefix}stranded"] = (max(n for n, _, _ in rows) <= STRANDED_TURNS, f"一番長い続き {top}")


def effects(off: list[Run], new: list[Run], after) -> dict[str, list[float]]:
    """線 2〜5・7・8 の数の、組ごとの分。足すと、16 組をまとめた差になる。"""
    n = len(off)

    def sized(f) -> list[float]:
        """16 組の合計どうしの差（元の合計に対する %）。"""
        base = sum(f(o) for o in off)
        return [100 * ratio_or_zero(f(x) - f(o), base) for o, x in zip(off, new, strict=True)]

    def even(f) -> list[float]:
        """組ごとの差の平均。"""
        return [f(o, x) / n for o, x in zip(off, new, strict=True)]

    deals = [total(rs, "deals", after) for rs in (off, new)]
    return {
        "契約の荷の外国の船の割合（ポイント）": even(lambda o, x: 100 * (x.share(CONTRACT, after(x)) - o.share(CONTRACT, after(o)))),
        "契約の達成率（ポイント）": [
            100 * (ratio_or_zero(total([x], "filled", after), deals[1]) - ratio_or_zero(total([o], "filled", after), deals[0]))
            for o, x in zip(off, new, strict=True)
        ],
        "圏の荷の外国の船の割合（ポイント）": even(lambda o, x: 100 * (x.share(BLOC, after(x)) - o.share(BLOC, after(o)))),
        "崩れ（件、16 組の合計）": [float(x.collapse - o.collapse) for o, x in zip(off, new, strict=True)],
        "実質の産出（%、最後の 50 ターン）": sized(lambda r: r.last(OUTPUT)),
        "人口（%、最後のターン）": sized(lambda r: r.rows[-1]["population"]),
        "物価（%、最後のターンの平均）": even(lambda o, x: 100 * (ratio(x.cpi(), o.cpi()) - 1)),
        "海に出ている船（%、最後の 50 ターン）": sized(lambda r: r.last(BUSY)),
        "船の数（%、最後の 50 ターン）": sized(lambda r: r.last(FLEET)),
    }


def joined(parts: list[float]) -> tuple[float, float]:
    """16 組をまとめた差と、その標準誤差（組ごとの散らばりから）。"""
    return sum(parts), math.sqrt(len(parts)) * statistics.stdev(parts)


def shakes(runs: dict[str, dict[str, Run]]) -> list[str]:
    """揺れとの比べ: 入・途中から入・揺らしの、切との差と、揺らしの差から出した標準誤差の 2 倍。"""
    keys = sorted(set.intersection(*(set(runs[a]) for a in ARMS))) if all(runs[a] for a in ARMS) else []
    if len(keys) < 2:
        return []
    now, off, on, late, jit = ([runs[a][k] for k in keys] for a in ARMS)
    first, switched = start, (lambda r: r.switch)
    whole = [effects(now, off, first), effects(off, on, first), effects(now, jit, first)]
    after = [effects(off, late, switched), effects(now, jit, switched)]
    lines = [
        "",
        "## 揺れとの比べ（線が不合格の時に、README の「読み方」で使う。合否は替えない）",
        "",
        "| 数えた物 | 直しだけ − 今のまま | ＋段 1 − 直しだけ | 揺らし − 今のまま | 揺れの標準誤差の 2 倍 | 途中から − 直しだけ（切り替えの後） | 揺らし（同じターン） | 同 2 倍 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name in whole[0]:
        cells = []
        for *new, shaken in (whole, after):
            b, se = joined(shaken[name])
            cells += [f"{joined(x[name])[0]:+.2f}" for x in new] + [f"{b:+.2f}", f"{2 * se:.2f}"]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return lines


def judge(runs: dict[str, dict[str, Run]], zero: dict[str, Run], main_digests: dict | None) -> dict:
    out: dict[str, tuple[bool | None, str]] = {}
    if main_digests is None or not zero or set(zero) != set(main_digests):
        out["same"] = (None, "比べる指紋がそろっていない")
    else:
        bad = [k for k, r in zero.items() if r.digests != main_digests[k]]
        out["same"] = (not bad, f"{len(zero)} 本のうち違う物 {len(bad)} 本" + (f"（{'・'.join(bad)}）" if bad else ""))
    keys = sorted(set.intersection(*(set(runs[a]) for a in ARMS))) if all(runs[a] for a in ARMS) else []
    if len(keys) < PAIRS:
        for name in (line["id"] for line in load(HERE / "tally.json")["lines"] if line["id"] != "same"):
            out[name] = (None, f"そろった組が {len(keys)} 組しかない")
        return out
    now, off, on, late, jit = ([runs[a][k] for k in keys] for a in ARMS)
    first, switched = start, (lambda r: r.switch)
    yard_lines(out, now, off)
    a, b = foreign_share(off, "contract", first), foreign_share(on, "contract", first)
    out["target"] = (None if a < 0.10 else b <= a / 2, f"契約の荷の外国の船の割合 {a:.1%} → {b:.1%}")
    a, b = unpaid(off, first), unpaid(on, first)
    out["unpaid"] = (None if a < 0.01 else b <= a / 4, f"払えなかった運賃の割合 {a:.2%} → {b:.2%}")
    share = ratio_or_zero(total(on, "stuck_cheap", first), total(on, "free", first))
    out["fuel"] = (share <= 0.01, f"安い売れ残りがあるのに燃料切れの船は、空いた船の {share:.2%}（直しだけは {ratio_or_zero(total(off, 'stuck_cheap', first), total(off, 'free', first)):.2%}）")
    shaken = list(zip(now, jit, strict=True))
    common(out, "", keys, off, on, shaken, first)
    common(out, "late_", keys, off, late, shaken, switched)
    return out


def yard_table(runs: dict[str, dict[str, Run]]) -> list[str]:
    """頼んだ船・届いた船と、注文のある造船所の止まった割合（契約を足した後から最後まで。合否には使わない）。"""
    keys = sorted(set.intersection(*(set(runs[a]) for a in ("now", "yard"))))
    if not keys:
        return []
    causes = ("材料が割高", "材料が品切れ", "お金", "人", "送電網の外", "停電")
    lines = [
        f"## 造船所の直しの見どころ（{len(keys)} 組の合計。合否には使わない）",
        "",
        "| 腕 | 頼んだ船 | 届いた船 | 期日に届かず取り消し | 払えず取り消し | 注文のある造船所の月 | 止まった % | "
        + " | ".join(f"{c} %" for c in causes)
        + " | そのほか % |",
        "|---|" + "---|" * (7 + len(causes)),
    ]
    for a in ("now", "yard", "jit"):
        rs = [runs[a][k] for k in keys if k in runs[a]]
        placed, delivered, late, unpaid_ = (total(rs, f"ev_{k}", start) for k in ("placed", "delivered", "late", "unpaid"))
        found = [r.halted(r.first) for r in rs]
        months, halted = sum(n for n, _ in found), sum((c for _, c in found), Counter())
        rest = sum(halted.values()) - sum(halted[c] for c in causes)
        part = [f"{100 * ratio_or_zero(v, months):.1f}" for v in (sum(halted.values()), *(halted[c] for c in causes), rest)]
        lines.append(
            f"| {LABEL[a]} | {placed:.0f} | {delivered:.0f}（{ratio_or_zero(delivered, placed):.0%}） | {late:.0f}（{ratio_or_zero(late, placed):.0%}）"
            f" | {unpaid_:.0f} | {months} | " + " | ".join(part) + " |"
        )
    return [*lines, ""]


def spells(run: Run) -> list[dict]:
    """造船所があるのにどこにも頼めず、市場で船を買う形に戻った続き（国ごと）。"""
    groups: list[list[list]] = []
    last: dict[int, list[list]] = {}  # 国 → 今の続き
    for r in run.avoided:
        group = last.get(r[1])
        if group is None or r[0] - group[-1][0] > GAP:
            group = last[r[1]] = []
            groups.append(group)
        group.append(r)
    happened: dict[tuple[int, str], list[tuple[int, float]]] = {}
    for t, i, kind, qty, *_ in run.events:
        happened.setdefault((i, kind), []).append((t, qty))
    out = []
    for g in groups:
        first, end, i = g[0][0], g[-1][0], g[0][1]
        why = {w[0] for r in g for w in r[2]}
        out.append({
            "why": why.pop() if len(why) == 1 else "mixed",
            "months": end - first + 1,
            "want": g[0][3],
            "joined": sum(q for t, q in happened.get((i, "joined"), ()) if first <= t <= end + GAP),
            "fleet": g[-1][4] - g[0][4],
            "again": any(end < t <= end + GAP for t, _ in happened.get((i, "placed"), ())),
        })
    return out


def avoid_table(runs: dict[str, dict[str, Run]]) -> list[str]:
    """造船所を避けた間に、船団に入る船が細っていないか（ネオンの見直し #10051 の勧め。合否には使わない）。"""
    keys = sorted(set.intersection(*(set(runs[a]) for a in ARMS)))
    if not any(runs[a][k].avoided for a in ARMS for k in keys):
        return []
    lines = [
        f"## 造船所を避けて、市場で船を買う形に戻った国（{len(keys)} 組の合計。契約を足した後から。合否には使わない）",
        "",
        "造船所はあるのに、どこにも頼めなかった月。わけは、期日 = 期日に届けられずに取り消したばかり、原料 = 1 隻を造る原料の当てがない、"
        f"費用 = 造る費用が海運業の払う上限より高い（FX-110。直しが切の腕にもある）。間が {GAP} か月までの続きは 1 つに数える。",
        "",
        "| 腕 | 船団に入った船（うち造船所から） | 解いた船 | 最後の 50 ターンの船 | わけ | 続き | 月（平均・一番長い） | 避け始めに足りない船 | その間と後 3 か月に船団に入った船 | その間の船団の増減 | 後 3 か月に造船所へ頼んだ % |",
        "|---|" + "---|" * 10,
    ]
    for a in ARMS:
        rs = [runs[a][k] for k in keys]
        joined, delivered, scrapped = (total(rs, f"ev_{k}", start) for k in ("joined", "delivered", "scrapped"))
        head = f"| {LABEL[a]} | {joined:.0f}（{delivered:.0f}） | {scrapped:.0f} | {sum(r.last(FLEET) for r in rs):.0f} |"
        found = [s for r in rs for s in spells(r)]
        for why in ("late", "input", "cost", "mixed", None):
            part = [s for s in found if why is None or s["why"] == why]
            if not part and why is not None:
                continue
            n = len(part)
            months = [s["months"] for s in part]
            lines.append(
                f"{head} {'全部' if why is None else AVOID.get(why, '混ざる')} | {n} | {ratio_or_zero(sum(months), n):.1f}・{max(months, default=0)}"
                f" | {sum(s['want'] for s in part):.0f} | {sum(s['joined'] for s in part):.1f} | {sum(s['fleet'] for s in part):+.1f}"
                f" | {100 * ratio_or_zero(sum(s['again'] for s in part), n):.0f} |"
            )
    lines += [
        "",
        "原料の当てがないと見た造船所の月（一番足りない原料ごと。当て = 手元の分 ＋ 全力で造る間に島で買える分）:",
        "",
        "| 腕 | 原料 | 造船所の月 | うち前のターンの売りが 0 % | 当て ÷ 要る量（真ん中） |",
        "|---|---|---|---|---|",
    ]
    for a in ARMS:
        short: dict[str, list[tuple[bool, float]]] = {}
        for k in keys:
            for r in runs[a][k].avoided:
                for why, *w in r[2]:
                    if why == "input":
                        short.setdefault(w[0], []).append((w[2] <= 0, ratio_or_zero(w[1] + w[2], w[3])))
        for good, rows in sorted(short.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            none = 100 * sum(z for z, _ in rows) / len(rows)
            lines.append(f"| {LABEL[a]} | {good} | {len(rows)} | {none:.0f} | {statistics.median(v for _, v in rows):.2f} |")
    return [*lines, ""]


def tables(runs: dict[str, dict[str, Run]]) -> list[str]:
    keys = sorted(set().union(*(set(runs[a]) for a in ARMS)))
    lines = yard_table(runs) + avoid_table(runs) + [
        "## 組ごと（今のまま → 直しだけ → ＋段 1 → ＋段 1 を途中から）",
        "",
        "| 組 | 契約の荷の外国の船 % | 圏の荷の外国の船 % | 達成率 % | 払えない運賃 % | 崩れ | 実質の産出（倍） | 船（最後の 50 ターン） | 海に出ている船（同じ） |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    show = ("now", "yard", "on", "late")
    for k in keys:
        row = [runs[a].get(k) for a in show]

        def cell(f, row=row) -> str:
            return " → ".join("-" if r is None else f(r) for r in row)

        base = runs[BASE].get(k)
        lines.append(
            f"| {k} | {cell(lambda r: f'{100 * r.share(CONTRACT, r.first):.1f}')}"
            f" | {cell(lambda r: f'{100 * r.share(BLOC, r.first):.1f}')}"
            f" | {cell(lambda r: f'{100 * filled([r], start):.1f}')}"
            f" | {cell(lambda r: f'{100 * unpaid([r], start):.1f}')}"
            f" | {cell(lambda r: str(r.collapse))}"
            f" | {cell(lambda r: f'{ratio(r.last(OUTPUT), base.last(OUTPUT)):.3f}' if base else '-')}"
            f" | {cell(lambda r: f'{r.last(FLEET):.1f}')} | {cell(lambda r: f'{r.last(BUSY):.1f}')} |"
        )
    lines += [
        "",
        "## 一番長く続いたターン（今のまま・直しだけ・＋段 1・＋段 1 を途中から・揺らし。かっこは終わりのターン）",
        "",
        "| 組 | 船が出払った（線 10、T201 から） | 安い売れ残りがあるのに燃料切れの船（線 11。契約を足した後から） |",
        "|---|---|---|",
    ]
    for k in keys:
        row = [runs[a].get(k) for a in ARMS]
        cells = [
            "・".join("-" if r is None else "{} ({})".format(*f(r)) if f(r)[0] else "0" for r in row)
            for f in (all_out, lambda r: stranded(r, r.first))
        ]
        lines.append(f"| {k} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## 場面ごと（今のまま → 直しだけ → ＋段 1 → ＋段 1 を途中から。割合は、その場面の組をまとめて数える）",
        "",
        "| 場面 | 契約の荷の外国の船 % | 圏の荷の外国の船 % | 達成率 % | 契約の荷 ÷ 船（休まず使った隻数、%） | 船（最後の 50 ターン） |",
        "|---|---|---|---|---|---|",
    ]
    for scene in sorted({k.rsplit("-s", 1)[0] for k in keys}):
        groups = [[r for k, r in runs[a].items() if k.rsplit("-s", 1)[0] == scene] for a in show]

        def each(f, groups=groups) -> str:
            return " → ".join(f(rs) if rs else "-" for rs in groups)

        lines.append(
            f"| {scene} | {each(lambda rs: f'{100 * foreign_share(rs, CONTRACT, start):.1f}')}"
            f" | {each(lambda rs: f'{100 * foreign_share(rs, BLOC, start):.1f}')}"
            f" | {each(lambda rs: f'{100 * filled(rs, start):.1f}')}"
            f" | {each(lambda rs: f'{100 * ratio_or_zero(sum(total(rs, CONTRACT + w, start) for w in UNDER) / FULL, total(rs, FLEET, start)):.1f}')}"
            f" | {each(lambda rs: f'{sum(r.last(FLEET) for r in rs):.1f}')} |"
        )
    lines += ["", "## 合計（参考の欄）", "", "| 数えた物 | " + " | ".join(LABEL[a] for a in ARMS) + " |", "|---|" + "---|" * len(ARMS)]
    first = start

    def why(rs: list[Run]) -> str:
        names = sorted({k for r in rs for row in r.rows for k in row if k.startswith("whyn_")})
        deals = total(rs, "deals", first)
        return "・".join(f"{n[5:]} {100 * ratio_or_zero(total(rs, n, first), deals):.2f}" for n in names)

    def split(rs: list[Run], kind: str) -> str:
        moved = [total(rs, f"{kind}_{w}", first) for w in WHO]
        return "・".join(f"{100 * ratio_or_zero(v, sum(moved)):.1f}" for v in moved)

    def per_turn(rs: list[Run], key: str) -> float:
        """1 ターンの平均の、組の合計。"""
        return sum(ratio_or_zero(r.add(key, first(r)), r.end - r.first) for r in rs)

    def parts(rs: list[Run], head: str, names: tuple[str, ...]) -> str:
        found = [total(rs, head + n, first) for n in names]
        return "・".join(f"{100 * ratio_or_zero(v, sum(found)):.1f}" for v in found)

    rows = [
        ("組の数", lambda rs: str(len(rs))),
        ("契約の荷を運んだ船（自国・ほかの国・外国 %）", lambda rs: split(rs, "contract")),
        ("圏の荷を運んだ船（同じ）", lambda rs: split(rs, "bloc")),
        ("契約の荷（重さ × 区画、億）", lambda rs: f"{sum(total(rs, f'contract_{w}', first) for w in WHO) / 1e8:.3f}"),
        ("達成率の足りない分のわけ（約束に対する %）", why),
        ("外国の船に払った運賃 ÷ 物価（億）", lambda rs: f"{total(rs, 'foreign_freight', first) / 1e8:,.2f}"),
        ("借りた船に払った運賃 ÷ 物価（億）＝ 貸した国の収入", lambda rs: f"{total(rs, 'charter_paid', first) / 1e8:,.2f}"),
        ("取り分けた荷（1 ターンの平均、トン）", lambda rs: f"{ratio_or_zero(total(rs, 'reserved', first), sum(r.end - r.first for r in rs)):,.1f}"),
        ("自分の船が、ほかの国の空いた船より高くついた荷の割合 %", lambda rs: f"{100 * ratio_or_zero(total(rs, 'own_dearer', first), total(rs, 'own_seen', first)):.1f}"),
        ("燃料切れで出られない船 ÷ 空いた船 %", lambda rs: f"{100 * ratio_or_zero(total(rs, 'stuck', first), total(rs, 'free', first)):.2f}"),
        ("船の使われ方（出ている ÷ 持っている %）", lambda rs: f"{100 * ratio_or_zero(total(rs, 'busy', first), total(rs, 'fleet', first)):.1f}"),
        ("契約の約束・届いた荷（1 ターンの平均、トン）", lambda rs: "・".join(f"{ratio_or_zero(total(rs, k, first), sum(r.end - r.first for r in rs)):,.0f}" for k in ("want", "got"))),
        ("港のある島 × ターンのうち、力の 95% を超えた分・沖で待つ荷が力 1 ターン分を超えた分 %", lambda rs: "・".join(f"{100 * ratio_or_zero(total(rs, k, first), total(rs, 'ports', first)):.1f}" for k in ("port_full", "port_jam"))),
        ("沖で待つ荷（契約・圏。1 ターンの平均、トン）", lambda rs: "・".join(f"{ratio_or_zero(total(rs, k, first), sum(r.end - r.first for r in rs)):,.1f}" for k in ("wait_contract", "wait_bloc"))),
        ("沖の荷がふさぐ船（自分・借りた。1 ターンの平均、隻）", lambda rs: "・".join(f"{ratio_or_zero(total(rs, k, first), sum(r.end - r.first for r in rs)):.2f}" for k in ("wait_ships_own", "wait_ships_lent"))),
        ("持ち主が海運業に入れたお金 ÷ 物価（億）・うち船を頼んでいない分", lambda rs: "・".join(f"{total(rs, k, first) / 1e8:,.2f}" for k in ("inject", "inject_no_order"))),
        ("船が足りない印の島 × ターン・市場で船を買いたい島 × ターン（造船所のない島だけ）", lambda rs: f"{total(rs, 'short_flag', first):,.0f}・{total(rs, 'wanted', first):,.0f}"),
        ("最後の 50 ターンの船の使われ方（出ている ÷ 持っている %）", lambda rs: f"{100 * ratio_or_zero(sum(r.last('busy') for r in rs), sum(r.last(FLEET) for r in rs)):.1f}"),
        ("最後の 50 ターンの、足りない船・造船所に頼んで届いていない船・足りないのに頼めていない船（隻、組の合計）", lambda rs: "・".join(f"{sum(r.last(k) for r in rs):,.1f}" for k in ("short_ships", "ordered", "not_ordered"))),
        ("最後の 50 ターンの、注文を受ける造船所のある島（組の合計）", lambda rs: f"{sum(r.last('yard_islands') for r in rs):,.1f}"),
        ("輸入 ÷ 物価（億）", lambda rs: f"{total(rs, 'imports', first) / 1e8:,.1f}"),
        ("商社の輸入のうち外貨で止まった割合 %", lambda rs: f"{100 * ratio_or_zero(total(rs, 'flow_money', first), total(rs, 'flow', first)):.1f}"),
        ("物価で割った GDP（最後の 50 ターン、億）", lambda rs: f"{sum(r.last('gdp') for r in rs) / 1e8:,.1f}"),
        ("実質の産出（最後の 50 ターン、億）", lambda rs: f"{sum(r.last('output') for r in rs) / 1e8:,.1f}"),
        ("崩れ", lambda rs: str(sum(r.collapse for r in rs))),
        ("船を頼めない国の足りない船（1 ターンの平均、隻、組の合計）: 数える先があった・なかった", lambda rs: "・".join(f"{per_turn(rs, k):.2f}" for k in ("call_found", "call_nobody"))),
        ("船を頼めないわけ %（海運業なし・建設中・止まった・取り消しの後・注文なし）", lambda rs: parts(rs, "call_", ("none", "building", "stopped", "failed", "no_order"))),
        ("数える先がないわけ %（貸す国なし・頼める造船所なし・船が空いている・運賃が高い）", lambda rs: parts(rs, "nobody_", ("no_lender", "no_yard", "idle", "dear"))),
        ("数える先がない分のうち、95% 以上が出ているのに 1/100 隻を超える空きで外れた国がある分 %", lambda rs: f"{100 * ratio_or_zero(total(rs, 'nobody_almost_full', first), total(rs, 'call_nobody', first)):.1f}"),
        ("数えられた国 × ターン・その国が頼んだ船（隻）", lambda rs: "・".join(f"{total(rs, k, first):,.0f}" for k in ("call_islands", "call_orders"))),
        ("船の注文（隻）: 頼んだ・届いた・期日に届かず取り消し・払えず取り消し（買い手の倒産も）", lambda rs: "・".join(f"{total(rs, f'ev_{k}', first):,.0f}" for k in ("placed", "delivered", "late", "unpaid"))),
        ("船団に入った船（市場で買った分も）・寿命で解いた船（隻）", lambda rs: "・".join(f"{total(rs, f'ev_{k}', first):,.0f}" for k in ("joined", "scrapped"))),
        ("板寄せの後に買い足した燃料（隻 × ターン）・うち SH-25 で買えた分・SH-25 が働いた島 × ターン", lambda rs: "・".join(f"{total(rs, k, first):,.1f}" for k in ("late_fuel", "sh25_fuel", "sh25_islands"))),
    ]
    whole = [k for k in keys if all(k in runs[a] for a in ARMS)]
    for name, f in rows:
        lines.append(f"| {name} | " + " | ".join(f([runs[a][k] for k in whole]) if whole else "-" for a in ARMS) + " |")
    lines += [
        "",
        "## 作り終えていない注文のある造船所の月（時期ごと。止まったわけは多い順に 5 つ）",
        "",
        "| 腕 | 時期 | 月 | 止まった % | 1 割に届かない % | 止まったわけ（月） |",
        "|---|---|---|---|---|---|",
    ]
    for a in ARMS:
        for lo, hi in SPANS:
            rows = [r for k in whole for r in runs[a][k].yards if lo < r[0] <= hi]
            halted = Counter(halt_reason(r) for r in rows if r[4] <= 0)
            slow = sum(0 < r[4] < 100 for r in rows)
            reasons = "・".join(f"{k} {v}" for k, v in halted.most_common(5)) or "-"
            lines.append(
                f"| {LABEL[a]} | T{lo + 1}〜{hi} | {len(rows)} | {100 * ratio_or_zero(sum(halted.values()), len(rows)):.0f}"
                f" | {100 * ratio_or_zero(slow, len(rows)):.0f} | {reasons} |"
            )
    return lines


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    man = load(Path(args.manifest))
    base = Path(man.get("work_dir") or Path(args.manifest).resolve().parent)
    runs: dict[str, dict[str, Run]] = {a: {} for a in (*ARMS, "sell")}
    zero: dict[str, Run] = {}
    for name, info in sorted(man["runs"].items()):
        m = NAME.match(name)
        if not m:
            continue
        files = [base / p for p in info.get("artifacts", {}).values()]
        probe = next((p for p in files if p.name.endswith(".sh2.json") and p.exists()), None)
        summary = next((p for p in files if p.name.endswith(".json") and not p.name.endswith(".sh2.json") and p.exists()), None)
        if probe is None or summary is None:
            continue
        run = Run(load(probe), load(summary))
        key = f"{m['scenario']}-s{m['seed']}"
        if m["arm"] == "zero":
            zero[key + (m["plain"] or "")] = run
        else:
            runs[m["arm"]][key] = run
    zero |= {k: runs["now"][k] for k in ("plan-s1", "open-s1") if k in runs["now"]}
    known = HERE / "main-digests.json"
    verdicts = judge(runs, zero, load(known) if known.exists() else None)
    declared = [line["id"] for line in load(HERE / "tally.json")["lines"]]
    assert sorted(declared) == sorted(verdicts), (declared, sorted(verdicts))
    lines = tables(runs) + shakes(runs)
    whole = sorted(set.intersection(*(set(runs[a]) for a in ARMS)))
    if whole:  # 1 回目の線 8（0.9 倍以上）の数。合否には使わない
        was = sum(runs[BASE][k].last(FLEET) for k in whole)
        seen = "、".join(f"{LABEL[a]} {ratio(sum(runs[a][k].last(FLEET) for k in whole), was):.3f} 倍" for a in ("on", "late"))
        lines += ["", f"参考: 1 回目の線 8（世界の船の数が、段 1 が切の時の 0.9 倍以上）の数は、{seen}（{len(whole)} 組）。"]
    if runs["sell"]:
        lines += ["", "## 契約の 3 つに 1 つを売り手が運ぶ形（記録だけ）", "", "| 組 | 契約の荷（自国・ほかの国・外国 %） | 達成率 % |", "|---|---|---|"]
        for k, r in sorted(runs["sell"].items()):
            moved = [r.add(f"contract_{w}", r.first) for w in WHO]
            lines.append(f"| {k} | {'・'.join(f'{100 * ratio_or_zero(v, sum(moved)):.1f}' for v in moved)} | {100 * filled([r], lambda x: x.first):.1f} |")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    word = {True: "pass", False: "fail", None: "hold"}
    result = {"lines": [{"id": i, "verdict": word[verdicts[i][0]], "note": verdicts[i][1]} for i in declared]}
    (out / "tally-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

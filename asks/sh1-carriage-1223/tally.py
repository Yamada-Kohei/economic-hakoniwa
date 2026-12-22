"""契約の荷の船（trade.contract_carriage、設計書 19 の段 1）の測りの集計。

切（off）・建国から入（on）・150 ターン目の後から入（late）・切のまま揺らした物（jit）を、full 16 組で比べ、回す前に
決めた合格線（tally.json）を判定する。

- 数える物は carriage_probe.py の <名前>.sh1.json（毎ターンの数）と、simulate の --out（崩れの数）
- on の線は、契約を足した後（first の次）から最後まで。late の線は、切り替えの次のターンから最後までを、同じターンの
  off と比べる
- 線 1 は、切の指紋（契約を足した世界は off、足さない世界は zero）を、差分を当てない土台で回した
  main-digests.json と比べる
- 16 組のうち 1 つでも、その線で比べる腕の出力がなければ、保留（hold）にする
- 「揺れとの比べ」の表は、線が不合格の時に、差が揺れの内かを読むため（README「読み方」。合否は替えない）"""

from __future__ import annotations

import argparse
import json
import math
import re
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = re.compile(r"^sh1-(?P<arm>off|on|late|jit|sell|zero)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)(?P<plain>-plain)?$")
ARMS = ("off", "on", "late", "jit")
LABEL = {"off": "切", "on": "入", "late": "途中から入", "jit": "揺らし"}
PAIRS = 16
LAST = 50  # 「最後」に平均するターン数
WHO = ("own", "lent", "foreign")
UNDER = tuple(f"_{w}" for w in WHO)
CONTRACT, BLOC, FLEET, OUTPUT = "contract", "bloc", "fleet", "output"
FULL = 1600  # 船 1 隻が、往復を休まず走って 1 ターンに運べる重さ × 区画（800 トン × 4 区画 ÷ 2）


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


def common(verdicts: dict, prefix: str, off: list[Run], new: list[Run], jit: list[Run], after) -> None:
    """建国から入と途中から入で共通の線（3・5・7・8）。"""
    a, b = filled(off, after), filled(new, after)
    verdicts[f"{prefix}filled"] = (b - a >= -0.02, f"達成率 {a:.2%} → {b:.2%}（差 {100 * (b - a):+.2f} ポイント）")
    gap = statistics.mean(n.share("bloc", after(n)) - o.share("bloc", after(o)) for o, n in zip(off, new, strict=True))
    se = wobble(list(zip(off, jit, strict=True)), after)
    limit = max(0.01, 2 * se)
    verdicts[f"{prefix}bloc"] = (
        gap <= limit,
        f"圏の荷の外国の船の割合の差の平均 {100 * gap:+.2f} ポイント（許す幅 {100 * limit:.2f}。揺れの標準誤差 {100 * se:.2f}）",
    )
    collapse = sum(n.collapse for n in new) - sum(o.collapse for o in off)
    output = ratio(sum(n.last("output") for n in new), sum(o.last("output") for o in off))
    people = ratio(sum(n.rows[-1]["population"] for n in new), sum(o.rows[-1]["population"] for o in off))
    cpi = statistics.median(ratio(n.cpi(), o.cpi()) for o, n in zip(off, new, strict=True))
    verdicts[f"{prefix}growth"] = (
        collapse <= 30 and output >= 0.98 and people >= 0.98 and cpi <= 1.05,
        f"崩れ {collapse:+d}・実質の産出 {output:.4f} 倍・人口 {people:.4f} 倍・物価の中央の値 {cpi:.4f} 倍",
    )
    fleet = ratio(sum(n.last("fleet") for n in new), sum(o.last("fleet") for o in off))
    verdicts[f"{prefix}fleet"] = (
        fleet >= 0.9,
        f"最後の {LAST} ターンの船の数 {sum(o.last('fleet') for o in off):.1f} → {sum(n.last('fleet') for n in new):.1f}"
        f"（{fleet:.3f} 倍）",
    )


def effects(off: list[Run], new: list[Run], after) -> dict[str, tuple[list[float], list[float]]]:
    """線 2〜5・7・8 の数の、組ごとの差と重さ（重さを掛けて足すと、16 組をまとめた差になる）。"""
    n = len(off)
    even = [1 / n] * n
    deals = [total([o], "deals", after) for o in off]

    def sized(f) -> tuple[list[float], list[float]]:
        """切に対する割合（%）。組の大きさで重さを付ける。"""
        base = [f(o) for o in off]
        return (
            [100 * (ratio(f(x), b) - 1) for x, b in zip(new, base, strict=True)],
            [ratio_or_zero(b, sum(base)) for b in base],
        )

    return {
        "契約の荷の外国の船の割合（ポイント）": (
            [100 * (x.share(CONTRACT, after(x)) - o.share(CONTRACT, after(o))) for o, x in zip(off, new, strict=True)],
            even,
        ),
        "契約の達成率（ポイント）": (
            [100 * (filled([x], after) - filled([o], after)) for o, x in zip(off, new, strict=True)],
            [ratio_or_zero(d, sum(deals)) for d in deals],
        ),
        "圏の荷の外国の船の割合（ポイント）": (
            [100 * (x.share(BLOC, after(x)) - o.share(BLOC, after(o))) for o, x in zip(off, new, strict=True)],
            even,
        ),
        "崩れ（件、16 組の合計）": ([x.collapse - o.collapse for o, x in zip(off, new, strict=True)], [1.0] * n),
        "実質の産出（%、最後の 50 ターン）": sized(lambda r: r.last(OUTPUT)),
        "人口（%、最後のターン）": sized(lambda r: r.rows[-1]["population"]),
        "物価（%、最後のターンの平均）": (
            [100 * (ratio(x.cpi(), o.cpi()) - 1) for o, x in zip(off, new, strict=True)],
            even,
        ),
        "船の数（%、最後の 50 ターン）": sized(lambda r: r.last(FLEET)),
    }


def joined(gaps: list[float], weights: list[float]) -> tuple[float, float]:
    """16 組をまとめた差と、その標準誤差（組ごとの散らばりから）。"""
    n = len(gaps)
    mean = sum(gaps) / n
    spread = sum((w * (g - mean)) ** 2 for g, w in zip(gaps, weights, strict=True))
    return sum(g * w for g, w in zip(gaps, weights, strict=True)), math.sqrt(spread * n / max(1, n - 1))


def shakes(runs: dict[str, dict[str, Run]]) -> list[str]:
    """揺れとの比べ: 入・途中から入・揺らしの、切との差と、揺らしの差から出した標準誤差の 2 倍。"""
    keys = sorted(set.intersection(*(set(runs[a]) for a in ARMS))) if all(runs[a] for a in ARMS) else []
    if len(keys) < 2:
        return []
    off, on, late, jit = ([runs[a][k] for k in keys] for a in ARMS)
    whole = [effects(off, x, start) for x in (on, jit)]
    after = [effects(off, x, lambda r: r.switch) for x in (late, jit)]
    lines = [
        "",
        "## 揺れとの比べ（切との差。線が不合格の時に、README の「読み方」で使う。合否は替えない）",
        "",
        "| 数えた物 | 入 | 揺らし | 揺れの標準誤差の 2 倍 | 途中から入（切り替えの後） | 揺らし（同じターン） | 同 2 倍 |",
        "|---|---|---|---|---|---|---|",
    ]
    for name in whole[0]:
        cells = []
        for new, shaken in (whole, after):
            (a, _), (b, se) = joined(*new[name]), joined(*shaken[name])
            cells += [f"{a:+.2f}", f"{b:+.2f}", f"{2 * se:.2f}"]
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
        for name in ("target", "filled", "unpaid", "bloc", "fuel", "growth", "fleet", "late_filled", "late_bloc", "late_growth", "late_fleet"):
            out[name] = (None, f"そろった組が {len(keys)} 組しかない")
        return out
    off, on, late, jit = ([runs[a][k] for k in keys] for a in ARMS)
    first, switched = start, (lambda r: r.switch)
    a, b = foreign_share(off, "contract", first), foreign_share(on, "contract", first)
    out["target"] = (None if a < 0.10 else b <= a / 2, f"契約の荷の外国の船の割合 {a:.1%} → {b:.1%}")
    a, b = unpaid(off, first), unpaid(on, first)
    out["unpaid"] = (None if a < 0.01 else b <= a / 4, f"払えなかった運賃の割合 {a:.2%} → {b:.2%}")
    share = ratio_or_zero(total(on, "stuck_cheap", first), total(on, "free", first))
    out["fuel"] = (share <= 0.01, f"安い売れ残りがあるのに燃料切れの船は、空いた船の {share:.2%}（切は {ratio_or_zero(total(off, 'stuck_cheap', first), total(off, 'free', first)):.2%}）")
    common(out, "", off, on, jit, first)
    common(out, "late_", off, late, jit, switched)
    return out


def tables(runs: dict[str, dict[str, Run]]) -> list[str]:
    keys = sorted(set().union(*(set(runs[a]) for a in ARMS)))
    lines = [
        "## 組ごと（切 → 入 → 途中から入）",
        "",
        "| 組 | 契約の荷の外国の船 % | 圏の荷の外国の船 % | 達成率 % | 払えない運賃 % | 崩れ | 実質の産出（倍） | 船（最後の 50 ターン） |",
        "|---|---|---|---|---|---|---|---|",
    ]
    show = ("off", "on", "late")
    for k in keys:
        row = [runs[a].get(k) for a in show]

        def cell(f, row=row) -> str:
            return " → ".join("-" if r is None else f(r) for r in row)

        base = runs["off"].get(k)
        lines.append(
            f"| {k} | {cell(lambda r: f'{100 * r.share(CONTRACT, r.first):.1f}')}"
            f" | {cell(lambda r: f'{100 * r.share(BLOC, r.first):.1f}')}"
            f" | {cell(lambda r: f'{100 * filled([r], start):.1f}')}"
            f" | {cell(lambda r: f'{100 * unpaid([r], start):.1f}')}"
            f" | {cell(lambda r: str(r.collapse))}"
            f" | {cell(lambda r: f'{ratio(r.last(OUTPUT), base.last(OUTPUT)):.3f}' if base else '-')}"
            f" | {cell(lambda r: f'{r.last(FLEET):.1f}')} |"
        )
    lines += [
        "",
        "## 場面ごと（切 → 入 → 途中から入。割合は、その場面の組をまとめて数える）",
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
    lines += ["", "## 合計（参考の欄）", "", "| 数えた物 | " + " | ".join(LABEL[a] for a in ARMS) + " |", "|---|---|---|---|---|"]
    first = start

    def why(rs: list[Run]) -> str:
        names = sorted({k for r in rs for row in r.rows for k in row if k.startswith("whyn_")})
        deals = total(rs, "deals", first)
        return "・".join(f"{n[5:]} {100 * ratio_or_zero(total(rs, n, first), deals):.2f}" for n in names)

    def split(rs: list[Run], kind: str) -> str:
        moved = [total(rs, f"{kind}_{w}", first) for w in WHO]
        return "・".join(f"{100 * ratio_or_zero(v, sum(moved)):.1f}" for v in moved)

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
    ]
    whole = [k for k in keys if all(k in runs[a] for a in ARMS)]
    for name, f in rows:
        lines.append(f"| {name} | " + " | ".join(f([runs[a][k] for k in whole]) if whole else "-" for a in ARMS) + " |")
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
        probe = next((p for p in files if p.name.endswith(".sh1.json") and p.exists()), None)
        summary = next((p for p in files if p.name.endswith(".json") and not p.name.endswith(".sh1.json") and p.exists()), None)
        if probe is None or summary is None:
            continue
        run = Run(load(probe), load(summary))
        key = f"{m['scenario']}-s{m['seed']}"
        if m["arm"] == "zero":
            zero[key + (m["plain"] or "")] = run
        else:
            runs[m["arm"]][key] = run
    zero |= {k: runs["off"][k] for k in ("plan-s1", "open-s1") if k in runs["off"]}
    known = HERE / "main-digests.json"
    verdicts = judge(runs, zero, load(known) if known.exists() else None)
    declared = [line["id"] for line in load(HERE / "tally.json")["lines"]]
    assert sorted(declared) == sorted(verdicts), (declared, sorted(verdicts))
    lines = tables(runs) + shakes(runs)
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

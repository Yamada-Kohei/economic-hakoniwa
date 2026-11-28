"""価値の創造「先に測る」追加計測の集計（掲示板 #6986・#6989、締め #6814・#6818、
籠の改訂 #6841・#6844）。

vc_basket_probe.py の出力（島×ターンの jsonl.gz）から、会議の物差しの 6 系列を
1 つの表にする:

  1 人あたりの名目の家計の所得 / 買い物かごの値段 / 充足率（籠全体と品目ごと）/
  欠品を直した値段 / 1 人あたりの実質の所得 / 産業ごとに働く人の数

籠の作り（品目 = 食料・衣料・住まい・燃料）:
  食料: 要る量は栄養（自給の人を除く）。買えた量は約定の栄養。値段は、家計が実際に
    払った栄養あたりの平均（買えたターン）。買えなかったターンは市場のいちばん
    安い食料の栄養あたりの値段で代用する。
  衣料: 要る量は「傷む分＋目安までの差」。値段は市場の値段。
  燃料: 要る量は持っている自動車の分。値段は市場の値段。
  住まい: 要る量は望む広さ（1 人あたり）、買えた量は実際の広さ。値段は家計の
    住まいへの支出 ÷ 実際の床（㎡あたりの家賃）で、望む広さに掛ける。
欠品を直した値段（#6841・#6844）: 籠がそろった島ターンでは籠の値段と同じ。
  そろわない島ターンでは出せない（充足率だけを残す）。食料の中の代わり（主食が
  売り切れて別の食料を買う）は、栄養あたりの平均の値段に既に入っている。食料の
  外に代わりの品は記録の上でも仕組みの上でも無いので、品目が欠けた分を代わりの
  費用で埋めることはしない。衣料のそろいは、買えた量だけでなく、持っている量が
  目安に届いているかでも判定する（買わなくても目安どおり持っていれば暮らせる）。
実質の所得: 籠がそろった島ターンだけで、名目 ÷ 籠の値段。そろった島ターンの
  人口の割合も並べる。

まとめ方: 窓は 151〜300 / 451〜600 / 751〜900 / 1001〜1200（見出しは末のターン）。
  島ターンを人口で重み付けして run ごとにまとめ、run の中央値を出す。
  充足率の品目ごとは、窓の中で「買えた量の合計 ÷ 要る量の合計」。

線（tally.json の宣言）:
  columns: 指定の列が全 run で記録できたか
  cpi-divergence: 新しい走りで物価指数が発散した島（直さない。一覧を出す）

使い方（自動集計の契約どおり）:
    python3 tally.py --manifest <作業フォルダ>/manifest.json --out <出力フォルダ>
"""

from __future__ import annotations

import argparse
import gzip
import json
import statistics
import sys
from pathlib import Path

WINDOWS = {"300": (151, 300), "600": (451, 600), "900": (751, 900), "1200": (1001, 1200)}
CPI_RANGE = (10.0, 1000.0)  # 物価指数の通常の範囲（基準 100）の外れの線


def _load_rows(path: Path) -> list[dict]:
    opener = gzip.open if path.suffix == ".gz" else open
    rows = []
    with opener(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _island_turn(row: dict) -> dict | None:
    """1 島 1 ターンの籠の値を出す。値段が付かない品目があるときは basket は None。"""
    pop = row.get("population") or 0
    if pop <= 0:
        return None
    income = sum(v for k, v in row.items() if k.startswith("income."))
    # 食料の栄養あたりの値段: 実際に払った平均 → 無ければ市場の最安の食料
    ppn = None
    if row.get("food_bought", 0) > 0 and row.get("food_spent", 0) > 0:
        ppn = row["food_spent"] / row["food_bought"]
    else:
        candidates = []
        for g, nutr in (("grain", 1.0), ("fish", 1.0), ("meat", 1.2), ("food", 1.5)):
            price = row.get(f"price.{g}")
            if price:
                candidates.append(price / nutr)
        if candidates:
            ppn = min(candidates)
    # 量は 1000 分の 1 単位、市場の値段は 1 単位あたり。食料だけは栄養あたりの
    # 実払いの値段（量と同じく 1000 分の 1 単位の栄養あたり）でそろえてある
    parts: dict[str, float | None] = {}
    parts["food"] = row["food_need"] * ppn if ppn is not None else None
    cloth_price = row.get("price.clothing")
    parts["cloth"] = row["cloth_need"] / 1000 * cloth_price if cloth_price else None
    fuel_price = row.get("price.fuel")
    parts["fuel"] = row["fuel_need"] / 1000 * fuel_price if fuel_price else None
    want, space = row.get("housing_want"), row.get("housing_space")
    if want is not None and space is not None:
        if space > 0:
            parts["housing"] = want * pop * row.get("housing_spent", 0) / (space * pop)
        else:
            parts["housing"] = float(row.get("housing_spent", 0))
    else:
        parts["housing"] = None
    basket = None
    if all(v is not None for v in parts.values()):
        basket = sum(v for v in parts.values() if v is not None)
    bought_value = None
    if basket is not None:
        bought_value = (
            min(row["food_bought"], row["food_need"]) * (ppn or 0)
            + (min(row["cloth_bought"], row["cloth_need"]) / 1000 * cloth_price if cloth_price else 0)
            + (min(row["fuel_bought"], row["fuel_need"]) / 1000 * fuel_price if fuel_price else 0)
            + min(parts["housing"] or 0, float(row.get("housing_spent", 0)))
        )
    eps = 1e-6
    # 衣料は耐久に近い財なので、流れ（買えた量）だけでなく在庫（持っている量が
    # 目安に届いているか）でもそろいを判定する
    cloth_ok = (
        row["cloth_bought"] >= row["cloth_need"] * (1 - eps) - 1
        or (row.get("cloth_target", 0) > 0 and row.get("cloth_held", 0) >= row["cloth_target"] * 0.99)
        or row["cloth_need"] <= 0
    )
    complete = (
        row["food_bought"] >= row["food_need"] * (1 - eps) - 1
        and cloth_ok
        and row["fuel_bought"] >= row["fuel_need"] * (1 - eps) - 1
        and (want is not None and space is not None and space >= want * (1 - eps))
    )
    return {
        "pop": pop,
        "planned": row.get("planned", 0),
        "income": income,
        "basket": basket,
        "bought_value": bought_value,
        "complete": complete,
        "food_need": row["food_need"],
        "food_bought": row["food_bought"],
        "cloth_need": row["cloth_need"],
        "cloth_bought": row["cloth_bought"],
        "fuel_need": row["fuel_need"],
        "fuel_bought": row["fuel_bought"],
        "housing_want": (want or 0) * pop,
        "housing_space": (space or 0) * pop,
        "kinds": {k.removeprefix("kind.").removesuffix(".working"): v
                  for k, v in row.items() if k.startswith("kind.") and k.endswith(".working")},
    }


def _aggregate(turns: list[dict], n_turns: int) -> dict:
    """島ターンの集まりを、人口で重み付けして 1 つの窓の値にする。"""
    out: dict = {}
    pop_total = sum(t["pop"] for t in turns)
    out["income_pc"] = sum(t["income"] for t in turns) / pop_total if pop_total else None
    priced = [t for t in turns if t["basket"] is not None]
    pop_priced = sum(t["pop"] for t in priced)
    out["basket_pc"] = (
        sum(t["basket"] for t in priced) / pop_priced if pop_priced else None
    )
    out["fulfillment"] = (
        sum(t["bought_value"] for t in priced if t["bought_value"] is not None)
        / sum(t["basket"] for t in priced)
        if priced and sum(t["basket"] for t in priced)
        else None
    )
    for cat in ("food", "cloth", "fuel"):
        need = sum(t[f"{cat}_need"] for t in turns)
        out[f"ful_{cat}"] = (
            min(1.0, sum(t[f"{cat}_bought"] for t in turns) / need) if need > 0 else None
        )
    hwant = sum(t["housing_want"] for t in turns)
    out["ful_housing"] = (
        min(1.0, sum(t["housing_space"] for t in turns) / hwant) if hwant > 0 else None
    )
    complete = [t for t in turns if t["complete"] and t["basket"]]
    pop_complete = sum(t["pop"] for t in complete)
    out["real_income"] = (
        sum((t["income"] / t["pop"]) / (t["basket"] / t["pop"]) * t["pop"] for t in complete)
        / pop_complete
        if pop_complete
        else None
    )
    out["complete_share"] = pop_complete / pop_total if pop_total else None
    kinds: dict[str, float] = {}
    for t in turns:
        for kind, value in t["kinds"].items():
            kinds[kind] = kinds.get(kind, 0.0) + value
    # 1 ターンあたりの世界の合計（窓のターン数で割る）
    out["kinds_per_turn"] = {k: v / n_turns for k, v in kinds.items()} if n_turns else {}
    out["island_turns"] = len(turns)
    return out


def _run_windows(rows: list[dict]) -> dict:
    pairs = [(r["turn"], t) for r in rows if (t := _island_turn(r)) is not None]
    out: dict = {}
    for label, (t0, t1) in WINDOWS.items():
        window = [t for turn, t in pairs if t0 <= turn <= t1]
        n_turns = len({turn for turn, _ in pairs if t0 <= turn <= t1})
        out[label] = {
            "all": _aggregate(window, n_turns),
            "planned": _aggregate([t for t in window if t["planned"]], n_turns),
            "market": _aggregate([t for t in window if not t["planned"]], n_turns),
        }
    return out


def _divergences(rows: list[dict]) -> list[dict]:
    """物価指数が通常の範囲を外れたまま戻らなかった島（崩れ始めのターンつき）。"""
    by_island: dict[int, list[tuple[int, float]]] = {}
    for r in rows:
        if r.get("cpi") is not None:
            by_island.setdefault(r["island"], []).append((r["turn"], r["cpi"]))
    out = []
    lo, hi = CPI_RANGE
    for island, series in sorted(by_island.items()):
        series.sort()
        if lo <= series[-1][1] <= hi:
            continue
        last_ok = -1
        for i, (_, cpi) in enumerate(series):
            if lo <= cpi <= hi:
                last_ok = i
        start = series[last_ok + 1][0] if last_ok + 1 < len(series) else series[-1][0]
        out.append({"island": island, "start": start, "cpi_last": series[-1][1]})
    return out


def _fmt(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value:,.{digits}f}"


def _fmt_rate(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _median(values: list[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return statistics.median(vals) if vals else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    manifest = json.loads(Path(a.manifest).read_text(encoding="utf-8"))
    work = Path(manifest.get("work_dir", "."))
    runs: dict[str, dict] = {}
    divergences: dict[str, list[dict]] = {}
    columns_ok = True
    for name, info in sorted(manifest["runs"].items()):
        artifacts = info.get("artifacts", {})
        series_path = next((p for p in artifacts.values() if p.endswith(".jsonl.gz")), None)
        if series_path is None:
            columns_ok = False
            continue
        rows = _load_rows(work / series_path)
        if not rows:
            columns_ok = False
            continue
        sample = rows[len(rows) // 2]
        for prefix in ("income.", "price.", "kind."):
            if not any(k.startswith(prefix) for k in sample):
                columns_ok = False
        for key in ("food_need", "food_bought", "cloth_need", "cloth_bought",
                    "fuel_need", "fuel_bought", "housing_want", "housing_space"):
            if key not in sample:
                columns_ok = False
        runs[name] = _run_windows(rows)
        divergences[name] = _divergences(rows)

    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    lines.append("# 価値の創造「先に測る」追加計測の集計（#6986）")
    lines.append("")
    lines.append(
        f"走り: {len(runs)} 本（plan・independent × 種 1〜3、今の main）。"
        "窓は 151〜300 / 451〜600 / 751〜900 / 1001〜1200 ターン（見出しは末のターン）。"
        "値は run ごとの人口重みの平均を出し、run の中央値でまとめた。"
    )
    lines.append("")
    lines.append("## 表: 世界（全島）")
    lines.append("")
    lines.append("| 系列 | 300 | 600 | 900 | 1200 |")
    lines.append("|---|---|---|---|---|")
    series_defs = [
        ("1 人あたりの名目の家計の所得", "income_pc", 0),
        ("買い物かごの値段（1 人 1 ターン）", "basket_pc", 0),
        ("1 人あたりの実質の所得（名目 ÷ 籠。籠がそろった島ターンだけ）", "real_income", 2),
        ("充足率（籠全体、値段で重み）", "fulfillment", None),
        ("充足率: 食料", "ful_food", None),
        ("充足率: 衣料", "ful_cloth", None),
        ("充足率: 燃料", "ful_fuel", None),
        ("充足率: 住まい", "ful_housing", None),
        ("籠がそろった島ターンの人口の割合", "complete_share", None),
    ]
    for label, key, digits in series_defs:
        cells = []
        for w in WINDOWS:
            value = _median([runs[n][w]["all"][key] for n in runs]) if runs else None
            cells.append(_fmt_rate(value) if digits is None else _fmt(value, digits))
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append(
        "欠品を直した値段: 籠がそろった島ターンでは籠の値段と同じ。そろわない島ターン"
        "では出せない（#6841）ので、実質の所得はそろった島ターンだけで出した。"
        "割合の行が、その島ターンの人口の割合。"
    )
    lines.append("")
    lines.append("## 表: 体制別（1200 の窓）")
    lines.append("")
    lines.append("| 系列 | 計画の島 | 市場の島 |")
    lines.append("|---|---|---|")
    for label, key, digits in [
        ("1 人あたりの名目の家計の所得", "income_pc", 0),
        ("買い物かごの値段", "basket_pc", 0),
        ("1 人あたりの実質の所得", "real_income", 2),
        ("充足率（籠全体）", "fulfillment", None),
        ("籠がそろった島ターンの人口の割合", "complete_share", None),
    ]:
        row_cells = []
        for group in ("planned", "market"):
            value = _median([runs[n]["1200"][group][key] for n in runs]) if runs else None
            row_cells.append(_fmt_rate(value) if digits is None else _fmt(value, digits))
        lines.append(f"| {label} | " + " | ".join(row_cells) + " |")
    lines.append("")
    lines.append("## 表: 産業ごとに働く人の数（1 ターンあたりの世界の合計、1200 の窓、run の中央値）")
    lines.append("")
    lines.append("| 施設の種類 | 働く人の数 | 割合 |")
    lines.append("|---|---|---|")
    kind_names = sorted(
        {k for n in runs for k in runs[n]["1200"]["all"]["kinds_per_turn"]}
    )
    totals = {
        k: _median([runs[n]["1200"]["all"]["kinds_per_turn"].get(k, 0) for n in runs])
        for k in kind_names
    }
    grand = sum(v for v in totals.values() if v) or 1
    for kind in sorted(totals, key=lambda k: -(totals[k] or 0)):
        value = totals[kind] or 0
        if value <= 0:
            continue
        lines.append(f"| {kind} | {_fmt(value, 0)} | {value / grand * 100:.1f}% |")
    lines.append("")
    lines.append(
        "注: 産業の表は、窓（1001〜1200）の 1 ターンあたりの世界の合計を run の中央値"
        "にした物。"
    )
    lines.append("")

    div_lines = []
    for name, divs in sorted(divergences.items()):
        for d in divs:
            div_lines.append(
                f"- {name}: 島 {d['island']}、{d['start']} ターンから物価指数が範囲外"
                f"（最後のターン {d['cpi_last']:,.1f}）"
            )
    if div_lines:
        lines.append("## 物価指数の発散（新しい走り）")
        lines.append("")
        lines.extend(div_lines)
        lines.append("")

    (out_dir / "table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    verdicts = [
        {
            "id": "columns",
            "verdict": "pass" if columns_ok and len(runs) == len(manifest["runs"]) else "fail",
            "note": (
                "指定の列は全 run で記録できた"
                if columns_ok and len(runs) == len(manifest["runs"])
                else "列の欠けた run がある"
            ),
        },
        {
            "id": "cpi-divergence",
            "verdict": "hold" if any(divergences.values()) else "pass",
            "note": (
                "発散した島: "
                + "、".join(
                    f"{n} 島{d['island']}（{d['start']} ターンから）"
                    for n, divs in sorted(divergences.items())
                    for d in divs
                )
                if any(divergences.values())
                else "新しい走りで物価指数の発散は出なかった"
            ),
        },
    ]
    (out_dir / "tally-result.json").write_text(
        json.dumps({"lines": verdicts}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"{len(runs)} 本を集計")
    return 0


if __name__ == "__main__":
    sys.exit(main())

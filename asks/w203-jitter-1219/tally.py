"""W-203 の揺らしの回し（w203-jitter-1219）の集計。

2026-12-19 の会議の結論（掲示板 #9189、全文は共有フォルダ meeting-w203-dig-conclusion.md）で、走らせる前に
固定した比べ方をそのまま計算する。

- 切は 0.200（4 回目の切と w203-dig-1219 の切。baseline-0200.json）と、この包みの揺らし 3 本
  （market.price_speed 0.199・0.201・0.202）の計 4 本。入は 4 回目の入（0.200、W-203 入）。
- 10 組それぞれで、切 4 本の平均と分散（不偏分散。n − 1 で割る）を出す。
- 判定値 =「入 − 切の平均」の 10 組の合計 ÷ √(1.25 × 分散の 10 組の合計)。
- 0.202 を抜いた版（切 3 本、係数 4/3）も必ず計算する。
- 悪い向きに 2.5 を超えたら「変動の外」（その数の件をもう一度 1 件ずつ見る。tally では fail）。
- 見分けられる幅 = 2.5 × √(係数 × 分散の合計)。変動の内で幅が上限以内なら受け入れ（pass）、上限を超えたら
  「今の測りでは見分けられない」（hold、会議に戻す）。
- 0.202 ありと抜きで判定が割れたら、有利な方を採らず会議に戻す（hold）。

見る数（上限は会議で決めた値）:
  ① 銀行の不足額（.w203.json の banking.capital_deficit_sum）            上限 0.0085 億
  ④ 小売の倒産・倒産だけ（.dig-fac.json の店の facility_bankrupt の行）    上限 174 件
  ④ firm_cascade（.json の collapse.counts）                             上限 1 件
  ④ 品切れの崩れ（.json の collapse.counts の stockout）                   上限 11 件
  ⑤ 外貨の持ち高の合計（.w203.json の島ごとの late_fx_holdings_mean の和）  上限 0.154 兆（少ない向きが悪い）

使い方:
  受付: python3 tally.py --manifest <作業フォルダ>/manifest.json --out <作業フォルダ>/script-out
  手元（揺らしの出力を 1 つのフォルダに置いた時）: python3 tally.py --local DIR --out OUTDIR
  基準の作り直し（担当の手元）: python3 tally.py --make-baseline --fourth DIR --dig DIR --out baseline-0200.json
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import statistics
from typing import Any

NAME = re.compile(
    r"^jit-(?P<arm>0199|0201|0202)-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
JITTERS = ("0199", "0201", "0202")
OFF_ALL = ("0199", "0200", "0201", "0202")
OFF_NO202 = ("0199", "0200", "0201")
COEF_ALL = 1.25  # 入 1 本 ＋ 切 4 本の平均（1 + 1/4）
COEF_NO202 = 4 / 3  # 入 1 本 ＋ 切 3 本の平均（1 + 1/3）
Z_LIMIT = 2.5
MERCHANT_END = 240
PAIRS = (
    "long-plan-s17",
    "long-plan-s18",
    "long-plan-s19",
    "full-plan-s1",
    "full-plan-s2",
    "full-plan-s3",
    "full-independent-s1",
    "full-independent-s2",
    "full-open-s1",
    "full-small-s1",
)
RULE = (
    "判定値 =（入 − 切 4 本の平均）の 10 組の合計 ÷ √(1.25 × 切の分散の 10 組の合計)。悪い向きに 2.5 を"
    "超えたら変動の外（fail、もう一度 1 件ずつ見る）。変動の内で、見分けられる幅 2.5 × √(1.25 × 分散の"
    "合計) が上限以内なら受け入れ（pass）、上限を超えたら見分けられない（hold、会議に戻す）。0.202 を"
    "抜いた版（係数 4/3）も計算し、判定が割れたら会議に戻す（hold）"
)
METRICS = (
    {
        "id": "w203-jit-bank",
        "key": "deficit",
        "name": "① 銀行の不足額",
        "worse": 1,
        "limit": 850_000.0,
        "unit": "億",
        "scale": 1e8,
        "digits": 4,
    },
    {
        "id": "w203-jit-retail",
        "key": "retail_bk",
        "name": "④ 小売の倒産（倒産だけ）",
        "worse": 1,
        "limit": 174.0,
        "unit": "件",
        "scale": 1.0,
        "digits": 1,
    },
    {
        "id": "w203-jit-firm-cascade",
        "key": "firm_cascade",
        "name": "④ firm_cascade",
        "worse": 1,
        "limit": 1.0,
        "unit": "件",
        "scale": 1.0,
        "digits": 2,
    },
    {
        "id": "w203-jit-stockout",
        "key": "stockout",
        "name": "④ 品切れの崩れ（stockout）",
        "worse": 1,
        "limit": 11.0,
        "unit": "件",
        "scale": 1.0,
        "digits": 1,
    },
    {
        "id": "w203-jit-fx",
        "key": "fx",
        "name": "⑤ 外貨の持ち高の合計（終盤 100 ターンの月平均）",
        "worse": -1,
        "limit": 1.54e11,
        "unit": "兆",
        "scale": 1e12,
        "digits": 3,
    },
)
REFERENCE = (
    {"key": "retail_all", "name": "参考: 小売の倒産（清算込み、4 回目の数え）", "worse": 1, "unit": "件",
     "scale": 1.0, "digits": 1},
    {"key": "retail_bk_early", "name": "参考: 小売の倒産のうち T1〜240（商人の間）", "worse": 1, "unit": "件",
     "scale": 1.0, "digits": 1},
    {"key": "retail_bk_late", "name": "参考: 小売の倒産のうち T241 から（商人の後）", "worse": 1, "unit": "件",
     "scale": 1.0, "digits": 1},
)
VERDICT = {"outside": "fail", "accept": "pass", "indistinct": "hold", "split": "hold"}
WORDS = {
    "outside": "変動の外",
    "accept": "変動の内・幅が上限以内（受け入れ）",
    "indistinct": "見分けられない（幅が上限を超える）",
    "split": "0.202 ありと抜きで判定が割れた（会議に戻す）",
}


# --- 記録を読む -----------------------------------------------------------------------


def _load(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def shop_bankrupt(fac: dict[str, Any]) -> tuple[int, int]:
    """店（小売りの財を作る施設）の倒産（差し押さえ、facility_bankrupt）の行の数と、そのうち T240 まで。
    w339 の dig_analyze.py の shop_split と同じ数え方。"""
    shop_kinds = {
        rec["k"]
        for recs in fac["facilities"].values()
        for rec in recs.values()
        if rec.get("shop")
    }
    total = early = 0
    for t, _iid, kind, fk in fac["fail_log"]:
        if kind == "facility_bankrupt" and fk in shop_kinds:
            total += 1
            if t <= MERCHANT_END:
                early += 1
    return total, early


def record(summary: dict[str, Any], probe: dict[str, Any], fac: dict[str, Any]) -> dict[str, Any]:
    counts = summary["collapse"]["counts"]
    bk, early = shop_bankrupt(fac)
    fx = {
        str(iid): float(v["late_fx_holdings_mean"])
        for iid, v in (probe.get("islands") or {}).items()
        if isinstance(v, dict) and v.get("late_fx_holdings_mean") is not None
    }
    return {
        "digest": summary.get("digest"),
        "arm": probe.get("arm"),
        "receiver_limits": probe.get("receiver_limits"),
        "receiver_budget": probe.get("receiver_budget"),
        "deficit": float((probe.get("banking") or {}).get("capital_deficit_sum", 0.0) or 0.0),
        "retail_bk": bk,
        "retail_bk_early": early,
        "retail_bk_late": bk - early,
        "retail_all": int((probe.get("retail") or {}).get("failures_all", 0) or 0),
        "firm_cascade": int(counts.get("firm_cascade", 0)),
        "stockout": int(counts.get("stockout", 0)),
        "fx": fx,
    }


def _valid_summary(sm: Any) -> bool:
    return (
        isinstance(sm, dict)
        and isinstance(sm.get("collapse"), dict)
        and isinstance(sm["collapse"].get("counts"), dict)
        and bool(sm.get("digest"))
    )


# --- 判定 -------------------------------------------------------------------------------


def _value(rec: dict[str, Any], key: str, fx_islands: list[str]) -> float:
    if key == "fx":
        return sum(rec["fx"][i] for i in fx_islands)
    return float(rec[key])


def judge(data: dict[str, dict[str, Any]], m: dict[str, Any], keys: tuple[str, ...], coef: float) -> dict:
    total_d = 0.0
    total_var = 0.0
    per_pair = []
    for pk in PAIRS:
        d = data[pk]
        xs = [_value(d["off"][k], m["key"], d["fx_islands"]) for k in keys]
        y = _value(d["on"], m["key"], d["fx_islands"])
        mean = statistics.fmean(xs)
        var = statistics.variance(xs)
        total_d += y - mean
        total_var += var
        per_pair.append({"pair": pk, "on": y, "off": dict(zip(keys, xs, strict=True)), "mean": mean,
                         "var": var, "d": y - mean})
    se = math.sqrt(coef * total_var)
    if se > 0:
        z = total_d / se
    else:
        z = 0.0 if total_d == 0 else math.copysign(math.inf, total_d)
    z_bad = z * m["worse"]
    width = Z_LIMIT * se
    if z_bad > Z_LIMIT:
        verdict = "outside"
    elif width <= m.get("limit", math.inf):
        verdict = "accept"
    else:
        verdict = "indistinct"
    return {"d": total_d, "var": total_var, "se": se, "z": z, "z_bad": z_bad, "width": width,
            "verdict": verdict, "per_pair": per_pair}


def _fmt(v: float, m: dict[str, Any], sign: bool = False) -> str:
    if v is None:
        return "-"
    if isinstance(v, float) and math.isinf(v):
        return "+∞" if v > 0 else "−∞"
    x = v / m["scale"]
    s = f"{x:+,.{m['digits']}f}" if sign else f"{x:,.{m['digits']}f}"
    return s.replace("-", "−")


def _z(v: float) -> str:
    if math.isinf(v):
        return "+∞" if v > 0 else "−∞"
    return f"{v:+.2f}".replace("-", "−")


# --- 集める -----------------------------------------------------------------------------


def collect_jitter(runs: dict[str, dict[str, str]]) -> tuple[dict[tuple[str, str], dict], list[str]]:
    """runs: run 名 → {"json": path, "w203": path, "fac": path}。揃わない物は problems に書く。"""
    got: dict[tuple[str, str], dict] = {}
    problems: list[str] = []
    for pk in PAIRS:
        for j in JITTERS:
            name = f"jit-{j}-{pk}"
            paths = runs.get(name)
            if not paths or not all(paths.get(k) for k in ("json", "w203", "fac")):
                problems.append(f"{name}: 出力が揃っていない（.json・.w203.json・.dig-fac.json）")
                continue
            sm = _load(paths["json"])
            if not _valid_summary(sm):
                problems.append(f"{name}: .json に collapse.counts か digest が無い")
                continue
            got[(pk, j)] = record(sm, _load(paths["w203"]), _load(paths["fac"]))
    return got, problems


def runs_from_manifest(man_path: str) -> dict[str, dict[str, str]]:
    man = _load(man_path)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(man_path))
    out: dict[str, dict[str, str]] = {}
    for name, info in (man.get("runs") or {}).items():
        if not NAME.match(name):
            continue
        slot: dict[str, str] = {}
        for p in (info.get("artifacts") or {}).values():
            bn = os.path.basename(p)
            full = p if os.path.isabs(p) else os.path.join(base, p)
            if bn == f"{name}.json":
                slot["json"] = full
            elif bn == f"{name}.w203.json":
                slot["w203"] = full
            elif bn == f"{name}.dig-fac.json":
                slot["fac"] = full
        out[name] = slot
    return out


def runs_from_dir(d: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for pk in PAIRS:
        for j in JITTERS:
            name = f"jit-{j}-{pk}"
            slot = {}
            for key, suffix in (("json", ".json"), ("w203", ".w203.json"), ("fac", ".dig-fac.json")):
                hits = sorted(glob.glob(os.path.join(d, f"*{name}{suffix}")))
                hits = [h for h in hits if os.path.basename(h).endswith(f"{name}{suffix}")]
                if key == "json":
                    hits = [h for h in hits if not h.endswith((".w203.json", ".dig-fac.json"))]
                if hits:
                    slot[key] = hits[-1]
            out[name] = slot
    return out


def checks(base: dict[str, Any], jit: dict[tuple[str, str], dict]) -> list[str]:
    problems = []
    for pk in PAIRS:
        off0 = base["pairs"][pk]["off"]
        seen = {off0["digest"]: "0200"}
        for j in JITTERS:
            r = jit.get((pk, j))
            if r is None:
                continue
            if r["arm"] != "off":
                problems.append(f"jit-{j}-{pk}: 切の回しではない（arm={r['arm']}）")
            for k in ("receiver_limits", "receiver_budget"):
                if r[k] != off0[k]:
                    problems.append(f"jit-{j}-{pk}: {k} が 4 回目の切と違う（{r[k]} と {off0[k]}）")
            if r["digest"] in seen:
                problems.append(
                    f"jit-{j}-{pk}: digest が {seen[r['digest']]} と同じ（揺らしが当たっていない）"
                )
            seen[r["digest"]] = j
    return problems


# --- 書く -------------------------------------------------------------------------------


def build(base: dict[str, Any], jit: dict[tuple[str, str], dict], problems: list[str]) -> tuple[str, dict]:
    lines_out = []
    md = ["# w203-jitter-1219 の集計（2026-12-19 の会議の結論 #9189 の比べ方）", ""]
    md.append(
        "切 4 本（0.200 は 4 回目と w203-dig-1219 の切、0.199・0.201・0.202 はこの包み）と入（4 回目、0.200）を"
        "組ごとに並べた。分散は不偏分散（n − 1）。悪い向きは ①④ が多い向き、⑤ が少ない向き。"
    )
    md.append("")
    if problems:
        md.append("## 揃っていない・確かめで外れた物（全部の線を保留にした）")
        md.append("")
        md += [f"- {p}" for p in problems]
        md.append("")
        for m in METRICS:
            lines_out.append({"id": m["id"], "verdict": "hold", "note": "出力が揃っていないか確かめで外れた"})
        return "\n".join(md) + "\n", {"lines": lines_out}

    data: dict[str, dict[str, Any]] = {}
    for pk in PAIRS:
        b = base["pairs"][pk]
        off = {"0200": b["off"]}
        for j in JITTERS:
            off[j] = jit[(pk, j)]
        runs = [b["on"]] + list(off.values())
        fx_islands = sorted(set.intersection(*(set(r["fx"]) for r in runs)), key=lambda s: int(s))
        data[pk] = {"on": b["on"], "off": off, "fx_islands": fx_islands}

    md.append("## 揺らしが効いたかの確かめ")
    md.append("")
    md.append("30 本とも digest が 0.200 の切と違い、揺らしどうしでも違う。arm は切、W-338・W-339 の切り替えは 4 回目の"
              "切と同じ。")
    md.append("")

    md.append("## 判定")
    md.append("")
    md.append("| 数 | 入 − 切の平均（10 組の和） | 判定値 | 見分けられる幅 | 上限 | 判定 | 0.202 を抜いた版"
              "（差・判定値・幅・判定） | 結論 |")
    md.append("|---|---|---|---|---|---|---|---|")
    results = {}
    for m in METRICS:
        a = judge(data, m, OFF_ALL, COEF_ALL)
        b3 = judge(data, m, OFF_NO202, COEF_NO202)
        final = a["verdict"] if a["verdict"] == b3["verdict"] else "split"
        results[m["id"]] = (a, b3, final)
        md.append(
            f"| {m['name']} | {_fmt(a['d'], m, True)} {m['unit']} | {_z(a['z'])} | {_fmt(a['width'], m)} {m['unit']} | "
            f"{_fmt(m['limit'], m)} {m['unit']} | {WORDS[a['verdict']]} | {_fmt(b3['d'], m, True)}・{_z(b3['z'])}・"
            f"{_fmt(b3['width'], m)}・{WORDS[b3['verdict']]} | **{WORDS[final]}** |"
        )
        note = (
            f"差 {_fmt(a['d'], m, True)}{m['unit']}・判定値 {_z(a['z'])}・幅 {_fmt(a['width'], m)}{m['unit']}"
            f"（0.202 抜き: {_fmt(b3['d'], m, True)}・{_z(b3['z'])}・{_fmt(b3['width'], m)}）・上限 "
            f"{_fmt(m['limit'], m)}{m['unit']} → {WORDS[final]}"
        )
        lines_out.append({"id": m["id"], "verdict": VERDICT[final], "note": note})
    md.append("")
    md.append("判定値は悪い向きが正になるようにはしていない（⑤ は負が悪い向き）。")
    md.append("")

    md.append("## 組ごとの向き（入 − 切 4 本の平均）")
    md.append("")
    md.append("| 数 | 悪い向きの組 | 良い向きの組 | 差 0 の組 | 分散がいちばん大きい組（分散の合計に占める割合） |")
    md.append("|---|---|---|---|---|")
    for m in METRICS:
        a = results[m["id"]][0]
        bad = sum(1 for p in a["per_pair"] if p["d"] * m["worse"] > 0)
        good = sum(1 for p in a["per_pair"] if p["d"] * m["worse"] < 0)
        zero = len(a["per_pair"]) - bad - good
        top = max(a["per_pair"], key=lambda p: p["var"])
        share = top["var"] / a["var"] if a["var"] > 0 else 0.0
        flag = "（半分以上）" if share > 0.5 else ""
        md.append(f"| {m['name']} | {bad} | {good} | {zero} | {top['pair']} {share:.0%}{flag} |")
    md.append("")

    md.append("## 参考（判定には使わない）")
    md.append("")
    md.append("| 数 | 入 − 切 4 本の平均（10 組の和） | 判定値（係数 1.25） | 0.202 抜き |")
    md.append("|---|---|---|---|")
    for m in REFERENCE:
        a = judge(data, m, OFF_ALL, COEF_ALL)
        b3 = judge(data, m, OFF_NO202, COEF_NO202)
        md.append(f"| {m['name']} | {_fmt(a['d'], m, True)} {m['unit']} | {_z(a['z'])} | {_z(b3['z'])} |")
    md.append("")

    md.append("## 0.200 からの離れ（10 組の |揺らし − 0.200| の和）")
    md.append("")
    md.append("| 数 | 0.199 | 0.201 | 0.202 |")
    md.append("|---|---|---|---|")
    for m in METRICS:
        cells = []
        for j in JITTERS:
            s = sum(
                abs(_value(data[pk]["off"][j], m["key"], data[pk]["fx_islands"])
                    - _value(data[pk]["off"]["0200"], m["key"], data[pk]["fx_islands"]))
                for pk in PAIRS
            )
            cells.append(f"{_fmt(s, m)} {m['unit']}")
        md.append(f"| {m['name']} | " + " | ".join(cells) + " |")
    md.append("")

    md.append("## 組ごとの値")
    md.append("")
    for m in METRICS + REFERENCE:
        md.append(f"### {m['name']}（{m['unit']}）")
        md.append("")
        md.append("| 組 | 入 | 切 0.199 | 切 0.200 | 切 0.201 | 切 0.202 | 切 4 本の平均 | 入 − 平均 |")
        md.append("|---|---|---|---|---|---|---|---|")
        a = judge(data, m, OFF_ALL, COEF_ALL)
        for p in a["per_pair"]:
            md.append(
                f"| {p['pair']} | {_fmt(p['on'], m)} | " + " | ".join(_fmt(p["off"][k], m) for k in OFF_ALL)
                + f" | {_fmt(p['mean'], m)} | {_fmt(p['d'], m, True)} |"
            )
        md.append("")
    md.append("⑤ の島は、組ごとに 5 本（入と切 4 本）のどれでも終盤の外貨の持ち高がある島だけを足した。")
    md.append("")
    return "\n".join(md) + "\n", {"lines": lines_out}


# --- 基準（0.200）を作る ------------------------------------------------------------------


def make_baseline(fourth: str, dig: str, out: str) -> None:
    pairs: dict[str, Any] = {}
    for pk in PAIRS:
        side = {}
        for arm in ("off", "on"):
            sm_p = [p for p in glob.glob(os.path.join(fourth, f"*-w203-{arm}-{pk}.json"))]
            pr_p = glob.glob(os.path.join(fourth, f"*-w203-{arm}-{pk}.w203.json"))
            fac_p = glob.glob(os.path.join(dig, f"*dig-{arm}-{pk}.dig-fac.json"))
            dsm_p = [p for p in glob.glob(os.path.join(dig, f"*dig-{arm}-{pk}.json"))
                     if not p.endswith((".dig-fac.json", ".w203.json"))]
            if not (len(sm_p) == len(pr_p) == len(fac_p) == len(dsm_p) == 1):
                raise SystemExit(f"{pk} {arm}: 4 回目か w203-dig-1219 の記録がちょうど 1 つずつ無い")
            sm = _load(sm_p[0])
            dsm = _load(dsm_p[0])
            if sm.get("digest") != dsm.get("digest"):
                raise SystemExit(f"{pk} {arm}: 4 回目と w203-dig-1219 の digest が違う")
            rec = record(sm, _load(pr_p[0]), _load(fac_p[0]))
            rec["source"] = {"fourth": os.path.basename(sm_p[0]), "dig_fac": os.path.basename(fac_p[0])}
            side[arm] = rec
        pairs[pk] = side
    doc = {
        "about": "W-203 の揺らしの回しの基準: 切 0.200 と入 0.200 の組ごとの数（4 回目 w203-merchant-fx-4-1219 の "
        ".json・.w203.json と、記録だけの回し w203-dig-1219 の .dig-fac.json から tally.py --make-baseline で作った）",
        "pairs": pairs,
    }
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write("\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--local")
    ap.add_argument("--out", required=True)
    ap.add_argument("--make-baseline", action="store_true")
    ap.add_argument("--fourth")
    ap.add_argument("--dig")
    ap.add_argument("--baseline")
    a = ap.parse_args()
    if a.make_baseline:
        make_baseline(a.fourth, a.dig, a.out)
        return
    base_path = a.baseline or os.path.join(os.path.dirname(os.path.abspath(__file__)), "baseline-0200.json")
    base = _load(base_path)
    if a.manifest:
        runs = runs_from_manifest(a.manifest)
    elif a.local:
        runs = runs_from_dir(a.local)
    else:
        raise SystemExit("--manifest か --local が要る")
    jit, problems = collect_jitter(runs)
    problems += checks(base, jit)
    table, result = build(base, jit, problems)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(table)
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
        fh.write("\n")


if __name__ == "__main__":
    main()

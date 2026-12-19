"""W-203 の揺らしの回しの 2 回目（w203-jitter2-1219）の集計。

2026-12-19 の会議の結論（掲示板 #9237、全文は共有フォルダの meeting-w203-jitter-conclusion.md）で決めた
比べ方を、結果を見る前に固定した物。割れの決め方は、その後の司会の答えとコデックスの指摘（#9239）で直した。

■ 使う本（組ごと）
- 入 8 本・切 8 本: market.price_speed 0.1985・0.199・0.1995・0.200・0.2005・0.201・0.2015・0.202。
  入 0.200 と切 0.200 は 4 回目（w203-merchant-fx-4-1219）、切 0.199・0.201・0.202 は w203-jitter-1219、
  残り（入 7 本・切 4 本）がこの回し。前の回しの数は baseline-j2.json（tally.py --make-baseline で作る）。
- 新しい 4 つの値: 0.1985・0.1995・0.2005・0.2015（両側とも 4 本ずつ、値もそろう。まだ誰も見ていない本）。

■ 比べ方（担当の見立て、共有フォルダの w339/w203-jitter-assessment.md の 3）
組ごとの差 =（入 n 本の平均 − 切 n 本の平均）、分散 =（入の不偏分散 + 切の不偏分散）÷ 2。
判定値 = 差の 10 組の和 ÷ √(分散の 10 組の和 × 2 ÷ n)、見分けられる幅 = 2.5 × √(分散の 10 組の和 × 2 ÷ n)。
悪い向きに 2.5 を超えたら「変動の外」（fail、1 件ずつ見る）。超えず、幅が上限以内なら「受け入れ」（pass）、
上限を超えたら「見分けられない」（hold、会議へ）。判定は 8 本ずつで出す。悪い向きの差 = 差 × 悪い向き
（①④ は 差、⑤ は 切 − 入）。⑤ の和は、組ごとに 8 本ずつの 16 本ともに数のある島で、3 通りとも同じ島を使う。
16 本のどれかに数の無い島があれば、組・島・数の無い本を表に書く（無ければ書かない）。

■ 割れ（有利な方を採らず会議に戻す、hold）の決め方（司会の答えと #9239）
- 0.202 を両側から抜いた 7 本ずつ: 判定が 8 本ずつと違えば割れ。
- 新しい 4 つの値だけの 4 本ずつ: すでに結果を見た本が差をゆがめていないかの確かめ。4 本ずつの幅は表に
  書くだけで、判定には使わない。
  - 8 本ずつが「変動の外」: 4 本ずつの悪い向きの差が 8 本ずつの悪い向きの差の半分以上なら割れなし、
    そうでなければ割れ。
  - 8 本ずつが「受け入れ」: 4 本ずつが変動の外（悪い向きに 2.5 超え）か、4 本ずつの悪い向きの差が 8 本ずつの
    見分けられる幅を超えたら割れ。どちらでもなければ割れなし。
  - 8 本ずつが「見分けられない」: そのまま保留（4 本ずつでは確かめない）。

■ 線
- 決めた線: ④ 小売の倒産（.dig-fac.json の店の facility_bankrupt の行、上限 174 件）・④ 品切れの崩れ
  （stockout、上限 11 件）。
- ① 銀行・④ firm_cascade・⑤ 為替: 12-19 19:09 JST に本人が線を替えると決めた（コーディネーターのカード。
  「これから回す新しい本だけで、新しい線で判定します。今までの結果には当て直しません。」）。新しい線（細かい数は
  会議 #9237 の物）を新しい 4 つの値だけ（両側 4 本ずつ）で判定し、8 本ずつは参考。前の線（#9189 の形、上限
  0.0085 億・1 件・0.154 兆）は上の比べ方で出し、参考として並べる。
  - ① 新しい線: 銀行の破綻の数（bank_failures_total）と規制の下限を下回った銀行の月の数（under_regulatory_turns）。
    どちらかの判定値が悪い向きに 2.5 を超えたら落ち。超えなければ「悪化は見つからなかった」と書き、幅を添える
    （「悪化は小さいと確かめた」とは書かない）。替えるわけ（結果とは別）: 不足額は、割れの月が記録されるかが
    月の中の順番で決まり、実害を映さない。
  - ⑤ 新しい線: 島ごとの比（入 4 本の平均 ÷ 切 4 本の平均、終盤 100 ターンの外貨の持ち高の月平均、8 本ともに数の
    ある島、切の平均が 0 の島は別に数える）の 10 組を通した中央値が 0.85 以上。0.85 の出どころ: 12-15 の線
    （島ごとの比の中央値と合計比がどちらも 0.85 以上）の中央値の半分をそのまま残す。合計比と比の低い島は参考。
  - ④ firm_cascade 新しい線: 件数をやめ、1 件ずつ自然か不具合かを見る（12-01 の本人の決まり）。集計では
    決めない。司会の答え: 新しい 4 つの値の入の側に 1 件でもあれば hold（1 件ずつ見終わるまで全体も保留）、
    1 件も無ければ pass（見る件が無い）。見るのは入の側のすべての件で、種・島・発端の企業で切の側と突き合わせて
    「入だけ」「両方」に分け、#9166 の 5 つに分ける。表には本ごとの件数と、件ごとの組・値・島・ターン・発端の
    企業（.json の collapse.found）と、切の側の同じ島の件の機械の下見を並べる。

■ 倒産の割合（#9237 の 2。小売が変動の外のときに見る物。新しい 4 つの値で両側をそろえる）
倒産の割合 = 店の倒産の数 ÷ 動いている店の延べ数（店 × 月。.dig-shops.json の run を足す）。T1〜240 と
T241 からに分ける。店の数の行 t はターン t の計算の前の数、新しくできた店の行 t は t − 1 のターンにできた店。
増えた分 = 割合の平均 ×（延べ数の差）［多くできた分］+ 延べ数の平均 ×（割合の差）［潰れやすくなった分］。

■ 全部の線を保留にする時
この回しの出力（.json・.w203.json・.dig-fac.json・.dig-shops.json）が欠けている、.json に digest か
collapse.counts が無い、arm や price_speed が名前と違う、W-338・W-339 の切り替えか code_fingerprint が
4 回目と違う、店の数がターンの数だけ無い、同じ組の 16 本の中に digest が同じ本がある、.json の collapse.found の
firm_cascade の件の数が collapse.counts と違う。

使い方:
    python tally.py --manifest MANIFEST.json --out OUT_DIR        （受付の集計）
    python tally.py --local DIR --out OUT_DIR                     （平らに置いた出力から）
    python tally.py --make-baseline --fourth DIR --dig DIR --jit1 DIR --out baseline-j2.json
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
    r"^j2-(?P<arm>(?P<side>on|off)(?P<ps>1985|1990|1995|2005|2010|2015|2020))"
    r"-(?P<set>long|full)-(?P<scenario>[a-z]+)-s(?P<seed>[0-9]+)$"
)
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
SPEED = {
    "1985": 0.1985,
    "1990": 0.199,
    "1995": 0.1995,
    "2000": 0.2,
    "2005": 0.2005,
    "2010": 0.201,
    "2015": 0.2015,
    "2020": 0.202,
}
NEW_RUNS = {"on": ("1985", "1990", "1995", "2005", "2010", "2015", "2020"), "off": ("1985", "1995", "2005", "2015")}
BASE_RUNS = {"on": ("2000",), "off": ("1990", "2000", "2010", "2020")}
JIT1 = {"1990": "0199", "2010": "0201", "2020": "0202"}
ALL8 = ("1985", "1990", "1995", "2000", "2005", "2010", "2015", "2020")
NO202 = tuple(v for v in ALL8 if v != "2020")
NEW4 = ("1985", "1995", "2005", "2015")
VERSIONS = (("8 本ずつ", ALL8), ("0.202 抜き（7 本ずつ）", NO202), ("新しい 4 つの値だけ（4 本ずつ）", NEW4))
Z_LIMIT = 2.5
HALF = 0.5  # 8 本ずつが変動の外の時、4 本ずつの悪い向きの差に求める 8 本ずつの悪い向きの差の割合
MERCHANT_END = 240
FX_MEDIAN_LINE = 0.85

DECIDED = (
    {"id": "w203-j2-retail", "key": "retail_bk", "name": "④ 小売の倒産（倒産だけ）", "worse": 1, "limit": 174.0,
     "unit": "件", "scale": 1.0, "digits": 1},
    {"id": "w203-j2-stockout", "key": "stockout", "name": "④ 品切れの崩れ（stockout）", "worse": 1, "limit": 11.0,
     "unit": "件", "scale": 1.0, "digits": 1},
)
KEEP = (
    {"id": "w203-j2-bank", "key": "deficit", "name": "① 銀行の不足額", "worse": 1, "limit": 850_000.0,
     "unit": "億", "scale": 1e8, "digits": 4},
    {"id": "w203-j2-firm-cascade", "key": "firm_cascade", "name": "④ firm_cascade", "worse": 1, "limit": 1.0,
     "unit": "件", "scale": 1.0, "digits": 2},
    {"id": "w203-j2-fx", "key": "fx", "name": "⑤ 外貨の持ち高の合計（終盤 100 ターンの月平均）", "worse": -1,
     "limit": 1.54e11, "unit": "兆", "scale": 1e12, "digits": 3},
)
BANK_NEW = (
    {"key": "bank_fail", "name": "銀行の破綻の数", "worse": 1, "unit": "件", "scale": 1.0, "digits": 2},
    {"key": "under_reg", "name": "規制の下限を下回った銀行の月の数", "worse": 1, "unit": "月", "scale": 1.0,
     "digits": 1},
)
REFERENCE = (
    {"key": "retail_all", "name": "参考: 小売の倒産（清算込み）", "worse": 1, "unit": "件", "scale": 1.0, "digits": 1},
    {"key": "retail_bk_early", "name": "参考: 小売の倒産のうち T1〜240（商人の間）", "worse": 1, "unit": "件",
     "scale": 1.0, "digits": 1},
    {"key": "retail_bk_late", "name": "参考: 小売の倒産のうち T241 から（商人の後）", "worse": 1, "unit": "件",
     "scale": 1.0, "digits": 1},
    {"key": "cap_neg", "name": "参考: 資本が負になった銀行の月の数", "worse": 1, "unit": "月", "scale": 1.0,
     "digits": 2},
)
VERDICT = {"outside": "fail", "accept": "pass", "indistinct": "hold", "split": "hold", "notfound": "pass"}
WORDS = {
    "outside": "変動の外",
    "accept": "変動の内・幅が上限以内（受け入れ）",
    "indistinct": "見分けられない（幅が上限を超える）",
    "split": "割れた（会議に戻す）",
    "notfound": "悪化は見つからなかった",
}

# --- 記録を読む -----------------------------------------------------------------------


def _load(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def shop_bankrupt(fac: dict[str, Any]) -> tuple[int, int]:
    """店の倒産（facility_bankrupt の行）の数と、そのうち T240 まで（tally.py・dig_analyze.py と同じ数え方）。"""
    shop_kinds = {rec["k"] for recs in fac["facilities"].values() for rec in recs.values() if rec.get("shop")}
    total = early = 0
    for t, _iid, kind, fk in fac["fail_log"]:
        if kind == "facility_bankrupt" and fk in shop_kinds:
            total += 1
            if t <= MERCHANT_END:
                early += 1
    return total, early


def shop_counts(shops: dict[str, Any]) -> dict[str, Any]:
    """動いている店の延べ数（店 × 月）と新しくできた店の数を T1〜240 と T241 からに分ける。"""
    out = {"exp_early": 0, "exp_late": 0, "new_early": 0, "new_late": 0, "rows_max": 0, "t_max": 0}
    for rows in shops["islands"].values():
        out["rows_max"] = max(out["rows_max"], len(rows))
        for t, run, _b, _s, _c, new in rows:
            out["t_max"] = max(out["t_max"], t)
            if t <= MERCHANT_END:
                out["exp_early"] += run
            else:
                out["exp_late"] += run
            if t - 1 <= MERCHANT_END:
                out["new_early"] += new
            else:
                out["new_late"] += new
    out["price_speed"] = shops.get("price_speed")
    out["arm"] = shops.get("arm")
    out["first_t"] = shops.get("first_t")
    return out


def record(summary: dict[str, Any], probe: dict[str, Any], fac: dict[str, Any],
           shops: dict[str, Any] | None = None) -> dict[str, Any]:
    counts = summary["collapse"]["counts"]
    banking = probe.get("banking") or {}
    bk, early = shop_bankrupt(fac)
    fx = {
        str(iid): float(v["late_fx_holdings_mean"])
        for iid, v in (probe.get("islands") or {}).items()
        if isinstance(v, dict) and v.get("late_fx_holdings_mean") is not None
    }
    rec = {
        "digest": summary.get("digest"),
        "code_fingerprint": summary.get("code_fingerprint"),
        "turns": summary.get("turns"),
        "arm": probe.get("arm"),
        "receiver_limits": probe.get("receiver_limits"),
        "receiver_budget": probe.get("receiver_budget"),
        "deficit": float(banking.get("capital_deficit_sum", 0.0) or 0.0),
        "cap_neg": int(banking.get("capital_negative_turns", 0) or 0),
        "under_reg": int(banking.get("under_regulatory_turns", 0) or 0),
        "bank_fail": int(banking.get("bank_failures_total", 0) or 0),
        "retail_bk": bk,
        "retail_bk_early": early,
        "retail_bk_late": bk - early,
        "retail_all": int((probe.get("retail") or {}).get("failures_all", 0) or 0),
        "firm_cascade": int(counts.get("firm_cascade", 0)),
        "stockout": int(counts.get("stockout", 0)),
        "fx": fx,
        # 連鎖倒産の件（関門の数え方で島ごとに 1 件）: [島, 始まったターン, 当たったターンの数, 企業（多い順）]
        "fc_events": [
            [int(e.get("island")), int(e.get("first")), int(e.get("turns", 0)), list(e.get("what") or [])]
            for e in (summary["collapse"].get("found") or [])
            if isinstance(e, dict) and e.get("kind") == "firm_cascade"
        ],
    }
    if shops is not None:
        rec["shops"] = shop_counts(shops)
    return rec


def _valid_summary(sm: Any) -> bool:
    return (
        isinstance(sm, dict)
        and isinstance(sm.get("collapse"), dict)
        and isinstance(sm["collapse"].get("counts"), dict)
        and bool(sm.get("digest"))
    )


# --- 集める -----------------------------------------------------------------------------


def _slot_key(name: str, bn: str) -> str | None:
    for key, suffix in (("w203", ".w203.json"), ("fac", ".dig-fac.json"), ("shops", ".dig-shops.json"),
                        ("json", ".json")):
        if bn == f"{name}{suffix}":
            return key
    return None


def runs_from_manifest(man_path: str) -> dict[str, dict[str, str]]:
    man = _load(man_path)
    base = man.get("work_dir") or os.path.dirname(os.path.abspath(man_path))
    out: dict[str, dict[str, str]] = {}
    for name, info in (man.get("runs") or {}).items():
        if not NAME.match(name):
            continue
        slot: dict[str, str] = {}
        for p in (info.get("artifacts") or {}).values():
            key = _slot_key(name, os.path.basename(p))
            if key:
                slot[key] = p if os.path.isabs(p) else os.path.join(base, p)
        out[name] = slot
    return out


def runs_from_dir(d: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for p in sorted(glob.glob(os.path.join(d, "*j2-*.json"))):
        bn = os.path.basename(p)
        i = bn.find("j2-")
        for key, suffix in (("w203", ".w203.json"), ("fac", ".dig-fac.json"), ("shops", ".dig-shops.json"),
                            ("json", ".json")):
            if bn.endswith(suffix):
                name = bn[i : -len(suffix)]
                if NAME.match(name):
                    out.setdefault(name, {})[key] = p
                break
    return out


def collect(runs: dict[str, dict[str, str]]) -> tuple[dict[tuple[str, str, str], dict], list[str]]:
    got: dict[tuple[str, str, str], dict] = {}
    problems: list[str] = []
    for pk in PAIRS:
        for side, values in NEW_RUNS.items():
            for v in values:
                name = f"j2-{side}{v}-{pk}"
                paths = runs.get(name) or {}
                if not all(paths.get(k) for k in ("json", "w203", "fac", "shops")):
                    problems.append(f"{name}: 出力が揃っていない（.json・.w203.json・.dig-fac.json・.dig-shops.json）")
                    continue
                sm = _load(paths["json"])
                if not _valid_summary(sm):
                    problems.append(f"{name}: .json に collapse.counts か digest が無い")
                    continue
                got[(pk, side, v)] = record(sm, _load(paths["w203"]), _load(paths["fac"]), _load(paths["shops"]))
    return got, problems


def checks(base: dict[str, Any], new: dict[tuple[str, str, str], dict]) -> list[str]:
    problems = []
    fp = base["code_fingerprint"]
    for pk in PAIRS:
        ref = base["pairs"][pk]
        seen: dict[str, str] = {}
        for side, values in BASE_RUNS.items():
            for v in values:
                seen.setdefault(ref[side][v]["digest"], f"{side}{v}")
        for side, values in NEW_RUNS.items():
            for v in values:
                r = new.get((pk, side, v))
                if r is None:
                    continue
                name = f"j2-{side}{v}-{pk}"
                if r["arm"] != side:
                    problems.append(f"{name}: arm が名前と違う（{r['arm']}）")
                sh = r["shops"]
                if sh["arm"] != side or sh["price_speed"] != SPEED[v]:
                    problems.append(f"{name}: .dig-shops.json の arm・price_speed が名前と違う（{sh['arm']}・"
                                    f"{sh['price_speed']}）")
                if sh["first_t"] != 1 or sh["rows_max"] != r["turns"] or sh["t_max"] != r["turns"]:
                    problems.append(f"{name}: 店の数がターンの数だけ無い（first_t {sh['first_t']}・"
                                    f"行 {sh['rows_max']}・ターン {r['turns']}）")
                for k in ("receiver_limits", "receiver_budget"):
                    if r[k] != ref[side]["2000"][k]:
                        problems.append(f"{name}: {k} が 4 回目の同じ側と違う（{r[k]} と {ref[side]['2000'][k]}）")
                if r["code_fingerprint"] != fp:
                    problems.append(f"{name}: code_fingerprint が 4 回目と違う")
                if len(r["fc_events"]) != r["firm_cascade"]:
                    problems.append(f"{name}: collapse.found の firm_cascade の件の数（{len(r['fc_events'])}）が "
                                    f"collapse.counts（{r['firm_cascade']}）と違う")
                if r["digest"] in seen:
                    problems.append(f"{name}: digest が {seen[r['digest']]} と同じ（揺らしが当たっていない）")
                seen.setdefault(r["digest"], f"{side}{v}")
    return problems


def build_data(base: dict[str, Any], new: dict[tuple[str, str, str], dict]) -> dict[str, dict[str, Any]]:
    data: dict[str, dict[str, Any]] = {}
    for pk in PAIRS:
        ref = base["pairs"][pk]
        side_runs: dict[str, dict[str, Any]] = {"on": {}, "off": {}}
        for side in ("on", "off"):
            for v in BASE_RUNS[side]:
                side_runs[side][v] = ref[side][v]
            for v in NEW_RUNS[side]:
                side_runs[side][v] = new[(pk, side, v)]
        data[pk] = side_runs
    return data


# --- 判定 -------------------------------------------------------------------------------


def _fx_islands(d: dict[str, Any], values: tuple[str, ...]) -> list[str]:
    runs = [d["on"][v] for v in values] + [d["off"][v] for v in values]
    return sorted(set.intersection(*(set(r["fx"]) for r in runs)), key=int)


def fx_dropped(data: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """⑤ で外した島: 組の 16 本のどれかに数が無い島（前の線の和から外した）と、数の無い本（無ければ空）。
    new4 は、新しい 4 つの値の本に数が無く、島ごとの比の中央値からも外した島。"""
    out = []
    for pk in PAIRS:
        runs = {(side, v): set(data[pk][side][v]["fx"]) for side in ("on", "off") for v in ALL8}
        gone = sorted(set.union(*runs.values()) - set.intersection(*runs.values()), key=int)
        if gone:
            lack = {i: [(side, v) for (side, v), isl in runs.items() if i not in isl] for i in gone}
            out.append({
                "pair": pk,
                "gone": gone,
                "missing": {i: [f"{'入' if side == 'on' else '切'} {SPEED[v]}" for side, v in lack[i]] for i in gone},
                "new4": [i for i in gone if any(v in NEW4 for _side, v in lack[i])],
            })
    return out


def _value(rec: dict[str, Any], key: str, islands: list[str]) -> float:
    if key == "fx":
        return sum(rec["fx"][i] for i in islands)
    return float(rec[key])


def judge(data: dict[str, dict[str, Any]], m: dict[str, Any], values: tuple[str, ...],
          isl_values: tuple[str, ...] | None = None) -> dict[str, Any]:
    """values の本で比べる。⑤ の島は isl_values（無ければ values）の本すべてに数のある島。"""
    n = len(values)
    total_d = 0.0
    total_var = 0.0
    per_pair = []
    for pk in PAIRS:
        d = data[pk]
        isl = _fx_islands(d, isl_values or values) if m["key"] == "fx" else []
        on = [_value(d["on"][v], m["key"], isl) for v in values]
        off = [_value(d["off"][v], m["key"], isl) for v in values]
        diff = statistics.fmean(on) - statistics.fmean(off)
        var = (statistics.variance(on) + statistics.variance(off)) / 2
        total_d += diff
        total_var += var
        per_pair.append({"pair": pk, "on": on, "off": off, "d": diff, "var": var})
    se = math.sqrt(total_var * 2 / n)
    if se > 0:
        z = total_d / se
    else:
        z = 0.0 if total_d == 0 else math.copysign(math.inf, total_d)
    z_bad = z * m["worse"]
    width = Z_LIMIT * se
    if z_bad > Z_LIMIT:
        verdict = "outside"
    elif "limit" not in m:
        verdict = "notfound"
    elif width <= m["limit"]:
        verdict = "accept"
    else:
        verdict = "indistinct"
    return {"n": n, "d": total_d, "var": total_var, "se": se, "z": z, "z_bad": z_bad, "width": width,
            "verdict": verdict, "per_pair": per_pair}


def judge3(data: dict[str, dict[str, Any]],
           m: dict[str, Any]) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """8 本ずつで判定し、頭の説明の「割れの決め方」で割れを決める。⑤ の島は 3 通りとも 8 本ずつの島。"""
    res = [judge(data, m, values, ALL8) for _label, values in VERSIONS]
    r8, r7, r4 = res
    v8 = r8["verdict"]
    u = m["unit"]
    d8w = r8["d"] * m["worse"]
    d4w = r4["d"] * m["worse"]
    reasons = []
    if r7["verdict"] != v8:
        reasons.append(f"0.202 抜きの 7 本ずつの判定（{WORDS[r7['verdict']]}）が 8 本ずつと違う")
    if v8 == "outside":
        half = HALF * d8w
        if d4w >= half:
            check = (f"悪い向きの差 {_fmt(d4w, m, True)}{u} が 8 本ずつの悪い向きの差の半分 "
                     f"{_fmt(half, m, True)}{u} 以上（割れなし）")
        else:
            check = (f"悪い向きの差 {_fmt(d4w, m, True)}{u} が 8 本ずつの悪い向きの差の半分 "
                     f"{_fmt(half, m, True)}{u} に届かない（割れ）")
            reasons.append("新しい 4 つの値の悪い向きの差が 8 本ずつの半分に届かない")
    elif v8 == "accept":
        bad = []
        if r4["z_bad"] > Z_LIMIT:
            bad.append(f"新しい 4 つの値だけで変動の外（判定値 {_z(r4['z'])}）")
        if d4w > r8["width"]:
            bad.append(f"新しい 4 つの値の悪い向きの差 {_fmt(d4w, m, True)}{u} が 8 本ずつの見分けられる幅 "
                       f"{_fmt(r8['width'], m)}{u} を超えた")
        if bad:
            check = "・".join(bad) + "（割れ）"
            reasons += bad
        else:
            check = (f"変動の外でなく（判定値 {_z(r4['z'])}）、悪い向きの差 {_fmt(d4w, m, True)}{u} が "
                     f"8 本ずつの見分けられる幅 {_fmt(r8['width'], m)}{u} 以内（割れなし）")
    else:
        check = "8 本ずつが見分けられないので、そのまま保留（4 本ずつでは確かめない）"
    final = "split" if reasons else v8
    return res, final, {"check4": check, "reasons": reasons}


def fc_on_events(data: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """新しい 4 つの値の入の側の連鎖倒産の件と、同じ組の切の側（新しい 4 つの値）の同じ島の件の機械の下見。"""
    out = []
    for pk in PAIRS:
        offs = [(v, ev) for v in NEW4 for ev in data[pk]["off"][v].get("fc_events", [])]
        for v in NEW4:
            for island, first, turns, firms in data[pk]["on"][v].get("fc_events", []):
                same_isl = [(vo, ev) for vo, ev in offs if ev[0] == island]
                same_firm = [(vo, ev) for vo, ev in same_isl if set(ev[3]) & set(firms)]
                if same_firm:
                    hint = "両方の候補（同じ島・同じ企業）"
                elif same_isl:
                    hint = "同じ島（企業は違う）"
                else:
                    hint = "入だけの候補"
                off_text = "；".join(f"{SPEED[vo]} T{ev[1]} {'・'.join(ev[3]) or '-'}" for vo, ev in same_isl) or "無し"
                out.append({"pair": pk, "value": v, "island": island, "first": first, "turns": turns,
                            "firms": firms, "off_text": off_text, "hint": hint})
    return out


def fx_median(data: dict[str, dict[str, Any]], values: tuple[str, ...]) -> dict[str, Any]:
    ratios: list[float] = []
    rows = []
    on_sum = off_sum = 0.0
    zero_zero = zero_pos = 0
    pair_dir = {"bad": 0, "good": 0, "zero": 0}
    for pk in PAIRS:
        d = data[pk]
        isl = _fx_islands(d, values)
        p_on = p_off = 0.0
        for i in isl:
            m_on = statistics.fmean(d["on"][v]["fx"][i] for v in values)
            m_off = statistics.fmean(d["off"][v]["fx"][i] for v in values)
            p_on += m_on
            p_off += m_off
            if m_off > 0:
                ratios.append(m_on / m_off)
                rows.append((m_on / m_off, pk, i, m_on, m_off))
            elif m_on == 0:
                zero_zero += 1
            else:
                zero_pos += 1
        on_sum += p_on
        off_sum += p_off
        pair_dir["bad" if p_on < p_off else ("good" if p_on > p_off else "zero")] += 1
    med = statistics.median(ratios) if ratios else None
    return {
        "median": med,
        "n": len(ratios),
        "sum_ratio": (on_sum / off_sum) if off_sum > 0 else None,
        "zero_zero": zero_zero,
        "zero_pos": zero_pos,
        "lowest": sorted(rows)[:10],
        "largest_drop": sorted(rows, key=lambda r: r[3] - r[4])[:10],
        "pair_dir": pair_dir,
    }


def shop_split(data: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """新しい 4 つの値で、両側の店の倒産・延べ数・新しい店を足し、増えた分を 2 つに分ける。"""
    out: dict[str, Any] = {"periods": {}, "per_pair": []}
    periods = (("T1〜240", "early"), ("T241 から", "late"), ("全期間", "all"))
    n = len(NEW4)

    def get(rec: dict[str, Any], what: str, per: str) -> float:
        sh = rec["shops"]
        if what == "bk":
            e, la = rec["retail_bk_early"], rec["retail_bk_late"]
        elif what == "exp":
            e, la = sh["exp_early"], sh["exp_late"]
        else:
            e, la = sh["new_early"], sh["new_late"]
        return float({"early": e, "late": la, "all": e + la}[per])

    for label, per in periods:
        tot = {side: {w: 0.0 for w in ("bk", "exp", "new")} for side in ("on", "off")}
        zsum = {w: [0.0, 0.0] for w in ("bk", "exp", "new", "rate")}
        for pk in PAIRS:
            d = data[pk]
            vals: dict[str, dict[str, list[float]]] = {}
            for side in ("on", "off"):
                vals[side] = {w: [get(d[side][v], w, per) for v in NEW4] for w in ("bk", "exp", "new")}
                vals[side]["rate"] = [
                    (b / e) if e > 0 else 0.0 for b, e in zip(vals[side]["bk"], vals[side]["exp"], strict=True)
                ]
                for w in ("bk", "exp", "new"):
                    tot[side][w] += sum(vals[side][w]) / n
            for w in ("bk", "exp", "new", "rate"):
                zsum[w][0] += statistics.fmean(vals["on"][w]) - statistics.fmean(vals["off"][w])
                zsum[w][1] += (statistics.variance(vals["on"][w]) + statistics.variance(vals["off"][w])) / 2
            if per == "late":
                out["per_pair"].append({
                    "pair": pk,
                    **{f"{side}_{w}": statistics.fmean(vals[side][w]) for side in ("on", "off")
                       for w in ("bk", "exp", "new")},
                })
        r_on = tot["on"]["bk"] / tot["on"]["exp"] if tot["on"]["exp"] > 0 else 0.0
        r_off = tot["off"]["bk"] / tot["off"]["exp"] if tot["off"]["exp"] > 0 else 0.0
        e_on, e_off = tot["on"]["exp"], tot["off"]["exp"]
        zs = {}
        for w, (dsum, vsum) in zsum.items():
            se = math.sqrt(vsum * 2 / n)
            zs[w] = (dsum / se) if se > 0 else (0.0 if dsum == 0 else math.copysign(math.inf, dsum))
        out["periods"][label] = {
            "on": tot["on"],
            "off": tot["off"],
            "rate_on": r_on,
            "rate_off": r_off,
            "d_bk": tot["on"]["bk"] - tot["off"]["bk"],
            "part_more": (r_on + r_off) / 2 * (e_on - e_off),
            "part_rate": (e_on + e_off) / 2 * (r_on - r_off),
            "z": zs,
        }
    return out


# --- 書く -------------------------------------------------------------------------------


def _fmt(v: float | None, m: dict[str, Any], sign: bool = False) -> str:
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


def _num(v: float | None, digits: int = 3) -> str:
    return "-" if v is None else f"{v:,.{digits}f}".replace("-", "−")


def _versions_md(md: list[str], m: dict[str, Any], res: list[dict[str, Any]], final: str,
                 info: dict[str, Any], ref: bool = False) -> None:
    r8, r7, r4 = res
    u = m["unit"]
    lim = f"{_fmt(m['limit'], m)} {u}"
    same = "8 本ずつと同じ" if r7["verdict"] == r8["verdict"] else "8 本ずつと違う → 割れ"
    md.append(f"| {m['name']} の比べ方 | 差（10 組の和） | 判定値 | 見分けられる幅 | 上限 | 判定・確かめ |")
    md.append("|---|---|---|---|---|---|")
    md.append(f"| 8 本ずつ{'' if ref else '（判定）'} | {_fmt(r8['d'], m, True)} {u} | {_z(r8['z'])} | "
              f"{_fmt(r8['width'], m)} {u} | {lim} | {WORDS[r8['verdict']]} |")
    md.append(f"| 0.202 抜き（7 本ずつ） | {_fmt(r7['d'], m, True)} {u} | {_z(r7['z'])} | {_fmt(r7['width'], m)} {u} | "
              f"{lim} | {WORDS[r7['verdict']]}（{same}） |")
    md.append(f"| 新しい 4 つの値だけ（4 本ずつ、確かめ） | {_fmt(r4['d'], m, True)} {u} | {_z(r4['z'])} | "
              f"{_fmt(r4['width'], m)} {u}（書くだけ） | - | {info['check4']} |")
    md.append(f"| **{'前の線での結論（参考）' if ref else '結論'}** | | | | | **{WORDS[final]}** |")
    md.append("")
    if info["reasons"]:
        md.append("割れのわけ: " + "；".join(info["reasons"]) + "。")
        md.append("")


def _note3(m: dict[str, Any], res: list[dict[str, Any]], final: str, info: dict[str, Any],
           ref: bool = False) -> str:
    r8, r7, r4 = res
    u = m["unit"]
    parts = [
        (f"8 本ずつ{'' if ref else '（判定）'}: 差 {_fmt(r8['d'], m, True)}{u}・判定値 {_z(r8['z'])}・幅 "
         f"{_fmt(r8['width'], m)}{u}"
         f"（上限 {_fmt(m['limit'], m)}{u}）・{WORDS[r8['verdict']]}"),
        (f"0.202 抜き（7 本ずつ）: 差 {_fmt(r7['d'], m, True)}{u}・判定値 {_z(r7['z'])}・幅 "
         f"{_fmt(r7['width'], m)}{u}・{WORDS[r7['verdict']]}"),
        (f"新しい 4 つの値だけ（4 本ずつ、確かめ）: 差 {_fmt(r4['d'], m, True)}{u}・判定値 {_z(r4['z'])}・幅 "
         f"{_fmt(r4['width'], m)}{u}（書くだけ）・{info['check4']}"),
    ]
    tail = f" → {WORDS[final]}"
    if info["reasons"]:
        tail += "（" + "；".join(info["reasons"]) + "）"
    return "；".join(parts) + tail


def _per_pair_md(md: list[str], m: dict[str, Any], res8: dict[str, Any]) -> None:
    md.append(f"### {m['name']}（{m['unit']}、8 本ずつ。並びは price_speed "
              "0.1985・0.199・0.1995・0.200・0.2005・0.201・0.2015・0.202）")
    md.append("")
    md.append("| 組 | 入 8 本 | 切 8 本 | 入の平均 − 切の平均 |")
    md.append("|---|---|---|---|")
    for p in res8["per_pair"]:
        on = "・".join(_fmt(x, m) for x in p["on"])
        off = "・".join(_fmt(x, m) for x in p["off"])
        md.append(f"| {p['pair']} | {on} | {off} | {_fmt(p['d'], m, True)} |")
    md.append("")


def build(base: dict[str, Any], new: dict[tuple[str, str, str], dict], problems: list[str]) -> tuple[str, dict]:
    md = ["# w203-jitter2-1219 の集計（2026-12-19 の会議の結論 #9237 の比べ方）", ""]
    md.append("入と切を 8 本ずつ（price_speed 0.1985・0.199・0.1995・0.200・0.2005・0.201・0.2015・0.202）並べた。"
              "新しい 4 つの値（0.1985・0.1995・0.2005・0.2015）はこの回しだけの本で、両側とも 4 本ずつ。"
              "比べ方と割れの決め方は tally.py の頭の説明のとおり（結果を見る前に固定）。悪い向きは ①④ が多い向き、"
              "⑤ が少ない向き。")
    md.append("")
    lines_out = []
    if problems:
        md.append("## 揃っていない・確かめで外れた物（全部の線を保留にした）")
        md.append("")
        md += [f"- {p}" for p in problems]
        md.append("")
        for m in DECIDED + KEEP:
            lines_out.append({"id": m["id"], "verdict": "hold", "note": "出力が揃っていないか確かめで外れた"})
        return "\n".join(md) + "\n", {"lines": lines_out}

    data = build_data(base, new)
    md.append("## 確かめ")
    md.append("")
    md.append("110 本とも出力が揃い、arm・price_speed・W-338 と W-339 の切り替え・code_fingerprint が 4 回目と同じ。"
              "店の数はどの本も 1 ターン目からターンの数だけある。同じ組の 16 本の digest は全部違う。")
    md.append("")

    md.append("## 決めた線（小売・品切れ）")
    md.append("")
    for m in DECIDED:
        res, final, info = judge3(data, m)
        _versions_md(md, m, res, final, info)
        lines_out.append({"id": m["id"], "verdict": VERDICT[final], "note": _note3(m, res, final, info)})
    md.append("判定は 8 本ずつ。割れ（有利な方を採らず会議に戻す）は、0.202 抜きの 7 本ずつの判定が 8 本ずつと違う時と、"
              "新しい 4 つの値だけの 4 本ずつの確かめで外れた時（8 本ずつが変動の外なら、4 本ずつの悪い向きの差が "
              "8 本ずつの半分に届かない。受け入れなら、4 本ずつが変動の外か、4 本ずつの悪い向きの差が 8 本ずつの見分けられる"
              "幅を超えた）。8 本ずつが見分けられないなら、そのまま保留。4 本ずつの幅は書くだけ（司会の答えと #9239）。")
    md.append("")

    md.append("## 倒産の割合（#9237 の 2。新しい 4 つの値で両側 4 本ずつ、10 組の和を 1 本あたりにした数）")
    md.append("")
    sp = shop_split(data)
    md.append("| 時期 | 側 | 店の倒産 | 動いている店の延べ数（店 × 月） | 新しくできた店 "
              "| 倒産の割合（1,000 店・月あたり） |")
    md.append("|---|---|---|---|---|---|")
    for label, p in sp["periods"].items():
        for side, word in (("on", "入"), ("off", "切")):
            rate = p["rate_on"] if side == "on" else p["rate_off"]
            md.append(f"| {label} | {word} | {_num(p[side]['bk'], 1)} | {_num(p[side]['exp'], 0)} | "
                      f"{_num(p[side]['new'], 1)} | {_num(rate * 1000, 3)} |")
    md.append("")
    md.append("| 時期 | 倒産の増え（入 − 切） | うち多くできた分 | うち潰れやすくなった分 "
              "| 参考の判定値: 倒産・延べ数・新しい店・割合 |")
    md.append("|---|---|---|---|---|")
    for label, p in sp["periods"].items():
        z = p["z"]
        md.append(f"| {label} | {_num(p['d_bk'], 1)} | {_num(p['part_more'], 1)} | {_num(p['part_rate'], 1)} | "
                  f"{_z(z['bk'])}・{_z(z['exp'])}・{_z(z['new'])}・{_z(z['rate'])} |")
    md.append("")
    md.append("多くできた分 = 割合の平均 × 延べ数の差、潰れやすくなった分 = 延べ数の平均 × 割合の差（足すと増えに"
              "なる）。参考の判定値は上と同じ式（4 本ずつ、割合は本ごとの倒産 ÷ 延べ数）で、判定には使わない。")
    md.append("")
    md.append("T241 からの組ごと（新しい 4 つの値の平均）:")
    md.append("")
    md.append("| 組 | 入: 倒産・延べ数・新しい店 | 切: 倒産・延べ数・新しい店 |")
    md.append("|---|---|---|")
    for p in sp["per_pair"]:
        md.append(f"| {p['pair']} | {_num(p['on_bk'], 2)}・{_num(p['on_exp'], 0)}・{_num(p['on_new'], 2)} | "
                  f"{_num(p['off_bk'], 2)}・{_num(p['off_exp'], 0)}・{_num(p['off_new'], 2)} |")
    md.append("")

    md.append("## ① 銀行・④ firm_cascade・⑤ 為替（12-19 19:09 JST に本人が線を替えると決めた）")
    md.append("")
    md.append("本人の決め: 銀行は不足額をやめ、破綻した銀行の数と、自己資本が下限を割った月の数で見る。firm_cascade は"
              "件数をやめ、1 件ずつ自然か不具合かを見る（12-01 の決まりと同じ形）。外貨は全部の島の合計をやめ、"
              "島ごとの比の中央値で見る。これから回す新しい本だけで新しい線で判定し、今までの結果には当て直さない。"
              "細かい数（判定値 2.5・中央値 0.85）は会議 #9237 の物。判定は新しい 4 つの値だけ（両側 4 本ずつ）で、"
              "8 本ずつと前の線（#9189 の形）は参考。")
    md.append("")

    # ① 新しい線
    md.append("### ① 銀行の破綻の数と、規制の下限を下回った銀行の月の数（判定）")
    md.append("")
    md.append("| 数 | 新しい 4 つの値（判定）: 差・判定値・幅 | 8 本ずつ（参考）: 差・判定値・幅 |")
    md.append("|---|---|---|")
    bank_new_bad = False
    bank_parts = []
    for m in BANK_NEW:
        r4 = judge(data, m, NEW4)
        r8 = judge(data, m, ALL8)
        bank_new_bad = bank_new_bad or r4["verdict"] == "outside"
        md.append(f"| {m['name']} | {_fmt(r4['d'], m, True)}・{_z(r4['z'])}・{_fmt(r4['width'], m)} {m['unit']} | "
                  f"{_fmt(r8['d'], m, True)}・{_z(r8['z'])}・{_fmt(r8['width'], m)} {m['unit']} |")
        bank_parts.append(f"{m['name']} 差 {_fmt(r4['d'], m, True)}{m['unit']}・判定値 {_z(r4['z'])}・幅 "
                          f"{_fmt(r4['width'], m)}{m['unit']}")
    bank_new_word = "落ち（判定値が悪い向きに 2.5 を超えた）" if bank_new_bad else "悪化は見つからなかった"
    md.append("")
    md.append(f"結果: **{bank_new_word}**（新しい 4 つの値、両側 4 本ずつ。どちらかの判定値が悪い向きに 2.5 を超えたら"
              "落ち。超えなくても「悪化は小さいと確かめた」とは書かず、幅を添える）。")
    md.append("")

    # ⑤ 新しい線
    f4 = fx_median(data, NEW4)
    f8 = fx_median(data, ALL8)
    if f4["median"] is None:
        fx_new, fx_new_word = "hold", "比べられる島が無い（保留）"
    elif f4["median"] >= FX_MEDIAN_LINE:
        fx_new, fx_new_word = "pass", "通る（中央値が 0.85 以上）"
    else:
        fx_new, fx_new_word = "fail", "落ち（中央値が 0.85 未満）"
    md.append("### ⑤ 島ごとの比の中央値（0.85 以上、判定）")
    md.append("")
    md.append("| 本 | 中央値（島の数） | 合計比（参考） | 切の平均が 0 の島（入も 0・入は正） "
              "| 組ごとの合計の向き（悪い・良い・同じ） |")
    md.append("|---|---|---|---|---|")
    for label, f in (("新しい 4 つの値（判定）", f4), ("8 本ずつ（参考）", f8)):
        dr = f["pair_dir"]
        md.append(f"| {label} | {_num(f['median'], 3)}（{f['n']}） | {_num(f['sum_ratio'], 3)} | "
                  f"{f['zero_zero']}・{f['zero_pos']} | {dr['bad']}・{dr['good']}・{dr['zero']} |")
    md.append("")
    md.append(f"結果: **{fx_new_word}**。中央値が通っても、大きく悪くなった島はわけを見る（種 17 も捨てない）。"
              "新しい 4 つの値で、比のいちばん低い 10 島と、減り（切の平均 − 入の平均）のいちばん大きい 10 島:")
    md.append("")
    md.append("| 並べ方 | 比 | 組 | 島 | 入の平均（億） | 切の平均（億） |")
    md.append("|---|---|---|---|---|---|")
    for label, rows in (("比が低い", f4["lowest"]), ("減りが大きい", f4["largest_drop"])):
        for ratio, pk, i, m_on, m_off in rows:
            md.append(f"| {label} | {ratio:.3f} | {pk} | {i} | {m_on / 1e8:,.1f} | {m_off / 1e8:,.1f} |")
    md.append("")
    dropped = fx_dropped(data)
    if dropped:
        md.append("⑤ で外した島（組の 16 本のどれかに数が無い島。前の線の和からは 3 通りとも外し、新しい 4 つの値の本に"
                  "数が無ければ中央値からも外した）:")
        md.append("")
        md.append("| 組 | 外した島 | 数の無い本 | 中央値からも外した |")
        md.append("|---|---|---|---|")
        for dd in dropped:
            for i in dd["gone"]:
                md.append(f"| {dd['pair']} | {i} | {'・'.join(dd['missing'][i])} | "
                          f"{'はい' if i in dd['new4'] else 'いいえ'} |")
        md.append("")

    # firm_cascade 新しい線
    md.append("### ④ firm_cascade: 件数をやめ、1 件ずつ自然か不具合かを見る（集計では決めない）")
    md.append("")
    tot4 = {s: sum(data[pk][s][v]["firm_cascade"] for pk in PAIRS for v in NEW4) for s in ("on", "off")}
    tot8 = {s: sum(data[pk][s][v]["firm_cascade"] for pk in PAIRS for v in ALL8) for s in ("on", "off")}
    md.append(f"件数: 新しい 4 つの値で 入 {tot4['on']}・切 {tot4['off']}（4 本ずつの和）。参考: 8 本ずつで "
              f"入 {tot8['on']}・切 {tot8['off']}。")
    md.append("")
    fc_rows = []
    for pk in PAIRS:
        on_c = [data[pk]["on"][v]["firm_cascade"] for v in NEW4]
        off_c = [data[pk]["off"][v]["firm_cascade"] for v in NEW4]
        if any(on_c) or any(off_c):
            fc_rows.append((pk, on_c, off_c))
    if fc_rows:
        md.append("新しい 4 つの値で連鎖倒産のあった組（本ごとの件数。並びは price_speed 0.1985・0.1995・0.2005・0.2015）:")
        md.append("")
        md.append("| 組 | 入 | 切 |")
        md.append("|---|---|---|")
        for pk, on_c, off_c in fc_rows:
            md.append(f"| {pk} | {'・'.join(map(str, on_c))} | {'・'.join(map(str, off_c))} |")
        md.append("")
    else:
        md.append("新しい 4 つの値では、入にも切にも連鎖倒産は無かった。")
        md.append("")
    fc_events = fc_on_events(data)
    if fc_events:
        md.append(f"1 件ずつ見る件（新しい 4 つの値の入の側のすべて、{len(fc_events)} 件）。件は関門の数え方で島ごとに 1 件"
                  "（始まったターンと当たったターンの数、企業は多い順に 5 つまで）。種・島・発端の企業で切の側と突き合わせて"
                  "「入だけ」「両方」に分け、#9166 の 5 つ（自然な動き・不具合・集計の見かけ・時点のずれ・原因未確定）に"
                  "分ける。右の 2 列は、同じ組の切の側（新しい 4 つの値）の同じ島の件を機械で並べた下見で、分けた結果では"
                  "ない。中身は各本の .dig-fac.json を dig_analyze.py の cascade で見る。")
        md.append("")
        md.append("| 組 | 値 | 島 | ターン | 発端の企業 | 切の側の同じ島（値・ターン・企業） | 下見 |")
        md.append("|---|---|---|---|---|---|---|")
        for ev in fc_events:
            md.append(f"| {ev['pair']} | {SPEED[ev['value']]} | {ev['island']} | T{ev['first']} から {ev['turns']} ターン | "
                      f"{'・'.join(ev['firms']) or '-'} | {ev['off_text']} | {ev['hint']} |")
        md.append("")

    # 前の線（参考）
    md.append("### 前の線（#9189 の形。参考、判定には使わない）")
    md.append("")
    md.append("比べ方と割れの決め方は決めた線と同じ（⑤ の悪い向きの差は 切 − 入）。")
    md.append("")
    keep_res = {}
    for m in KEEP:
        res, final, info = judge3(data, m)
        keep_res[m["id"]] = (res, final, info)
        _versions_md(md, m, res, final, info, ref=True)

    who = "新しい線（12-19 19:09 JST に本人が替えると決めた。会議 #9237 の数）"
    for m in KEEP:
        res, final, info = keep_res[m["id"]]
        if m["id"] == "w203-j2-bank":
            verdict = "fail" if bank_new_bad else "pass"
            head = f"{who}、新しい 4 つの値・両側 4 本ずつ: {bank_new_word}（" + "；".join(bank_parts) + "）"
        elif m["id"] == "w203-j2-fx":
            verdict = fx_new
            head = (f"{who}、新しい 4 つの値・両側 4 本ずつ: 島ごとの比の中央値で {fx_new_word}（中央値 "
                    f"{_num(f4['median'], 3)}、島 {f4['n']}。合計比 {_num(f4['sum_ratio'], 3)} は参考。比の低い島・減りの"
                    "大きい島は table.md で、わけを見る）")
            if dropped:
                head += "。外した島: " + "・".join(
                    f"{dd['pair']} の島 {','.join(dd['gone'])}" for dd in dropped)
        elif tot4["on"] == 0:
            verdict = "pass"
            head = (f"{who}: 件数をやめ、1 件ずつ自然か不具合かを見る。新しい 4 つの値の入の側に連鎖倒産が無く、"
                    f"見る件が無い（合格、司会の答え）。切の側は {tot4['off']} 件")
        else:
            verdict = "hold"
            head = (f"{who}: 件数をやめ、1 件ずつ自然か不具合かを見る。新しい 4 つの値の入の側の {tot4['on']} 件"
                    f"（切の側 {tot4['off']} 件）を 1 件ずつ見終わるまで保留（件ごとの組・値・島・ターン・発端の企業は"
                    "table.md）")
        lines_out.append({
            "id": m["id"],
            "verdict": verdict,
            "note": head + "。参考の前の線: " + _note3(m, res, final, info, ref=True),
        })

    md.append("## 参考（判定には使わない）")
    md.append("")
    md.append("| 数 | 8 本ずつ: 差・判定値 | 新しい 4 つの値: 差・判定値 |")
    md.append("|---|---|---|")
    for m in REFERENCE:
        r8 = judge(data, m, ALL8)
        r4 = judge(data, m, NEW4)
        md.append(f"| {m['name']} | {_fmt(r8['d'], m, True)}・{_z(r8['z'])} | {_fmt(r4['d'], m, True)}・"
                  f"{_z(r4['z'])} |")
    md.append("")

    md.append("## 組ごとの値")
    md.append("")
    for m in DECIDED + KEEP[:2] + REFERENCE[1:3]:
        _per_pair_md(md, m, judge(data, m, ALL8))
    return "\n".join(md) + "\n", {"lines": lines_out}


def make_baseline(fourth: str, dig: str, jit1: str, out: str) -> None:
    pairs: dict[str, Any] = {}
    fps = set()

    def one(glob_json: str, glob_w203: str, glob_fac: str, what: str) -> dict[str, Any]:
        sm_p = [p for p in glob.glob(glob_json) if not p.endswith((".w203.json", ".dig-fac.json", ".dig-target.json",
                                                                    ".dig-island.json", "-summary.json"))]
        pr_p = glob.glob(glob_w203)
        fac_p = glob.glob(glob_fac)
        if not (len(sm_p) == len(pr_p) == len(fac_p) == 1):
            raise SystemExit(f"{what}: 記録がちょうど 1 つずつ無い（{len(sm_p)}・{len(pr_p)}・{len(fac_p)}）")
        rec = record(_load(sm_p[0]), _load(pr_p[0]), _load(fac_p[0]))
        rec["source"] = {"json": os.path.basename(sm_p[0]), "fac": os.path.basename(fac_p[0])}
        fps.add(rec["code_fingerprint"])
        return rec

    for pk in PAIRS:
        side: dict[str, dict[str, Any]] = {"on": {}, "off": {}}
        for arm in ("on", "off"):
            rec = one(os.path.join(fourth, f"*-w203-{arm}-{pk}.json"),
                      os.path.join(fourth, f"*-w203-{arm}-{pk}.w203.json"),
                      os.path.join(dig, f"dig-{arm}-{pk}.dig-fac.json"), f"{pk} {arm} 0.200")
            dsm = _load(os.path.join(dig, f"dig-{arm}-{pk}.json"))
            if dsm.get("digest") != rec["digest"]:
                raise SystemExit(f"{pk} {arm}: 4 回目と w203-dig-1219 の digest が違う")
            side[arm]["2000"] = rec
        for v, tok in JIT1.items():
            name = f"jit-{tok}-{pk}"
            side["off"][v] = one(os.path.join(jit1, f"*{name}.json"), os.path.join(jit1, f"*{name}.w203.json"),
                                 os.path.join(jit1, f"*{name}.dig-fac.json"), name)
        pairs[pk] = side
    if len(fps) != 1:
        raise SystemExit(f"code_fingerprint が 1 つにそろわない: {sorted(fps)}")
    doc = {
        "about": "W-203 の揺らしの回しの 2 回目の基準: 入 0.200・切 0.200（4 回目の .json・.w203.json と "
        "w203-dig-1219 の .dig-fac.json）と、切 0.199・0.201・0.202（w203-jitter-1219）の組ごとの数。"
        "tally.py --make-baseline で作った",
        "code_fingerprint": fps.pop(),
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
    ap.add_argument("--jit1")
    ap.add_argument("--baseline")
    a = ap.parse_args()
    if a.make_baseline:
        make_baseline(a.fourth, a.dig, a.jit1, a.out)
        return
    base_path = a.baseline or os.path.join(os.path.dirname(os.path.abspath(__file__)), "baseline-j2.json")
    base = _load(base_path)
    if a.manifest:
        runs = runs_from_manifest(a.manifest)
    elif a.local:
        runs = runs_from_dir(a.local)
    else:
        raise SystemExit("--manifest か --local が要る")
    new, problems = collect(runs)
    problems += checks(base, new)
    table, result = build(base, new, problems)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(table)
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
        fh.write("\n")


if __name__ == "__main__":
    main()

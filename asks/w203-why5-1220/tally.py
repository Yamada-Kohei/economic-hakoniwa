"""w203-why5-1220 の集計（受付の自動集計）。

記録だけの回しなので、合否の線は 1 本だけ（w203-why5-same）。

長い本は T900、短い本は連鎖倒産の最後のターンで切るので、最後のターンの状態の指紋（digest）は、元の本
（w203-why4-1220 の同じ引数の本。1,200・500・300 ターン）の物とは比べられない。代わりに、元の本の記録のうち
切ったターンまでの部分が 1 つも違わないことを見る（expected.json に、元の本の記録から作った指紋を置いた）:
  1. .why-island.json: 島ごとの T1〜切ったターンの毎ターンの行（物価・人口・店の帳簿など 85 列）
  2. .json の curve: 世界全体の合計の、切ったターンまでの点（T1・12・24…）
  3. .why-fac.json: 切ったターンまでの差し押さえと閉鎖の件（直前 24 ターンの施設の行つき）
  4. .why-shops.json: 切ったターンまでの名簿の時点と、切ったターンまでに終わった区切りの行と参入の行
足した 6 つの記録（.why5-plan.json・.why5-fx.json・.why5-fuel.json・.why5-pop.json・.why5-layers.json・
.why5-firms.json）は、そろって読め、列の数が合い、切ったターンまであること（企業は 1 つ以上）を見る。
全部そろえば pass、1 つでも違えば hold（記録がゲームの中身を変えたか、回し方が違う。見てから決める）。
わけの読み（国営の店・為替・人口・連鎖倒産）は、この台本ではしない（担当が記録を読んで書く）。

table.md には本ごとに、切ったターン、照らした行・点・件の数と違った所、足した記録の行の数と大きさ、切った
ターンの digest（参考。同じ本の記録あり・なしの照らしは手元でした）、code_fingerprint が元の本と同じか（参考）を並べる。

使い方:
    python tally.py --manifest MANIFEST.json --out OUT_DIR    （受付の集計）
    python tally.py --local DIR --out OUT_DIR                 （手元。DIR に <name>.json などを置く）
    python tally.py --make-expected REF_DIR --ask ask.json --out expected.json
        （expected.json の作り方。REF_DIR に元の本の出力を <元の本の名前>/<元の本の名前>.json などで置く）
    --expected FILE で照らす先を替えられる（手元の確かめ用）。
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = re.compile(r"^why5-(?:on|off)(?:1985|1995|2005|2015)-(?:long|full)-[a-z]+-s[0-9]+$")
# .json は最後（ほかの名前もみな .json で終わる）
SUFFIXES = (
    ("island", ".why-island.json"),
    ("fac", ".why-fac.json"),
    ("shops", ".why-shops.json"),
    ("plan", ".why5-plan.json"),
    ("fx", ".why5-fx.json"),
    ("fuel", ".why5-fuel.json"),
    ("pop", ".why5-pop.json"),
    ("layers", ".why5-layers.json"),
    ("firms", ".why5-firms.json"),
    ("json", ".json"),
)
WHY5 = ("plan", "fx", "fuel", "pop", "layers", "firms")
LINE = "w203-why5-same"


def _load(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _canon(x: Any) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hx(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


# --- 元の本の記録の、切ったターンまでの指紋 ---------------------------------------------------


def fp_curve(d: dict[str, Any], cut: int) -> dict[str, str]:
    return {str(e["t"]): _hx(_canon(e)) for e in d.get("curve") or [] if e["t"] <= cut}


def fp_island(d: dict[str, Any], cut: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for iid, rows in sorted(d["rows"].items(), key=lambda kv: int(kv[0])):
        sel = [r for r in rows if r[0] <= cut]
        if sel:
            out[iid] = [len(sel), sel[-1][0], _hx(_canon(sel))]
    return {"columns": _hx(_canon(d["columns"])), "islands": out}


def fp_fac(d: dict[str, Any], cut: int) -> dict[str, Any]:
    ev = sorted(_canon(e) for e in d["events"] if e["t"] <= cut)
    return {"columns": _hx(_canon([d["window"], d["columns"]])), "n": len(ev), "sha": _hx("\n".join(ev))}


def fp_shops(d: dict[str, Any], cut: int) -> dict[str, Any]:
    block = d["block"]
    cc, sc, ec = d["census_columns"], d["columns"], d["entry_columns"]
    ti = cc.index("t")
    bi, b0 = sc.index("b"), sc.index("t0")
    ei, e0 = ec.index("b"), ec.index("t0")

    def group(rows: list[list[Any]], key: int, keep: Any) -> dict[str, list[Any]]:
        g: dict[Any, list[str]] = {}
        for r in rows:
            if keep(r):
                g.setdefault(r[key], []).append(_canon(r))
        return {str(k): [len(v), _hx("\n".join(sorted(v)))] for k, v in sorted(g.items())}

    return {
        "head": _hx(_canon([block, d["first_t"], cc, sc, ec])),
        "census": group(d["census"], ti, lambda r: r[ti] <= cut),
        "blocks": group(d["blocks"], bi, lambda r: r[b0] + block - 1 <= cut),  # 切ったターンまでに終わった区切り
        "entry": group(d["entry"], ei, lambda r: r[e0] + block - 1 <= cut),
    }


def _first_diff(want: dict[str, Any], got: dict[str, Any]) -> list[str]:
    """違うキー（数の順）。"""
    keys = set(want) | set(got)
    return sorted((k for k in keys if want.get(k) != got.get(k)), key=lambda k: (int(k) if k.lstrip("-").isdigit() else 0, k))


# --- 受付の成果物 -------------------------------------------------------------------------------


def _slot(name: str, base: str) -> str | None:
    if not base.startswith(name):
        return None
    rest = base[len(name) :]
    for key, suffix in SUFFIXES:
        if rest == suffix:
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
            key = _slot(name, os.path.basename(p))
            if key:
                slot[key] = p if os.path.isabs(p) else os.path.join(base, p)
        out[name] = slot
    return out


def runs_from_dir(d: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for p in sorted(glob.glob(os.path.join(d, "why5-*.json"))):
        bn = os.path.basename(p)
        for key, suffix in SUFFIXES:
            if bn.endswith(suffix):
                name = bn[: -len(suffix)]
                if NAME.match(name):
                    out.setdefault(name, {})[key] = p
                break
    return out


def _mb(path: str) -> float:
    return round(os.path.getsize(path) / 1e6, 1)


def _tables(d: dict[str, Any], pairs: tuple[tuple[str, str], ...]) -> tuple[dict[str, list[Any]], int]:
    """(列の名前, 行の名前) の組ごとの行と、列の数の合わない行の数。"""
    out: dict[str, list[Any]] = {}
    bad = 0
    for ck, rk in pairs:
        cols, rows = d[ck], d[rk]
        bad += sum(1 for r in rows if len(r) != len(cols))
        out[rk] = rows
    return out, bad


WHY5_TABLES = {
    "plan": (("plan_columns", "plan"), ("state_shop_columns", "state_shops"), ("event_columns", "events")),
    "fx": (("fx_columns", "fx"), ("merchant_columns", "merchant")),
    "fuel": (("fuel_columns", "fuel"), ("plant_columns", "plants")),
    "pop": (("columns", "rows"),),
    "layers": (("columns", "rows"),),
    "firms": (("columns", "firms"),),
}
# 切ったターンまであることを見る表（ファイル, 行の名前）
LAST_T = (("plan", "plan"), ("plan", "state_shops"), ("fx", "fx"), ("pop", "rows"), ("layers", "rows"))


def check_why5(name: str, slot: dict[str, str], cut: int, row: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    tables: dict[str, dict[str, list[Any]]] = {}
    mb = 0.0
    for key in WHY5:
        if key not in slot:
            continue
        try:
            d = _load(slot[key])
            t, bad = _tables(d, WHY5_TABLES[key])
            if key == "firms":
                fw, sw = len(d["columns"]), len(d["snap_columns"])
                bad += sum(
                    1
                    for r in d["firms"]
                    if len(r) == fw
                    for s in r[-4:]
                    if s is not None and (not isinstance(s, list) or len(s) != sw)
                )
            tables[key] = t
            mb += _mb(slot[key])
            if bad:
                problems.append(f"{name}: {os.path.basename(slot[key])} の列の数の合わない行が {bad} 行")
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            problems.append(f"{name}: {os.path.basename(slot[key])} が読めない（{exc.__class__.__name__}）")
    for key, rk in LAST_T:
        if key in tables:
            last = max((r[0] for r in tables[key][rk]), default=None)
            if last != cut:
                problems.append(f"{name}: .why5-{key}.json の {rk} の最後のターン {last} が切ったターン {cut} と違う")
    if "firms" in tables and not tables["firms"]["firms"]:
        problems.append(f"{name}: .why5-firms.json に企業が無い")
    for key, rk, col in (
        ("plan", "plan", "plan"),
        ("plan", "state_shops", "shops"),
        ("plan", "events", "shop_events"),
        ("fx", "fx", "fx"),
        ("fx", "merchant", "merchant"),
        ("fuel", "fuel", "fuel"),
        ("fuel", "plants", "plants"),
        ("pop", "rows", "pop"),
        ("layers", "rows", "layers"),
        ("firms", "firms", "firms"),
    ):
        if key in tables:
            row[col] = len(tables[key][rk])
    if "firms" in tables:
        cols = None
        try:
            cols = _load(slot["firms"])["columns"]
        except (OSError, ValueError, KeyError):
            pass
        if cols:
            i0, i1 = cols.index("pool0_t"), cols.index("arrears1_t")
            firms = tables["firms"]["firms"]
            row["firms_pool0"] = sum(1 for r in firms if r[i0] is not None)
            row["firms_arrears1"] = sum(1 for r in firms if r[i1] is not None)
    row["why5_mb"] = round(mb, 1)
    return problems


def check_run(name: str, exp: dict[str, Any], slot: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
    cut = exp["cut"]
    row: dict[str, Any] = {"name": name, "source": exp["source"], "cut": cut}
    problems: list[str] = []
    for key, suffix in SUFFIXES:
        if key not in slot:
            problems.append(f"{name}: {suffix} が無い")
    if "json" in slot:
        try:
            d = _load(slot["json"])
            row["digest"] = d.get("digest")
            row["fp_same"] = d.get("code_fingerprint") == exp["code_fingerprint"]
            row["turns"] = d.get("turns")
            row["seconds"] = d.get("seconds")
            if d.get("turns") != cut:
                problems.append(f"{name}: ターンの数 {d.get('turns')} が切ったターン {cut} と違う")
            got = fp_curve(d, cut)
            diff = _first_diff(exp["curve"], got)
            row["curve"] = f"{len(got)}" + (f"（違う T{diff[0]}）" if diff else "")
            if diff:
                problems.append(f"{name}: 世界の曲線が元の本と違う点 {len(diff)}（初めは T{diff[0]}）")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            problems.append(f"{name}: .json が読めない（{exc.__class__.__name__}）")
    if "island" in slot:
        try:
            got = fp_island(_load(slot["island"]), cut)
            want = exp["island"]
            if got["columns"] != want["columns"]:
                problems.append(f"{name}: .why-island.json の列が元の本と違う")
            diff = _first_diff(want["islands"], got["islands"])
            n = sum(v[0] for v in got["islands"].values())
            row["island"] = f"{len(got['islands'])} 島 {n} 行" + (f"（違う {len(diff)} 島）" if diff else "")
            if diff:
                problems.append(f"{name}: .why-island.json の T{cut} までの行が元の本と違う島 {len(diff)}（{', '.join(diff[:5])}）")
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            problems.append(f"{name}: .why-island.json が読めない（{exc.__class__.__name__}）")
    if "fac" in slot:
        try:
            got = fp_fac(_load(slot["fac"]), cut)
            want = exp["fac"]
            row["fac"] = f"{got['n']}" + ("" if got == want else f"（元 {want['n']}）")
            if got != want:
                problems.append(f"{name}: .why-fac.json の T{cut} までの件が元の本と違う（{got['n']} 件と {want['n']} 件）")
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            problems.append(f"{name}: .why-fac.json が読めない（{exc.__class__.__name__}）")
    if "shops" in slot:
        try:
            got = fp_shops(_load(slot["shops"]), cut)
            want = exp["shops"]
            if got["head"] != want["head"]:
                problems.append(f"{name}: .why-shops.json の列が元の本と違う")
            parts = []
            for key, label in (("census", "名簿の時点"), ("blocks", "区切り"), ("entry", "参入の区切り")):
                diff = _first_diff(want[key], got[key])
                parts.append(f"{len(got[key])}" + (f"（違う {diff[0]}）" if diff else ""))
                if diff:
                    problems.append(f"{name}: .why-shops.json の{label}が元の本と違う {len(diff)}（初めは {diff[0]}）")
            row["census"], row["blocks"], row["entry"] = parts
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            problems.append(f"{name}: .why-shops.json が読めない（{exc.__class__.__name__}）")
    problems += check_why5(name, slot, cut, row)
    return row, problems


COLUMNS = (
    ("本", "name"),
    ("元の本", "source"),
    ("切った T", "cut"),
    ("島の行", "island"),
    ("曲線の点", "curve"),
    ("差し押さえ・閉鎖の件", "fac"),
    ("名簿の時点", "census"),
    ("区切り", "blocks"),
    ("参入", "entry"),
    ("計画の行", "plan"),
    ("国営の店の行", "shops"),
    ("国営の店の出来事", "shop_events"),
    ("為替の行", "fx"),
    ("商人の行", "merchant"),
    ("燃料の行", "fuel"),
    ("発電所の行", "plants"),
    ("人口の行", "pop"),
    ("層の行", "layers"),
    ("企業", "firms"),
    ("預金が尽きた企業", "firms_pool0"),
    ("返済が遅れた企業", "firms_arrears1"),
    ("足した記録 MB", "why5_mb"),
    ("秒", "seconds"),
    ("切った T の digest（参考）", "digest"),
    ("code_fingerprint（参考）", "fp_same"),
)


def build(expected: dict[str, dict[str, Any]], runs: dict[str, dict[str, str]]) -> tuple[str, dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    for name, exp in expected.items():
        if name not in runs:
            problems.append(f"{name}: 成果物が 1 つも無い")
            rows.append({"name": name, "source": exp["source"], "cut": exp["cut"]})
            continue
        row, probs = check_run(name, exp, runs[name])
        rows.append(row)
        problems += probs
    extra = sorted(set(runs) - set(expected))
    problems += [f"{n}: 頼みに無い本" for n in extra]
    bad_runs = {p.split(":", 1)[0] for p in problems}
    same = sum(1 for r in rows if r["name"] not in bad_runs)
    lines = [
        "# w203-why5-1220: W-203 の会議（5 回目）の記録だけの回し（国営の店・為替と商人と燃料・人口の式の入力・企業のお金）",
        "",
        f"元の本（w203-why4-1220 の同じ引数の本）の記録の、切ったターンまでの部分が全部同じで、足した記録がそろった本: "
        f"{same} / {len(expected)} 本",
        "",
        "| " + " | ".join(c for c, _ in COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
    ]
    for r in rows:
        cells = []
        for _, key in COLUMNS:
            v = r.get(key, "")
            if key == "digest" and v:
                v = f"`{str(v)[:8]}`"
            elif key == "fp_same" and v != "":
                v = "同じ" if v else "**違う**"
            elif key == "seconds" and isinstance(v, (int, float)):
                v = round(v)
            cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    if problems:
        lines.append("## 見つかった食い違い（判定は保留）")
        lines.append("")
        lines += [f"- {p}" for p in problems]
        lines.append("")
    verdict = "pass" if not problems and same == len(expected) else "hold"
    note = (
        f"{len(expected)} 本とも、元の本の記録の切ったターンまでの部分が 1 つも違わず、足した記録がそろった"
        "（記録はゲームの中身を変えていない）"
        if verdict == "pass"
        else f"食い違い {len(problems)} 件（table.md）。そろった本 {same} / {len(expected)}"
    )
    return "\n".join(lines), {"lines": [{"id": LINE, "verdict": verdict, "note": note}]}


# --- expected.json を作る（手元） ----------------------------------------------------------------


def make_expected(ref_dir: str, ask_path: str) -> dict[str, Any]:
    ask = _load(ask_path)
    runs: dict[str, Any] = {}
    for r in ask["runs"]:
        name = r["name"]
        args = r["args"]
        cut = int(args[args.index("--turns") + 1])
        source = "why4-" + name[len("why5-") :]
        base = os.path.join(ref_dir, source, source)
        j = _load(base + ".json")
        if not j["turns"] > cut:
            raise SystemExit(f"{name}: 元の本のターンの数 {j['turns']} が切ったターン {cut} 以下")
        runs[name] = {
            "source": source,
            "cut": cut,
            "source_turns": j["turns"],
            "source_digest": j["digest"],
            "code_fingerprint": j["code_fingerprint"],
            "curve": fp_curve(j, cut),
            "island": fp_island(_load(base + ".why-island.json"), cut),
            "fac": fp_fac(_load(base + ".why-fac.json"), cut),
            "shops": fp_shops(_load(base + ".why-shops.json"), cut),
        }
    return {
        "about": (
            "w203-why4-1220 の同じ引数の本（受付の出力）の記録から作った、切ったターンまでの部分の指紋。"
            "tally.py --make-expected で作った（sha256 の頭 16 桁）"
        ),
        "runs": runs,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--local")
    ap.add_argument("--make-expected", metavar="REF_DIR")
    ap.add_argument("--ask", default=os.path.join(HERE, "ask.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--expected", default=os.path.join(HERE, "expected.json"))
    a = ap.parse_args()
    if a.make_expected:
        data = make_expected(a.make_expected, a.ask)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
        return
    expected = _load(a.expected)["runs"]
    if a.manifest:
        runs = runs_from_manifest(a.manifest)
    elif a.local:
        runs = runs_from_dir(a.local)
    else:
        raise SystemExit("--manifest か --local が要る")
    table, result = build(expected, runs)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "table.md"), "w", encoding="utf-8") as fh:
        fh.write(table + "\n")
    with open(os.path.join(a.out, "tally-result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
        fh.write("\n")


if __name__ == "__main__":
    main()

"""W-203 の 4 回目（w203-merchant-fx-4-1219）の入で増えた件を 1 件ずつ見るための、記録だけの回し
（w203-dig-1219。2026-12-19 の会議の結論 #9166 の調べ方）。

4 回目と同じ版・差分・台本（w203_probe.py は 4 回目の写し）・引数で回し、結果は変えずに
次を書き足す。出力の <name>.json の digest が 4 回目の同じ組と同じなら、記録のための差で
結果は変わっていない（README）。

1. <name>.dig-fac.json: 店（小売りの財を作る施設）・民営の企業の施設・差し押さえになった施設のうち、
   一度でも動いている以外の様子（差し押さえ・閉鎖・なくなった）になった施設の移り変わり
   （ターンと様子の並び、その時の持ち主の企業）と、倒産・取り壊しのログの行（ターン・種類・施設の種類）。
   ④の小売の倒産を店ごとに突き合わせ（倒産と清算の 2 回数え）、firm_cascade の発端の企業を見る。
2. <name>.dig-target.json: dig-targets.json の組の島（4 回目で入だけ・切だけ品切れになった島）の、
   月ごとの島の数え（物価・連鎖為替指数・外貨と貿易）と、品ごとの市場（値段・約定・買い・売り・
   売り手と買い手の別）・生産・作り手の様子の数・稼働率の合計と、輸入を断られた試み（品とわけ）。
   連鎖為替指数は、切の側も w203_probe.py の影の計算（_shadow_update_fx）と同じやり方で出す。
3. <name>.dig-island.json（--dig-island-all のとき）: 全部の島の月ごとの外貨と貿易の数え。
   ⑤の種 17 を見る。
4. --banks のとき: bank_dig.py（12-17 の銀行の追跡と同じ物）の銀行ごとの記録
   （<name>.bankdig.jsonl・<name>.bankdig-summary.json）。①の independent 種 1 を見る。

使い方（作業ツリーの直下で）:
    python w203_dig.py --dig-key full-independent-s1 [--dig-island-all] [--banks] \\
        --arm on --scenario independent --seed 1 --turns 300 --name NAME [--island-monthly]
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

# 受付は台本を runpy.run_path で回すので、隣の w203_probe.py・bank_dig.py を読めるように置き場を足す
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import w203_probe as probe  # noqa: E402

from hakoniwa_core import simulate  # noqa: E402
from hakoniwa_core.economy import companies  # noqa: E402
from hakoniwa_core.trade import merchant, traders, traders_of  # noqa: E402

ISLAND_STATS = (
    "fx.holdings",
    "fx.reserves",
    "trade.imports",
    "trade.exports",
    "trade.balance",
    "trade.merchant",
    "trade.merchant_sold",
    "fx.swap.borrowed",
    "fx.swap.lent",
)

FAC: dict[int, dict[int, dict[str, Any]]] = {}  # 島 → 施設の番号 → 記録
FAIL_LOG: list[list[Any]] = []  # [ターン, 島, ログの種類, 施設の種類]
TARGET: dict[str, Any] = {"islands": {}, "goods": {}, "imports": []}
ISLAND_ROWS: dict[str, list[list[Any]]] = {}


def _num(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, float):
        return round(v, 4) if abs(v) < 1e6 else int(round(v))
    return v


def _targets(key: str) -> dict[int, list[str]]:
    data = json.loads((HERE / "dig-targets.json").read_text(encoding="utf-8"))
    return {int(i): list(goods) for i, goods in data.get(key, {}).items()}


def _outputs(defs: Any, f: Any) -> set[str]:
    """施設の今の作り方の産出の財（定義だけを読む）。"""
    spec = defs.facilities.get(f.kind) or {}
    recipe = (spec.get("recipes") or {}).get(f.recipe) or {}
    return set((recipe.get("outputs") or {}).keys())


def _state(f: Any) -> str:
    if "foreclosed" in f.economy:
        return "seized"
    if "closing" in f.economy:
        return "closing"
    return "run" if f.built else "build"


def _fac_recorder(defs: Any, config: Any):
    shop_kinds = probe._retail_facility_kinds(defs, config)
    now: dict[int, dict[int, tuple[str, str, int | None]]] = {}

    def record(world: Any, t: int) -> None:
        for island in world.islands.values():
            if not island.has_economy:
                continue
            iid = island.id
            known = now.setdefault(iid, {})
            seen: set[int] = set()
            for f in island.facilities:
                st = _state(f)
                firm = companies.private_firm_of(island, f)
                prev = known.get(f.id)
                if prev is None and not (f.kind in shop_kinds or firm is not None or st != "run"):
                    continue
                seen.add(f.id)
                cur = (f.kind, st, firm)
                if prev == cur:
                    continue
                known[f.id] = cur
                rec = FAC.setdefault(iid, {}).get(f.id)
                if rec is None:
                    rec = {"k": f.kind, "shop": f.kind in shop_kinds, "first": t, "hist": []}
                    FAC[iid][f.id] = rec
                rec["hist"].append([t, st, firm])
            for fid in [fid for fid in known if fid not in seen]:
                kind, st, firm = known.pop(fid)
                FAC.setdefault(iid, {}).setdefault(
                    fid, {"k": kind, "shop": kind in shop_kinds, "first": t, "hist": []}
                )["hist"].append([t, "gone", firm])
            for entry in island.log:
                if entry.kind in probe.FAIL_KINDS:
                    args = entry.args or {}
                    FAIL_LOG.append([t, iid, entry.kind, args.get("facility")])

    return record


def _target_recorder(world_defs: Any, config: Any, targets: dict[int, list[str]]):
    shadow: dict[int, dict[str, Any]] = {}

    def record(world: Any, t: int) -> None:
        probe._shadow_update_fx(world, shadow)
        for iid, goods in sorted(targets.items()):
            island = world.islands.get(iid)
            if island is None or not island.has_economy:
                continue
            s = island.stats
            sh = shadow.get(iid)
            real_fx = merchant.fx_rate(island)
            TARGET["islands"].setdefault(str(iid), []).append(
                [t, _num(s.get("cpi")), sh["idx"] if sh is not None else None, real_fx]
                + [_num(s.get(k)) for k in ISLAND_STATS]
            )
            gset = set(goods)
            fac: dict[str, Counter] = {g: Counter() for g in goods}
            rate = dict.fromkeys(goods, 0)
            for f in island.facilities:
                hit = _outputs(world_defs, f) & gset
                if not hit:
                    continue
                st = _state(f)
                code = (f.status or "full") if st == "run" else st
                for g in hit:
                    fac[g][code] += 1
                    if st == "run":
                        rate[g] += int(f.operating_rate)
            markets = {m.good: m for m in island.markets if m.good in gset}
            for g in goods:
                m = markets.get(g)
                row = [
                    t,
                    int(m.price) if m is not None else None,
                    int(m.volume) if m is not None else None,
                    int(m.demand) if m is not None else None,
                    int(m.supply) if m is not None else None,
                    _num(s.get(f"production.{g}", 0)),
                    rate[g],
                    dict(fac[g]),
                    dict(m.sellers) if m is not None and m.sellers else None,
                    dict(m.buyers) if m is not None and m.buyers else None,
                ]
                TARGET["goods"].setdefault(f"{iid}:{g}", []).append(row)
            for tf in traders_of(island, config, t):
                for good, item in traders.goods_of(tf).items():
                    mt = item.get(traders.IMPORT_TRY)
                    why = item.get("why")
                    if isinstance(mt, list) and len(mt) >= 1 and mt[0] == t and why:
                        TARGET["imports"].append([t, iid, good, why])

    return record


def _island_recorder():
    def record(world: Any, t: int) -> None:
        for island in world.islands.values():
            if not island.has_economy:
                continue
            s = island.stats
            ISLAND_ROWS.setdefault(str(island.id), []).append(
                [t, _num(s.get("cpi"))] + [_num(s.get(k)) for k in ISLAND_STATS]
            )

    return record


def _pop_flag(argv: list[str], flag: str, has_value: bool) -> tuple[list[str], Any]:
    if flag not in argv:
        return argv, None
    i = argv.index(flag)
    if has_value:
        return argv[:i] + argv[i + 2 :], argv[i + 1]
    return argv[:i] + argv[i + 1 :], True


def main(argv: list[str]) -> int:
    argv, key = _pop_flag(argv, "--dig-key", True)
    argv, island_all = _pop_flag(argv, "--dig-island-all", False)
    argv, with_banks = _pop_flag(argv, "--banks", False)
    if key is None:
        raise SystemExit("--dig-key が要る（dig-targets.json の組の名前）")
    name = argv[argv.index("--name") + 1]
    targets = _targets(key)
    bank_dig = None
    if with_banks:
        import bank_dig  # noqa: PLC0415  （銀行の記録は independent の組だけ）

        bank_dig._install_write_off_hook()

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        recorders = [_fac_recorder(game.defs, game.config)]
        if targets:
            recorders.append(_target_recorder(game.defs, game.config, targets))
        if island_all:
            recorders.append(_island_recorder())
        if bank_dig is not None:
            recorders.append(bank_dig._recorder(game.config))
        run = game.engine.run_turn

        def run_turn(world):
            if bank_dig is not None:
                bank_dig.T[0] = world.turn + 1
            report = run(world)
            for record in recorders:
                record(world, world.turn)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = None
    try:
        code = probe.main(argv)
    finally:
        simulate.load_game = original
        fac_out = {
            "key": key,
            "columns": {
                "hist": ["t", "state", "firm"],
                "fail_log": ["t", "island", "kind", "facility"],
            },
            "facilities": {
                str(iid): {
                    str(fid): rec
                    for fid, rec in sorted(recs.items())
                    if any(h[1] != "run" and h[1] != "build" for h in rec["hist"])
                }
                for iid, recs in sorted(FAC.items())
            },
            "fail_log": FAIL_LOG,
        }
        with open(f"{name}.dig-fac.json", "w", encoding="utf-8") as fh:
            json.dump(fac_out, fh, ensure_ascii=False, separators=(",", ":"))
        if targets:
            TARGET["key"] = key
            TARGET["targets"] = {str(i): g for i, g in sorted(targets.items())}
            TARGET["columns"] = {
                "islands": ["t", "cpi", "fx_idx_shadow", "fx_idx_real"] + list(ISLAND_STATS),
                "goods": [
                    "t",
                    "price",
                    "volume",
                    "demand",
                    "supply",
                    "production",
                    "rate_sum",
                    "facilities_by_state",
                    "sellers",
                    "buyers",
                ],
                "imports": ["t", "island", "good", "why"],
            }
            with open(f"{name}.dig-target.json", "w", encoding="utf-8") as fh:
                json.dump(TARGET, fh, ensure_ascii=False, separators=(",", ":"))
        if island_all:
            with open(f"{name}.dig-island.json", "w", encoding="utf-8") as fh:
                json.dump(
                    {"columns": ["t", "cpi"] + list(ISLAND_STATS), "islands": ISLAND_ROWS},
                    fh,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
        if bank_dig is not None:
            with open(f"{name}.bankdig.jsonl", "w", encoding="utf-8") as fh:
                for rec in bank_dig.NW_LINES:
                    fh.write(json.dumps({"nw": rec}, ensure_ascii=False, default=str) + "\n")
                for rec in bank_dig.DETAILS:
                    fh.write(json.dumps({"detail": rec}, ensure_ascii=False, default=str) + "\n")
                for rec in bank_dig.WRITE_OFFS:
                    fh.write(json.dumps({"write_off": rec}, ensure_ascii=False, default=str) + "\n")
            with open(f"{name}.bankdig-summary.json", "w", encoding="utf-8") as fh:
                json.dump(bank_dig._summary(name), fh, ensure_ascii=False, indent=1, default=str)
    n_fac = sum(len(v) for v in FAC.values())
    print(f"w203_dig: probe exit {code}, facilities {n_fac}, fail_log {len(FAIL_LOG)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

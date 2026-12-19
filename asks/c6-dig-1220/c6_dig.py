"""台帳 C6（建て替えを前もって。根の地図の 2-b・2-c）の調べの、記録だけの回し（動きは変えない）。

9b の W-254 の戻し方（台帳: 「需要が減って作らなくてよい件と足りないのに作り直されない件を分ける調べから」）と、
C6 のほかの 3 つ（単独の作り手が消えた後の長い品切れ W-200 の残り、原料待ち・工事の行列が建て増しの合図に
なっているか、工場の規模の上限 10 に当たっているか W-177）を、長い世界で数える。合否は決めない。

simulate を --gate --out つきで回し（崩れなどのいつもの数え）、毎ターン数えて {name}.c6.json に書く:

1. 電気（power）: 電力の不足率（power.shortage）が 5% を超えた島×ターンを、わけで分ける。
   - 発電所が売りに出した量（power.capacity）が要る量（power.demand）より少ない
     - 動いている発電所の全力（設備の傷みを除く）の合計も要る量に届かない →「能力不足」。工事中の発電所
       （新しく建てる工事・建て増し）があるか、直近 24 ターンに発電所が倒れたか（取り除かれた・差し押さえ・
       閉鎖に入った）で分ける
     - 全力の合計は届くのに売りが少ない →「動かない」。全力より少なく動いた発電所の状態（燃料・人手・
       電気料金・設備・災害など）の、足りない量の一番大きいわけ
   - 売りは要る量に届くのに、使えた量（power.used）が 95% に届かない →「値段」（買いの指値が届かない）
2. 倒れた発電所（取り除かれた・作り替えではなく消えた発電所）ごとに: 倒れたターン、止まり始めたターン
   （閉鎖・差し押さえ）、その島で次の発電所の工事が始まるまでのターン数、その間（と倒れた後 24 ターン）の
   電気が 5% 超足りない島×ターン、能力不足の島×ターン。間に能力不足か 5% 超の不足があれば「要った」、
   なければ「要らなかった」。
3. 単独の作り手が消えた後: 島×財（電気を除く）で、動く作り手が 1 以上から 0 になった続き。12 ターン以上の
   続きについて、長さ・終わり方（戻った・終わりまで）・買いたい量と約定した量・売りが無かったターン・工事中の
   作り手（国営・民営）・計画経済の島か・民営の参入の止まったわけ（島の最後の entry_block。その財の工場の
   物だけ数える）・その財の作り手が最後に消えたわけ（撤退のわけ・倒産・取り除き）。
4. 原料待ち: 施設の状態が input:財（原料が品切れ）の施設×ターンを、島にその財の動く作り手がいるか・売りが
   買いに届いたか・作り手が建て増せる工場か（規模の上限が 1 より大きい）・民営の作り手が売り逃しを記録したか
   で分ける（財ごとにも）。
5. 工事の行列: 資材待ち（ext["waiting"]）の工事×ターンと、資材ごとに、待っている工事の残りの資材の合計
   （行列）とその島のその資材の買いたい量（市場の記録の demand）の比（行列 ÷ 買いたい量）の分布。
6. 規模の上限: 規模の上限が 1 より大きい施設（工場・発電所など）で、規模が上限の施設×ターンと、そのうち
   民営で売り逃しを記録した施設×ターン。建て増しの工事が始まった数（施設の種類ごと）。

    python c6_dig.py --scenario plan --seed 1 --turns 300 --name c6-plan-s1
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict

import hakoniwa_core.modules.failures as failures_mod
import hakoniwa_core.modules.firms as firms_mod
from hakoniwa_core import facilities as fac
from hakoniwa_core import simulate, stock
from hakoniwa_core.economy import SEIZED, equipment, is_stopped
from hakoniwa_core.economy.plan import is_planned
from hakoniwa_core.state import OWNER_PRIVATE

AFTER = 24  # 倒れた後に見るターン数
LONG = 12  # 長い品切れの続きの下限


def _q(x: float) -> float:
    return round(float(x), 4)


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(p * (len(s) - 1) + 0.5))]


def main(argv: list[str]) -> int:
    name = argv[argv.index("--name") + 1]
    rest, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a == "--name":
            skip = True
            continue
        rest.append(a)

    ev: list[dict] = []  # このターンの出来事

    orig_exit = firms_mod.EntryExit._exit_signal

    def _exit_signal(island, ctx, f, rate, waiting=False, *, actual_books=None):
        r = orig_exit(island, ctx, f, rate, waiting, actual_books=actual_books)
        if r:
            scrap = round(ctx.config.get("equipment.scrap") * fac.FULL)
            idle_turns = ctx.config.get("firms.exit_idle_turns")
            why = (
                "worn"
                if equipment.condition(f) < scrap
                else ("idle" if f.economy.get("idle_turns", 0) >= idle_turns else "loss")
            )
            ev.append({"e": "exit", "i": island.id, "f": f.id, "why": why,
                       "seized": SEIZED in f.economy})
        return r

    firms_mod.EntryExit._exit_signal = staticmethod(_exit_signal)

    orig_bk = failures_mod.bankrupt

    def bankrupt(island, ctx, f, run=None):
        ev.append({"e": "bankrupt", "i": island.id, "f": f.id})
        return orig_bk(island, ctx, f, run)

    failures_mod.bankrupt = bankrupt
    firms_mod.bankrupt = bankrupt

    orig_rm = firms_mod.remove_facility

    def remove_facility(island, ctx, f):
        ev.append({"e": "removed", "i": island.id, "f": f.id, "built": f.built})
        return orig_rm(island, ctx, f)

    firms_mod.remove_facility = remove_facility

    out: dict = {
        "args": rest,
        "turns": 0,
        "island_turns": 0,
        "power": {
            "short5": 0,
            "classes": Counter(),
            "not_running_why": Counter(),
            "planned_short5": 0,
        },
        "falls": [],  # 倒れた発電所
        "vanish": {"episodes": 0, "long": [], "long_count": 0},
        "starved": {"total": 0, "classes": Counter(), "by_good": defaultdict(Counter)},
        "queue": {"site_turns": 0, "waiting_by_good": Counter(), "ratio": defaultdict(list)},
        "cap": {"at_cap": Counter(), "at_cap_missed": Counter(), "expansions": Counter()},
    }
    falls_open: dict[tuple[int, int], dict] = {}  # (島, 施設) → 倒れた発電所の記録（次の工事まで）
    stop_start: dict[tuple[int, int], int] = {}  # (島, 施設) → 止まり始めたターン（発電所）
    plant_kind: dict[tuple[int, int], tuple[str, str]] = {}
    seen_ids: dict[int, set[int]] = {}
    last_power_fall: dict[int, int] = {}
    prod_prev: dict[tuple[int, str], int] = {}
    vanish_open: dict[tuple[int, str], dict] = {}
    last_gone: dict[tuple[int, str], dict] = {}  # (島, 財) → 最後の作り手が消えたときの出来事
    fac_info: dict[tuple[int, int], tuple[str, str, list[str]]] = {}
    goods_seen: dict[int, set[str]] = defaultdict(set)
    last_gone_turn: dict[int, set] = {}

    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        defs, config = game.defs, game.config
        power = config.get("power.good")
        run = game.engine.run_turn
        outs_cache: dict = {}
        maxsize_cache: dict = {}

        def maxsize(kind: str) -> int:
            if kind not in maxsize_cache:
                maxsize_cache[kind] = fac.max_size(defs, kind)
            return maxsize_cache[kind]

        def run_turn(world):
            ev.clear()
            rep = run(world)
            t = world.turn
            out["turns"] += 1
            evs_by_island: dict[int, list[dict]] = defaultdict(list)
            for e in ev:
                evs_by_island[e["i"]].append(e)
            for isl in world.islands.values():
                if not isl.has_economy:
                    continue
                i = isl.id
                out["island_turns"] += 1
                planned = is_planned(isl, defs)
                ids = {f.id for f in isl.facilities}
                before = seen_ids.get(i, set())
                new_ids = ids - before
                seen_ids[i] = ids
                markets = {m.good: m for m in isl.markets}
                # --- 作り手の数（動く施設）と工事 ---
                active_count: Counter = Counter()
                sites_of: dict[str, list[str]] = defaultdict(list)
                makers_of: dict[str, list] = defaultdict(list)
                plants_active = []
                plant_sites_new = 0
                for f in isl.facilities:
                    key = (f.kind, f.recipe, fac.size_of(f))
                    o = outs_cache.get(key)
                    if o is None:
                        o = outs_cache[key] = fac.outputs_of(defs, f)
                    if not o:
                        continue
                    fac_info[(i, f.id)] = (f.kind, f.owner, list(o))
                    stopped = is_stopped(f)
                    if f.built and not stopped:
                        for g in o:
                            active_count[g] += 1
                            makers_of[g].append(f)
                    if not f.built:
                        for g in o:
                            sites_of[g].append("p" if f.owner == OWNER_PRIVATE else "s")
                        if f.id in new_ids:
                            if fac.EXPANDS in f.ext:
                                out["cap"]["expansions"][f.kind] += 1
                            if power in o:
                                plant_sites_new += 1
                    if power in o and f.built:
                        k = (i, f.id)
                        plant_kind[k] = (f.kind, f.owner)
                        if stopped and k not in stop_start:
                            stop_start[k] = t
                        if not stopped:
                            stop_start.pop(k, None)
                            plants_active.append(f)
                    # 規模の上限（建て増せる施設だけ）
                    if f.built and not stopped and maxsize(f.kind) > 1:
                        if fac.size_of(f) >= maxsize(f.kind):
                            out["cap"]["at_cap"][f.kind] += 1
                            missed = f.economy.get("missed") or [0]
                            if f.owner == OWNER_PRIVATE and missed[-1] > 0:
                                out["cap"]["at_cap_missed"][f.kind] += 1
                # --- 1. 電気 ---
                st = isl.stats
                shortage = st.get("power.shortage", 0.0) or 0.0
                demand = st.get("power.demand", 0.0) or 0.0
                offered = st.get("power.capacity", 0.0) or 0.0
                nominal = sum(
                    fac.scale(fac.outputs_of(defs, f).get(power, 0), fac.equipment_cap(f))
                    for f in plants_active
                ) / 1000
                sites_power = len(sites_of.get(power, []))
                fell_recent = last_power_fall.get(i, -(10**9)) >= t - AFTER
                cls = None
                if shortage > 0.05:
                    out["power"]["short5"] += 1
                    if planned:
                        out["power"]["planned_short5"] += 1
                    if offered < demand * 0.95:
                        if nominal < demand * 0.95:
                            cls = "能力不足"
                        else:
                            cls = "動かない"
                            gaps: Counter = Counter()
                            for f in plants_active:
                                full = fac.scale(fac.outputs_of(defs, f).get(power, 0), fac.FULL)
                                got = fac.scale(full, f.operating_rate)
                                if got < full:
                                    gaps[(f.status or "全力").split(":")[0]] += full - got
                            why = gaps.most_common(1)[0][0] if gaps else "不明"
                            out["power"]["not_running_why"][why] += 1
                    else:
                        cls = "値段"
                    label = cls
                    if cls == "能力不足":
                        label += "・工事中あり" if sites_power else "・工事なし"
                        label += "・直近に倒れた" if fell_recent else ""
                    out["power"]["classes"][label] += 1
                # --- 2. 倒れた発電所 ---
                gone_ids = before - ids  # 前のターンにあって今ない施設（閉鎖・取り壊し・壊れた）
                for fid in sorted(gone_ids):
                    k = (i, fid)
                    if k not in plant_kind:
                        continue
                    kind, owner = plant_kind.pop(k)
                    rec = {
                        "island": i, "turn": t, "kind": kind,
                        "owner": "p" if owner == OWNER_PRIVATE else "s",
                        "stopped_from": stop_start.pop(k, None),
                        "planned": planned, "next_site": None, "short5": 0, "lacking": 0,
                        "short5_after": 0, "lacking_after": 0, "seen": 0,
                    }
                    falls_open[k] = rec
                    out["falls"].append(rec)
                    last_power_fall[i] = t
                for k, rec in list(falls_open.items()):
                    if k[0] != i:
                        continue
                    if rec["turn"] == t:
                        continue
                    rec["seen"] += 1
                    lacking = cls == "能力不足" or (demand > 0 and nominal < demand)
                    if rec["next_site"] is None:
                        if plant_sites_new:
                            rec["next_site"] = t
                        else:
                            rec["short5"] += 1 if shortage > 0.05 else 0
                            rec["lacking"] += 1 if lacking else 0
                    if rec["seen"] <= AFTER:
                        rec["short5_after"] += 1 if shortage > 0.05 else 0
                        rec["lacking_after"] += 1 if lacking else 0
                    if rec["next_site"] is not None and rec["seen"] > AFTER:
                        del falls_open[k]
                # --- 3. 作り手が消えた後 ---
                gone_events = [{"e": "gone", "f": fid} for fid in sorted(gone_ids)]
                for e in evs_by_island.get(i, []) + gone_events:
                    info = fac_info.get((i, e["f"]))
                    if info is None:
                        continue
                    for g in info[2]:
                        if g == power:
                            continue
                        done = last_gone_turn.setdefault(t, set())
                        if active_count.get(g, 0) == 0 and (i, g) not in done:
                            done.add((i, g))
                            last_gone[(i, g)] = {
                                "e": e["e"], "why": e.get("why"), "kind": info[0],
                                "owner": "p" if info[1] == OWNER_PRIVATE else "s", "turn": t,
                            }
                goods = set(goods_seen[i]) | set(active_count)
                goods_seen[i].update(active_count)
                for g in goods:
                    if g == power:
                        continue
                    now = active_count.get(g, 0)
                    before_n = prod_prev.get((i, g), 0)
                    k = (i, g)
                    if before_n > 0 and now == 0 and k not in vanish_open:
                        out["vanish"]["episodes"] += 1
                        vanish_open[k] = {
                            "island": i, "good": g, "start": t, "planned": planned,
                            "want": 0, "got": 0, "no_sell": 0, "sites": Counter(),
                            "blocks": Counter(),
                            "gone": last_gone.get(k) if (last_gone.get(k) or {}).get("turn") == t
                            else None,
                        }
                    rec = vanish_open.get(k)
                    if rec is not None:
                        if now > 0:
                            rec["end"] = t
                            rec["back"] = True
                            if t - rec["start"] >= LONG:
                                out["vanish"]["long_count"] += 1
                                out["vanish"]["long"].append(rec)
                            del vanish_open[k]
                        else:
                            m = markets.get(g)
                            if m is not None:
                                rec["want"] += m.demand
                                rec["got"] += m.volume
                                rec["no_sell"] += 1 if m.demand > 0 and m.supply == 0 else 0
                            for s in sites_of.get(g, []):
                                rec["sites"][s] += 1
                            eb = isl.economy.finance.get("entry_block") or {}
                            fk = eb.get("facility")
                            if fk and g in defs.facilities.get(fk, {}).get("recipes", {}).get(
                                "default", {}
                            ).get("outputs", {}):
                                rec["blocks"][eb.get("reason")] += 1
                    prod_prev[(i, g)] = now
                # --- 4. 原料待ち ---
                for f in isl.facilities:
                    if not f.built or is_stopped(f):
                        continue
                    status = f.status or ""
                    if not status.startswith("input:"):
                        continue
                    g = status.split(":", 1)[1]
                    out["starved"]["total"] += 1
                    m = markets.get(g)
                    makers = makers_of.get(g, [])
                    if not makers:
                        label = "作り手なし" + ("・工事中" if sites_of.get(g) else "")
                    else:
                        expandable = any(maxsize(x.kind) > 1 for x in makers)
                        missed = any(
                            x.owner == OWNER_PRIVATE and (x.economy.get("missed") or [0])[-1] > 0
                            for x in makers
                        )
                        label = "作り手あり・" + ("工場" if expandable else "土地") + (
                            "・売り逃しあり" if missed else ""
                        )
                    if m is None or m.supply == 0:
                        label += "・売り無し"
                    elif m.supply < m.demand:
                        label += "・売り<買い"
                    else:
                        label += "・売り≥買い"
                    out["starved"]["classes"][label] += 1
                    out["starved"]["by_good"][g][label.split("・")[0]] += 1
                # --- 5. 工事の行列 ---
                backlog: Counter = Counter()
                waiting_goods: set[str] = set()
                for f in isl.facilities:
                    if f.built:
                        continue
                    waiting = f.ext.get("waiting")
                    if waiting:
                        out["queue"]["site_turns"] += 1
                        for g in waiting:
                            out["queue"]["waiting_by_good"][g] += 1
                            waiting_goods.add(g)
                    whole = fac.total_progress(defs, f)
                    done = min(f.progress, whole)
                    for g, q in fac.materials_of(defs, f).items():
                        left = q - q * done // max(1, whole)
                        have = stock.total(f.stock, g)
                        backlog[g] += max(0, left - have)
                for g in waiting_goods:
                    m = markets.get(g)
                    d = m.demand if m is not None else 0
                    out["queue"]["ratio"][g].append(backlog[g] / d if d > 0 else -1.0)
            return rep

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    code = simulate.main(rest + ["--gate", "--out", f"{name}.json"])
    # まだ戻っていない続きも書く
    for rec in vanish_open.values():
        rec["end"] = None
        rec["back"] = False
        if out["turns"] - rec["start"] + 1 >= LONG:
            out["vanish"]["long_count"] += 1
            out["vanish"]["long"].append(rec)
    ratios = out["queue"].pop("ratio")
    out["queue"]["ratio_summary"] = {
        g: {
            "n": len(v),
            "no_demand": sum(1 for x in v if x < 0),
            "p50": _pct([x for x in v if x >= 0], 0.5),
            "p90": _pct([x for x in v if x >= 0], 0.9),
        }
        for g, v in sorted(ratios.items())
    }
    falls = out["falls"]
    needed = [r for r in falls if (r["lacking_after"] or r["short5_after"])]
    out["falls_summary"] = {
        "count": len(falls),
        "needed": len(needed),
        "not_needed": len(falls) - len(needed),
        "delay_needed": [r["next_site"] - r["turn"] if r["next_site"] else None for r in needed],
        "short5_before_site": sum(r["short5"] for r in falls),
        "lead": [r["turn"] - r["stopped_from"] for r in falls if r["stopped_from"] is not None],
    }
    for r in out["vanish"]["long"]:
        r["sites"] = dict(r["sites"])
        r["blocks"] = dict(r["blocks"])
    out["vanish"]["long"] = sorted(out["vanish"]["long"], key=lambda r: r["start"])[:400]
    out["power"]["classes"] = dict(out["power"]["classes"])
    out["power"]["not_running_why"] = dict(out["power"]["not_running_why"])
    out["starved"]["classes"] = dict(out["starved"]["classes"])
    out["starved"]["by_good"] = {g: dict(c) for g, c in out["starved"]["by_good"].items()}
    out["queue"]["waiting_by_good"] = dict(out["queue"]["waiting_by_good"])
    out["cap"] = {k: dict(v) for k, v in out["cap"].items()}
    with open(f"{name}.c6.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print("simulate の戻り値", code, json.dumps(out["power"], ensure_ascii=False))
    return 0  # 記録だけ。受付が出力を取るよう必ず 0 で終わる


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

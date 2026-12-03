"""軍の要約（フェーズ4-2 の②）。国の要約と JSON API に出す、兵と国防費の状態。

ルールの計算はせず、軍の維持の段が島に残した状態（island.ext["military"]。説明は
hakoniwa_core/military/）と国の統計を読みます。見える範囲の決まり（MI-26・MI-55）に合わせて、
持ち主には全部、ほかの国には国全体の兵の数と国防費と、その国の艦隊のうち見えたもの（見えている
艦隊と、前に見た場所とターン）だけを見せます。
"""

from __future__ import annotations

from typing import Any

from django.db.models import Sum

from hakoniwa_core import facilities as fac
from hakoniwa_core import scale
from hakoniwa_core.military import army, civil_war, forces, missiles, occupation, vision
from hakoniwa_core.units import BASIS, QUANTITY_SCALE
from server.game import get_game
from server.web import display
from server.world import models as m

KEY = forces.KEY


def brief(island: m.Island, mine: bool, viewer: int | None = None) -> dict[str, Any] | None:
    """国の要約に出す軍の要約。持ち主には全部、ほかの国には国全体の兵の数と国防費と、見えた艦隊だけ
    （viewer は見ている人の島の番号。艦隊が見えるかはその国の見える範囲による）。"""
    raw = (island.ext or {}).get(KEY) or {}
    stats_turn, stats = display.latest_stats(island)
    policy = island.policy or {}
    budget = policy.get("budget") or {}
    volunteers = raw.get("volunteers", 0)
    conscripts = raw.get("conscripts", 0)
    spend = {
        "personnel": budget.get(forces.BUDGET_PERSONNEL, 0),
        "procurement": budget.get(forces.BUDGET_PROCUREMENT, 0),
    }
    civil = civil_war_brief(island, mine)
    if not mine:
        return {
            "soldiers": volunteers + conscripts,
            "budget": spend,
            "civil_war": civil,
            "stats_turn": stats_turn,
            "fleets": seen_fleets(island.world, viewer, island.id),
            "seen_units": seen_land(island.world, viewer, owner=island.id),
        }
    return {
        "soldiers": volunteers + conscripts,
        "volunteers": volunteers,
        "conscripts": conscripts,
        "morale": raw.get("morale", 0) / BASIS,
        "training": raw.get("training", 0) / BASIS,
        "wages_late_turns": raw.get("late", 0),
        "hungry": bool(raw.get("hungry", False)),
        "volunteer_wage": raw.get("volunteer_wage", BASIS) / BASIS,
        "conscript_wage": raw.get("conscript_wage", BASIS) / BASIS,
        "budget": spend,
        "stats_turn": stats_turn,
        "wages_paid": stats.get("military.wages", 0),
        "wages_unpaid": stats.get("military.wages_unpaid", 0),
        "deserted": stats.get("military.deserted", 0),
        "starved": stats.get("military.starved", 0),
        "assigned": raw.get("assigned", 0),
        "free_soldiers": volunteers + conscripts - raw.get("assigned", 0),
        "units": units(island),
        "fleets": fleets(island),
        "bases": bases(island),
        "trenches": trenches(island),
        "enemy_units": seen_land(island.world, island.id, place=island.id, others=True),
        "wounded": sum(n for _, n in raw.get("wounded", [])),
        "abroad": raw.get("abroad", 0),
        "reserve": _shown_goods(raw.get("reserve")),
        "warehouse": warehouse_goods(island),
        "formation": formation(island),
        "purchases": purchases(raw),
        "prisoners": prisoners(raw),
        "captive": raw.get("captive", 0),
        "civil_war": civil,
        "reselect": _reselect(island),
        "occupied": occupied_tiles(island),
        "occupying": occupying(island),
        "stats": {
            "killed": stats.get("military.killed", 0),
            "wounded": stats.get("military.wounded", 0),
            "kills": stats.get("military.kills", 0),
            "civilian_dead": stats.get("military.civilian_dead", 0),
            "refugees": stats.get("military.refugees", 0),
        },
    }


def warehouse_goods(island: m.Island) -> dict[str, float]:
    """国の倉庫にある軍に関わる物（兵の食べ物・弾薬・燃料と、装備の財）の在庫（見せる単位。W-191・
    艦隊の燃料の備え）。"""
    defs = get_game().defs
    goods = {"food", "ammunition", "fuel"}
    for spec in defs.army.values():
        goods.update(spec.get("equipment", {}))
    rows = (
        island.stocks.filter(facility__isnull=True, good__in=goods)
        .values("good")
        .annotate(qty=Sum("quantity"))
        .values_list("good", "qty")
    )
    return {g: display.amount(q, g) for g, q in rows}


def formation(island: m.Island) -> dict[str, Any]:
    """編成中の部隊・艦隊に足りないもの（兵と装備）の合計と、国の倉庫の在庫。徴兵で兵を集めても、
    武器などの装備が倉庫になければ編成が終わらないので、画面に出す（W-191）。足りない装備は、
    国防費の装備の分（備蓄の目標か国として買う注文）で倉庫へ買い足す。"""
    defs = get_game().defs
    stock = warehouse_goods(island)
    soldiers = 0
    short: dict[str, float] = {}
    for u in [*units(island), *fleets(island)]:
        soldiers += u["missing"]["soldiers"]
        for good, qty in u["missing"]["equipment"].items():
            short[good] = short.get(good, 0) + qty
    return {
        "soldiers_short": soldiers,
        "equipment": [
            {
                "good": g,
                "good_name": defs.name("goods", g, display.defs_lang(defs)),
                "unit": defs.unit_name(g, display.defs_lang(defs)),
                "short": q,
                "in_stock": stock.get(g, 0),
                "blocked": stock.get(g, 0) < q,
            }
            for g, q in sorted(short.items())
        ],
    }


def purchases(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """国として買った兵の食べ物・弾薬・装備の、直近のターンの結果（買いたかった量・買えた量・足りな
    かったわけ。W-184）。足りなかったものを先に並べる。"""
    defs = get_game().defs
    rows = []
    for good, row in sorted((raw.get("purchases") or {}).items()):
        why = row.get("why")
        rows.append(
            {
                "good": good,
                "good_name": defs.name("goods", good, display.defs_lang(defs)),
                "unit": defs.unit_name(good, display.defs_lang(defs)),
                "wanted": display.amount(row["wanted"], good),
                "filled": display.amount(row["filled"], good),
                "short": why is not None,
                "why": why,
                "why_text": display.message(f"military_why_{why}") if why else "",
                "turn": row["turn"],
            }
        )
    return sorted(rows, key=lambda r: not r["short"])


def _shown_goods(amounts: dict[str, int] | None) -> dict[str, float]:
    """財 → 1000 分の 1 単位の量（備蓄の目標・部隊の補給の蓄え・艦隊の積荷）を、画面と同じ見せる単位
    （重さの財は実物のトン）に（W-182。命令で打ち込む量と同じ単位）。"""
    return {g: display.amount(q, g) for g, q in (amounts or {}).items()}


def _shown_weight(tons: float) -> float:
    """船の運べる重さ（計算のトン）を、見せるトンに（積荷の量と同じ単位。W-182）。"""
    return tons * get_game().defs.weight_scale()


def _raw_units(island: m.Island) -> list[dict[str, Any]]:
    return ((island.world.ext or {}).get(forces.KEY) or {}).get("units", [])


def units(island: m.Island) -> list[dict[str, Any]]:
    """島の持ち主の陸の部隊（フェーズ4-2 の③。外国の島に揚陸した部隊も含む。4-3 の①）。ほかの国の
    部隊は seen_land（見える範囲）で出す。"""
    defs = get_game().defs
    out = []
    for u in _raw_units(island):
        if u["owner"] != island.id or army.is_sea(u):
            continue
        spec = defs.army.get(u["kind"], {})
        out.append(
            {
                "id": u["id"],
                "army": u["kind"],
                "name": defs.name("army", u["kind"], display.defs_lang(defs))
                if u["kind"] in defs.army
                else u["kind"],
                "x": u["x"],
                "y": u["y"],
                "soldiers": u["soldiers"],
                "soldiers_full": spec.get("soldiers"),
                "equipment": u["equipment"],
                "equipment_full": {
                    g: q // QUANTITY_SCALE for g, q in spec.get("equipment", {}).items()
                },
                "status": u["status"],
                "order": u["order"],
                "aboard": u.get("aboard"),
                "island": army.where(u),  # いる島（外国の島に揚陸していれば、その島の番号）
                "abroad": army.abroad(u),
                "stores": _shown_goods(u.get("stores")),
                "hungry": bool(u.get("hungry")),
                "role": u.get("role"),  # 戦っている間: attack 攻め・defend 守り
                "fought": u.get("fought", 0),
                "requisition": u.get("requisition", True),
                "no_fuel": bool(u.get("no_fuel")),  # 燃料が足りず車両が進めなかった（直近）
                "missing": _missing(spec, u),
            }
        )
    return sorted(out, key=lambda u: u["id"])


def _missing(spec: dict[str, Any], u: dict[str, Any]) -> dict[str, Any]:
    """編成中の部隊・艦隊に足りない兵と装備（そろったら空。見せる単位。W-191）。"""
    if u["status"] != army.FORMING:
        return {"soldiers": 0, "equipment": {}}
    size = army.size(u)
    equipment = {}
    for good, qty in spec.get("equipment", {}).items():
        short = qty // QUANTITY_SCALE * size - u["equipment"].get(good, 0)
        if short > 0:
            equipment[good] = short
    return {
        "soldiers": max(0, spec.get("soldiers", 0) * size - u["soldiers"]),
        "equipment": equipment,
    }


def fleets(island: m.Island) -> list[dict[str, Any]]:
    """島の持ち主の艦隊（フェーズ4-2 の③'）。置き場所は世界マップの区画 (x, y)。"""
    defs = get_game().defs
    out = []
    for u in _raw_units(island):
        if u["owner"] != island.id or not army.is_sea(u):
            continue
        spec = defs.army.get(u["kind"], {})
        order = u["order"]
        out.append(
            {
                "id": u["id"],
                "army": u["kind"],
                "name": defs.name("army", u["kind"], display.defs_lang(defs))
                if u["kind"] in defs.army
                else u["kind"],
                "ships": u["ships"],
                "x": u["x"],
                "y": u["y"],
                "docked": (u["x"], u["y"]) == (island.wx, island.wy),
                "soldiers": u["soldiers"],
                "soldiers_full": spec.get("soldiers", 0) * u["ships"],
                "equipment": u["equipment"],
                "status": u["status"],
                "duty": u.get("duty"),
                "order": {k: v for k, v in order.items() if k != "route"} if order else None,
                "steps_left": len(order["route"]) if order and "route" in order else 0,
                "cargo": u["cargo"],
                "capacity": _shown_weight(spec.get("capacity", 0) * u["ships"]),
                "goods": _shown_goods(u.get("goods")),
                "no_fuel": bool(u.get("no_fuel")),  # 燃料が足りず出航できなかった（直近）
                "missing": _missing(spec, u),
            }
        )
    return sorted(out, key=lambda f: f["id"])


def seen_fleets(
    world: m.World, viewer: int | None, owner: int | None = None
) -> list[dict[str, Any]]:
    """見ている国（viewer）が見た、ほかの国の艦隊（見えている艦隊は current、前に見たものは最後の
    場所とターン）。owner を決めるとその国の艦隊だけ。operations の段が残した記録を読む。"""
    if viewer is None:
        return []
    defs = get_game().defs
    memory = ((world.ext or {}).get(forces.KEY) or {}).get(vision.SEEN, {}).get(str(viewer), {})
    out = []
    for fid, row in memory.items():
        if row.get("arm") == "land" or (owner is not None and row["owner"] != owner):
            continue
        out.append(
            {
                "id": int(fid),
                "owner": row["owner"],
                "army": row["kind"],
                "name": defs.name("army", row["kind"], display.defs_lang(defs))
                if row["kind"] in defs.army
                else row["kind"],
                "x": row["x"],
                "y": row["y"],
                "turn": row["turn"],
                "current": row["turn"] == world.turn,
            }
        )
    return sorted(out, key=lambda f: f["id"])


def seen_land(
    world: m.World,
    viewer: int | None,
    owner: int | None = None,
    place: int | None = None,
    others: bool = False,
) -> list[dict[str, Any]]:
    """見ている国（viewer）が見た、ほかの国の陸の部隊（今見えているものは current、前に見たものは
    最後の場所とターン）。owner はその国の部隊だけ、place はその島にいる部隊だけ、others は持ち主
    以外の部隊だけ。兵の数は出さない（自分の部隊だけが知っている）。"""
    if viewer is None:
        return []
    defs = get_game().defs
    memory = ((world.ext or {}).get(forces.KEY) or {}).get(vision.SEEN, {}).get(str(viewer), {})
    out = []
    for key, row in memory.items():
        if row.get("arm") != "land":
            continue
        if owner is not None and row["owner"] != owner:
            continue
        if place is not None and row["at"] != place:
            continue
        if others and row["owner"] == viewer:
            continue
        out.append(
            {
                "id": int(key[1:]),
                "owner": row["owner"],
                "army": row["kind"],
                "name": defs.name("army", row["kind"], display.defs_lang(defs))
                if row["kind"] in defs.army
                else row["kind"],
                "island": row["at"],
                "x": row["x"],
                "y": row["y"],
                "turn": row["turn"],
                "current": row["turn"] == world.turn,
            }
        )
    return sorted(out, key=lambda u: u["id"])


def prisoners(raw: dict[str, Any]) -> dict[str, Any]:
    """捕らえている捕虜（出身の島ごと）。"""
    by_origin: dict[int, int] = {}
    for _turn, origin, count in raw.get("prisoners", []):
        by_origin[origin] = by_origin.get(origin, 0) + count
    return {
        "total": sum(by_origin.values()),
        "by_island": {str(k): v for k, v in sorted(by_origin.items())},
    }


def civil_war_brief(island: m.Island, mine: bool) -> dict[str, Any]:
    """反乱と内戦（フェーズ4-4。MI-39〜MI-41）。起きているか、反乱軍の兵の総数と占領しているマスの数は
    だれにも見える（国じゅうが知ること）。持ち主には反乱軍のグループ（いる場所・兵・士気・武器・飢え）と、
    次の反乱までの見張り（前触れが続いたターン数・鎮まるまでのターン数・次の反乱が起きない期間）も。"""
    raw = ((island.world.ext or {}).get(forces.KEY) or {}).get(civil_war.KEY) or []
    groups = [g for g in raw if g["island"] == island.id]
    held = island.tiles.filter(**{f"ext__{occupation.OCCUPIED}__by": civil_war.REBELS}).count()
    out: dict[str, Any] = {
        "active": bool(groups),
        "rebels": sum(g["soldiers"] for g in groups),
        "held_tiles": held,
    }
    if mine:
        state = (island.ext or {}).get(civil_war.STATE) or {}
        out["groups"] = [
            {
                "id": g["id"],
                "x": g["x"],
                "y": g["y"],
                "soldiers": g["soldiers"],
                "weapons": g["weapons"],
                "morale": g["morale"] / BASIS,
                "hungry": bool(g.get("hungry")),
                "since": g["since"],
            }
            for g in sorted(groups, key=lambda g: g["id"])
        ]
        out["alarm_turns"] = state.get("alarm", 0)
        out["calm_turns"] = state.get("calm", 0)
        out["cooldown_until"] = state.get("cooldown", 0)
    return out


def occupied_tiles(island: m.Island) -> list[dict[str, int]]:
    """この島で占領されているマス（占領した国の島の番号と、占領されたターン）。"""
    rows = island.tiles.filter(**{f"ext__{occupation.OCCUPIED}__isnull": False}).order_by("y", "x")
    return [
        {
            "x": t.x,
            "y": t.y,
            "by": t.ext[occupation.OCCUPIED]["by"],
            "turn": t.ext[occupation.OCCUPIED]["turn"],
        }
        for t in rows
    ]


def occupying(island: m.Island) -> list[dict[str, int]]:
    """この国が占領しているほかの島のマス。"""
    rows = m.Tile.objects.filter(
        island__world=island.world, **{f"ext__{occupation.OCCUPIED}__by": island.id}
    ).order_by("island_id", "y", "x")
    return [
        {"island": t.island_id, "x": t.x, "y": t.y, "turn": t.ext[occupation.OCCUPIED]["turn"]}
        for t in rows
    ]


def island_units(island: m.Island, viewer: m.Island | None) -> list[dict[str, Any]]:
    """島の俯瞰図に出す陸の部隊: 見ている国（viewer）に見えるもの。島の持ち主には、
    入ってきた敵も見える
    （MI-26）。船に載っている部隊は出さない。"""
    if viewer is None:
        return []
    mine = [
        {
            "id": u["id"],
            "owner": viewer.id,
            "army": u["army"],
            "x": u["x"],
            "y": u["y"],
            "current": True,
        }
        for u in units(viewer)
        if u["aboard"] is None and u["island"] == island.id
    ]
    seen = [
        {k: row[k] for k in ("id", "owner", "army", "x", "y", "current")}
        for row in seen_land(island.world, viewer.id, place=island.id, others=True)
    ]
    return sorted(mine + seen, key=lambda r: (r["owner"], r["id"]))


def harbor_fleets(island: m.Island, viewer: m.Island | None) -> list[dict[str, Any]]:
    """島の俯瞰図に出す、母港に繋留中の艦隊（W-100）。持ち主には自分の艦隊（艦種と隻数）、
    ほかの国には見えている（今いる）艦隊の艦種だけ（隻数は出さない。陸の部隊の island_units と
    同じ線引き）。ログインしていない人には出さない。"""
    if viewer is None:
        return []
    if viewer.id == island.id:
        return [
            {"army": f["army"], "ships": f["ships"], "mine": True}
            for f in fleets(island)
            if f["docked"]
        ]
    home = (island.wx, island.wy)
    return [
        {"army": f["army"], "ships": None, "mine": False}
        for f in seen_fleets(island.world, viewer.id, owner=island.id)
        if f["current"] and (f["x"], f["y"]) == home
    ]


def world_fleets(world: m.World, viewer: int | None) -> dict[str, Any]:
    """世界マップに出す艦隊: 見ている国の艦隊と、見えたほかの国の艦隊（MI-26）。"""
    mine: list[dict[str, Any]] = []
    if viewer is not None:
        island = world.islands.filter(pk=viewer).first()
        if island is not None:
            mine = fleets(island)
    return {"turn": world.turn, "viewer": viewer, "mine": mine, "seen": seen_fleets(world, viewer)}


def bases(island: m.Island) -> list[dict[str, Any]]:
    """建ち終わった基地の施設（兵舎・軍港・レーダー・要塞）。誰にでも見える（施設は俯瞰図で見える）が、
    要約には持ち主の分だけ入れる。"""
    defs = get_game().defs
    kept = {
        (facility, good): qty
        for facility, good, qty in island.stocks.filter(
            facility__isnull=False, good__in=[g for _, g in missiles.SOURCES]
        )
        .values("facility", "good")
        .annotate(qty=Sum("quantity"))
        .values_list("facility", "good", "qty")
    }  # ミサイルと迎撃ミサイルの在庫（要約は持ち主の分だけ）
    out = []
    for f in island.facilities.filter(built=True).order_by("number"):
        info = defs.facilities.get(f.kind, {}).get("military")
        if info:
            size = int((f.ext or {}).get(fac.SIZE, 1))  # 建て増した基地の定員（段6 A3）
            info = {k: v * size if k in scale.MILITARY_SIZED else v for k, v in info.items()}
            row = {"facility": f.number, "kind": f.kind, "x": f.x, "y": f.y, **info}
            for key, good in missiles.SOURCES:
                if key in info:  # 核弾頭は stock と別の欄（warheads）に出す
                    name = "warheads" if good == missiles.WARHEAD else "stock"
                    row[name] = kept.get((f.pk, good), 0) // QUANTITY_SCALE
            out.append(row)
    return out


def trenches(island: m.Island) -> list[dict[str, int]]:
    """陣地（塹壕）のあるマス。"""
    rows = island.tiles.filter(**{f"ext__{army.TRENCH}": 1}).order_by("y", "x")
    return [{"x": t.x, "y": t.y} for t in rows]


def _reselect(island) -> dict | None:
    """体制の選び直し待ちと、その期限（混乱期間の終わりのターン。過ぎると今の体制のまま固まる。W-112）。"""
    state = (island.ext or {}).get("politics") or {}
    reselect = state.get("reselect")
    if reselect is None:
        return None
    until = (state.get("transition") or {}).get("until")
    return {**reselect, "until": until}

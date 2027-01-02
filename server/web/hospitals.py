"""病院と医療の見せ方（PO-76。UI-145）。

地図のマスの欄・施設のページ・建てる前の確かめと命令の注意・地図の重ね表示・国の要約が、同じ数と
同じ文を使います。数え方は hakoniwa_core/economy/health.py にあり、ここは見せるだけです。切り替え
population.health が切の世界には病院が無く、どれも何も出しません。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from django.utils.translation import gettext

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import HEALTH, health
from hakoniwa_core.state import Facility, IslandState
from server.game import get_game
from server.web import budget_guide, display
from server.world import models as m
from server.world.repository import load_island

SITES = 3  # 建てる前の確かめで勧めるマスの数


def enabled() -> bool:
    return health.enabled(get_game().config)


def is_hospital(kind: str) -> bool:
    return bool(get_game().defs.facilities.get(kind, {}).get("health"))


def help_facts() -> dict[str, Any] | None:
    """手引きに出す数: 1 つの病院が全力で受け持てる人数 people・届く範囲 radius（マス）・医療の
    届いた人の、亡くなる割合の下がり saves（%）・職員 staff と、そのうちの技術者 engineers・技術者が
    1 人もいない時に動ける割合 floor（%）。病院のない世界は None。"""
    game = get_game()
    if not enabled():
        return None
    kind = next(kind for kind in game.defs.facilities if is_hospital(kind))
    spec = game.defs.facilities[kind]["health"]
    return {
        "people": f"{spec['capacity']:,}",
        "radius": spec["radius"],
        "saves": f"{game.config.get('population.health.saves') * 100:g}",
        "staff": f"{fac.workers_needed(game.defs, kind):,}",
        "engineers": f"{fac.engineers_needed(game.defs, kind):,}",
        "floor": _floor(),
    }


def _floor() -> str:
    """技術者が 1 人もいない時に動ける割合（%）。"""
    return f"{get_game().config.get('labor.engineer_floor') * 100:g}"


def _people(count: float) -> str:
    return gettext("{count} 人").format(count=f"{round(count):,}")


def hospital(row: m.Island, f: m.Facility | Facility) -> dict[str, Any] | None:
    """病院 f（ほかの施設と工事中は None）: 全力で受け持てる人数 full・今の稼働率で受け持てる人数
    seats・届く範囲（radius マスまで）に住む人 near・そのうち医療の届いた人 reached と割合 percent
    （近くのほかの病院の分も合わせて）。rows は画面に出す行（見出しと文）。"""
    if not is_hospital(f.kind) or not f.built:
        return None
    defs, island = get_game().defs, load_island(row)
    here = island.facility_at(f.x, f.y)
    if here is None:
        return None
    near = health.patients(island, defs, here.kind, (here.x, here.y))
    care = health.reach(island, defs)
    people = sum(near.values())
    reached = round(sum(count * care.get(pos, 0.0) for pos, count in near.items()))
    out: dict[str, Any] = {
        "radius": defs.facilities[here.kind]["health"]["radius"],
        "full": round(health.seats(defs, here, full=True)),
        "seats": round(health.seats(defs, here)),
        "near": people,
        "reached": reached,
        "percent": round(100 * reached / people) if people else 0,
    }
    rows = [
        (
            gettext("受け持てる人数"),
            gettext("{seats}（全力なら {full}）").format(
                seats=_people(out["seats"]), full=_people(out["full"])
            ),
        ),
        (
            gettext("届く範囲に住む人"),
            gettext("{near}（{radius} マスまで）").format(
                near=_people(people), radius=out["radius"]
            ),
        ),
        (
            gettext("そのうち医療の届いた人"),
            gettext("{reached}（{percent}%。近くのほかの病院の分も合わせて）").format(
                reached=_people(reached), percent=out["percent"]
            ),
        ),
    ]
    out["rows"] = [{"label": label, "text": text} for label, text in rows]
    return out


def site(state: IslandState, kind: str, x: int, y: int) -> dict[str, Any] | None:
    """(x, y) に病院 kind を建てる（建て増す）と新しく医療の届く人 people と、新しく届く人の多い
    マス best（SITES か所まで。今ある病院の建て増しなら expand が真）と、その文 text。ほかの施設は
    None。今ある病院と工事中の病院は、全力で動いたとみて引く。"""
    if not is_hospital(kind):
        return None
    defs = get_game().defs
    people = health.newly_reached(state, defs, kind, [(x, y)])[(x, y)]
    best = [
        {
            "x": bx,
            "y": by,
            "people": count,
            "expand": fac.expansion_target(state, kind, bx, by) is not None,
        }
        for (bx, by), count in health.best_sites(state, defs, kind, SITES)
    ]
    radius = defs.facilities[kind]["health"]["radius"]
    text = (
        gettext(
            "{radius} マスまでに住む人のうち、新しく {people}に医療が届く見込みです"
            "（全力で動いたとき。技術者が 1 人もいなければ、その {floor}% まで。今ある病院と"
            "工事中の病院の分は引いています）。"
        ).format(radius=radius, people=_people(people), floor=_floor())
        if people > 0
        else gettext("ここに建てても、新しく医療の届く人はいない見込みです。")
    )
    if best:
        places = gettext("、").join(
            f"({b['x']}, {b['y']}) {_people(b['people'])}"
            + (gettext("（今の病院の建て増し）") if b["expand"] else "")
            for b in best
        )
        text = display.run_on(
            [text, gettext("新しく届く人の多いマス: {places}。").format(places=places)]
        )
    return {"radius": radius, "people": people, "best": best, "text": text}


def order_notes(
    row: m.Island,
    state: IslandState,
    payload: Mapping[str, Any],
    queued: Iterable[tuple[Any, Any]] | None = None,
) -> list[str]:
    """病院を建てる（建て増す）命令への注意: 医療費（年の予算。建国の値は 0）が、ほかの病院（工事中
    と、命令の列の分も）と合わせて全力で動かすのに足りない時。命令の列で決めた医療費も見る。

    queued は、この命令も入った列を丸ごと送る時の、命令の列の（種類, 中身）。None なら、この命令の
    前に待っている列を読む。"""
    kind = payload.get("facility")
    if not isinstance(kind, str) or not is_hospital(kind) or not state.has_economy:
        return []
    waiting = queued is None
    if queued is None:
        queued = row.orders.filter(status="pending").values_list("kind", "payload")
    queued = list(queued)
    count = waiting + sum(
        k == "build" and isinstance(p, Mapping) and p.get("facility") == kind for k, p in queued
    )
    budget = (row.policy or {}).get("budget") or {}
    have = budget_guide.queued_year(HEALTH, int(budget.get(HEALTH, 0) or 0), queued)
    need = budget_guide.staffed_year(state, HEALTH, kind, count=count)
    if have >= need:
        return []
    others = count > 1 or any(f.kind == kind for f in state.facilities)
    cur = (row.names or {}).get("currency_symbol", "")
    return [
        display.message(
            "check_note_health_budget_all" if others else "check_note_health_budget",
            have=display.money_text(have, cur),
            need=display.money_text(need, cur),
        )
    ]


def overlay(row: m.Island) -> list[int | None]:
    """地図の重ね表示: マスごとの医療の届いた割合（%。人の住まないマスは None）。並びは
    y * size + x。"""
    defs, island = get_game().defs, load_island(row)
    care = health.reach(island, defs)
    return [round(100 * care.get((t.x, t.y), 0.0)) if t.population else None for t in island.tiles]


def brief(row: m.Island, stats: dict[str, float]) -> dict[str, Any] | None:
    """国の要約の医療の欄: 住民のうち医療の届いた割合 reach（%）・病院で助かった人 saved
    （1 ターン）・建っている病院の数 hospitals。切の世界と、まだ記録の無い島は None。"""
    if not enabled() or "health.reach" not in stats:
        return None
    kinds = [kind for kind in get_game().defs.facilities if is_hospital(kind)]
    count = row.facilities.filter(kind__in=kinds, built=True).count()
    reach, saved = stats["health.reach"], stats.get("health.saved", 0)
    return {
        "reach": reach,
        "saved": saved,
        "hospitals": count,
        "text": gettext(
            "医療の届いた人は住民の {reach}%（病院 {hospitals} か所）で、このターンに {saved}"
            "が助かりました。"
        ).format(reach=f"{reach:g}", hospitals=count, saved=_people(saved)),
    }

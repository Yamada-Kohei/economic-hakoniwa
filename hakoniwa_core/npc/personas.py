"""NPC ユーザーの性格: どの係をどの順で使うか（重みは後の段で、国の姿から毎年計算する）。

今は性格「標準」だけで、中で測りの標準の計画（autoplan）を呼ぶ係 1 つです。出る命令は標準の計画と
同じ。標準の計画は島の ext に覚えを書くことがある（計画経済の公定価格の改定の覚え。測りの世界だけ
の手当て、2026-12-04 本人）ので、呼んだ後に ext を元に戻します（世界を丸ごと写すと重いので、
書かれうる ext だけを戻す）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from hakoniwa_core.i18n import gettext_noop
from hakoniwa_core.npc.mind import Context, Ministry, Proposal

STANDARD = "standard"
# Steam の一人用の NPC ユーザー（2026-12-05）: 届いた申し込みに返事をする係（replies.py）、電気と
# 燃料の見通しの係（power.py）、標準の計画の順に並べる
STEAM = "steam"
# 理由の文は遊ぶ人に見せる（公電・声明・月報）ので訳せる形で持ち、見せるときに訳す
AUTOPLAN_REASON = gettext_noop("標準の計画")


def autoplan_ministry(ctx: Context) -> dict[int, list[Proposal]]:
    """標準の計画の係: plan_turn（島ごと）・plan_trade・plan_war（世界）の命令をそのまま候補に。"""
    from hakoniwa_core import autoplan

    world = ctx.world
    saved = {i: dict(world.islands[i].ext) for i in ctx.npc}  # 標準の計画が書く覚えを残さない
    # 公定価格の改定は測り専用。電気料金の上限と原料待ちの覚えだけを係の側に残す。
    keys = (autoplan.POWER_CAP_KEY, autoplan.RECIPE_REVIEW_KEY, autoplan.RECIPE_TRIAL_KEY)
    out: dict[int, list[Proposal]] = {}
    try:
        for i in sorted(ctx.npc):
            island = world.islands[i]
            memory = ctx.memory[i]
            for key in keys:
                if key in memory:
                    island.ext[key] = memory[key]
            orders = autoplan.plan_turn(island, ctx.defs, ctx.config, ctx.calendar.turn)
            for key in keys:
                if key in island.ext:
                    memory[key] = island.ext[key]
                else:
                    memory.pop(key, None)
            out[i] = [Proposal(k, p, AUTOPLAN_REASON, "autoplan") for k, p in orders]
        for table in (
            autoplan.plan_trade(world, ctx.defs, ctx.config),
            autoplan.plan_war(world, ctx.defs, ctx.config),
        ):
            for i, orders in table.items():
                if i in ctx.npc:
                    out.setdefault(i, []).extend(
                        Proposal(k, p, AUTOPLAN_REASON, "autoplan") for k, p in orders
                    )
    finally:
        for i, ext in saved.items():
            world.islands[i].ext.clear()
            world.islands[i].ext.update(ext)
    return out


def power_ministry(ctx: Context) -> dict[int, list[Proposal]]:
    """電気と燃料の見通しの係（hakoniwa_core/npc/power.py）。"""
    from hakoniwa_core.npc import power

    return power.ministry(ctx)


def autoplan_after_power(ctx: Context) -> dict[int, list[Proposal]]:
    """標準の計画の係。ただし電気の係がこの月に発電所の着工を出した島では、標準の計画の発電所の
    着工（とそれに続く送電線・道路）を除く（同じ月に 2 つ重ねて建てない）。標準の計画のほかの命令は
    そのまま。"""
    from hakoniwa_core.npc import power

    out = autoplan_ministry(ctx)
    plant_kinds = _power_kinds(ctx)
    for i, proposals in out.items():
        if not power.building_power(ctx.memory.get(i, {}), ctx.calendar.turn):
            continue
        kept, skip = [], False
        for p in proposals:
            if p.kind == "build" and p.payload.get("facility") in plant_kinds:
                skip = True
                continue
            if skip and p.kind in ("build_power_line", "build_infrastructure"):
                continue
            skip = False
            kept.append(p)
        out[i] = kept
    return out


def _power_kinds(ctx: Context) -> frozenset[str]:
    good = ctx.config.get("power.good")
    return frozenset(
        k
        for k, fdef in ctx.defs.facilities.items()
        if any(good in r["outputs"] for r in fdef["recipes"].values())
    )


@dataclass(frozen=True)
class Persona:
    name: str
    ministries: tuple[Ministry, ...]


def _replies(ctx: Context) -> dict[int, list[Proposal]]:
    from hakoniwa_core.npc.replies import replies_ministry

    return replies_ministry(ctx)


PERSONAS: dict[str, Persona] = {
    STANDARD: Persona(STANDARD, (autoplan_ministry,)),
    STEAM: Persona(STEAM, (_replies, power_ministry, autoplan_after_power)),
}


def persona_of(memory: dict[str, Any]) -> Persona:
    return PERSONAS.get(memory.get("persona", STANDARD), PERSONAS[STANDARD])

"""npc-power4-1205: 作業ツリーの tools/npc/power_trial.py を呼ぶ。必ず 0 で終わる。

--arm base は「今の main の係」（燃料を売る量の歯止めと入札の量の見込みを入れる前）: 版の中の
replies._tender_bids・power._secure_fuel を main（9e71f22）の文に差し戻し、売れる量を spare のままにして、
--arm steam として回す。standard・steam はそのまま。"""

import runpy
import sys
from pathlib import Path

root = Path.cwd()
sys.path.insert(0, str(root))
args = sys.argv[1:]

OLD_TENDER_BIDS = 'def _tender_bids(ctx: Context, island: IslandState, memory: dict) -> list[Proposal]:\n    """ほかの国の受付中の入札（W-268）に、売れる余りのある財なら札を入れる（1 つの入札に 1 度）。\n    札の値段は、国内の相場の 5% 引きを出した国の通貨に直した額と、札の下限の高い方。上限を超える\n    なら入れない。札は伏せられるので、添え書きはない。"""\n    out: list[Proposal] = []\n    world = ctx.world\n    floor_rate = ctx.config.get("trade.tender.floor")\n    answered = memory["answered"]\n    for t in world.ext.get("trade", {}).get("tenders", []):\n        if t["state"] != "open" or t["buyer"] == island.id or t["deadline"] < ctx.calendar.turn:\n            continue\n        key = f"b{t[\'id\']}"\n        if key in answered or str(island.id) in t.get("bids", {}):\n            continue\n        terms = Terms(t["buyer"], "sell", t["good"], t["qty"], t["cap"], t["buyer"], t["turns"])\n        if _blocked(world, island, t["buyer"], t["good"]) is not None:\n            continue\n        if not _trusted(world, island, t["buyer"], memory):\n            continue\n        defs = ctx.defs\n        if defs.goods.get(t["good"], {}).get("arms"):\n            continue\n        if defs.goods.get(t["good"], {}).get("food") and island.stats.get("food.ratio", 1.0) < 1.0:\n            continue\n        ref = island.economy.prices.get(t["good"])\n        if not ref or spare(island, t["good"]) < terms.qty:\n            continue\n        rate = rate_in_own(world, island, t["buyer"])\n        price = max(\n            math.ceil(t["cap"] * floor_rate),\n            foreign_price(math.ceil(ref * (1 - SELL_DISCOUNT)), rate),\n        )\n        if price > t["cap"]:\n            continue\n        answered[key] = ctx.calendar.turn\n        reason = gettext("{good}の売れる余りで入札に札を入れる").format(\n            good=defs.name("goods", t["good"])\n        )\n        payload = {"tender": t["id"], "good": t["good"], "price": price}\n        out.append(Proposal("bid_tender", payload, reason, MINISTRY))\n    return out'

OLD_SECURE_FUEL = 'def _secure_fuel(\n    world: WorldState,\n    island: IslandState,\n    defs: Defs,\n    config: GameConfig,\n    turn: int,\n    counted: list[Plant],\n    plan: dict[str, Any],\n    memory: dict[str, Any],\n    why: str,\n) -> list[Proposal]:\n    """圏の市場で買う燃料に頼る火力（建った・工事中・計画）の燃料を、長い契約の入札で押さえる。"""\n    need: dict[str, int] = {}\n    for p in counted:\n        if p.source == "market" and p.fuel:\n            need[p.fuel] = need.get(p.fuel, 0) + p.fuel_use\n    power = config.get("power.good")\n    market = market_goods(island, config)\n    for kind, rname in plan.get("builds", []):\n        fuel, use = _fuel_of(defs.facilities[kind]["recipes"][rname], power)\n        if fuel and fuel in market and not _home_feasible(island, defs, kind, rname):\n            need[fuel] = need.get(fuel, 0) + use\n    out = []\n    last = memory.get("tender") or {}\n    for fuel in sorted(need):\n        if _open_tender(world, island.id, fuel) is not None:\n            continue\n        if last.get("good") == fuel and turn - last.get("turn", -TURNS_PER_YEAR) < TURNS_PER_YEAR:\n            continue  # 同じ年に出し直さない（流れたら市場の輸入のまま、次の年にまた出す）\n        # 上限の値段は今の燃料の値段（島の市場。無ければ圏の市場）。今の値段で長く押さえる\n        # （電気料金は原価で決まる公共料金なので、燃料の値段から電気の採算を逆算しない）\n        cap = fuel_price(island, fuel)\n        if cap <= 0:\n            continue\n        quantity = need[fuel] / QUANTITY_SCALE\n        payload = {\n            "good": fuel,\n            "quantity": quantity,\n            "turns": HORIZON_YEARS * TURNS_PER_YEAR,\n            "cap": cap,\n            "deadline": min(3, config.get("trade.tender.max_open_turns")),\n            "delivery": "market",\n        }\n        reason = gettext(\n            "{why}: 火力の燃料（{good}）を圏の市場に頼っているので、{years} 年の契約で押さえる"\n            "（上限は今の値段 {cap}）"\n        ).format(why=why, good=defs.name("goods", fuel), years=HORIZON_YEARS, cap=cap)\n        out.append(Proposal("open_tender", payload, reason, NAME))\n        memory["tender"] = {"good": fuel, "turn": turn, "qty": need[fuel]}\n    return out'


def _as_main():
    from hakoniwa_core.npc import power, replies

    exec(OLD_TENDER_BIDS, replies.__dict__)
    exec(OLD_SECURE_FUEL, power.__dict__)
    replies.sellable = lambda ctx, island, good: replies.spare(island, good)


if "--arm" in args and args[args.index("--arm") + 1] == "base":
    args[args.index("--arm") + 1] = "steam"
    try:
        _as_main()
    except Exception as exc:  # 差し戻せなければ、出力に書いて 0 で終わる
        name = args[args.index("--name") + 1]
        import json

        Path(f"{name}.json").write_text(json.dumps({"name": name, "error": repr(exc)}))
        sys.exit(0)
sys.argv = [str(root / "tools/npc/power_trial.py"), *args]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit:
    pass
sys.exit(0)

"""見直し待ちの直しを全部重ねた木で、でたらめな命令を出す国の世界を回し、ターンの計算と命令の受け付けが
例外を出さないかを見る。

夜の点検（hakoniwa_core/nightly.py、設計書 12 の GT-21）の「でたらめな国」と同じ形。島のうち 10
（10 より少ない世界は全部）が、画面と同じ確かめを通ったでたらめな命令を毎ターン 0〜3 個出す。計算は
変えない。

夜の点検と違う所は 2 つ。
- つまずいても、そこで終えない。サーバーの更新と同じ守り（GT-54、turn/rerun.py）で、つまずいた所を
  外して計算し直し、記録して先へ進む。1 つのつまずきが、後ろのつまずきを隠さないように。
- 毎ターン、世界を JSON に書いて読み直してから計算する（サーバーは毎ターン保存して読み直すので）。

腕: next は main に入る時の既定のまま。on は、切で入る切り替え（下の ON）を全部入にする。
選び方: even は夜の点検のまま（どの種類も同じ割合）。new は、新しい命令と、新しい中身の入った命令に
4 割（下の FOCUS。場所も、その命令が通りそうな所から選ぶ）、契約・貿易圏・条約・部隊などの番号で
物を指す命令に 3 割（下の DEALS。番号は、いまの世界に本当にある物から選ぶ）、残りをどの種類からも
同じ割合で選ぶ。

    python rand_stack.py --arm next --pick even --scenario plan --seed 1 --turns 300 --name a1
"""

import argparse
import gzip
import json
import random
import sys
import time
from collections import Counter

from hakoniwa_core import facilities as fac
from hakoniwa_core import measure, nightly, scale
from hakoniwa_core.autoplan import queue_orders
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.orders import check_order
from hakoniwa_core.state import ORDER_DONE, ORDER_FAILED, ORDER_PENDING
from hakoniwa_core.state.serialize import world_from_dict, world_to_dict
from hakoniwa_core.turn import Engine, aftercare, rerun
from hakoniwa_core.turn.relief import NONE

ON = (
    "market.whole_offers",
    "market.ask_low_after_freight.enabled",
    "trade.ask_at_restock",
    "trade.steady_net_by_good",
    "trade.plan_second_bloc",
    "equipment.power_keeps_up",
    "equipment.repair_with_subsidy",
    "equipment.generations.enabled",
    "firms.state_funds_at_traded",
    "firms.group_project",
    "firms.small_build.enabled",
    "firms.reopen_closing",
    "bonds.reopen",
    "population.health.enabled",
    "population.child_allowance.enabled",
)
TRIES = 60  # 1 つの命令の中身を探す回数
FOCUS = (
    "build",
    "build",
    "build",
    "cancel_works",
    "cancel_works",
    "set_trader_bloc",
    "set_trader_bloc",
    "set_state_renewal",
    "build_infrastructure",
    "demolish",
    "pause_facility",
    "change_recipe",
    "nationalize",
    "privatize",
    "set_labor_policy",
    "set_budget",
    "set_subsidy",
    "set_bond_policy",
    "set_bank_policy",
    "resolve_bank",
    "set_monetary_policy",
    "amend_constitution",
    "change_economy",
)


DEALS = (
    *("accept_contract", "accept_contract_change", "refuse_contract_change", "propose_contract"),
    *("propose_contract_change", "cancel_contract", "set_contract_delivery", "open_tender"),
    *("bid_tender", "cancel_tender", "settle_tender_default", "create_bloc", "bloc_settings"),
    *("join_bloc", "take_over_bloc", "transfer_bloc", "leave_bloc", "propose_treaty"),
    *("sign_treaty", "refuse_treaty", "withdraw_treaty", "denounce_treaty", "declare_war"),
    *("form_unit", "move_unit", "stop_unit", "dig_trench", "disband_unit", "fire_missile"),
    *("form_fleet", "sail_fleet", "fleet_duty", "load_unit", "unload_unit", "load_supplies"),
    *("force_relocate", "recruit", "resolve_bank", "choose_regime"),
)
SEA = ("corvette", "frigate", "submarine", "transport")


class NewMaker(nightly.OrderMaker):
    """新しい命令と、新しい中身の入った命令に寄せる。場所は、通りそうな所から選ぶ。"""

    def orders(self, island, count):
        """種類を先に選び、確かめを通る中身を TRIES 回まで探す（通りやすい種類に寄らない）"""
        out, errors = [], []
        for _ in range(count):
            x = self.rng.random()
            kind = self.rng.choice(FOCUS if x < 0.4 else DEALS if x < 0.7 else self.kinds)
            for _ in range(TRIES):
                payload = self.payload(island, kind)
                try:
                    ok = check_order(self.game.defs, self.game.registry, island, kind, payload).ok
                except Exception as e:  # 画面なら 500。記録して続ける
                    errors.append((kind, payload, e))
                    continue
                if ok:
                    out.append((kind, payload))
                    break
        return out, errors

    def _spot(self, island):
        rows = None
        if self.kind == "cancel_works":
            rows = [f for f in island.facilities if not f.built and fac.expansion_of(f) is not None]
        elif self.kind == "set_trader_bloc":
            trade = [f for f in island.facilities if f.kind == "trading_company"]
            rows = [f for f in trade if f.owner == "state"] or trade
        elif self.kind == "build" and self.rng.random() < 0.5:
            rows = [f for f in island.facilities if f.owner == "state" and f.built]
        if rows:
            f = self.rng.choice(rows)
            x, y = fac.position(f)
            return x, y, f.kind
        return super()._spot(island)

    def payload(self, island, kind):
        p = super().payload(island, kind)
        if not isinstance(p, dict):
            return p
        if kind in DEALS and self.rng.random() < 0.9:
            self._real(island, kind, p)
        if kind == "build":
            if "share" in p and self.rng.random() < 0.9:  # 12.5% 刻み（FM-113）
                p["share"] = self.rng.randint(1, 8) * 12.5
            if self.spot[2] and self.rng.random() < 0.8:  # 建っている施設の建て増し
                p["facility"] = self.spot[2]
                p.pop("recipe", None)
            recipes = list(self.game.defs.facilities[p["facility"]]["recipes"])
            if p.get("recipe") and recipes:
                p["recipe"] = self.rng.choice(recipes)
            for key in ("note", "hidden", "crane"):  # 断られるだけの組み合わせを減らす
                if self.rng.random() < 0.7:
                    p.pop(key, None)
        return p

    def _real(self, island, kind, p):
        """契約・入札・貿易圏・条約・部隊の番号を、いまの世界に本当にある物に替える。"""
        me, ext, rng = island.id, self.world.ext, self.rng
        trade, dip = ext.get("trade") or {}, ext.get("diplomacy") or {}

        def put(key, rows, get=lambda r: r["id"]):
            row = rng.choice(rows) if rows else None
            if row is not None:
                p[key] = get(row)
            return row

        deals = [c for c in trade.get("contracts", ()) if me in (c["buyer"], c["seller"])]
        blocs = list(trade.get("blocs", ()))
        treaties = [t for t in dip.get("treaties", ()) if me in t["parties"]]
        wars = [w for w in dip.get("wars", ()) if me in (w["attacker"], w["defender"])]
        foes = sorted(
            {i for w in wars if w["state"] != "ended" for i in (w["attacker"], w["defender"])}
            & set(self.world.islands) - {me}
        )
        units = [u for u in (ext.get("military") or {}).get("units", ()) if u["owner"] == me]
        sea = [u for u in units if u["kind"] in SEA]
        land = [u for u in units if u["kind"] not in SEA]
        if kind == "accept_contract":
            put("contract", [c for c in deals if c["state"] == "proposed" and c["proposer"] != me])
        elif kind in ("propose_contract_change", "cancel_contract"):
            c = put("contract", [c for c in deals if c["state"] == "active"])
            if c and "price" in p:
                p["price"] = max(1, int(c["price"] * rng.uniform(0.7, 1.4)))
            if c and "quantity" in p:
                p["quantity"] = max(1, int(c["qty"] * rng.uniform(0.3, 1.6)))
        elif kind == "set_contract_delivery":
            put("contract", [c for c in deals if c["buyer"] == me and c["state"] == "active"])
        elif kind in ("accept_contract_change", "refuse_contract_change"):
            ids = {c["id"] for c in deals}
            rows = trade.get("contract_changes", ())
            put("change", [c for c in rows if c["contract"] in ids and c["proposer"] != me])
        elif kind == "settle_tender_default":
            put("contract", deals)
        elif kind in ("bid_tender", "cancel_tender"):
            mine = kind == "cancel_tender"
            rows = [t for t in trade.get("tenders", ()) if t["state"] == "open"]
            t = put("tender", [t for t in rows if (t["buyer"] == me) == mine])
            if t and not mine:
                p["good"] = t["good"]
                p["price"] = max(1, int((t["cap"] or 50_000) * rng.uniform(0.3, 1.1)))
        elif kind in ("bloc_settings", "transfer_bloc"):
            b = put("bloc", [b for b in blocs if b["rep"] == me])
            if b and "approve" in p and b["applicants"]:
                p["approve"] = rng.choice(list(b["applicants"]))
            if b and "to" in p and len(b["members"]) > 1:
                p["to"] = rng.choice([i for i in b["members"] if i != me])
        elif kind in ("take_over_bloc", "leave_bloc"):
            put("bloc", [b for b in blocs if me in b["members"]])
        elif kind == "join_bloc":
            put("bloc", [b for b in blocs if me not in b["members"]])
        elif kind in ("sign_treaty", "refuse_treaty", "withdraw_treaty"):
            mine = kind == "withdraw_treaty"
            rows = [t for t in treaties if t["state"] == "proposed"]
            put("treaty", [t for t in rows if (t["proposer"] == me) == mine])
        elif kind == "denounce_treaty":
            put("treaty", [t for t in treaties if t["state"] == "in_force"])
        elif kind in ("move_unit", "stop_unit", "dig_trench", "disband_unit"):
            u = put("unit", land or units)
            if u and "x" in p:
                p["x"] = max(0, u["x"] + rng.randint(-3, 3))
                p["y"] = max(0, u["y"] + rng.randint(-3, 3))
        elif kind in ("sail_fleet", "fleet_duty", "load_supplies"):
            put("fleet", sea)
        elif kind in ("load_unit", "unload_unit"):
            put("unit", land)
            put("fleet", [u for u in sea if u["kind"] == "transport"] or sea)
            if kind == "unload_unit" and foes and rng.random() < 0.6:
                p["island"] = rng.choice(foes)
        elif kind in ("form_unit", "resolve_bank"):
            want = "barracks" if kind == "form_unit" else "bank"
            f = put("x", [f for f in island.facilities if f.kind == want], lambda f: f.x)
            if f is not None:
                p["y"] = f.y
        elif kind == "fire_missile":
            put("base", [f for f in island.facilities if f.kind == "missile_base"], lambda f: f.id)
            if foes:
                p["island"] = rng.choice(foes)


def build(arm: str, people: float | None) -> tuple[Game, dict]:
    config = load_config(default_config_path(), people)
    changed = {}
    for key in ON:
        *path, last = key.split(".")
        node = config.raw
        for part in path:
            node = node[part]
        assert node[last] is False, (key, node[last])
        if arm == "on":
            changed[key] = [node[last], True]
            node[last] = True
    defs = load_defs(config)  # 定義の読み込みが見る切り替えもあるので、替えてから読む
    registry = build_registry(defs)
    game = Game(
        config=config,
        defs=defs,
        registry=registry,
        engine=Engine(defs, config, registry),
        calendar=world_calendar(config),
    )
    return game, changed


class Play:
    """世界 1 つを、つまずいた所を外しながら進める。"""

    def __init__(self, game: Game, a: argparse.Namespace, changed: dict) -> None:
        self.game, self.a = game, a
        self.rng = random.Random(a.seed)
        self.maker = NewMaker if a.pick == "new" else nightly.OrderMaker
        self.found: dict[str, dict] = {}  # つまずき（段・例外・行ごと）
        self.accept: dict[str, dict] = {}  # 受け付けの確かめで出た例外
        self.queued: Counter = Counter()
        self.ended: Counter = Counter()
        self.reasons: Counter = Counter()
        self.slow: list = []  # 長くかかったターン（秒, ターン）
        self.relief: list = []
        self.gave_up: list = []
        self.odd: list = []  # JSON に NaN が出たターン
        self.stopped = None
        self.waiting: dict[int, set[int]] = {}  # まだ終わっていない、でたらめな命令（島ごと）
        self.started = time.perf_counter()
        self.turn = 0
        self.changed = changed

    def result(self) -> dict:
        return {
            "name": self.a.name,
            "arm": self.a.arm,
            "pick": self.a.pick,
            "scenario": self.a.scenario,
            "seed": self.a.seed,
            "turns": self.a.turns,
            "turns_done": self.turn,
            "seconds": round(time.perf_counter() - self.started, 1),
            "stopped": self.stopped,
            "gave_up": self.gave_up,
            "found": self.found,
            "accept_errors": self.accept,
            "nan": self.odd,
            "relief": self.relief,
            "slow": sorted(self.slow, reverse=True)[:8],
            "changed": self.changed,
            "orders": {
                "queued": dict(sorted(self.queued.items())),
                "ended": {"|".join(k): v for k, v in sorted(self.ended.items())},
                "reasons": {"|".join(k): v for k, v in self.reasons.most_common(300)},
            },
        }

    def save(self) -> None:
        with open(f"{self.a.name}.json", "w", encoding="utf-8") as f:
            json.dump(self.result(), f, ensure_ascii=False, indent=1)

    def order(self, world, chosen: list[int]) -> dict[int, list]:
        """でたらめな命令を並べる。返すのは、このターンに足した命令（島ごとの 番号・種類・中身）"""
        maker = self.maker(self.game, world, self.rng)
        added: dict[int, list] = {}
        for i in chosen:
            island = world.islands[i]
            if sum(o.status == ORDER_PENDING for o in island.orders) >= nightly.RANDOM_PENDING:
                continue
            orders, errors = maker.orders(island, self.rng.choice(nightly.RANDOM_COUNTS))
            queue_orders(island, orders)
            new = island.orders[len(island.orders) - len(orders) :]
            added[i] = [(o.id, o.kind, o.payload) for o in new]
            self.waiting.setdefault(i, set()).update(o.id for o in new)
            self.queued.update(o.kind for o in new)
            for kind, payload, e in errors:
                row = nightly._error(e)
                first = {"turn": world.turn + 1, "island": i, "kind": kind, "payload": payload}
                seen = self.accept.setdefault(row["signature"], first | row | {"count": 0})
                seen["count"] += 1
        return added

    def note(self, fault, relief, turn: int, data: dict, added: dict) -> None:
        key = f"{fault.stage} | {fault.error} | {fault.where}"
        row = self.found.setdefault(
            key,
            {"count": 0, "text": fault.text, "trace": fault.trace.splitlines()[-16:], "cases": []},
        )
        row["count"] += 1
        if len(row["cases"]) >= 5:
            return
        order = None
        if fault.order is not None:
            i, n = fault.order
            rows = next(d["orders"] for d in data["islands"] if d["id"] == i)
            order = next(([o["kind"], o["payload"]] for o in rows if o["id"] == n), None)
        case = {
            "turn": turn,
            "island": fault.island,
            "suspects": list(fault.suspects),
            "order": order,
            "relief": str(relief),
        }
        if not row["cases"]:
            case["added"] = {str(i): [[k, p] for _, k, p in rows] for i, rows in added.items()}
        row["cases"].append(case)

    def step(self, world, added: dict):
        """1 ターン進めた世界を返す（手が尽きて、でたらめな命令を外しても通らなければ None）"""
        turn = world.turn + 1
        text = json.dumps(world_to_dict(world), ensure_ascii=False)
        del world
        if "NaN" in text:
            self.odd.append(turn - 1)
        most = self.game.config.get("turn.relief.max_tries")
        for dropped in (False, True):
            if dropped:
                data = json.loads(text)
                for d in data["islands"]:
                    ours = {n for n, _, _ in added.get(d["id"], ())}
                    d["orders"] = [o for o in d["orders"] if o["id"] not in ours]
                text = json.dumps(data, ensure_ascii=False)
            left = [most]

            def make(text=text, left=left):
                left[0] -= 1
                return world_from_dict(json.loads(text))

            def on_fault(fault, relief, text=text):
                self.note(fault, relief, turn, json.loads(text), added)

            try:
                got = rerun.run(
                    self.game.engine, make, lambda left=left: left[0], lambda w: (), on_fault
                )
            except rerun.GaveUp as e:
                self.gave_up.append({"turn": turn, "dropped": dropped, "text": str(e)[:600]})
                continue
            if got.relief != NONE:
                record = aftercare.settle(self.game.engine, got)
                before = world_from_dict(json.loads(text))
                for i in record[
                    "resting"
                ]:  # 休んだ国の記録を、前の月の分で補う（fill_rested と同じ）
                    b = before.islands[i]
                    aftercare.carry(got.world.islands[i], b.stats, b.markets, b.books)
                self.relief.append([turn, str(got.relief), got.tries])
            return got.world
        return None

    def count(self, world) -> None:
        for i, ids in self.waiting.items():
            for o in world.islands[i].orders:
                if o.id in ids and o.status in (ORDER_DONE, ORDER_FAILED):
                    ids.discard(o.id)
                    self.ended[o.kind, o.status] += 1
                    if o.status == ORDER_FAILED:
                        why = o.reason
                        if not isinstance(why, str):
                            why = json.dumps(why, ensure_ascii=False)
                        self.reasons[o.kind, why[:90]] += 1

    def run(self) -> None:
        a = self.a
        scenario = measure.SCENARIOS[a.scenario]
        if a.world:
            with gzip.open(a.world, "rt", encoding="utf-8") as f:
                world = world_from_dict(json.load(f))
        else:
            world = nightly.generate_world(
                a.seed, scenario.islands, self.game.config, self.game.defs
            )
        self.turn = world.turn
        ids = world.island_ids()
        chosen = sorted(self.rng.sample(ids, min(nightly.RANDOM_ISLANDS, len(ids))))
        for n in range(a.turns):
            began = time.perf_counter()
            measure.queue_scenario_orders(world, scenario, self.game.defs, self.game.config)
            added = self.order(world, chosen)
            world = self.step(world, added)
            if world is None:
                self.stopped = self.gave_up[-1]
                return
            self.turn = world.turn
            self.count(world)
            self.slow.append((round(time.perf_counter() - began, 2), world.turn))
            if (n + 1) % 25 == 0:
                print(
                    f"ターン {world.turn}（{time.perf_counter() - self.started:.0f} 秒）",
                    flush=True,
                )
                self.save()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--arm", choices=("next", "on"), required=True)
    p.add_argument("--pick", choices=("even", "new"), required=True)
    p.add_argument("--scenario", choices=sorted(measure.SCENARIOS), required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--turns", type=int, required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--world", default="")  # 手元の試し: 新しい世界の代わりに、この控えから始める
    a = p.parse_args()
    people = None
    if a.world:
        with gzip.open(a.world, "rt", encoding="utf-8") as f:
            people = float((json.load(f).get("ext") or {}).get(scale.WORLD_KEY, 1))
    play = Play(*build_args(a, people))
    play.run()
    play.save()
    out = play.result()
    print(
        "止まった" if out["stopped"] else "最後まで回った",
        out["turns_done"],
        "ターン",
        out["seconds"],
        "秒、つまずき",
        {k: v["count"] for k, v in out["found"].items()},
        "受け付けの例外",
        {k: v["count"] for k, v in out["accept_errors"].items()},
    )
    return 0


def build_args(a: argparse.Namespace, people: float | None) -> tuple:
    game, changed = build(a.arm, people)
    return game, a, changed


if __name__ == "__main__":
    sys.exit(main())

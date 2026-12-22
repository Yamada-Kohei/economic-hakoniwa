from __future__ import annotations

import random

from hakoniwa_core.defs.freeze import thaw
from hakoniwa_core.game import load_game
from hakoniwa_core.nightly import OrderMaker
from hakoniwa_core.orders import MAX_NUMBER, PayloadValidator, check_order
from hakoniwa_core.state import ORDER_DONE, ORDER_FAILED, ORDER_PENDING, OrderState
from hakoniwa_core.state.generate import generate_world


def setup(orders):
    game = load_game()
    world = generate_world(1, 1, game.config)
    island = world.islands[1]
    island.orders = [
        OrderState(id=i + 1, seq=i + 1, kind=k, payload=p) for i, (k, p) in enumerate(orders)
    ]
    return game, world, island


def test_check_order_reports_shape_errors():
    game, _, island = setup([])
    ok = check_order(game.defs, game.registry, island, "rename_island", {"name": "新島"})
    assert ok.ok
    bad = check_order(game.defs, game.registry, island, "rename_island", {"nam": "x"})
    assert not bad.ok and bad.reason == "reason_invalid_payload" and bad.details
    unknown = check_order(game.defs, game.registry, island, "launch_rocket", {})
    assert unknown.reason == "reason_unknown_order"
    same = check_order(game.defs, game.registry, island, "rename_island", {"name": island.name})
    assert same.reason == "reason_same_name"


def _decimals(value):
    """命令の中身の整数を、小数の形（3 を 3.0）で書いた物。"""
    if isinstance(value, dict):
        return {k: _decimals(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decimals(v) for v in value]
    return float(value) if type(value) is int else value


def _with_each_number(value, new):
    """命令の中身の数を 1 つだけ new に替えた物を、数の数だけ。"""
    if type(value) in (int, float):
        yield new
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from ({**value, key: v} for v in _with_each_number(item, new))
    elif isinstance(value, list):
        for n, item in enumerate(value):
            yield from ([*value[:n], v, *value[n + 1 :]] for v in _with_each_number(item, new))


def _fields(schema, name=""):
    """命令の中身の形にある全部の欄の、名前と形。"""
    yield name, schema
    for key, sub in schema.get("properties", {}).items():
        yield from _fields(sub, key)
    for sub in (
        schema.get("items"),
        schema.get("additionalProperties"),
        *schema.get("prefixItems", ()),
    ):
        if isinstance(sub, dict):
            yield from _fields(sub, name)


def test_integer_fields_take_only_numbers_written_as_integers():
    """整数の欄は、整数の形で書いた数だけを通す（OV-29）。数の欄は、どちらの形で書いてもよい。"""
    for schema in ({"type": "integer"}, {"type": ["integer", "null"]}):
        valid = PayloadValidator(schema).is_valid
        assert valid(3) and valid(0) and valid(-3)
        assert not valid(3.0) and not valid(3.5) and not valid(True) and not valid("3")
    assert PayloadValidator({"type": "number"}).is_valid(3.0)

    game, _, island = setup([])
    x, y = _land_tiles(island, 1)[0]
    line = {"tiles": [[x, y]]}
    assert check_order(game.defs, game.registry, island, "build_power_line", line).ok
    bad = check_order(game.defs, game.registry, island, "build_power_line", _decimals(line))
    assert bad.reason == "reason_invalid_payload"
    assert bad.details[0].startswith(f"tiles/0/0: {float(x)} ")
    for rate in (15, 15.0):
        taxes = {"income_tax": rate}
        assert check_order(game.defs, game.registry, island, "set_taxes", taxes).ok


def test_numbers_have_a_size_limit():
    """ありえない大きさの数は、整数の欄でも数の欄でも形の誤り（OV-29）。限りちょうどは通す。"""
    for schema in ({"type": "integer"}, {"type": "number"}, {"type": ["integer", "null"]}):
        valid = PayloadValidator(schema).is_valid
        assert valid(MAX_NUMBER) and valid(-MAX_NUMBER)
        for number in (MAX_NUMBER + 1, -MAX_NUMBER - 1, 10**400, -(10**400), 1e306, -1e306):
            assert not valid(number)
        for number in (float("nan"), float("inf"), -float("inf")):
            assert not valid(number)

    game, _, island = setup([])

    def check(kind, payload):
        return check_order(game.defs, game.registry, island, kind, payload)

    assert check("set_budget", {"construction": MAX_NUMBER}).ok
    bad = check("set_budget", {"construction": MAX_NUMBER + 1})
    assert bad.reason == "reason_invalid_payload"
    assert bad.details[0].startswith("construction: ")
    # もっと低い限りのある欄（orders.yaml の maximum）
    assert check("set_labor_policy", {"minimum_wage": 10**8}).ok
    assert check("set_labor_policy", {"minimum_wage": 10**8 + 1}).reason == bad.reason
    for kind in ("set_official_price", "set_retail_price", "set_price_floor"):
        assert check(kind, {"good": "grain", "price": 10**12}).reason != bad.reason
        assert check(kind, {"good": "grain", "price": 10**12 + 1}).reason == bad.reason


# 値段・量・レートの欄の大きさの限り（OV-29。財の数や人数と掛けるので、ほかの数より低い）。
# 同じ名前で意味の違う欄は（命令, 欄）で書く
LOWER_LIMITS = {
    **dict.fromkeys(("price", "fixed_price", "cap", "limit", "release"), 10**12),
    ("set_export_subsidy", "amount"): 10**12,  # 1 単位あたりの補助
    ("set_staff_plan", "cap"): None,  # 働く人の数の上限
    **dict.fromkeys(("quantity", "food", "ammunition", "fuel"), 10**9),
    "minimum_wage": 10**8,
    "rate": 10**6,
}


def test_every_field_has_a_type_and_prices_and_quantities_have_lower_limits():
    """数の大きさは type を見る所で確かめるので、どの欄にも type（か enum・const）を書く。値段・量・
    レートの欄には、もっと低い限り（maximum）も書く。"""
    limited = 0
    for kind, order in load_game().defs.orders.items():
        for name, schema in _fields(thaw(order["payload"])):
            assert schema.keys() & {"type", "enum", "const"}, (kind, name)
            limit = LOWER_LIMITS.get((kind, name), LOWER_LIMITS.get(name))
            if limit is not None:
                assert schema["maximum"] <= limit, (kind, name)
                limited += 1
    assert limited >= 30


def test_every_kind_checks_its_numbers_when_queued_and_when_run(monkeypatch):
    """小数の形で書いた整数と大きすぎる数は、どの種類の命令のどの欄でも形の誤り。もう列にある命令も、
    実行のときに同じ確かめで失敗になる。"""
    game = load_game()
    monkeypatch.setitem(game.config.raw["orders"], "base_admin_power", 1000)
    world = generate_world(1, 3, game.config, game.defs)
    island = world.islands[1]
    maker = OrderMaker(game, world, random.Random(1))

    def refused(kind, payload):
        check = check_order(game.defs, game.registry, island, kind, payload)
        return check.reason == "reason_invalid_payload"

    decimals, huge = [], []
    for kind in maker.kinds:
        for payload in (maker.payload(island, kind) for _ in range(5)):
            if refused(kind, payload):
                continue
            if repr(_decimals(payload)) != repr(payload):
                assert refused(kind, _decimals(payload))
                decimals.append((kind, _decimals(payload)))
            for number in (10**400, -(10**400), 1e306):
                for changed in _with_each_number(payload, number):
                    assert refused(kind, changed), (kind, changed)
                    huge.append((kind, changed))
    assert len({kind for kind, _ in decimals}) >= 60
    assert len({kind for kind, _ in huge}) >= 80

    queue = [*dict(decimals).items(), *dict(huge).items(), ("rename_island", {"name": "後の命令"})]
    island.orders = [
        OrderState(id=i + 1, seq=i + 1, kind=k, payload=p) for i, (k, p) in enumerate(queue)
    ]
    game.engine.run_turn(world)
    *odd, last = island.orders
    assert {(o.status, o.reason) for o in odd} == {(ORDER_FAILED, "reason_invalid_payload")}
    assert last.status == ORDER_DONE and island.name == "後の命令"


def test_orders_run_in_sequence_and_failures_are_logged():
    game, world, island = setup(
        [
            ("rename_island", {"name": "A"}),
            ("rename_island", {"name": ""}),
            ("rename_island", {"name": "B"}),
        ]
    )
    game.engine.run_turn(world)
    assert island.name == "B"
    assert [o.status for o in island.orders] == [ORDER_DONE, ORDER_FAILED, ORDER_DONE]
    assert island.orders[1].reason == "reason_invalid_payload"
    assert [e.kind for e in island.log].count("order_failed") == 1


def _land_tiles(island, count):
    return [(t.x, t.y) for t in island.tiles if t.terrain in ("plain", "forest")][:count]


def test_orders_stop_when_admin_power_runs_out():
    power = load_game().config.get("orders.base_admin_power")
    game, world, island = setup([])
    tiles = _land_tiles(island, power + 2)
    island.orders = [
        OrderState(id=i + 1, seq=i + 1, kind="build_power_line", payload={"tiles": [list(p)]})
        for i, p in enumerate(tiles)
    ]
    game.engine.run_turn(world)
    statuses = [o.status for o in island.orders]
    assert statuses.count(ORDER_DONE) == power
    assert statuses[power:] == [ORDER_PENDING, ORDER_PENDING]
    assert island.log[-1].kind == "order_postponed"
    game.engine.run_turn(world)  # 残りは次のターン以降に実行される
    game.engine.run_turn(world)
    assert all(o.status == ORDER_DONE for o in island.orders)


def test_renames_do_not_use_admin_power():
    power = load_game().config.get("orders.base_admin_power")
    orders = [("rename_island", {"name": f"N{i}"}) for i in range(power + 3)]
    game, world, island = setup(orders)
    game.engine.run_turn(world)
    assert all(o.status == ORDER_DONE for o in island.orders)
    assert island.name == f"N{power + 2}"


def test_log_formatting():
    from hakoniwa_core.log import format_log

    defs = load_game().defs
    text = format_log(
        defs, "order_failed", {"order": "rename_island", "reason": "reason_same_name"}
    )
    assert text == "命令「国名の変更」を実行できませんでした（現在と同じ名称です）"
    # 量と 1 単位あたりの値段は見せる単位で（W-30。穀物は 25 倍）。量は画面と同じ書き方（W-343・
    # UI-116: 10 以上は整数に四捨五入して三桁区切り、10 未満は小数第 1 位まで）
    spoiled = format_log(defs, "goods_spoiled", {"good": "grain", "amount": 2.5})
    assert spoiled == "穀物 63 トンが劣化により廃棄されました"
    spoiled = format_log(defs, "goods_spoiled", {"good": "grain", "amount": 0.1})
    assert spoiled == "穀物 2.5 トンが劣化により廃棄されました"
    spoiled = format_log(defs, "goods_spoiled", {"good": "grain", "amount": 1_234_567})
    assert spoiled == "穀物 30,864,175 トンが劣化により廃棄されました"
    floor = format_log(defs, "price_floor_set", {"good": "grain", "price": 25000})
    assert floor == "穀物の値段の下限を 1トンあたり 1,000 にしました"
    cars = format_log(defs, "cargo_arrived", {"good": "automobile", "amount": 3})
    assert cars == "自動車 3 台が船で港に着きました"

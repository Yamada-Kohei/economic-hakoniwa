"""今ある施設の使い残しの力を見る参入（W-355 の残り。設計書 5 施設と企業 FM-91。切り替え
firms.entry_spare、2026-12-22 から既定で入）。

入のときは、今ある施設（国営も）が新しい工場にも同じく当たるわけ（売れ行き・動き出す前・新しい工場の
原料と電力が足りないか高い）で使い残した力を、財ごと・わけごとに直近 firms.price_turns ターン残し、
使い残しが新しい工場の全力の firms.entry_gap 倍以上のターンが firms.shortage_turns 以上あれば値段の
合図では建てず、品切れの合図は足りない量から使い残しを引いて見る（居抜きの買いも同じ）。参入が見合う
値段（entry_price）は見ない。切のときは記録も書かず、前のまま。
"""

from __future__ import annotations

import pytest

from hakoniwa_core import facilities as fac
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import receivership
from hakoniwa_core.game import Game
from hakoniwa_core.modules import build_registry, firms
from hakoniwa_core.modules.firms import SPARE, EntryExit, entry_price
from hakoniwa_core.state import OWNER_PRIVATE
from hakoniwa_core.turn import Engine
from tests.core.test_balance_round4 import _ctx_of
from tests.core.test_rules import add, make_island, with_economy

SETTINGS = {"entry_gap": 0.5, "shortage_turns": 3, "cost_ratio": 1.2}
FISH_FOOD = {"inputs": {"fish": 1500, "electricity": 100}, "outputs": {"food": 1000}}
GRAIN_FOOD = {"inputs": {"grain": 1500, "electricity": 100}, "outputs": {"food": 1000}}
DEMAND = {"food": [3000] * 6}  # 値段の合図: 今ある施設の全力 2000 と新しい工場 1000 で 1.0
CAPACITY = {"food": 2000}


def _game(on: bool) -> Game:
    config = load_config(default_config_path())
    config.raw["firms"]["entry_spare"] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def on():
    return _game(True)


@pytest.fixture(scope="module")
def off():
    return _game(False)


def _fill(recipe, spare, shortages=None, price=100):
    """原価 100 の作り方の売れる見込みの割合。price が 120 を超えれば値段の合図がある。"""
    demand = DEMAND if price > 120 else {}
    return EntryExit._fill(
        recipe, shortages or {}, demand, CAPACITY, {"food": price}, 100, SETTINGS, spare
    )


def _market_island(game):
    island = make_island(game)
    island.regime["economy"] = "market"
    return with_economy(game, island)


def test_switch_is_on_by_default_with_the_unmet_food_signal():
    """食品工場の建ちすぎを抑えるので、market.food_unmet_signal（MK-54）と必ず一緒に入にする。"""
    config = load_config(default_config_path())
    assert config.get("firms.entry_spare") is True
    assert config.get("market.food_unmet_signal") is True


def test_without_a_record_the_signals_are_unchanged():
    """記録がない（切の None、入にしたばかりで空）ときは前のまま。"""
    for spare in (None, {}, {"food": []}):
        assert _fill(FISH_FOOD, spare, price=130) == 1.0
        assert _fill(FISH_FOOD, spare, {"food": [900] * 6}) == pytest.approx(0.9)
        assert _fill(FISH_FOOD, spare, {"food": [400] * 6}) == 0.0


def test_price_signal_waits_while_makers_have_room():
    """今の作り手の使い残しが新しい工場の全力の半分以上のターンが、直近のうち shortage_turns 以上
    あれば、値段が高くても建たない（今の作り手が作る量を増やせば足りる）。"""

    def fill(rows):
        return _fill(FISH_FOOD, {"food": rows}, price=130)

    assert fill([{"": 600}] * 3 + [{}] * 3) == 0.0
    assert fill([{"": 600}] * 2 + [{}] * 4) == 1.0  # 2 ターンだけなら建つ
    assert fill([{"": 400}] * 6) == 1.0  # 新しい工場の半分に届かない使い残しは見ない
    assert fill([{"": 300, "fish": 300}] * 3) == 0.0  # 当たるわけの和で見る


def test_input_reasons_hold_back_only_recipes_that_use_the_input():
    """原料が足りない・高いわけの使い残しは、その原料を使う作り方の参入だけを止める（魚が手に入らず
    止まった食品工場の横に、穀物の食品工場は建ちうる）。電力も原料と同じ。なくても動く消耗品のわけ
    では止めない。"""
    fish = {"food": [{"fish": 2000}] * 6}
    power = {"food": [{"electricity": 2000}] * 6}
    assert _fill(FISH_FOOD, fish, price=130) == 0.0
    assert _fill(GRAIN_FOOD, fish, price=130) == 1.0
    assert _fill(GRAIN_FOOD, power, price=130) == 0.0
    loose = {**GRAIN_FOOD, "optional_inputs": ["electricity"]}
    assert _fill(loose, power, price=130) == 1.0


def test_shortage_signal_subtracts_room_turn_by_turn():
    """品切れの合図は、ターンごとの足りない量から、そのターンの使い残しを引いて見る。"""
    short = {"food": [900] * 6}
    assert _fill(FISH_FOOD, {"food": [{"": 600}] * 6}, short) == 0.0  # 残り 300 は半分に届かない
    assert _fill(FISH_FOOD, {"food": [{"": 200}] * 6}, short) == pytest.approx(0.7)
    # 使い残しの記録が短ければ（入にしたばかり）、前のターンは 0 とみて末尾をそろえる
    late = {"food": [900] * 4 + [100] * 2}
    assert _fill(FISH_FOOD, {"food": [{"": 600}] * 2}, late) == pytest.approx(0.6)
    # 原料のわけは、その原料を使う作り方だけ引く
    assert _fill(GRAIN_FOOD, {"food": [{"fish": 600}] * 6}, short) == pytest.approx(0.9)


def test_room_is_recorded_by_reason(on):
    """使い残しの力は、作り方の産出 ×（設備の傷みで動ける割合 − 稼働率）を、だれにでも当たるわけ
    （売れ行き・動き出す前）は ""、原料と電力のわけはその財の名前に分けて残す。その施設だけのわけ
    （資金・人手・送電網・設備）と、閉鎖中の施設・工事中の施設は数えない。"""
    island = _market_island(on)
    spots = iter([(x, y) for y in range(8, 13) for x in range(8, 13)])

    def put(status, rate, recipe="default", built=True, **economy):
        x, y = next(spots)
        f = add(island, "food_factory", x, y, built=built, recipe=recipe, owner=OWNER_PRIVATE)
        f.status, f.operating_rate = status, rate
        f.economy.update(economy)
        return f

    q = fac.recipe_of(on.defs, put("target", 400))["outputs"]["food"]
    put("starting", 0)
    put("input:fish", 100, recipe="fish")
    put("input_price:grain", 0)
    put("power", 500)
    put("target", 500, condition=700)  # 設備の傷みで 0.7 までしか動けない
    put("funds:grain", 0)
    put("workers", 200)
    put("no_grid", 0)
    put("equipment", 300, condition=300)
    put("target", 0, closing={"turn": 0})
    put("target", 0, built=False)
    ctx = _ctx_of(on, island)
    EntryExit._record_spare(island, ctx, 6)
    assert island.economy.finance[SPARE]["food"] == [
        {
            "": fac.scale(q, 600) + fac.scale(q, 1000) + fac.scale(q, 200),
            "fish": fac.scale(q, 900),
            "grain": q,
            on.config.get("power.good"): fac.scale(q, 500),
        }
    ]
    # 直近 keep ターンだけ残し、使い残しのないターンも空で残す（品切れの記録と末尾をそろえる）
    for f in island.facilities:
        if f.kind == "food_factory":
            f.status = ""
    for _ in range(6):
        EntryExit._record_spare(island, ctx, 6)
    assert island.economy.finance[SPARE]["food"] == [{}] * 6


def test_room_is_recorded_only_when_switched_on(on, off):
    """切なら記録を書かない（前のままの状態）。計画経済の島は民営の参入がないので書かず、体制が
    計画経済に変われば前の記録も消す（市場経済に戻ったとき、古い使い残しを見ない）。"""
    for game, want in ((on, True), (off, False)):
        island = _market_island(game)
        f = add(island, "food_factory", 8, 8, owner=OWNER_PRIVATE)
        f.status, f.operating_rate = "target", 0
        EntryExit._record_shortages(island, _ctx_of(game, island))
        assert (SPARE in island.economy.finance) is want
    island = _market_island(on)
    EntryExit._record_shortages(island, _ctx_of(on, island))
    assert SPARE in island.economy.finance
    island.regime["economy"] = "planned"
    EntryExit._record_shortages(island, _ctx_of(on, island))
    assert SPARE not in island.economy.finance


def _spy(monkeypatch):
    seen = []

    def fill(recipe, shortages, demand, capacity, prices, cost, settings, spare=None):
        seen.append(spare)
        return 0.0

    monkeypatch.setattr(EntryExit, "_fill", staticmethod(fill))
    return seen


def test_entry_reads_the_record_only_when_switched_on(on, off, monkeypatch):
    """新しく建てる参入は、入のときだけ記録を渡す（切なら None で前のまま）。"""
    seen = _spy(monkeypatch)
    for game, want in ((on, True), (off, False)):
        island = _market_island(game)
        island.economy.finance[SPARE] = record = {"food": [{"": 1}]}
        seen.clear()
        EntryExit()._try_enter(island, _ctx_of(game, island), [], shops=False)
        assert seen
        assert all((s is record) if want else s is None for s in seen)


def test_sale_reads_the_record_only_when_switched_on(on, off, monkeypatch):
    """閉鎖に入った施設の居抜きの買いも、新しく建てる参入と同じ物差しで見る。"""
    seen = _spy(monkeypatch)
    monkeypatch.setattr(receivership, "asking_price", lambda *a: 1)
    for game, want in ((on, True), (off, False)):
        island = _market_island(game)
        farm = add(island, "farm", 8, 8, owner=OWNER_PRIVATE)
        farm.economy["closing"] = {"turn": 0}
        island.economy.finance[SPARE] = record = {"grain": [{"": 1}]}
        seen.clear()
        assert EntryExit()._sell_on_sale(island, _ctx_of(game, island), 1) == 0
        assert seen
        assert all((s is record) if want else s is None for s in seen)


def test_entry_price_does_not_read_the_record(on, monkeypatch):
    """参入が見合う値段（売りに出ない財の値段を上げる先）は、入でも記録を見ない（作り手が原料で
    止まって売りに出ないとき、値段が上がらないと原料に高く出せない）。"""
    seen = _spy(monkeypatch)
    monkeypatch.setattr(EntryExit, "_site", lambda *a: ((8, 8), 0))
    monkeypatch.setattr(firms, "needs_site_work", lambda *a: False)
    island = _market_island(on)
    island.economy.finance[SPARE] = {"grain": [{"": 10**9}] * 6}
    entry_price(island, _ctx_of(on, island), "grain")
    assert seen and all(s is None for s in seen)

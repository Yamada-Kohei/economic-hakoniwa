"""水力発電所の季節の流れとダムの湖（W-154。FM-87。切り替え climate.seasonal_flow、既定は入）。

- 川の流れは月ごとに変わる（climate.yaml の flow。寒冷は雪解け、熱帯は雨季と乾季）
- 水力発電所はダムの湖（facilities.yaml の water.storage）にためて、その年の平均の流れを出し続け、
  あふれる分は全力まで多く使い、湖が空になれば流れ込む分だけで動く
- 売れずに使わなかった水は湖に残る
- 建てる前の見込み（weather が偽）と計画が数える作る量は、平年の月ごとの流れで湖を使って出せる年の
  平均。建てたばかりの発電所の湖は空。途中から入にした世界で前から動いている発電所は、平年のその月の
  水から始める
- 切なら定義を読むときに flow と storage を外すので、今までどおり年に 1 度の雨のぶれだけを見る
"""

from __future__ import annotations

import pytest

from hakoniwa_core import autoplan, nature
from hakoniwa_core import facilities as fac
from hakoniwa_core.config import default_config_path, load_config
from hakoniwa_core.dates import world_calendar
from hakoniwa_core.defs import load_defs
from hakoniwa_core.economy import productivity
from hakoniwa_core.game import Game, load_game
from hakoniwa_core.modules import build_registry
from hakoniwa_core.state import Facility
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.turn import Engine

KIND = "hydro_power_plant"


def _game(on: bool) -> Game:
    config = load_config(default_config_path())
    config.raw["climate"]["seasonal_flow"] = on
    defs = load_defs(config)
    registry = build_registry(defs)
    return Game(config, defs, registry, Engine(defs, config, registry), world_calendar(config))


@pytest.fixture(scope="module")
def game():
    return _game(True)


def _island(game, climate="temperate", size=5):
    """全部が平地の島に、(10.., 10..) の山の塊を 1 つだけ置いたもの（施設はなし）。size が
    小さいほど水が少ない。"""
    world = generate_world(7, 1, game.config, game.defs)
    isl = world.islands[1]
    isl.facilities = []
    for t in isl.tiles:
        t.terrain = "plain" if 2 <= t.x < 30 and 2 <= t.y < 30 else "sea"
    for y in range(10, 10 + size):
        for x in range(10, 10 + size):
            isl.tile(x, y).terrain = "mountain"
    isl.ext[nature.CLIMATE] = climate
    isl.ext.pop(nature.RAIN, None)
    return isl


def _spec(game):
    return game.defs.facilities[KIND]["recipes"]["default"]["water"]


def _plant(island, x, y):
    f = Facility(id=island.next_facility_id(), kind=KIND, x=x, y=y, recipe="default", built=True)
    island.facilities.append(f)
    return f


def _year(game, island, f, rate=1000):
    """1〜12 月を、生産の段と同じ順（初めに水を決め、終わりに湖を直す）で回す。月ごとの出力の
    倍率。"""
    out = []
    for month in range(1, 13):
        nature.start_flow(island, game.defs, f, month)
        out.append(nature.water_factor(island, game.defs, _spec(game), f.x, f.y))
        nature.end_flow(game.defs, f, rate)
    return out


def test_it_is_on_by_default():
    game = load_game()
    assert game.config.get("climate.seasonal_flow") is True
    assert _spec(game)["storage"] == 2  # 手引きの「季節の流れとダムの湖」に「2か月分」と書いてある
    assert all(len(zone["flow"]) == 12 for zone in game.defs.climate.values())


def test_when_it_is_off_the_hydro_keeps_the_yearly_rain_only():
    game = _game(False)
    spec = game.defs.facilities[KIND]["recipes"]["default"]["water"]
    assert "storage" not in spec
    assert all("flow" not in zone for zone in game.defs.climate.values())
    island = _island(game)
    f = _plant(island, 12, 12)
    nature.start_flow(island, game.defs, f, 4)
    assert nature.FLOW not in f.ext  # 季節を見ないので、月の水は置かない
    assert nature.water_factor(island, game.defs, spec, 12, 12) == 1.0
    assert nature.lake_of(island, game.defs, spec, 12, 12) is None


def test_the_monthly_flows_average_one_and_follow_the_seasons(game):
    peaks = {}
    for zone in ("cold", "temperate", "tropical"):
        island = _island(game, zone)
        values = [nature.flow_of(game.defs, island, m) for m in range(1, 13)]
        assert sum(values) / 12 == pytest.approx(1.0)
        peaks[zone] = (values.index(max(values)) + 1, values.index(min(values)) + 1)
    assert peaks["cold"] == (5, 3)  # 雪解けの 5 月に多く、凍る 3 月に少ない
    assert peaks["temperate"] == (7, 2)
    assert peaks["tropical"] == (8, 4)  # 雨季の 8 月に多く、乾季の 4 月に少ない


def test_the_lake_rule_keeps_the_mean_spills_into_full_power_and_runs_dry():
    # 平年の流れ（0.8）を出し続ける。流れ込みが多ければ湖にためる
    use, avail = nature.lake_release(inflow=1.2, lake=0.5, mean=0.8, storage=2)
    assert (use, avail) == (pytest.approx(0.8), pytest.approx(1.7))
    # 湖からあふれる分は全力まで多く使う
    use, avail = nature.lake_release(inflow=2.5, lake=1.5, mean=0.8, storage=2)
    assert use == 1.0 and avail == pytest.approx(4.0)
    # 湖が空になれば、流れ込む分だけ
    use, _ = nature.lake_release(inflow=0.2, lake=0.1, mean=0.8, storage=2)
    assert use == pytest.approx(0.3)


def test_the_lake_carries_the_wet_season_into_the_dry_months(game):
    # 熱帯で水の多い場所: 雨季にためた水で乾季の初めは全力だが、4〜6 月には湖が空になって下がる
    island = _island(game, "tropical")
    f = _plant(island, 12, 12)
    mean = nature.water_ratio(island, game.defs, _spec(game), 12, 12)
    assert mean > 1.0
    _year(game, island, f)  # 湖を満たす 1 年目
    out = _year(game, island, f)
    assert out[0] == 1.0 and out[11] == 1.0  # 12〜1 月は湖の水で全力
    assert min(out[3:6]) < 0.6  # 乾季の終わりは湖が空になる
    assert out[7] == 1.0
    # 同じ水でも寒冷の島は湖が冬を持たせる
    cold = _island(game, "cold", size=7)
    g = _plant(cold, 13, 13)
    _year(game, cold, g)
    assert min(_year(game, cold, g)) == 1.0


@pytest.mark.parametrize("climate", ["cold", "temperate", "tropical"])
def test_the_output_of_the_next_month_is_foreseen(game, climate):
    """発電所が人を雇う時に使う、次の月の見込み（power.staffing）: その年の雨のとおりに流れれば、
    次の月に本当に出せる量と同じ。売れずに湖に残した水も数える。"""
    island = _island(game, climate)
    f = _plant(island, 12, 12)
    spec, output = _spec(game), game.defs.facilities[KIND]["recipes"]["default"]["outputs"]
    full = output["electricity"]
    seen = None
    for step in range(24):
        month, rate = step % 12 + 1, 1000 if step % 5 else 700
        nature.start_flow(island, game.defs, f, month)
        now = full * nature.water_factor(island, game.defs, spec, f.x, f.y)
        if seen is not None:
            assert seen == pytest.approx(now, abs=full * 0.003)
        seen = nature.next_month_output(island, game.defs, f, month, rate, round(now))
        nature.end_flow(game.defs, f, rate)


def test_a_plant_without_a_river_keeps_its_output(game):
    """燃料で動く発電所と、季節の流れを見ない世界では、今の月の量のまま。"""
    island = _island(game)
    f = Facility(id=island.next_facility_id(), kind="thermal_power_plant", x=5, y=5, built=True)
    island.facilities.append(f)
    nature.start_flow(island, game.defs, f, 4)
    assert nature.next_month_output(island, game.defs, f, 4, 1000, 1234) == 1234
    old = _game(False)
    island = _island(old)
    f = _plant(island, 12, 12)
    nature.start_flow(island, old.defs, f, 4)
    assert nature.next_month_output(island, old.defs, f, 4, 1000, 1234) == 1234


def test_unsold_power_leaves_the_water_in_the_lake(game):
    island = _island(game, "temperate")
    f = _plant(island, 12, 12)
    nature.start_flow(island, game.defs, f, 6)
    avail = f.ext[nature.FLOW]["avail"]
    nature.end_flow(game.defs, f, 0)  # 1 つも売れなかった月
    room = round(_spec(game)["storage"] * 1000)
    assert f.ext[nature.LAKE] == min(room, avail)
    nature.start_flow(island, game.defs, f, 7)
    nature.end_flow(game.defs, f, 1000)
    assert f.ext[nature.LAKE] <= room  # 入りきらない分はあふれる
    assert nature.lake_of(island, game.defs, _spec(game), 12, 12) == f.ext[nature.LAKE] / 1000


def test_the_site_is_judged_by_the_normal_year_with_the_lake(game):
    island = _island(game, "tropical")
    spec = _spec(game)
    mean = nature.water_ratio(island, game.defs, spec, 12, 12, weather=False)
    normal = nature.water_factor(island, game.defs, spec, 12, 12, weather=False)
    # 乾季に湖が空になるので、年の平均は全力に届かない
    assert normal < min(1.0, mean)
    assert normal == pytest.approx(nature.normal_year(game.defs, island, mean, spec["storage"]))
    # 水の少ない場所は、湖で季節をならしきれるので今までと同じ
    small = _island(game, "temperate", size=2)
    low = nature.water_ratio(small, game.defs, spec, 10, 10, weather=False)
    assert low < 0.6
    assert nature.water_factor(small, game.defs, spec, 10, 10, weather=False) == pytest.approx(low)


def test_the_production_stage_uses_the_month_and_fills_the_lake(game):
    world = generate_world(5, 3, game.config, game.defs)
    island = next(i for i in world.islands.values() if i.has_economy)
    island.ext[nature.CLIMATE] = "cold"
    mountains = [t for t in island.tiles if t.terrain == "mountain"]
    site = max(
        mountains,
        key=lambda t: nature.water_ratio(island, game.defs, _spec(game), t.x, t.y, weather=False),
    )
    f = _plant(island, site.x, site.y)
    f.ext[nature.LAKE] = 0  # 湖が空のとき
    game.engine.run_turn(world)  # 1 月
    assert nature.FLOW in f.ext and nature.LAKE in f.ext
    release = f.ext[nature.FLOW]["release"]
    assert release < 1000  # 凍る冬は流れ込みが少なく、湖も空
    # 生産性にその月の水が掛かる（水が全力なら、ほかの係数はそのままで生産性が水の比で上がる）
    stored = f.economy["productivity"]
    f.ext[nature.FLOW] = {"release": 1000, "avail": 1000}
    full = productivity.productivity(
        island, game.defs, game.config, fac.recipe_of(game.defs, f), f.x, f.y
    )
    assert stored == pytest.approx(full * release / 1000, abs=2)
    for _ in range(4):  # 5 月の雪解けで湖にたまる
        game.engine.run_turn(world)
    assert f.ext[nature.FLOW]["avail"] > f.ext[nature.FLOW]["release"]


@pytest.mark.parametrize("climate", ["cold", "temperate", "tropical"])
@pytest.mark.parametrize("month", [1, 4, 9])
def test_a_dam_running_before_the_switch_starts_with_the_water_it_would_have(game, climate, month):
    """途中から入にした世界: 前から動いている発電所の湖を空から始めると、流れの少ない月に島の水力が
    一度に落ちる。その年の雨で動かし続けてきたときの、その月の水から始める。"""
    island = _island(game, climate)
    spec = _spec(game)
    f = _plant(island, 12, 12)
    f.operating_rate = 1000  # 前の月も動いていた
    assert nature.lake_of(island, game.defs, spec, 12, 12) is None  # 次の月に決まるまで出さない
    mean = nature.water_ratio(island, game.defs, spec, 12, 12)
    start = nature.normal_lake(game.defs, island, mean, spec["storage"], month)
    nature.start_flow(island, game.defs, f, month)
    inflow = mean * nature.flow_of(game.defs, island, month)
    assert f.ext[nature.FLOW]["avail"] == round((start + inflow) * 1000)
    nature.end_flow(game.defs, f, 1000)
    after = nature.normal_lake(game.defs, island, mean, spec["storage"], month % 12 + 1)
    assert f.ext[nature.LAKE] == pytest.approx(after * 1000, abs=2)
    assert nature.lake_of(island, game.defs, spec, 12, 12) == f.ext[nature.LAKE] / 1000


def test_a_new_dam_starts_empty_and_the_plan_counts_the_yearly_outlook(game):
    island = _island(game, "tropical")
    spec = _spec(game)
    f = _plant(island, 12, 12)
    # 建てたばかりの湖は空（試験湛水で一番下まで下げてから動かす）で、流れ込む水でたまる
    assert nature.lake_of(island, game.defs, spec, 12, 12) == 0
    nature.start_flow(island, game.defs, f, 8)  # 雨季の 8 月
    assert f.ext[nature.FLOW]["avail"] > round(spec["storage"] * 1000)
    month = nature.water_factor(island, game.defs, spec, 12, 12)
    outlook = nature.water_outlook(island, game.defs, spec, 12, 12)
    assert outlook < month == 1.0  # 雨季の月は全力、年の平均は乾季の分だけ下がる
    # 計画は月の水でなく年の平均の見込みで発電所の作る量を数える（月ごとに計画が揺れない）
    supply, _ = autoplan._flows(island, game.defs, game.config)
    power = game.config.get("power.good")
    assert supply[power] == round(fac.recipe_of(game.defs, f)["outputs"][power] * outlook)


@pytest.mark.parametrize("climate", ["cold", "temperate", "tropical"])
def test_the_months_ahead_are_what_the_plant_then_gets(game, climate):
    """画面の「この先 1 年の水」（W-404）は、今の湖の水から全力で動かし続けたときに、その後の月に
    本当に使う水と同じ。雨の多さは年末まで今の年のぶれ、年が明けた後は平年。"""
    island = _island(game, climate)
    island.ext[nature.RAIN] = {"factor": 800, "turn": 24}
    f = _plant(island, 12, 12)
    turn = 24 + 5  # 3 年目の 5 月まで動かした後
    for month in range(1, 6):
        nature.start_flow(island, game.defs, f, month)
        nature.end_flow(game.defs, f, 1000)
    seen = nature.months_ahead(island, game.defs, 12, 12, turn)
    real = []
    for coming in range(turn + 1, turn + 13):
        nature.start_flow(island, game.defs, f, (coming - 1) % 12 + 1)
        real.append(f.ext[nature.FLOW]["release"] / 1000)
        nature.end_flow(game.defs, f, 1000)
        if coming % 12 == 0:
            island.ext[nature.RAIN] = {"factor": 1000, "turn": coming}
    assert seen == pytest.approx(real, abs=0.003)
    assert min(seen) < 1.0


def test_there_is_nothing_ahead_without_a_plant_or_the_seasons(game):
    island = _island(game)
    assert nature.months_ahead(island, game.defs, 12, 12, 5) == []  # 発電所がない
    off = _game(False)
    island = _island(off)
    _plant(island, 12, 12)
    assert nature.months_ahead(island, off.defs, 12, 12, 5) == []  # 季節を見ない

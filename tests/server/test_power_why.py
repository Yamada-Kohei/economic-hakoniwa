"""電力が足りないときの注意に添える、いちばん大きいわけと打てる手（UI-137、台帳 W-484）。

前は「電力が足りていません（不足率 25.0%）」だけで、燃料が無いのか、設備が傷んだのか、電線が
つながっていないのか、発電所が足りないのかが分からず、「次にすること」もどの国にも同じ文だった。
"""

from __future__ import annotations

import pytest
from django.core.cache import cache
from django.utils.translation import override

from hakoniwa_core import facilities as fac
from hakoniwa_core import nature
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import SEIZED, equipment
from hakoniwa_core.military import forces
from hakoniwa_core.state import Facility
from hakoniwa_core.trade import KEY, traders
from server.accounts import keys
from server.economy.models import MarketRecord
from server.game import get_game
from server.web import api, display, overview, power_why
from server.world import models as m
from server.world.repository import load_island
from tests.server.test_ai_players import _players, _set_turn
from tests.server.test_home_todo import _mcp, _summary
from tests.server.test_reports import _stats

pytestmark = pytest.mark.django_db

TURN = 100
ARRIVED = "足りなかった分は届いているので、この理由の止まりは次の更新で解けます"
POWER = "electricity"
X = 20  # 送電網ごとに行を分け、この列から右へ並べる


@pytest.fixture
def land(world):
    """何も建っていない平地の国（建国から 1 年より後）。"""
    cache.clear()
    _, (own, _, _) = _players(world)
    _set_turn(world, TURN)
    own.world = world
    own.facilities.all().delete()
    own.stats.all().delete()
    m.Stock.objects.filter(island=own).delete()
    MarketRecord.objects.filter(island=own).delete()
    own.tiles.update(terrain="plain", infra={}, population=0, zone="", ext={})
    own.ext = {**own.ext, nature.CLIMATE: "temperate"}
    own.save()
    yield own
    cache.clear()


def _full() -> int:
    """火力発電所 1 つの、全力の電気（1000 分の 1 単位）。場面の電気の量は、この何倍かで書く。"""
    recipes = get_game().defs.facilities["thermal_power_plant"]["recipes"]
    return recipes["default"]["outputs"][POWER]


def _place(island, kind, x, y, **fields) -> m.Facility:
    number = 1 + max(island.facilities.values_list("number", flat=True), default=0)
    fields = {"built": True, "operating_rate": 1000, **fields}
    return m.Facility.objects.create(island=island, number=number, kind=kind, x=x, y=y, **fields)


def _plant(island, x, y, offered, sold, status="", **fields) -> m.Facility:
    """前のターンに、全力の offered 倍を売りに出し、sold 倍が売れた火力発電所。"""
    sales = {POWER: [round(_full() * offered), round(_full() * sold), 0]}
    economy = {"sales": sales, **fields.pop("economy", {})}
    kind = fields.pop("kind", "thermal_power_plant")
    return _place(island, kind, x, y, status=status, economy=economy, **fields)


def _loaded(island, plant) -> Facility:
    return next(f for f in load_island(island).facilities if f.id == plant.number)


def _town(island, x, y, need) -> m.Facility:
    """要る電気が、火力発電所の全力の need 倍の町。"""
    each = get_game().config.get("power.household_use")
    people = round(_full() / 1000 * need / each)
    island.tiles.filter(x=x, y=y).update(population=people)
    return _place(island, "housing", x, y, ext={"level": "village"})


def _short(island, missing, demand=2.0) -> dict[str, float]:
    """足りない電気が、火力発電所の全力の missing 倍だったターンの統計。"""
    stats = {"power.short_supply": missing / demand, "power.demand": demand * _full() / 1000}
    island.stats.all().delete()
    _stats(island, TURN, stats)
    return stats


def _look(island, missing) -> power_why.Why | None:
    return power_why.look(island, _short(island, missing))


def _marks(why: power_why.Why | None) -> tuple[str, str] | None:
    """わけの印と、行き先（島の画面から先）。"""
    return why and (why.mark, why.remedy.url.split("/", 3)[3])


def test_a_country_without_a_running_plant(land):
    town = _town(land, X, 10, 1)
    why = _look(land, 1)
    assert _marks(why) == ("A2", "#island-map")
    assert why.cause == "動かせる発電所がありません"
    assert why.remedy.action.startswith(
        "「施設の建設」で発電所を建て、「インフラの工事」の送電線で"
    )
    # 閉鎖の途中の発電所と、電気を出さない工事中の施設は、発電所に数えない
    _plant(land, X + 1, 10, 0, 0, "target", economy={"closing": 1})
    _place(land, "refinery", X + 3, 10, built=False)
    assert _marks(_look(land, 1)) == ("A2", "#island-map")
    # 工事中の発電所が 2 つあれば、工事の進んだほう
    _place(land, "thermal_power_plant", X + 1, 12, built=False, progress=1000, name="東")
    west = _place(land, "thermal_power_plant", X + 2, 12, built=False, progress=3000, name="西")
    why = _look(land, 1)
    assert _marks(why) == ("A1", f"facilities/{west.number}/")
    assert why.cause == "発電所はまだ工事中です（西: 建設中）"
    assert why.remedy.action == "工事に要る資材と人手がそろえば進みます。"
    assert town.number != west.number


def test_places_off_the_grid_come_first(land):
    """足りない分の半分より多くが、発電所のある送電網の外の分なら、電線（表の B）。"""
    _plant(land, X, 10, 1, 1)
    _town(land, X + 1, 10, 1.4)
    _town(land, X, 14, 0.4)
    why = _look(land, 0.8)
    assert _marks(why) == ("B", "#island-map")
    assert why.cause == "1 か所の町が、発電所のある送電網につながっていません"
    assert why.remedy.action == (
        "「インフラの工事」の送電線でつなぎます（要る電気の一番多いマス 20,14）"
    )
    assert _marks(_look(land, 0.9)) == ("D", "#island-map")  # 半分に届かない
    mill = _place(land, "refinery", X, 18)
    assert _look(land, 0.8).cause.startswith("1 か所の町と 1 か所の施設が、発電所のある")
    # 休止中・災害で止まっている間・閉鎖の途中の施設は、電気が要らない
    # 建ったばかりの施設も、前のターンに電気を使っていない
    for ext, economy, status in (
        ({"paused": TURN}, {}, "paused"),
        ({"halted_until": TURN}, {}, "halted"),
        ({}, {"closing": 1}, "target"),
        ({}, {}, "starting"),
    ):
        m.Facility.objects.filter(pk=mill.pk).update(ext=ext, economy=economy, status=status)
        assert _look(land, 0.8).cause.startswith("1 か所の町が、"), status


def test_places_across_the_sea_need_their_own_plant(land):
    """送電線は海のマスに引けないので、別の陸地の町と送電網には、つなぐ手でなく発電所を勧める。"""
    _plant(land, X, 10, 1, 1)
    _town(land, X + 1, 10, 1.4)
    _town(land, X, 14, 0.4)
    strait = land.tiles.filter(y=12)
    strait.update(terrain="shallows")
    why = _look(land, 0.8)
    assert _marks(why) == ("B", "#island-map")
    assert why.cause == "1 か所の町が、発電所のある送電網につながっていません"
    assert why.remedy.action == (
        "海を挟んで送電線が届かないので、「施設の建設」で 20,14 のある陸地に発電所を建てます"
    )
    # 余っている送電網（20,14）と、足りない送電網（20,10）が別の陸地にある
    _plant(land, X + 1, 14, 1, 0.4)
    why = _look(land, 0.4)
    assert _marks(why) == ("B2", "#island-map")
    assert why.remedy.action == (
        "海を挟んで送電線が届かないので、「施設の建設」で 20,10 のある陸地に発電所を足します"
    )
    # 遠回りでも陸でつながっていれば、送電線
    strait.filter(x=1).update(terrain="mountain")
    assert _look(land, 0.4).remedy.action == (
        "「インフラの工事」の送電線で 2 つをつなぎます（余っている送電網の発電所 21,14）"
    )
    land.facilities.filter(x=X + 1, y=14).delete()
    assert _look(land, 0.8).remedy.action.startswith("「インフラの工事」の送電線でつなぎます")


def test_the_build_check_tells_when_no_line_can_reach(land):
    """建てる命令の確かめも、送電線を引けるマスと、海で離れたマスを言い分ける。"""

    def note(x, y) -> str:
        return " ".join(api._build_notes(load_island(land), "refinery", x, y, free=10**9))

    assert note(X, 14).startswith("このマスには、発電所のある送電網から送電線を引けません")
    _plant(land, X, 10, 1, 1)
    assert note(X + 1, 10) == ""  # 発電所の隣
    assert note(X, 14).startswith("このマスは発電所のある送電網につながっていないので")
    land.tiles.filter(y=12).update(terrain="sea")
    assert note(X, 14).endswith("同じ陸地に発電所を建てるまで、電力が届かず止まります")


def test_idle_plants_on_a_grid_with_enough_do_not_hide_the_unlinked_town(land):
    """足りている送電網に、休止と災害の発電所があっても、わけは別の所の電線。"""
    _plant(land, X, 10, 1, 0.8)
    _plant(land, X + 1, 10, 0, 0, "paused", ext={"paused": TURN})
    _plant(land, X + 2, 10, 0, 0, "halted", ext={"halted_until": TURN})
    _town(land, X + 3, 10, 0.8)
    _town(land, X, 14, 0.3)
    assert _marks(_look(land, 0.3))[0] == "B"


def test_the_plant_that_lost_the_most_is_named(land):
    """閉鎖中と、売れ行きに合わせて動く発電所（target）を飛ばして、人手の足りない発電所を選ぶ。"""
    _plant(land, X, 10, 0, 0, "target", economy={"closing": 1}, name="閉")
    _plant(land, X + 1, 10, 0.6, 0.6, "target", name="余")
    weak = _plant(land, X + 2, 10, 0.4, 0.4, "workers", name="東")
    young = _plant(land, X + 2, 11, 0, 0, "starting", name="新")
    _town(land, X + 1, 11, 1.5)
    why = _look(land, 0.5)
    assert _marks(why) == ("C", f"facilities/{weak.number}/")
    assert why.cause == "東（22,10）は、全力の 40% しか電気を出していません（労働者不足）"
    assert why.remedy.link == "施設のページへ"
    # 建ったばかりの発電所は、ほかに無いときだけ
    weak.delete()
    why = _look(land, 0.5)
    assert _marks(why) == ("C", f"facilities/{young.number}/")
    assert why.cause == "新（22,11）は、まだ動き出していません"
    assert why.remedy.action == "次の更新で動き出します。"
    # どれも売れ行きに合わせて動いているだけなら、わけを出さない
    young.delete()
    assert _look(land, 0.5) is None


def test_a_price_too_high_for_everyone(land):
    """要る量に足りず、しかも料金が高くて 1 つも売れなかった発電所は、全部を作り損ねとみる。"""
    plant = _plant(land, X, 10, 0.8, 0, "power_price", name="東")
    _town(land, X + 1, 10, 1)
    why = _look(land, 0.2)
    assert _marks(why) == ("C", f"facilities/{plant.number}/")
    assert why.cause.startswith("東（20,10）は、全力の 0% しか電気を出していません（")


def test_plants_on_a_grid_with_enough_are_not_blamed(land):
    """余っている送電網の発電所は、稼働率が低くても、料金が高くて売れなくても、わけにしない。"""
    _plant(land, X, 10, 0.8, 0.4, operating_rate=400)
    _plant(land, X + 1, 10, 0.8, 0, "power_price", operating_rate=0)
    _town(land, X + 2, 10, 0.7)
    assert _look(land, 0.1) is None
    # 電気を使う物の無い送電網も同じ
    m.Tile.objects.filter(island=land).update(population=0)
    assert _look(land, 0.1) is None


def test_a_few_unsold_units_do_not_hide_the_shortage(land):
    """足りずに料金が上がり、少し売れ残った月。計算の側でわけが消えるので、かっこを省く。工場だけの
    送電網（町が無い）でも同じ。"""
    low = _plant(land, X, 10, 0.5, 0.45, operating_rate=450, name="東")
    _plant(land, X + 1, 10, 0.9, 0.8, operating_rate=800)
    _town(land, X + 2, 10, 1.6)
    why = _look(land, 0.2)
    assert _marks(why) == ("C", f"facilities/{low.number}/")
    assert why.cause == "東（20,10）は、全力の 50% しか電気を出していません"
    assert why.remedy.action == "施設のページで、働き手・技術者・設備を確かめます"
    land.facilities.filter(kind="housing").delete()
    land.tiles.update(population=0)
    _place(land, "nuclear_facility", X + 2, 10)  # 発電所 1 つの全力より多く使う
    assert _marks(_look(land, 0.2)) == ("C", f"facilities/{low.number}/")


def test_two_grids_and_too_few_plants(land):
    _plant(land, X, 10, 1, 1)
    _town(land, X + 1, 10, 2.5)
    why = _look(land, 1.5)
    assert _marks(why) == ("D", "#island-map")
    assert why.cause == "発電所はどれも目いっぱい動いていますが、要る量に足りません"
    assert why.remedy.action == (
        "「施設の建設」で発電所を増やします（今の不足は、火力発電所 あと 2 つ分）"
    )
    # 水力しか無ければ、いくつ要るかは書かない（出せる量が川の水で変わる）
    land.facilities.filter(kind="thermal_power_plant").update(kind="hydro_power_plant")
    hydro = get_game().defs.facilities["hydro_power_plant"]["recipes"]["default"]["outputs"][POWER]
    sales = {"sales": {POWER: [hydro, hydro, 0]}}
    land.facilities.filter(kind="hydro_power_plant").update(economy=sales)
    why = _look(land, 1.5)
    assert (why.mark, why.remedy.action) == ("D", "「施設の建設」で発電所を増やします")
    # 別の送電網で余っていれば、2 つをつなぐ
    _plant(land, X, 14, 1, 0.2)
    _town(land, X + 1, 14, 0.2)
    why = _look(land, 1.5)
    assert _marks(why) == ("B2", "#island-map")
    assert why.cause == "電気の余っている送電網と、足りない送電網が分かれています"
    assert why.remedy.action.endswith("（余っている送電網の発電所 20,14）")


def test_hydro_plants_are_full_when_they_use_all_the_water(land):
    """水力の全力は、その月の水で決まる量（生産性に入っている）。水の少ない月に目いっぱい動く
    発電所を、作り損ねとみない。"""
    out = get_game().defs.facilities["hydro_power_plant"]["recipes"]["default"]["outputs"][POWER]
    sales = {POWER: [out * 2 // 5, out * 2 // 5, 0]}
    economy = {"sales": sales, "productivity": 400}
    _place(land, "hydro_power_plant", X, 10, economy=economy)
    _town(land, X + 1, 10, 1.5)
    assert _marks(_look(land, 1)) == ("D", "#island-map")


# --- 打てる手（燃料と、設備を直す資材が手に入らないとき） ---------------------------------


def _market(island, good, demand, supply) -> None:
    """前のターンの島の市場。demand を買いたくて、supply しか売りに出なかった。"""
    unmet, volume = max(0, demand - supply), min(demand, supply)
    MarketRecord.objects.update_or_create(
        island=island,
        turn=TURN,
        good=good,
        defaults={
            "price": 100,
            "demand": demand,
            "supply": supply,
            "volume": volume,
            "unmet": unmet,
        },
    )


def _warehouse(island, good, quantity) -> None:
    m.Stock.objects.filter(island=island, facility=None, good=good).delete()
    m.Stock.objects.create(island=island, good=good, made_turn=TURN, quantity=quantity)


def _bloc(island, member: bool) -> None:
    """世界に貿易圏を 1 つ置く。island は、貿易の始まった国。"""
    other = m.Island.objects.exclude(pk=island.pk).order_by("id").first()
    members = [other.id, *([island.id] if member else [])]
    bloc = {"id": 1, "name": "南の海", "rep": other.id, "members": members, "currency": other.id}
    bloc |= {"open": False, "applicants": []}
    island.world.ext = {**island.world.ext, KEY: {"blocs": [bloc]}}
    island.world.save(update_fields=["ext"])
    island.ext = {**island.ext, KEY: {"since": 3}}
    island.save(update_fields=["ext"])


def _trader(island, column, good, **item) -> m.Facility:
    economy = {"trade": {"goods": {good: item}}}
    return _place(island, "trading", column, -50, owner="private", economy=economy)


@pytest.fixture
def cold(land):
    """石炭が切れて止まった発電所と、1 つの町だけの国。"""
    _plant(land, X, 10, 0, 0, "input:coal", name="東")
    _town(land, X + 1, 10, 1)
    return land


def test_fuel_left_in_the_state_warehouse_can_be_sold(cold):
    why = _look(cold, 1)
    assert _marks(why) == ("C", "facilities/1/")  # 倉庫にも無く、市場の記録も無い
    assert why.remedy.action == "施設のページで、燃料の在庫と仕入れを確かめます"  # 輸入は勧めない
    assert why.cause == "東（20,10）は、全力の 0% しか電気を出していません（原料不足（石炭））"
    _bloc(cold, member=False)
    _warehouse(cold, "coal", 40_000)
    _market(cold, "coal", 5_000_000, 0)
    why = _look(cold, 1)
    assert _marks(why) == ("C", "market/coal/")
    assert why.remedy.action.startswith("国の倉庫に石炭が ")
    assert why.remedy.action.endswith("「国の倉庫のこのターンの売り買い」で売り出せます")
    # 軍の備蓄に取っておく分を除いて残らなければ、輸入の手へ進む
    army = {"volunteers": 0, "conscripts": 0, "reserve": {"coal": 40_000}}
    cold.ext = {**cold.ext, forces.KEY: army}
    cold.save(update_fields=["ext"])
    assert _marks(_look(cold, 1)) == ("C", "trade/blocs/#other-blocs")


def test_fuel_on_the_market_or_already_delivered(cold):
    """止まった後の市場で燃料が足りていた月。国の倉庫の余りを、さらに売り出す手は出さない。"""
    _bloc(cold, member=False)
    _warehouse(cold, "coal", 40_000)
    _market(cold, "coal", 5_000_000, 5_000_000)
    plant = cold.facilities.get(kind="thermal_power_plant")
    for why, hint in (("funds", "funds"), ("price", "input_price")):  # 買えなかったわけの手
        plant.economy = {**plant.economy, "short": {"coal": why}}
        plant.save(update_fields=["economy"])
        found = _look(cold, 1)
        assert _marks(found) == ("C", f"facilities/{plant.number}/")
        assert found.remedy.action == display.STATUS_HINTS[hint]
    # もう届いていれば、待つだけ（ほかの買い手の分が足りない月でも）
    plant.economy = {**plant.economy, "short": {}}
    plant.save(update_fields=["economy"])
    m.Stock.objects.create(island=cold, facility=plant, good="coal", made_turn=TURN, quantity=9)
    _market(cold, "coal", 5_000_000, 4_000_000)
    found = _look(cold, 1)
    assert _marks(found) == ("C", f"facilities/{plant.number}/")
    assert found.remedy.action == ARRIVED
    # 言い値で買い足した月（FM-103）は、わけが残っていても、目標の分がそろっていれば届いている
    _market(cold, "coal", 5_000_000, 5_000_000)
    plant.economy = {**plant.economy, "short": {"coal": "price"}}
    plant.save(update_fields=["economy"])
    assert _look(cold, 1).remedy.action == display.STATUS_HINTS["input_price"]
    burned = fac.recipe_of(get_game().defs, _loaded(cold, plant))["inputs"]["coal"]
    m.Stock.objects.filter(facility=plant).update(quantity=burned)
    assert _look(cold, 1).remedy.action == ARRIVED


def test_halted_plants_are_told_only_to_wait(land):
    """発電所は電気を買わず、水力には原料も無い。工場向けの「原料と電力の供給を確かめてください」は
    出さない（施設のページも同じ文）。"""
    plant = _plant(land, X, 10, 0, 0, "halted", ext={"halted_until": TURN + 2})
    _town(land, X + 1, 10, 1)
    assert _look(land, 1).remedy.action == "停止期間が終わるのを待ってください。"
    hints = {
        kind: str(display.status_hint(Facility(1, kind, X, 10, built=True, status="halted")))
        for kind in ("hydro_power_plant", "refinery")
    }
    assert "電力" not in hints["hydro_power_plant"] and "電力" in hints["refinery"], plant


def test_fuel_outside_every_bloc(cold):
    _market(cold, "coal", 5_000_000, 1_000_000)  # 少しは売りがある品不足
    _bloc(cold, member=False)
    why = _look(cold, 1)
    assert _marks(why) == ("C", "trade/blocs/#other-blocs")
    assert why.remedy.action == (
        "どの貿易圏にも入っていないので、市場では輸入できません。貿易圏に入るか、"
        "「二国間契約の申し込み」で石炭を輸入します"
    )
    # 世界に貿易圏が無ければ、契約だけ（UI-135 の「今月すべきこと」と同じ文と行き先）
    cold.world.ext = {**cold.world.ext, KEY: {"blocs": []}}
    cold.world.save(update_fields=["ext"])
    why = _look(cold, 1)
    assert _marks(why) == ("C", "trade/contracts/#contracts")
    assert why.remedy.action.endswith("足りない石炭の輸入は二国間の契約だけです")


def test_the_trader_with_the_largest_order_tells_why_imports_fall_short(cold):
    _market(cold, "coal", 5_000_000, 0)
    _bloc(cold, member=True)
    assert _marks(_look(cold, 1)) == ("C", "facilities/1/")  # 商社が 1 つも無い
    _trader(cold, -50, "coal", dir=traders.EXPORT, x=9_000_000, why="buyers")
    assert _marks(_look(cold, 1)) == ("C", "facilities/1/")  # 輸出の向きのわけは拾わない
    _trader(cold, -51, "coal", dir=traders.IMPORT, m=1_000_000, why="ships")
    _trader(cold, -52, "coal", dir=traders.IMPORT, m=2_000_000, why="money")
    why = _look(cold, 1)
    assert _marks(why) == ("C", "trade/")
    assert why.remedy.action == (
        "石炭の輸入が足りません（払う決済通貨が足りない（為替で買えた外貨が足りない））"
    )


def test_a_planned_trader_resting_on_a_high_price_is_read_too(cold):
    """圏の値段が輸入価格の上限を超えて見送った商社は、向きが空のまま、わけだけを残す。"""
    _market(cold, "coal", 5_000_000, 0)
    _bloc(cold, member=True)
    _trader(cold, -50, "coal", why=traders.WHY_PRICE)
    assert _marks(_look(cold, 1)) == ("C", "facilities/1/")  # 市場経済では休んでいるだけ
    cold.ext = {**cold.ext, "plan": {"prices": {"coal": 100}}}
    cold.save(update_fields=["ext"])
    why = _look(cold, 1)
    assert _marks(why) == ("C", "trade/")
    assert "計画経済の輸入価格の上限を超えた" in why.remedy.action


def _worn(island, owner, **left) -> m.Facility:
    """設備の残りが left（資材 → 新品に対する割合）の発電所と、1 つの町だけの国にする。"""
    island.facilities.all().delete()
    kit = equipment.kit(get_game().defs, "thermal_power_plant")
    held = {g: round(q * left.get(g, 1)) for g, q in kit.items()}
    _town(island, X + 1, 10, 1)
    low = round(1000 * min(left.values()))
    economy = {equipment.EQUIPMENT: held, equipment.CONDITION: low}
    return _plant(island, X, 10, 0.2, 0.2, "equipment", name="東", owner=owner, economy=economy)


def test_worn_state_plants_need_money_or_the_missing_material(land):
    _bloc(land, member=False)
    plant = _worn(land, "state", steel=0.5, machinery=0.2)
    why = _look(land, 0.8)
    assert _marks(why) == ("C", "fiscal/")  # 資材は市場にある
    assert why.remedy.action == (
        "「予算の変更」で公共事業費を増やします"
        "（国営の設備は公共事業費で直し、国の倉庫の資材を先に使います）"
    )
    # 稼働の上限を決めている機械は市場にあり、ほかの資材だけが足りない。鋼鉄を輸入しても直らない
    _market(land, "steel", 5_000_000, 0)
    _market(land, "machinery", 1_000_000, 1_000_000)
    assert _marks(_look(land, 0.8)) == ("C", "fiscal/")
    # 機械も足りなければ、機械の輸入。国の倉庫にあっても、売り出す手は出さない（国営の設備は、
    # 倉庫の資材を先に使う）
    _market(land, "machinery", 1_000_000, 100_000)
    _warehouse(land, "machinery", 1)
    why = _look(land, 0.8)
    assert _marks(why) == ("C", "trade/blocs/#other-blocs")
    assert why.remedy.action.endswith("で機械を輸入します")
    # 民営なら、国の倉庫の余りを売り出せる
    plant = _worn(land, "private", steel=0.5, machinery=0.2)
    assert _marks(_look(land, 0.8)) == ("C", "trade/blocs/#other-blocs")  # 見せる単位で 0
    works = get_game().defs.facilities["refinery"]["construction"]["materials"]["machinery"]
    _warehouse(land, "machinery", works)
    assert _marks(_look(land, 0.8)) == ("C", "market/machinery/")
    # 国の工事に取っておく分を除いて残らなければ、輸入の手
    _place(land, "refinery", X, 14, built=False, progress=0, owner="state")
    assert _marks(_look(land, 0.8)) == ("C", "trade/blocs/#other-blocs")
    land.facilities.filter(kind="refinery").delete()
    # 機械が市場にあるのに直していない民営の発電所は、お金の手と採算の手（鋼鉄は足りないまま）
    _market(land, "machinery", 1_000_000, 1_000_000)
    why = _look(land, 0.8)
    assert _marks(why) == ("C", f"facilities/{plant.number}/")
    assert why.remedy.action == (
        "民営の設備は、採算が合ってお金もある時に、持ち主が直します。お金の側は「補助金の変更」の"
        "生産補助、採算の側は電力の「値段の上限（公共料金など）の変更」で助けられます"
    )
    # 管財人のもとの発電所は、市場で足りない資材があっても、買い手が付くまで直さない
    plant.economy = {**plant.economy, SEIZED: {"turn": TURN, "run": True}}
    plant.save(update_fields=["economy"])
    _market(land, "machinery", 1_000_000, 0)
    why = _look(land, 0.8)
    assert _marks(why) == ("C", "#island-map")
    assert why.remedy.action.startswith("差し押さえ中の発電所の設備は、買い手が付くまで直りません")
    _market(land, "machinery", 1_000_000, 1_000_000)
    # 残りの割合が同じ資材が 2 つなら、足りないほう
    _worn(land, "private", steel=0.2, machinery=0.2)
    assert _look(land, 0.8).remedy.action.endswith("で鋼鉄を輸入します")
    # 止まった後の市場で直っていれば、待つだけ。設備は市場の後の決算でまた 1 か月分傷むので、
    # 満額直した月でも新品には届かない（資材が市場で足りないままでも、輸入は勧めない）
    _market(land, "machinery", 1_000_000, 0)
    month = {
        g: 1 - equipment.wear_rate(get_game().config, g) / TURNS_PER_YEAR
        for g in ("steel", "machinery")
    }
    for owner in ("state", "private"):
        plant = _worn(land, owner, **month)
        game = get_game()
        assert equipment.needs_repair(game.defs, game.config, _loaded(land, plant))
        assert _look(land, 0.8).remedy.action == ARRIVED
    # 直しきれていなければ、足りない資材の輸入
    _worn(land, "state", steel=1, machinery=month["machinery"] - 0.02)
    assert _look(land, 0.8).remedy.action.endswith("で機械を輸入します")
    # 操業目標まで動ければ、目標より上の直し残しは止まったわけではない
    plant = _worn(land, "private", steel=1, machinery=0.9)
    plant.economy = {**plant.economy, "target": 900}
    plant.save(update_fields=["economy"])
    assert _look(land, 0.8).remedy.action == ARRIVED


# --- 出す所（注意・次にすること・今月すべきこと・国の要約・MCP） ---------------------------


def _shown(data: dict) -> dict:
    """国の要約の、電力の注意と、「次にすること」「今月すべきこと」の電力の行。"""
    [alert] = [x for x in data["alerts"] if x.startswith("電力が足りていません")]
    steps = [s for s in data.get("next_steps", []) if s["key"] == "power"]
    rows = [r for r in data.get("todo", []) if r["kind"] == "power"]
    return {"alert": alert, "steps": steps, "rows": rows}


@pytest.mark.parametrize("first_year", [False, True])
def test_every_screen_shows_the_same_reason_to_the_owner_only(client, land, first_year):
    _plant(land, X, 10, 1, 1)
    _town(land, X + 1, 10, 1)
    _town(land, X, 14, 0.5)
    _short(land, 0.5)
    if first_year:
        land.ext = {**land.ext, "founded_turn": TURN - 3}
        land.save(update_fields=["ext"])
    why = (
        "1 か所の町が、発電所のある送電網につながっていません。"
        "「インフラの工事」の送電線でつなぎます（要る電気の一番多いマス 20,14）。"
    )
    url = f"/islands/{land.id}/#island-map"
    _, token = keys.issue(land.owner)
    data = _summary(token, land)
    assert _mcp(token, land)["todo"] == data["todo"]
    assert _mcp(token, land)["alerts"] == data["alerts"]
    shown = _shown(data)
    assert shown["alert"] == f"電力が足りていません（不足率 25.0%）。{why}"
    [row] = shown["rows"]
    assert (row["url"], row["link_text"]) == (url, "地図へ")
    if first_year:
        [step] = shown["steps"]
        assert step["text"] == row["text"] == f"電力が足りていません。{why}"
        assert (step["page"], step["url"], step["link_text"]) == ("map", url, "地図へ")
    else:
        assert shown["steps"] == []
        assert row["text"] == shown["alert"]
    client.force_login(land.owner)
    page = client.get(f"/islands/{land.id}/home/").content.decode()
    assert row["text"] in page and f'href="{url}"' in page
    # ほかの国の人と、入っていない人には、今までの文だけ
    other = m.Island.objects.exclude(pk=land.pk).order_by("id").first()
    _, token = keys.issue(other.owner)
    for data in (_summary(token, land), _mcp(token, land)):
        assert _shown(data)["alert"] == "電力が足りていません（不足率 25.0%）"
    client.force_login(other.owner)
    for viewer in ("ほかの国の人", "入っていない人"):
        page = client.get(f"/islands/{land.id}/home/", follow=True).content.decode()
        assert "発電所のある送電網につながっていません" not in page, viewer
        client.logout()


def test_the_old_texts_stay_when_no_reason_is_found(land):
    """わけを決められない月は、注意も「次にすること」も今までの文と行き先のまま。"""
    _plant(land, X, 10, 0.6, 0.6, "target")
    _town(land, X + 1, 10, 1)
    land.ext = {**land.ext, "founded_turn": TURN - 3}
    land.save(update_fields=["ext"])
    _short(land, 0.4)
    _, token = keys.issue(land.owner)
    shown = _shown(_summary(token, land))
    assert shown["alert"] == "電力が足りていません（不足率 20.0%）"
    [step], [row] = shown["steps"], shown["rows"]
    assert (
        step["text"]
        == row["text"]
        == ("電力が足りていません。発電所の燃料と、送電線でつながっている範囲を確かめます")
    )
    assert row["url"] == f"/islands/{land.id}/facilities/"


def test_the_reason_follows_the_note_about_the_rivers(land):
    """水力の水が少ない月（UI-127）は、その文の後ろにわけを足す。"""
    _set_turn(land.world, 29)  # 熱帯の乾季の終わり（tests/server/test_hydro_water.py と同じ場面）
    land.tiles.filter(x__range=(10, 14), y__range=(10, 14)).update(terrain="mountain")
    land.ext = {**land.ext, nature.CLIMATE: "tropical", nature.RAIN: {"factor": 1000}}
    land.save(update_fields=["ext"])
    ext = {nature.FLOW: {"release": 400, "avail": 500}, nature.LAKE: 100}
    _place(land, "hydro_power_plant", 12, 12, ext=ext, economy={"productivity": 400})
    _town(land, X, 14, 0.5)
    stats = _short(land, 0.5)
    why = power_why.look(land, stats)
    [plain] = overview.power_alerts(stats, island=land)
    [alert] = overview.power_alerts(stats, island=land, why=why)
    assert "水力発電所の水が少なく" in plain.text and (plain.url, plain.link) == ("", "")
    assert alert.text == f"{plain.text}。{why.cause}。{why.remedy.action}。"
    assert (alert.url, alert.link) == (why.remedy.url, why.remedy.link)


def test_remedies_open_the_pages_where_their_orders_are_given(client, land):
    """「施設の建設」は地図のマスの窓、「予算の変更」は財政の画面。命令のページには、命令を足す欄が
    無い（UI-74）。"""
    client.force_login(land.owner)
    assert 'id="island-map"' in client.get(f"/islands/{land.id}/").content.decode()
    assert "set_budget" in client.get(f"/islands/{land.id}/fiscal/").content.decode()
    assert "set_budget" not in client.get(f"/islands/{land.id}/orders/").content.decode()


def test_countries_with_enough_power_are_not_read(land, monkeypatch):
    monkeypatch.setattr(power_why, "load_island", None)  # 呼べば落ちる
    assert power_why.look(land, {"power.short_supply": 0.0, "power.demand": 10.0}) is None
    assert power_why.look(land, {}) is None


def test_reasons_and_remedies_are_translated(land):
    """わけ・手・リンクの文が、どれも英語になる（日本語の字が残らない）。"""

    def check(mark, missing=1):
        why = _look(land, missing)
        assert why.mark == mark
        with override("en"):
            why = power_why.look(land, {s.name: s.value for s in land.stats.all()})
            text = why.after("Power is short") + why.remedy.link
        assert text.isascii(), text

    _town(land, X, 10, 1)
    check("A2")
    _place(land, "thermal_power_plant", X + 2, 12, built=False, name="East")
    check("A1")
    _plant(land, X + 2, 10, 1, 1)
    check("B")
    strait = land.tiles.filter(x=X + 1)
    strait.update(terrain="sea")
    check("B")
    strait.update(terrain="plain")
    _place(land, "refinery", X, 11)
    check("B")
    land.facilities.filter(kind="housing").delete()
    check("B", 0.05)
    _town(land, X + 1, 10, 3)
    check("D")
    _plant(land, X + 5, 10, 1, 0, name="West")
    _town(land, X + 6, 10, 0.5)
    check("B2")
    strait = land.tiles.filter(x=X + 4)
    strait.update(terrain="sea")
    check("B2")
    strait.update(terrain="plain")
    _plant(land, X + 3, 10, 0, 0, "starting", name="North")
    check("C")
    _plant(land, X + 2, 11, 0, 0, "input:coal", name="South")
    check("C")
    _market(land, "coal", 5_000_000, 0)
    _bloc(land, member=True)
    _trader(land, -50, "coal", dir=traders.IMPORT, m=1_000_000, why="money")
    check("C")
    _bloc(land, member=False)
    check("C")
    _warehouse(land, "coal", 50_000)
    check("C")
    south = land.facilities.filter(name="South")
    south.update(status="equipment", owner="state")
    check("C")
    for owner in ("state", "private"):
        south.update(owner=owner, economy={equipment.CONDITION: 200})
        check("C")

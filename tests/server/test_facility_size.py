"""施設の大きさ（UI-125）: 建て増した施設の規模と、小さく建てた施設（FM-85）が全力の何 % の大きさ
かを、マスの欄・施設のページ・施設の一覧・地図の API・AI の地図と国の要約に同じ文で出す。要る
技術者と建設労働者も、その施設の大きさの分で出す。"""

from __future__ import annotations

import json

import pytest
from django.test import Client
from django.utils import translation

from hakoniwa_core import facilities as fac
from server.accounts import keys
from server.game import get_game
from server.web import display, reports
from server.world import models as m
from server.world.repository import facility_from_row
from tests.server.test_ai_players import _keyed, _tool
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db

FACTORY = "consumer_goods_factory"  # 見本の島にある、技術者も要る民営の工場
SMALL = (
    "全力の 12.5% の大きさ（島の買いたい量に合わせた小さな施設で、売れ行きを見て大きくなります）"
)


@pytest.fixture
def island(client, world) -> m.Island:
    return _own_island(client)


def _factory(island: m.Island, **ext) -> m.Facility:
    row = island.facilities.filter(kind=FACTORY, built=True).order_by("number").first()
    row.ext = {**row.ext, **ext}
    row.save()
    return row


def _site(island: m.Island, target: m.Facility, **ext) -> m.Facility:
    """施設 target を建て増す工事（位置は負。本当のマスは ext）。"""
    number = max(island.facilities.values_list("number", flat=True)) + 1
    return m.Facility.objects.create(
        island=island,
        number=number,
        kind=target.kind,
        recipe=target.recipe,
        x=-number,
        y=-number,
        owner=target.owner,
        accounting=target.accounting,
        built=False,
        ext={fac.SITE: [target.x, target.y], fac.EXPANDS: target.number, **ext},
    )


def _tile(client, island: m.Island, f: m.Facility) -> dict:
    return client.get(f"/api/islands/{island.id}/tiles/{f.x},{f.y}").json()["facility"]


def _listed(island: m.Island, f: m.Facility) -> dict:
    return next(r for r in reports.facility_rows(island, "")["rows"] if r["number"] == f.number)


def test_small_facility_shows_its_share_on_every_screen(client, island):
    f = _factory(island, part=125)
    spec = get_game().defs.facilities[FACTORY]
    shown = _tile(client, island, f)
    assert shown["share"] == 12.5 and shown["size_text"] == SMALL
    # 要る人数も大きさの分（人は切り上げ）。技術者は全力の 1 つ分のままだった
    assert shown["workers_needed"] == -(-spec["workers"] * 125 // 1000)
    assert shown["engineers_needed"] == -(-spec["staff"]["engineer"] * 125 // 1000)
    page = client.get(f"/islands/{island.id}/facilities/{f.number}/").content.decode()
    assert SMALL in page
    listed = _listed(island, f)
    assert listed["share"] == 12.5 and listed["size_label"] == "全力の 12.5% の大きさ"
    assert listed["engineers_needed"] == shown["engineers_needed"]
    table = client.get(f"/islands/{island.id}/facilities/").content.decode()
    assert "全力の 12.5% の大きさ" in table
    # ほかの国の人にも見せる（規模・働き手・稼働率と同じ。ネオンの見直し #9824）
    guest = Client()
    assert _tile(guest, island, f)["size_text"] == SMALL
    assert SMALL in guest.get(f"/islands/{island.id}/facilities/{f.number}/").content.decode()
    drawn = client.get(f"/api/islands/{island.id}/map").json()["facilities"]
    assert [(r["number"], r["share"]) for r in drawn if "share" in r] == [(f.number, 12.5)]


def test_ordinary_facility_shows_only_a_scale_above_one(client, island):
    """ふつうの大きさの施設には何も足さない。建て増した施設は前と同じ「規模」。"""
    f = _factory(island)
    shown, listed = _tile(client, island, f), _listed(island, f)
    assert shown["size_text"] == "" and "share" not in shown
    assert display.size_share(m.Facility(kind=FACTORY, ext=None)) is None
    assert not {"share", "size_label"} & set(listed)
    f = _factory(island, size=3)
    assert _tile(client, island, f)["size_text"] == "3"
    assert _listed(island, f)["size_label"] == "規模 3"
    assert "規模 3" in client.get(f"/islands/{island.id}/facilities/").content.decode()
    _site(island, f)
    assert _tile(client, island, f)["size_text"] == "3（建て増しの工事 1 件）"


@pytest.mark.parametrize("part", [300, 1000])
def test_grade_part_is_not_a_small_facility(client, island, part):
    """段階工事の割合は機械の分。施設の規模は変わらない（FM-104）。"""
    farm = island.facilities.filter(kind="farm", built=True).order_by("number").first()
    site = _site(island, farm, grade_to=1, part=part)
    assert not {"share", "size_label"} & _listed(island, site).keys()
    drawn = client.get(f"/api/islands/{island.id}/map").json()["facilities"]
    # 工事自体はマスを持たず、地図に出るのは元の農場だけ。
    assert all(r["number"] != site.number for r in drawn)
    assert "share" not in next(r for r in drawn if r["number"] == farm.number)
    assert display.size_share(site) is None
    site.delete()
    farm.ext.update(grade=1, machines_by_use=True)
    farm.recipe = fac.regrade(get_game().defs, farm.kind, farm.recipe, 1)
    farm.economy[fac.MACHINES] = 400
    farm.save()
    shown = _tile(client, island, farm)
    assert shown["machines"] == 0.4 and shown["machines_by_use"]
    assert "share" not in shown


def test_growing_a_small_facility_shows_the_added_share(client, island):
    """小さく建てた施設の建て増し: 元の施設は今の大きさと工事の数、工事の行は足す分。"""
    f = _factory(island, part=375)
    site = _site(island, f, part=125, part_from=375)
    assert _tile(client, island, f)["size_text"] == "全力の 37.5% の大きさ（建て増しの工事 1 件）"
    row = _listed(island, site)
    assert row["size_label"] == "全力の 12.5% 分" and row["share"] == 12.5
    page = client.get(f"/islands/{island.id}/facilities/{site.number}/").content.decode()
    assert "全力の 12.5% 分（小さく建てた施設の建て増しの工事）" in page
    labor = get_game().defs.facilities[FACTORY]["construction"]["labor"]
    assert row["workers_needed"] == -(-labor * 125 // 1000)
    works = client.get(f"/api/islands/{island.id}/summary").json()["facilities"]["construction"]
    assert [w["size_label"] for w in works if "size_label" in w] == ["全力の 12.5% 分"]


def test_nationalized_small_facility_does_not_promise_to_grow(client, island):
    """国有化した小さな施設は大きくならない。建て増しの欄にも「済むと規模 2」とは書かない。"""
    f = _factory(island, part=250)
    f.owner = "state"
    f.save()
    shown = _tile(client, island, f)
    assert shown["size_text"] == "全力の 25% の大きさ（小さく建てた施設）"
    f.ext["part"] = 1250  # 全力の 1 つ分に届いていれば「小さく建てた」と添えない（同 #9824）
    f.save()
    assert _tile(client, island, f)["size_text"] == "全力の 125% の大きさ"
    f.ext["part"] = 250
    f.save()
    shown = _tile(client, island, f)
    assert shown["expand"]["label"] == "建て増し"
    assert "小さく建てた施設" in shown["expand"]["problem"]


def test_small_farm_does_not_offer_the_next_stage(client, island):
    """小さく建てた農場（組の参入の綿の農場など）は、命令では段階も上げられない。前は「機械化への
    工事」が、できる工事のように出ていた（ネオンの見直し #9867）。"""
    f = island.facilities.filter(kind="farm", built=True).order_by("number").first()
    f.owner = "state"
    f.save()
    shown = _tile(client, island, f)
    assert shown["grade_next"]["name"] in shown["expand"]["label"]
    assert not shown["expand"]["problem"]
    f.ext = {**f.ext, "part": 250}
    f.save()
    shown = _tile(client, island, f)
    assert "grade_next" not in shown and shown["grade_name"] == "手作業"
    assert shown["expand"]["label"] == "建て増し"
    assert "小さく建てた施設" in shown["expand"]["problem"]
    page = client.get(f"/islands/{island.id}/facilities/{f.number}/").content.decode()
    assert "機械化への工事" not in page and shown["expand"]["problem"] in page


def test_site_crew_is_the_number_it_wants_to_hire(client, island):
    """工事中の「建設労働者 a / b 人」の b は、雇用の段で雇いたい人数と同じ。前は施設の定義の人数
    だけで、造成・高くつく建て増し・クレーン・建て増した施設の直しで a が b を超えた。"""
    defs = get_game().defs
    f = _factory(island)
    labor = defs.facilities[FACTORY]["construction"]["labor"]
    f.built = False
    cases = [
        ({"part": 125}, -(-labor * 125 // 1000)),
        ({"size": 3, "repair": True}, labor * 3),
        ({"site_work": {"labor": 200, "materials": {}}}, labor + 200),
        ({"labor_factor": 1.5}, round(labor * 1.5)),
    ]
    for ext, crew in cases:
        f.ext = {"serial": 1, **ext}
        f.save()
        assert _tile(client, island, f)["workers_needed"] == crew
        assert _listed(island, f)["workers_needed"] == crew
        core = facility_from_row(f)  # 資材がそろっていれば、雇用の段もこの人数を雇いたい
        core.stock = {g: [[0, q]] for g, q in fac.materials_of(defs, core).items()}
        assert display.crew_needed(defs, core) == fac.labor_demand(defs, core, 1) == crew
    port = island.facilities.filter(kind="port").first()
    crane = _site(island, port, crane=True)
    assert _listed(island, crane)["workers_needed"] == defs.facilities["port"]["crane"]["labor"]


def test_ai_map_lists_the_size(client, island):
    f = _factory(island, part=125)
    big = island.facilities.filter(kind="textile_mill").first()
    big.ext = {**big.ext, "size": 2}
    big.save()
    _, token = keys.issue(island.owner)
    text, error = _tool(_keyed(token), "map", island=island.id)
    assert not error, text
    lines = {line.split("#")[1].split()[0]: line for line in text.splitlines() if " #" in line}
    assert "） 全力の 12.5% の大きさ" in lines[str(f.number)]
    assert "） 規模 2" in lines[str(big.number)]
    others = [v for k, v in lines.items() if k not in (str(f.number), str(big.number))]
    assert others and not any("規模" in v or "の大きさ" in v for v in others)


def test_size_texts_have_english(island):
    f = facility_from_row(_factory(island, part=125))
    state = display.island_for_naming(island)
    with translation.override("en"):
        assert display.size_label(f) == "12.5% of full size"
        assert display.size_text(state, f).startswith("12.5% of full size (")
        f.ext = {"size": 3}
        assert display.size_label(f) == "Scale 3" and display.size_text(state, f) == "3"


def test_manual_explains_small_facilities(client, monkeypatch, world):
    page = client.get("/help/").content.decode()
    texts = ("ふつうの大きさ（全力の1つ分）の12.5%きざみ", "「全力の 25% の大きさ」のように出ます")
    assert all(text in page for text in texts)
    monkeypatch.setitem(get_game().config.raw["firms"]["small_entry"], "enabled", False)
    page = client.get("/help/").content.decode()
    assert not any(text in page for text in texts)


def test_log_and_screens_use_the_same_percent():
    assert [fac.percent(p) for p in (125, 250, 375, 1000, 1500)] == [12.5, 25, 37.5, 100, 150]
    assert json.dumps(fac.percent(250)) == "25"  # 「25.0%」と出さない

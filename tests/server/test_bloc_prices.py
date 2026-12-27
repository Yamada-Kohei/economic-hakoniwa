"""加盟していない貿易圏の値段（UI-126、台帳の受け口 W-396。公開世界の掲示板 t/25 #185）。

貿易圏のタブで、ほかの圏も加盟している圏と同じ品目の表を開け（?bloc=）、1 つの資源の値段と売り買いを
全部の圏で並べて比べられる（?good=）。どちらも自国通貨に直した値段と、島の値段との差が付く。
画面・JSON API・MCP の report（page=trade）は同じ中身で、島の持ち主だけ。
"""

from __future__ import annotations

import json
import re

import pytest
from django.core.cache import cache
from django.test import Client

from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.units import BASIS
from server.accounts import keys
from server.web import display
from server.web import trade as trade_views
from server.world import models as m
from tests.server.test_ai_players import _tool
from tests.server.test_trade import _trading_world

pytestmark = pytest.mark.django_db

HERE, FAR, EMPTY = 1, 2, 3  # 貿易圏の番号: 自国の入っている圏、入っていない圏、値段のない圏


@pytest.fixture
def three_blocs(client, world):
    """自国の入っている「北の圏」と、入っていない「南の圏」（石炭と鋼鉄に値段がある）・「西の圏」
    （できたばかりで値段がない）。"""
    own, second, third = _trading_world(client)
    w = m.World.objects.get()
    [north] = w.ext["trade"]["blocs"]
    north["prices"]["coal"] = 40_000
    north["prices"].pop("steel", None)
    south = {
        "id": FAR,
        "name": "南の圏",
        "rep": third.id,
        "members": [second.id, third.id],
        "applicants": [],
        "leaving": [],
        "open": False,
        "currency": third.id,
        "created": 1,
        "prices": {"coal": 90_000, "steel": 500_000},
        "history": {"coal": [100_000, 90_000], "steel": [500_000]},
        "volume": {"coal": 1_000},
        "demand": {"coal": 1_000, "steel": 2_000},
        "supply": {"coal": 5_000},
        "fixed": {"steel": 500_000},
    }
    empty = {"prices": {}, "history": {}, "volume": {}, "demand": {}, "supply": {}, "fixed": {}}
    west = {**south, "id": EMPTY, "name": "西の圏", "members": [third.id], **empty}
    w.ext["trade"]["blocs"] += [south, west]
    w.save()
    return own, second, third


def _get(client, island, query: str = ""):
    return client.get(f"/api/islands/{island.id}/trade{query}")


def _states(own, third):
    trading = trade_views.trading_islands(m.World.objects.get())
    return trading[own.id], trading[third.id]


def test_another_bloc_opens_the_same_table_in_own_money(client, three_blocs):
    own, _, third = three_blocs
    data = _get(client, own, f"?bloc={FAR}").json()
    bloc = data["other_bloc"]
    assert bloc["name"] == "南の圏" and bloc["rep"] == third.id and bloc["open"] is False
    # 自国がまだ使っていない通貨は、使い始めるときの初めのレートで直した目安
    here, there = _states(own, third)
    e = fxrates.initial_rate(here, there)
    assert bloc["estimate"] is True and bloc["rate"] == e / BASIS
    # 加盟している圏の表と同じ欄
    [member] = data["blocs"]
    assert set(bloc["goods"][0]) - {"change"} == set(member["goods"][0]) - {"change"}
    rows = {g["good"]: g for g in bloc["goods"]}
    assert set(rows) == {"coal", "steel"}
    coal, home = rows["coal"], here.economy.prices["coal"]
    assert coal["price"] == display.price("coal", 90_000)
    assert coal["price_own"] == display.price("coal", 90_000 * e // BASIS)
    assert coal["home_price"] == display.price("coal", home)
    assert coal["gap"] == round((90_000 * e // BASIS / home - 1) * 100, 1)
    assert coal["change"] == -10.0
    assert coal["supply"] == display.amount(5_000, "coal")


def test_one_good_is_compared_in_every_bloc(client, three_blocs):
    own, _, third = three_blocs
    data = _get(client, own, "?good=coal").json()
    compare = data["compare"]
    here, there = _states(own, third)
    assert compare["good"] == "coal" and compare["name"] == "石炭"
    assert compare["home_price"] == display.price("coal", here.economy.prices["coal"])
    # 自国通貨に直した値段の高い順。値段のない圏は名前だけ
    assert [(r["id"], r["member"], r["estimate"]) for r in compare["rows"]] == [
        (FAR, False, True),
        (HERE, True, False),
    ]
    assert compare["unpriced"] == [{"id": EMPTY, "name": "西の圏", "member": False}]
    far, near = compare["rows"]
    assert far["price_own"] == display.price(
        "coal", 90_000 * fxrates.initial_rate(here, there) // BASIS
    )
    # 加盟している圏の行は、その圏の表と同じ数
    [member] = data["blocs"]
    same = next(g for g in member["goods"] if g["good"] == "coal")
    keep = ("price", "price_own", "gap", "volume", "demand", "supply")
    assert {k: near[k] for k in keep} == {k: same[k] for k in keep}
    # 固定価格の印と、選べる財（どこかの圏に値段のある、商社の扱う財）
    [steel] = _get(client, own, "?good=steel").json()["compare"]["rows"]
    assert steel["fixed"] is True and far["fixed"] is False
    # 目安のレートで直した行があるときだけ、その印のわけを表の下に書く
    near_only = next(g["good"] for g in member["goods"] if g["good"] not in ("coal", "steel"))
    assert compare["estimated"] is True
    assert _get(client, own, f"?good={near_only}").json()["compare"]["estimated"] is False
    for query, noted in (("coal", True), (near_only, False)):
        html = client.get(f"/islands/{own.id}/trade/blocs/?good={query}").content.decode()
        assert ("「目安」は、この国がまだ使っていない通貨" in _section(html, "compare")) is noted
    assert {"coal", "steel"} <= set(data["priced_goods"])


def test_nothing_extra_until_chosen(client, three_blocs):
    own, *_ = three_blocs
    data = _get(client, own).json()
    assert "other_bloc" not in data and "compare" not in data
    assert [(b["id"], b["priced"]) for b in data["other_blocs"]] == [(FAR, 2), (EMPTY, 0)]


@pytest.mark.parametrize("query", ["?bloc=99", "?bloc=x", f"?bloc={HERE}", "?good=electricity"])
def test_a_wrong_choice_is_told(client, three_blocs, query):
    """なくなった圏・加盟している圏・貿易圏で売り買いしない財を選ぶと、API は 404 とわけ、画面は
    その欄にわけを書く。"""
    own, *_ = three_blocs
    res = _get(client, own, query)
    assert res.status_code == 404 and res.json()["error"]
    html = client.get(f"/islands/{own.id}/trade/blocs/{query}").content.decode()
    wrong = "選んだ資源は" if "good" in query else "選んだ貿易圏は"
    assert wrong in html
    assert 'id="bloc-market"' not in html and "compare-table" not in html


def _section(html: str, ident: str) -> str:
    return re.search(rf'<section [^>]*id="{ident}".*?</section>', html, re.S).group(0)


def test_the_blocs_page_shows_both(client, three_blocs):
    own, *_ = three_blocs
    page = f"/islands/{own.id}/trade/blocs/"
    html = client.get(page).content.decode()
    assert f'href="?bloc={FAR}#bloc-market"' in html and "値段のある資源 2" in html
    assert f"?bloc={EMPTY}#" not in html and "値段はまだない" in html
    assert "compare-table" not in html and 'id="bloc-market"' not in html

    html = client.get(page + f"?bloc={FAR}&good=coal").content.decode()
    table = _section(html, "compare")
    assert table.index("南の圏") < table.index("北の圏")
    assert f'href="?bloc={FAR}&amp;good=coal#bloc-market"' in table
    assert f'href="#bloc-{HERE}"' in table and f'id="bloc-{HERE}"' in html
    assert '<option value="coal" selected>' in table
    assert "この資源の値段がない貿易圏" in table and "西の圏" in table
    # ほかの圏の表は、加盟している圏と同じ形（圏の様子と品目の表）で、ほかの貿易圏の欄に出る
    other = _section(html, "other-blocs")
    assert 'id="bloc-market"' in other and "bloc-table" in other and "目安のレート" in other
    assert f'<input type="hidden" name="bloc" value="{FAR}">' in table  # 選んだ圏は残す


def test_a_nation_in_no_bloc_is_told_that_its_companies_wait(client, three_blocs):
    """ほかの圏からの買い（FX-89）も、どれかの圏に入っている国だけ（ネオンの見直し #9967）。"""
    own, *_ = three_blocs
    page, waiting = f"/islands/{own.id}/trade/blocs/?bloc={FAR}&good=coal", "どの貿易圏にも入って"
    outside = "ほかの圏からも買います"
    html = client.get(page).content.decode()
    assert outside in html and f"{waiting}いない間は" not in html
    w = m.World.objects.get()
    w.ext["trade"]["blocs"][0]["members"].remove(own.id)
    w.save()
    html = client.get(page).content.decode()
    assert html.count(f"{waiting}いない間は、商社は貿易圏の市場で売り買いしません") == 2
    assert outside not in html


def test_the_good_page_links_to_the_comparison(client, three_blocs):
    own, *_ = three_blocs
    link = f"/islands/{own.id}/trade/blocs/?good={{}}#compare"
    assert link.format("coal") in client.get(f"/islands/{own.id}/market/coal/").content.decode()
    power = client.get(f"/islands/{own.id}/market/electricity/").content.decode()
    assert link.format("electricity") not in power


def test_only_the_owner_sees_the_comparison(client, three_blocs):
    own, *_ = three_blocs
    client.logout()
    res = _get(client, own, f"?bloc={FAR}&good=coal")
    assert res.status_code == 200
    assert not {"other_bloc", "compare", "priced_goods", "other_blocs"} & set(res.json())
    html = client.get(f"/islands/{own.id}/trade/blocs/?bloc={FAR}&good=coal").content.decode()
    assert 'id="compare"' not in html and 'id="bloc-market"' not in html
    good = client.get(f"/islands/{own.id}/market/coal/").content.decode()
    assert "trade/blocs/?good=" not in good


def test_the_ai_report_gives_the_same_numbers(client, three_blocs):
    own, *_ = three_blocs
    cache.clear()
    _, token = keys.issue(own.owner, "test")
    ai = Client(HTTP_AUTHORIZATION=f"Bearer {token}")
    text, is_error = _tool(ai, "report", page="trade", good="coal", bloc=FAR)
    assert not is_error, text
    page = _get(client, own, f"?bloc={FAR}&good=coal").json()
    answer = json.loads(text)
    assert answer["compare"] == page["compare"] and answer["other_bloc"] == page["other_bloc"]
    text, is_error = _tool(ai, "report", page="trade", bloc=99)
    assert is_error and "other_blocs" in text
    cache.clear()

"""貿易圏に入っていない島の商人・品不足の案内（UI-135）。"""

import json

import pytest
from django.core.cache import cache
from django.test import Client
from django.utils.translation import override

from hakoniwa_core.nature import CLIMATE
from hakoniwa_core.trade import KEY
from server.accounts import keys
from server.game import get_game
from server.orders.models import Order
from server.web import overview, shortage_advice, todo
from tests.server.test_ai_players import _keyed, _players, _set_turn, _tool
from tests.server.test_home_todo import _mcp, _summary
from tests.server.test_reports import _stats
from tests.server.test_short_supply_notices import _record

pytestmark = pytest.mark.django_db


@pytest.fixture
def island(world):
    cache.clear()
    _, (own, other, _) = _players(world)
    _set_turn(world, 100)
    own.world = world
    own.ext = {**own.ext, KEY: {"since": 3, "merchant_from": 3}}
    own.save(update_fields=["ext"])
    bloc = {
        "id": 1,
        "name": "南の海",
        "rep": other.id,
        "members": [other.id],
        "currency": other.id,
        "open": False,
        "applicants": [],
    }
    world.ext = {**world.ext, KEY: {"blocs": [bloc]}}
    world.save(update_fields=["ext"])
    yield own
    cache.clear()


def _short(island, **streaks):
    economy = island.economy or {}
    island.economy = {**economy, "ext": {**economy.get("ext", {}), "shortage": streaks}}
    island.save(update_fields=["economy"])


def _status(island, status):
    world = island.world
    bloc = world.ext[KEY]["blocs"][0]
    if status in ("members", "applicants"):
        bloc[status].append(island.id)
        world.save(update_fields=["ext"])
    elif status in ("join_bloc", "create_bloc"):
        Order.objects.create(island=island, seq=1, kind=status, payload={"bloc": 1})


def test_merchant_notice_names_only_recent_purchases(island):
    _set_turn(island.world, 99)
    assert [r["kind"] for r in overview.trade_todo(island)] == ["bloc"]
    _set_turn(island.world, 100)
    prefix = "partner.merchant.imports."
    _stats(island, 68, {prefix + "grain": 5000})
    _stats(island, 69, {prefix + "coal": 30})
    _stats(
        island,
        80,
        {
            "partner.merchant.imports": 8000,
            "partner.merchant.exports.wood": 4000,
            prefix + "freight": 3000,
            prefix + "unknown": 2000,
            prefix + "coal": 10,
            prefix + "machinery": 30,
            prefix + "fuel": 30,
            prefix + "wood": 20,
        },
    )
    [row] = overview.trade_todo(island)
    assert row == {
        "kind": "merchant_bloc",
        "text": (
            "海外の商人は 24 ターン後から持ってくる量と買っていく量を減らし始めます"
            "（あと 142 ターン来て、その後は来なくなります）。"
            "どの貿易圏にも入っていないので、その後の輸入は二国間の契約だけになります。"
            "貿易圏に入ると、圏の市場からも買えます"
            "（この 1 年に商人から多く買った物: 石炭・石油燃料・機械）"
        ),
        "url": f"/islands/{island.id}/trade/blocs/#other-blocs",
        "link_text": "貿易圏のタブへ",
    }
    alerts, _, rows = overview.home_lists(island, True)
    assert row["text"] in alerts and row in rows and not any(r["kind"] == "bloc" for r in rows)
    with override("en"):
        [english] = overview.trade_todo(island)
        assert "Top purchases" in english["text"] and "bilateral contracts" in english["text"]
        assert not set("。・（）") & set(english["text"])


@pytest.mark.parametrize("status", ["members", "applicants", "join_bloc", "create_bloc"])
def test_members_and_islands_taking_action_keep_only_the_merchant_notice(island, status):
    # ほかに申し込める圏があっても、返事を待っている間は重ねて勧めない。
    blocs = island.world.ext[KEY]["blocs"]
    blocs.append(
        {
            **blocs[0],
            "id": 2,
            "name": "北の海",
            "applicants": [],
            "members": list(blocs[0]["members"]),
        }
    )
    _status(island, status)
    _short(island, coal=20)
    [row] = overview.trade_todo(island)
    assert row["kind"] == "merchant" and row["url"].endswith("/merchant/#merchant")
    assert row["text"].endswith("その後は来なくなります）")
    _set_turn(island.world, 245)
    assert overview.trade_todo(island) == []


def test_no_bloc_exists_and_the_food_merchant_keeps_its_own_link(island):
    island.world.ext[KEY]["blocs"] = []
    island.world.save(update_fields=["ext"])
    _set_turn(island.world, 130)
    island.ext[KEY]["food_merchant"] = {
        "active": True,
        "since": 130,
        "last": {"qty": 5000, "price": 90000, "sold": 4000, "cut": False},
    }
    island.save(update_fields=["ext"])
    _short(island, coal=30)
    contracts, food, merchant = overview.trade_todo(island)
    assert contracts["kind"] == "no_bloc_import"
    assert (
        contracts["text"]
        == "どの貿易圏にも入っていないので、足りない石炭の輸入は二国間の契約だけです"
    )
    assert (
        contracts["url"].endswith("/contracts/#contracts")
        and contracts["link_text"] == "契約のタブへ"
    )
    assert food["kind"] == "merchant" and food["url"].endswith("/merchant/#merchant")
    assert "割高で売りに来ています" in food["text"] and "貿易圏" not in food["text"]
    assert merchant["kind"] == "merchant_bloc" and merchant["url"].endswith("/blocs/#other-blocs")
    owner = Client()
    owner.force_login(island.owner)
    home = owner.get(f"/islands/{island.id}/home/").content.decode()
    for row in (merchant, contracts, food):
        assert f'href="{row["url"]}"' in home
        path, anchor = row["url"].split("#")
        page = owner.get(path).content.decode()
        assert f'id="{anchor}"' in page
        if row is merchant:
            assert "ほかの貿易圏はありません。" in page
    assert "減っています" in merchant["text"]
    assert merchant["text"].endswith("貿易圏を作るか、できた貿易圏に入ると、圏の市場からも買えます")


def test_shortage_and_merchant_notices_match_for_the_owner_only(island):
    _short(island, electricity=40, weapons=39, coal=12, wood=10, grain=9, fish=13)
    alerts, _, rows = overview.home_lists(island, True)
    trade = [r for r in rows if r["kind"] in todo.TRADE_KINDS]
    assert trade == overview.trade_todo(island)
    assert [r["kind"] for r in trade] == ["no_bloc_import", "merchant_bloc"]
    assert rows[rows.index(trade[0]) - 1]["kind"] == "shortage"
    assert trade[0]["text"] == (
        "どの貿易圏にも入っていないので、足りない魚・石炭・木材などを貿易圏の市場から買えません。"
        "入れる貿易圏が 1 あります"
    )
    assert trade[0]["url"] == trade[1]["url"] and trade[0]["link_text"] == "貿易圏のタブへ"
    assert trade[1]["text"] in alerts and "この 1 年" not in trade[1]["text"]
    with override("en"):
        translated = overview.trade_todo(island)
        assert "Trade blocs you can join" in translated[0]["text"]
        assert not set("。・（）") & set(translated[0]["text"])
    _, token = keys.issue(island.owner)
    assert _summary(token, island)["todo"] == _mcp(token, island)["todo"] == rows
    assert _keyed(token).get(f"/api/islands/{island.id}/trade").json()["todo"] == trade
    text, error = _tool(_keyed(token), "report", island=island.id, page="trade")
    assert not error and json.loads(text)["todo"] == trade
    public = Client().get(f"/api/islands/{island.id}/summary").json()
    assert "todo" not in public and trade[1]["text"] not in public["alerts"]
    assert "todo" not in Client().get(f"/api/islands/{island.id}/trade").json()
    assert overview.home_lists(island, False)[2] == []


def test_shortages_after_merchants_leave_and_during_settlement(island):
    _set_turn(island.world, 245)
    least = get_game().config.get("records.shortage")["turns"]
    _short(island, coal=least)
    for age in range(shortage_advice.SETTLE_TURNS + 1):
        island.ext["founded_turn"] = 245 - age
        [row] = overview.trade_todo(island)
        assert row["kind"] == ("bloc" if age < shortage_advice.SETTLE_TURNS else "no_bloc_import")
    for streaks in ({"coal": least - 1}, {"services": 30, "electricity": 20}, {"weapons": 30}):
        _short(island, **streaks)
        [row] = overview.trade_todo(island)
        assert row["kind"] == "bloc"
    del island.ext[KEY]["since"]
    _short(island, coal=least)
    assert overview.trade_todo(island) == []


@pytest.mark.parametrize("status", ["outside", "members", "applicants", "join_bloc", "create_bloc"])
def test_import_advice_agrees_on_every_screen(island, status):
    _status(island, status)
    island.ext.update({CLIMATE: "temperate", "founded_turn": 93})
    island.save(update_fields=["ext"])
    _short(island, luxury_crop=12)
    _record(island, "luxury_crop", 100000, 0, 0, 100000)
    expected = (
        "この島の気候・地下資源では作れません。貿易圏に入って圏の市場から買うか、"
        "「二国間契約の申し込み」で輸入します"
        if status == "outside"
        else "この島の気候・地下資源では作れません。"
        "貿易圏の市場か「二国間契約の申し込み」で輸入します"
    )
    _, steps, rows = overview.home_lists(island, True)
    assert expected in next(s["text"] for s in steps if s["key"] == "unmet")
    for kind in ("shortage", "unmet_good"):
        assert expected in next(r["text"] for r in rows if r["kind"] == kind)
    owner = Client()
    owner.force_login(island.owner)
    market = owner.get(f"/api/islands/{island.id}/market").json()["rows"]
    assert next(r["advice"] for r in market if r["good"] == "luxury_crop") == {
        "kind": "import",
        "text": expected,
    }

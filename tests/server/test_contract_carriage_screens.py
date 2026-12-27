"""契約の荷の船（設計書 19 の SH-09。trade.contract_carriage）を、画面・JSON API・MCP・国の要約・
命令の説明・手引きにそろえて出す。

切の世界では、どこも今までと同じ。入の世界では、船を手配する側・荷を運んだ船の内訳・払った運賃（払った
国にだけ）・届かなかったわけを、人の画面と AI の入り口に同じ中身で出す。
"""

from __future__ import annotations

import json

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from hakoniwa_core.i18n import get_language, set_language
from hakoniwa_core.trade import freight, shipping_of, traders
from server.accounts import keys
from server.game import get_game
from server.orders.models import Order
from server.turns.services import run_turn
from server.web import carriage, display, mcp
from server.world import models as m
from server.world.repository import WorldRepository
from tests.server.test_ai_parity import _tool
from tests.server.test_all_screens import ISLAND_APIS, ISLAND_PAGES
from tests.server.test_english_pages import ALLOWED, BOTH, JAPANESE, STUCK, _stored, _texts
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db

MILLI = 1000
SELLER_TEXT = "売る国が船を手配（値段は運賃込み）"


@pytest.fixture
def carriage_on(monkeypatch):
    monkeypatch.setitem(get_game().config.raw["trade"]["contract_carriage"], "enabled", True)


@pytest.fixture
def carriage_off(monkeypatch):
    monkeypatch.setitem(get_game().config.raw["trade"]["contract_carriage"], "enabled", False)


def _contract(number: int, seller: int, buyer: int, good: str, units: int, price: int, **more):
    """効いている契約。値段は計算の単位（1 単位あたり）で、通貨は more の currency。"""
    return {
        "id": number,
        "seller": seller,
        "buyer": buyer,
        "proposer": seller,
        "good": good,
        "qty": units * MILLI,
        "price": price,
        "turns": 24,
        "indefinite": False,
        "state": "active",
        "created": 1,
        "start": 2,
        "end": 40,
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": "market",
        **more,
    }


def _trade_state(change) -> None:
    """世界の貿易の状態を change（辞書を書き換える関数）で変えて保存する。"""
    world = m.World.objects.get()
    change(world.ext["trade"])
    world.save(update_fields=["ext"])


def _player(island: m.Island, name: str) -> Client:
    """島に持ち主を付け、その AI 用の鍵で入ったクライアントを返す。"""
    island.owner = get_user_model().objects.create_user(name)
    island.save(update_fields=["owner"])
    _, token = keys.issue(island.owner, name)
    return Client(HTTP_AUTHORIZATION=f"Bearer {token}")


def _started(client) -> tuple[m.Island, m.Island, m.Island]:
    """貿易の仕組みを置き終えた 3 島（自国・2 つ目・3 つ目）。"""
    own = _own_island(client)
    run_turn(force=True)
    others = m.Island.objects.exclude(pk=own.pk).order_by("id")
    return m.Island.objects.get(pk=own.pk), *others


def _sailing_world(client) -> tuple[m.Island, m.Island, m.Island]:
    """3 島が同じ圏に入り、どの国も船を少ししか持たない世界で、契約と援助を 1 ターン履行した後。

    1: 自国が鋼鉄を買う（買う国が手配）。自分の船に載らない分は、3 つ目の島の船を借りる
    2: 自国が鋼鉄を 3 つ目の島へ売る（売る国が手配）  3: 自国が鋼鉄を買う（売る国が手配）
    4: 自国から 2 つ目の島への木材の援助  5: 港で扱いきれない量の石炭を売る（買う国が手配）
    """
    own, second, third = _started(client)
    Order.objects.create(island=own, seq=1, kind="create_bloc", payload={"name": "北の圏"})
    run_turn(force=True)
    for island in (second, third):
        Order.objects.create(island=island, seq=1, kind="join_bloc", payload={"bloc": 1})
    run_turn(force=True)
    repo = WorldRepository(m.World.objects.get())
    state = repo.load()
    capacity = get_game().config.get("trade.ship_capacity")
    for i, tons in ((own.id, 5), (second.id, 8), (third.id, 40)):  # 全部の船で運べる重さ
        shipping = shipping_of(state.islands[i], get_game().config)
        shipping.economy["fleet"] = [[state.turn - 10, tons * MILLI // capacity]]
        shipping.economy["busy"] = {}
        for good in ("steel", "wood"):
            state.islands[i].warehouse[good] = [[state.turn, 3000 * MILLI]]
    money = {"currency": own.id}
    seller = {**money, "carriage": "seller"}
    state.ext["trade"]["contracts"] = [
        _contract(1, second.id, own.id, "steel", 20, 500, **money),
        _contract(2, own.id, third.id, "steel", 12, 900, **seller),
        _contract(3, second.id, own.id, "steel", 6, 900, **seller),
        _contract(4, own.id, second.id, "wood", 5, 0, **money, aid=True),
        _contract(5, own.id, second.id, "coal", 800, 10, **money),
    ]
    repo.save(state)
    run_turn(force=True)
    return own, second, third


def _rows(client, island) -> dict[int, dict]:
    data = client.get(f"/api/islands/{island.id}/trade").json()
    return {c["id"]: c for c in data["contracts"]}


# --- 切の世界 -----------------------------------------------------------------------------


def _find_carriage(value) -> bool:
    if isinstance(value, dict):
        return "carriage" in value or any(_find_carriage(v) for v in value.values())
    return isinstance(value, list) and any(_find_carriage(v) for v in value)


def test_nothing_is_added_when_the_switch_is_off(client, world, carriage_off):
    own, second, _ = _started(client)
    _trade_state(
        lambda t: t.update(contracts=[_contract(1, second.id, own.id, "steel", 1, 5, currency=1)])
    )
    trade = client.get(f"/api/islands/{own.id}/trade").json()
    assert "contract_carriage" not in trade and not _find_carriage(trade)
    assert trade["contracts"] and not {"carried", "ship_call"} & set(trade["contracts"][0])
    assert not any("freight" in p for p in trade["partners"])
    assert not any("weight" in g for g in trade["goods"])
    assert not {"charter_partners", "short_for"} & set(trade["fleet"]["shipping"])
    for path in ("summary", "changes?since=0"):
        assert "contract_cargo" not in client.get(f"/api/islands/{own.id}/{path}").json()
    orders = client.get("/api/defs/orders").json()["orders"]
    assert not _find_carriage({kind: o["payload"] for kind, o in orders.items()})
    assert "contract_carriage" not in client.get(f"/api/islands/{own.id}/diplomacy").json()["rules"]
    for path in ("trade/", "trade/contracts/", "trade/fleet/", "diplomacy/"):
        html = client.get(f"/islands/{own.id}/{path}").content.decode()
        assert 'name="carriage"' not in html and "contract_carriage" not in html, path
        assert "contract-freight" not in html and "契約の荷を運ぶ船" not in html, path
    html = client.get("/help/").content.decode()
    assert "荷は買う国の船で運びます。" in html and "船を手配" not in html
    assert "燃料の代金として用意したお金" not in html
    specs = {t["name"]: t["description"] for t in mcp._tool_specs()}
    assert not any(
        "contract_cargo" in text or "charter_partners" in text for text in specs.values()
    )


# --- 契約の表・船団・国の要約 ----------------------------------------------------------------


def test_contracts_show_who_arranged_the_ships_and_which_ships_carried(client, world, carriage_on):
    own, second, third = _sailing_world(client)
    turn = m.World.objects.get().turn
    rows = _rows(client, own)
    assert rows[1]["carriage"] == "buyer" and rows[1]["pays_freight"] is True
    assert rows[1]["carriage_name"] == "買う国が船を手配（運賃は別）"
    carried = rows[1]["carried"]
    assert carried["turn"] == turn  # 今出ている数と同じターンの荷
    assert [s["kind"] for s in carried["ships"]] == ["own", "lent"]
    assert [s["carrier_name"] for s in carried["ships"]] == ["自国の船", f"{third.name}の船"]
    assert sum(s["amount"] for s in carried["ships"]) == rows[1]["shipped"] == 500
    assert sum(s["share"] for s in carried["ships"]) == pytest.approx(100, abs=0.2)
    assert all(s["freight"] > 0 for s in carried["ships"])
    # 売る国が手配する契約: 運賃を払うのは売る国。払った額は、払った国にだけ見せる
    assert rows[2]["carriage"] == "seller" and rows[2]["pays_freight"] is True
    assert rows[2]["carried"]["ships"][0]["freight"] > 0
    assert rows[3]["carriage_name"] == SELLER_TEXT and rows[3]["pays_freight"] is False
    assert [s["freight"] for s in rows[3]["carried"]["ships"]] == [None]
    assert rows[4]["carriage_name"] == "送る国が船を手配（運賃も送る国）"
    assert rows[4]["pays_freight"] is True
    assert rows[5]["carried"]["ships"][-1]["kind"] == "foreign"
    assert rows[5]["carried"]["ships"][-1]["carrier"] is None
    assert rows[5]["short"] > 0 and rows[5]["short_text"] == "売る国の港が足りない"
    other = _player(second, "carriage-second")
    theirs = _rows(other, second)
    assert theirs[3]["pays_freight"] is True and theirs[3]["carried"]["ships"][0]["freight"] > 0
    assert theirs[3]["carried"]["ships"][0]["carrier_name"] == "自国の船"
    assert theirs[1]["pays_freight"] is False
    assert [s["freight"] for s in theirs[1]["carried"]["ships"]] == [None, None]
    # 画面と、AI の道具の答えも同じ
    html = client.get(f"/islands/{own.id}/trade/contracts/").content.decode()
    assert "契約の荷を運ぶ船" in html and f"{third.name}の船 75%" in html
    assert "売る国の港が足りない" in html
    freight_paid = f"{rows[1]['carried']['ships'][1]['freight']:,}"
    assert freight_paid in html
    # 受けるボタンのある契約の表でも、値段の欄で運賃込みか分かる（契約 2・3 と、援助 4）
    table = html.split("contracts-table")[1].split("</table>")[0]
    assert table.count(SELLER_TEXT) == 2 and "送る国が船を手配" in table
    assert "買う国が船を手配" not in table
    # 終わった契約だけになったら、荷を運ぶ船の表は出さない
    _trade_state(lambda t: [c.update(state="ended") for c in t["contracts"]])
    html = client.get(f"/islands/{own.id}/trade/contracts/").content.decode()
    assert "contracts-table" in html and "契約の荷を運ぶ船" not in html
    page = json.loads(_tool(other, "report", page="trade", island=second.id))
    assert page["contracts"] == other.get(f"/api/islands/{second.id}/trade").json()["contracts"]


def test_every_cargo_at_sea_names_the_country_of_its_ship(client, world, carriage_on):
    """売る国の船でも運ぶので、運ぶ途中の荷のどれにも、船の国の名前を出す。"""
    own, second, third = _sailing_world(client)
    trade = client.get(f"/api/islands/{own.id}/trade").json()
    ships = {(s["direction"], s["partner"], s["carrier_name"]) for s in trade["shipments"]}
    assert ships == {
        (traders.IMPORT, second.id, "自国"),  # 契約 1（自分の船に載った分）
        (traders.IMPORT, second.id, third.name),  # 契約 1 の残り
        (traders.IMPORT, second.id, second.name),  # 契約 3（売り手の船）
        (traders.EXPORT, third.id, third.name),  # 契約 2（自国の船がなく、買い手の船を借りた）
        (traders.EXPORT, second.id, third.name),  # 援助 4
        (traders.EXPORT, second.id, second.name),  # 契約 5
        (traders.EXPORT, second.id, "外国"),
    }


def test_lent_ships_list_who_paid(client, world, carriage_on):
    own, second, third = _sailing_world(client)
    lender = _player(third, "carriage-third")
    shipping = lender.get(f"/api/islands/{third.id}/trade").json()["fleet"]["shipping"]
    rows = shipping["charter_partners"]
    assert {r["partner"] for r in rows} == {own.id, second.id}
    assert [r["income"] for r in rows] == sorted((r["income"] for r in rows), reverse=True)
    assert sum(r["income"] for r in rows) == pytest.approx(shipping["charter_income"])
    html = lender.get(f"/islands/{third.id}/trade/fleet/").content.decode()
    if "このタブの中身は島の持ち主だけが見られます" in html:  # 鍵では画面を開けない
        browser = Client()
        browser.force_login(third.owner)
        html = browser.get(f"/islands/{third.id}/trade/fleet/").content.decode()
    assert "貸した船の収入の相手" in html and "国どうしの契約と援助" in html


def test_summary_and_changes_tell_how_the_contract_cargo_went(client, world, carriage_on):
    own, second, third = _sailing_world(client)
    turn = m.World.objects.get().turn
    cargo = client.get(f"/api/islands/{own.id}/summary").json()["contract_cargo"]
    rows = _rows(client, own)
    paid = sum(
        s["freight"] for i in (1, 2, 4) for s in rows[i]["carried"]["ships"] if s["kind"] != "own"
    )
    assert cargo["turn"] == turn and cargo["freight"] == paid
    assert cargo["tons"] == 500 + 300 + 87.5  # 自国が手配した契約 1・2 と、援助 4（木材 125 m³）
    assert sum(cargo["shares"].values()) == pytest.approx(100, abs=0.2)
    assert cargo["shares"]["foreign"] == 0 and cargo["shares"]["lent"] > cargo["shares"]["own"] > 0
    [short] = cargo["short"]
    assert short["contract"] == 5 and short["text"] == "売る国の港が足りない"
    assert short["short"] == rows[5]["short"] and short["partner_name"] == second.name
    changes = client.get(f"/api/islands/{own.id}/changes?since={turn - 1}").json()
    assert changes["contract_cargo"] == cargo
    # 契約の中身と払った運賃なので、持ち主にだけ
    visitor = _player(third, "carriage-visitor")
    for path in ("summary", f"changes?since={turn - 1}"):
        assert "contract_cargo" not in visitor.get(f"/api/islands/{own.id}/{path}").json()
    assert "contract_cargo" in json.loads(_tool(visitor, "summary", full=True))
    # 契約のない月は、中身がない
    _trade_state(lambda t: t.update(contracts=[]))
    assert client.get(f"/api/islands/{own.id}/summary").json()["contract_cargo"] is None


def test_the_country_that_adds_ships_is_shown_to_both_sides(client, world, carriage_on):
    """船を手配する国が船を頼めない間、代わりに足りない船を数えた国（SH-24。計算は
    tests/core/test_carriage_ship_call.py）を、契約の両国と、数えられた国の画面に出す。"""
    own, second, third = _sailing_world(client)
    turn = m.World.objects.get().turn
    ship = get_game().config.get("trade.ship_capacity") * MILLI

    def call(by: m.Island, ships: float, when: int = turn) -> dict:
        return {"by": by.id, "turn": when, "load": round(ships * ship)}

    def count(t):
        t["contracts"] = [c for c in t["contracts"] if c["id"] != 2]  # 3 つ目の島は当事者でない
        rows = {c["id"]: c for c in t["contracts"]}
        rows[1]["ship_call"] = call(third, 1.5)
        rows[3]["ship_call"] = call(own, 0.25)
        rows[4]["ship_call"] = call(third, 0.004)
        rows[5]["ship_call"] = call(third, 2, turn - 1)  # 前のターンには数えていない

    _trade_state(count)
    after = "船の不足が続けば、{}の海運業が船を増やします"
    rows = _rows(client, own)
    assert rows[1]["ship_call"] == {
        "by": third.id,
        "by_name": third.name,
        "ships": 1.5,
        "text": "買う国は今、船を頼めません。" + after.format(third.name),
    }
    assert rows[3]["ship_call"]["text"] == "売る国は今、船を頼めません。" + after.format("自国")
    assert rows[4]["ship_call"]["text"].startswith("送る国は今、")  # 物の援助
    assert rows[4]["ship_call"]["ships"] == 0.01 and rows[5]["ship_call"] is None
    html = client.get(f"/islands/{own.id}/trade/contracts/").content.decode()
    table = html.split("contract-ships")[1].split("</table>")[0]
    assert table.count("船を頼めません") == 3 and rows[1]["ship_call"]["text"] in table
    # 数えられた国: 手配する国ごとに、何隻分か。荷の中身は、当事者でない国には出さない
    lender = _player(third, "carriage-lender")
    trade = lender.get(f"/api/islands/{third.id}/trade").json()
    short_for = trade["fleet"]["shipping"]["short_for"]
    assert trade["contracts"] == []
    assert short_for == [{"partner": own.id, "partner_name": own.name, "ships": 1.5}]
    browser = Client()
    browser.force_login(third.owner)
    html = browser.get(f"/islands/{third.id}/trade/fleet/").content.decode()
    assert "ほかの国の荷のために足りない船" in html and f"{own.name} 1.5 隻分" in html
    mine = client.get(f"/api/islands/{own.id}/trade").json()["fleet"]["shipping"]["short_for"]
    assert mine == [{"partner": second.id, "partner_name": second.name, "ships": 0.25}]
    # 国の要約と差分にも。契約の当事者でなくても出る
    cargo = lender.get(f"/api/islands/{third.id}/summary").json()["contract_cargo"]
    assert cargo["short_for"] == short_for and cargo["short"] == [] and cargo["tons"] == 0
    changes = lender.get(f"/api/islands/{third.id}/changes?since={turn - 1}").json()
    assert changes["contract_cargo"] == cargo

    # 荷がごく軽くて、足りない船が 0 に丸まっても、0 隻とは出さない
    def lighten(t):
        for c in t["contracts"]:
            if "ship_call" in c:
                c["ship_call"]["load"] = 0

    _trade_state(lighten)
    assert _rows(client, own)[1]["ship_call"]["ships"] == 0.01
    cargo = lender.get(f"/api/islands/{third.id}/summary").json()["contract_cargo"]
    assert [row["ships"] for row in cargo["short_for"]] == [0.01]
    # 前のターンに数えていなければ、どこにも出ない
    _trade_state(
        lambda t: [c["ship_call"].update(turn=turn - 1) for c in t["contracts"] if "ship_call" in c]
    )
    assert lender.get(f"/api/islands/{third.id}/summary").json()["contract_cargo"] is None
    trade = lender.get(f"/api/islands/{third.id}/trade").json()
    assert trade["fleet"]["shipping"]["short_for"] == []


@pytest.fixture
def both_languages():
    """英語の画面も出す設定にし、終わったら計算側の言語を前の値に戻す。"""
    before = get_language()
    with BOTH:
        yield
    set_language(before)


def test_no_japanese_is_left_on_the_english_screens(client, world, carriage_on, both_languages):
    """英語で開くと、名前のほかに日本語が残らない（test_english_pages.py と同じ見方。あちらは設定が
    既定の世界なので、契約の荷の船の文が出ない）。"""
    own, second, third = _sailing_world(client)
    turn = m.World.objects.get().turn
    load = 2 * get_game().config.get("trade.ship_capacity") * MILLI
    seller = {"currency": own.id, "carriage": "seller"}
    offered = _contract(6, second.id, own.id, "steel", 1, 500, **seller)
    offered |= {"state": "proposed", "start": 0, "end": 0}
    change = {"id": 1, "contract": 1, "proposer": second.id, "qty": None, "price": 700}
    change |= {"turns": None, "indefinite": False, "created": 1, "accepted": None}

    def fill(t):
        rows = {c["id"]: c for c in t["contracts"]}
        rows[1]["ship_call"] = {"by": third.id, "turn": turn, "load": load}
        rows[3]["ship_call"] = {"by": own.id, "turn": turn, "load": load}
        t["contracts"].append(offered)
        t["contract_changes"] = [change | {"carriage": "seller"}]

    _trade_state(fill)
    third.owner = get_user_model().objects.create_user("carriage-english")
    third.save(update_fields=["owner"])
    texts = set()
    for island in (own, third):
        reader = Client(HTTP_ACCEPT_LANGUAGE="en")
        reader.force_login(island.owner)
        urls = [reverse(name, args=[island.id]) for name in ISLAND_PAGES + ISLAND_APIS]
        for url in [*urls, f"/api/islands/{island.id}/changes?since={turn - 1}"]:
            texts |= {(url, text) for text in _texts(reader, url)}
    shown = {text for _, text in texts}
    assert "The selling country arranges the ships (price includes freight)" in shown
    assert "Ships short for other countries' cargo" in shown
    names, left = [*ALLOWED, *_stored()], set()
    for url, text in texts:
        plain = text
        for name in names if JAPANESE.search(text) else ():
            plain = plain.replace(name, "")
        if JAPANESE.search(plain) or ("html" not in url and STUCK.search(plain)):
            left.add((url, text[:200]))
    assert left == set()


# --- 申し込みの欄と命令 ----------------------------------------------------------------------


def test_the_proposal_form_shows_prices_with_freight(client, world, carriage_on):
    """運賃の目安は、契約の荷に実際に使う運賃（戦争の危険の上乗せの前）と同じ。"""
    own, second, third = _started(client)
    data = client.get(f"/api/islands/{own.id}/trade").json()
    game = get_game()
    state = WorldRepository(m.World.objects.get()).load()
    here, there = state.islands[own.id], state.islands[third.id]
    row = next(p for p in data["partners"] if p["id"] == third.id)
    scale = game.defs.display_scale("wood")
    wood = next(g for g in data["goods"] if g["good"] == "wood")
    for side, ends in (("sell", (here, there)), ("buy", (there, here))):
        for by, arranger in (("seller", ends[0]), ("buyer", ends[1])):
            unit = freight.per_unit(game.defs, game.config, "wood", *ends, arranger)
            mine = "own" if arranger is here else "partner"
            shown = row["freight"][side][by][mine] * wood["weight"]
            assert shown == pytest.approx(unit / scale, abs=1 / scale)
    ship = next(g for g in data["goods"] if g["good"] == "transport_ship")
    assert ship["weight"] == 0  # 自分で航海して届くので、荷の船はいらない
    html = client.get(f"/islands/{own.id}/trade/").content.decode()
    assert '<select name="carriage">' in html and 'id="contract-freight"' in html
    start = html.index('<script id="contract-freight" type="application/json">')
    script = html[html.index(">", start) + 1 : html.index("</script>", start)]
    form = json.loads(script)
    assert set(form["partners"]) == {str(second.id), str(third.id)}
    assert form["partners"][str(third.id)]["freight"] == row["freight"]
    assert form["goods"]["wood"] == wood["weight"]


def test_orders_take_the_side_that_arranges_the_ships(client, world, carriage_on):
    own, second, _ = _started(client)
    orders = client.get("/api/defs/orders").json()["orders"]
    for kind in ("propose_contract", "propose_contract_change", "open_tender"):
        field = orders[kind]["payload"]["properties"]["carriage"]
        assert field["enum"] == ["buyer", "seller"] and "運賃" in field["description"], kind
    clause = orders["propose_treaty"]["payload"]["properties"]["clauses"]["items"]
    assert "運賃" in clause["properties"]["carriage"]["description"]
    payload = {
        "partner": second.id,
        "side": "buy",
        "good": "steel",
        "quantity": 100,
        "price": 40000,
        "currency": own.id,
        "turns": 6,
        "carriage": "seller",
    }
    res = client.post(
        f"/api/islands/{own.id}/orders/items",
        {"kind": "propose_contract", "payload": payload, "confirm": True},
        content_type="application/json",
    )
    assert res.status_code == 200, res.content.decode()
    [row] = res.json()["orders"]
    assert SELLER_TEXT in row["text"]
    describe = display.describe_order
    assert SELLER_TEXT not in describe("propose_contract", {**payload, "carriage": "buyer"})
    change = {"contract": 3, "carriage": "buyer"}
    assert "買う国が船を手配（運賃は別）" in describe("propose_contract_change", change)
    tender = {"good": "steel", "quantity": 1000, "turns": 6, "cap": 5, "deadline": 2}
    assert SELLER_TEXT in describe("open_tender", {**tender, "carriage": "seller"})
    assert "船を手配" not in describe("open_tender", tender)
    clause = {"type": "contract", "seller": second.id, **payload}
    assert SELLER_TEXT in display.clause_summary(clause)
    assert "船を手配" not in display.clause_summary({**clause, "carriage": "buyer"})


def test_a_treaty_can_set_the_side_that_arranges_the_ships(client, world, carriage_on):
    own, second, _ = _started(client)
    assert client.get(f"/api/islands/{own.id}/diplomacy").json()["rules"]["contract_carriage"]
    html = client.get(f"/islands/{own.id}/diplomacy/").content.decode()
    assert '<select name="contract_carriage">' in html
    clause = {
        "type": "contract",
        "seller": second.id,
        "good": "steel",
        "quantity": 100,
        "price": 10,
        "currency": own.id,
        "turns": 6,
        "carriage": "seller",
    }
    res = client.post(
        f"/api/islands/{own.id}/orders/items",
        {
            "kind": "propose_treaty",
            "payload": {"partner": second.id, "clauses": [clause]},
            "confirm": True,
        },
        content_type="application/json",
    )
    assert res.status_code == 200, res.content.decode()
    run_turn(force=True)
    [treaty] = client.get(f"/api/islands/{own.id}/diplomacy").json()["outgoing"]
    [shown] = treaty["clauses"]
    assert shown["terms"]["carriage"] == "seller" and SELLER_TEXT in shown["detail"]


def test_offers_and_changes_say_that_the_price_includes_freight(client, world, carriage_on):
    """ホームと貿易の「いますべきこと」の、受けるか断るかを選ぶ行と、契約の表の変更の申し込み。"""
    own, second, _ = _started(client)
    offered = _contract(1, second.id, own.id, "steel", 1, 500, currency=own.id, carriage="seller")
    offered |= {"state": "proposed", "start": 0, "end": 0}
    running = _contract(2, second.id, own.id, "wood", 1, 50, currency=own.id)
    change = {
        "id": 1,
        "contract": 2,
        "proposer": second.id,
        "qty": None,
        "price": 70,
        "turns": None,
        "indefinite": False,
        "created": 1,
        "accepted": None,
        "carriage": "seller",
    }
    _trade_state(lambda t: t.update(contracts=[offered, running], contract_changes=[change]))
    todo = client.get(f"/api/islands/{own.id}/trade").json()["todo"]
    texts = {row["kind"]: row["text"] for row in todo}
    assert SELLER_TEXT in texts["contract"] and SELLER_TEXT in texts["contract_change"]
    html = client.get(f"/islands/{own.id}/trade/contracts/").content.decode()
    form = html[html.index('id="contract-change-2"') :]
    form = form[: form.index("</form>")]
    assert '<option value="seller">' in form and '<option value="buyer">' not in form
    assert html.count(SELLER_TEXT) >= 2  # 契約の荷を運ぶ船の表と、変更の申し込み


def test_tenders_show_the_side_and_whose_fault_it_was(client, world, carriage_on):
    own, second, third = _started(client)
    client.put(
        f"/api/islands/{own.id}/orders",
        {
            "orders": [
                {
                    "kind": "open_tender",
                    "payload": {
                        "good": "coal",
                        "quantity": 50,
                        "turns": 6,
                        "cap": 4000,
                        "deadline": 2,
                        "carriage": "seller",
                    },
                }
            ],
            "confirm": True,
        },
        content_type="application/json",
    )
    run_turn(force=True)
    [row] = client.get(f"/api/islands/{own.id}/trade").json()["tenders"]["open"]
    assert row["carriage"] == "seller" and row["carriage_name"] == SELLER_TEXT
    html = client.get(f"/islands/{own.id}/trade/contracts/").content.decode()
    assert SELLER_TEXT in html
    running = _contract(7, second.id, own.id, "coal", 1, 9, currency=own.id, carriage="seller")
    claim = {"contract": 7, "payer": second.id, "payee": own.id}
    assert carriage.tender_why({**claim, "why": "ships"}, running) == "売る国の船が足りない"
    freight_text = carriage.tender_why({**claim, "why": "freight"}, running)
    assert freight_text == "売る国の運賃のお金が足りない"
    dock = {**claim, "why": "dock", "payer": own.id}
    assert carriage.tender_why(dock, running) == "買う国に荷を下ろす港がない"
    assert carriage.tender_why({**claim, "why": "goods"}, running) == ""


def test_only_the_side_that_arranges_is_warned_about_having_no_ships(
    client, world, carriage_on, monkeypatch
):
    own, second, _ = _started(client)
    repo = WorldRepository(m.World.objects.get())
    state = repo.load()
    shipping_of(state.islands[own.id], get_game().config).economy["fleet"] = []
    state.ext["trade"]["contracts"] = [
        _contract(1, second.id, own.id, "steel", 1, 500, currency=own.id)
        | {"state": "proposed", "start": 0, "end": 0},
        _contract(2, second.id, own.id, "steel", 1, 500, currency=own.id, carriage="seller")
        | {"state": "proposed", "start": 0, "end": 0},
    ]
    repo.save(state)

    def warned(kind, payload) -> str:
        res = client.post(
            f"/api/islands/{own.id}/orders/check",
            {"kind": kind, "payload": payload},
            content_type="application/json",
        )
        assert res.json()["ok"], res.content.decode()
        return "".join(n for n in res.json().get("notes", []) if "この島には船がない" in n)

    terms = {"partner": second.id, "good": "steel", "quantity": 1, "price": 100, "turns": 6}
    assert warned("propose_contract", {**terms, "side": "buy"})
    assert not warned("propose_contract", {**terms, "side": "sell"})
    assert not warned("propose_contract", {**terms, "side": "buy", "carriage": "seller"})
    assert warned("propose_contract", {**terms, "side": "sell", "carriage": "seller"})
    assert warned("accept_contract", {"contract": 1})
    assert not warned("accept_contract", {"contract": 2})
    tender = {"good": "steel", "quantity": 1, "turns": 6, "cap": 100, "deadline": 2}
    assert warned("open_tender", tender)
    assert not warned("open_tender", {**tender, "carriage": "seller"})
    # 外国の船が来ない設定でも、借りられるのは相手の国と同じ圏の国の船
    foreign = get_game().config.raw["trade"]["foreign_carrier"]
    for enabled in (True, False):
        monkeypatch.setitem(foreign, "enabled", enabled)
        text = warned("open_tender", tender)
        assert "相手の国や同じ貿易圏の国の空いた船" in text and ("外国の船" in text) is enabled


# --- 手引きと AI の道具の説明 ------------------------------------------------------------------


def test_help_and_tools_explain_the_ships_of_contract_cargo(client, world, carriage_on):
    html = client.get("/help/").content.decode()
    assert "荷は買う国の船で運びます。" not in html
    assert "どの国の船にも荷が載らなかったときだけ" not in html
    assert "相手の承諾なしに次のターンから相手国の船で運びます" not in html
    for text in (
        "国どうしの契約の荷は、契約で決めた側が手配します",
        "売る国が船を手配する契約の値段は、運賃込みです",
        "札の値段は運賃込みで",
        "船は送る国が手配し、運賃も送る国が払います",
        "船の国で決まります",
        "外国の船に回したか、運べずに残した荷だけです",
        "外国の船の運賃も、代金と一緒に用意します",
        "島の造船所に船を頼める 1 か国の海運業に数え",
        "燃料の代金として用意したお金は、銀行への返済より先に使います",
    ):
        assert text in html, text
    specs = {t["name"]: t["description"] for t in mcp._tool_specs()}
    assert "carriage" in specs["report"] and "contract_cargo" in specs["summary"]
    assert "ship_call" in specs["report"] and "short_for" in specs["report"]
    assert "short_for" in specs["summary"] and "contract_cargo" in specs["changes"]


def test_the_lending_log_names_contract_cargo_too(client, world, carriage_on):
    own, _, _ = _started(client)
    Order.objects.create(island=own, seq=1, kind="set_ship_lending", payload={"lend": True})
    run_turn(force=True)
    log = client.get(f"/api/islands/{own.id}/log").json()
    texts = [row["text"] for row in log["entries"]] if "entries" in log else [str(log)]
    assert any("国どうしの契約と援助" in text for text in texts)

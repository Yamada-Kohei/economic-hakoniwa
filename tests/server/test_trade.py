"""貿易と為替の画面と API（フェーズ3-1）: 世界の貿易圏・港・航路（荷の中身は自国の荷だけ）、島の貿易
（契約・商社・船団・海外の商人は持ち主だけ）、為替と国際収支（外貨の持ち高と非居住者の預金の内訳は
持ち主だけ）、貿易の命令の説明、画面・島の画面のリンク・世界マップ・手引き。"""

from __future__ import annotations

import copy
import dataclasses
import re
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings

from hakoniwa_core import ledger
from hakoniwa_core.economy.stats import SPENDING
from hakoniwa_core.trade import unit_weight
from server.economy.models import Account
from server.game import get_game
from server.orders.models import Order
from server.turns.services import run_turn
from server.web import display, reports
from server.web import trade as trade_views
from server.world import models as m
from server.world.repository import load_island
from tests.server.test_phase1 import _login, _own_island

pytestmark = pytest.mark.django_db


def _trading_world(client) -> tuple[m.Island, m.Island, m.Island]:
    """2つ目の島が貿易圏「北の圏」を作り、持ち主の島（1つ目）が命令の API で加盟し、2つ目の島が
    持ち主の島に石炭を売る契約を申し込んだ世界（3ターン回す）。(自国, 圏の代表, ほかの島)。"""
    own = _own_island(client)
    second, third = m.Island.objects.exclude(pk=own.pk).order_by("id")
    run_turn(force=True)  # 移し替えの段が港・海運業・商社を置く
    Order.objects.create(island=second, seq=1, kind="create_bloc", payload={"name": "北の圏"})
    run_turn(force=True)
    body = {"orders": [{"kind": "join_bloc", "payload": {"bloc": 1}}]}
    res = client.put(f"/api/islands/{own.id}/orders", body, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    contract = {
        "partner": own.id,
        "side": "sell",
        "good": "coal",
        "quantity": 2,
        "price": 500,
        "currency": second.id,
        "turns": 12,
    }
    Order.objects.create(island=second, seq=1, kind="propose_contract", payload=contract)
    run_turn(force=True)
    for island in (own, second, third):
        island.refresh_from_db()
    return own, second, third


def _shipment(sid: int, source: int, target: int, good: str, qty: int, turn: int) -> dict:
    return {
        "id": sid,
        "kind": "bloc",
        "ref": 1,
        "from": source,
        "to": target,
        "facility": None,
        "good": good,
        "batches": [[0, qty]],
        "load": qty,  # 重さ 1 トンの財（1000 分の 1 トン）
        "loaded": turn,
        "arrive": turn + 2,
    }


# --- 世界 ---------------------------------------------------------------------------------


def test_world_trade_shows_blocs_ports_and_routes(client, world):
    own, second, third = _trading_world(client)
    data = client.get("/api/world/trade").json()
    assert [b["name"] for b in data["blocs"]] == ["北の圏"]
    bloc = data["blocs"][0]
    assert bloc["rep"] == second.id and bloc["currency"] == second.id
    assert bloc["currency_name"] == second.names["currency"]
    assert [x["id"] for x in bloc["members"]] == sorted([own.id, second.id])
    assert {"good", "name", "unit", "price", "volume", "demand", "supply"} <= set(bloc["goods"][0])
    islands = {i["id"]: i for i in data["islands"]}
    assert islands[own.id]["blocs"] == [1] and islands[third.id]["blocs"] == []
    with_port = set(
        m.Facility.objects.filter(kind="port", built=True).values_list("island_id", flat=True)
    )
    assert with_port and {i for i, x in islands.items() if x["port"]} == with_port
    assert data["routes"] == []

    # 運ぶ途中の荷: 自国が受け取る荷だけ中身を見せ、ほかの島どうしの荷は船の数と重さだけ
    w = m.World.objects.get()
    w.ext["trade"]["shipments"] = [
        _shipment(101, second.id, own.id, "coal", 5000, w.turn),
        _shipment(102, second.id, third.id, "steel", 20000, w.turn),
        _shipment(103, second.id, third.id, "steel", 20000, w.turn),
    ]
    w.save()
    routes = {(r["from"], r["to"]): r for r in client.get("/api/world/trade").json()["routes"]}
    mine = routes[(second.id, own.id)]
    assert mine["mine"] is True
    assert mine["cargo"] == [
        {"good": "coal", "name": "石炭", "unit": "トン", "amount": 125.0, "arrive": w.turn + 2}
    ]
    others = routes[(second.id, third.id)]
    assert "cargo" not in others and "mine" not in others
    capacity = get_game().config.get("trade.ship_capacity")
    assert others["shipments"] == 2 and others["load"] == 1000.0
    assert others["ships"] == round(40 / capacity, 2)

    client.logout()  # ログインしていない人には、どの荷の中身も見せない
    routes = client.get("/api/world/trade").json()["routes"]
    assert len(routes) == 2 and not any("cargo" in r for r in routes)


def test_world_trade_route_load_counts_each_good_by_its_own_scale(client, world):
    """航路のまとめ表示のトン数は、便ごとの一覧と同じ重さで数える（Q.1009）。

    自動車120台の荷（重さ1.5トン/台＝180トン）は 180.0 と出ること。
    財を混ぜた合計を一括換算していた頃は 25 倍の 4500.0 になっていた。
    """
    own, second, third = _trading_world(client)
    w = m.World.objects.get()
    shipment = _shipment(201, second.id, third.id, "automobile", 120, w.turn)
    shipment["load"] = 120 * unit_weight(get_game().defs, "automobile")  # 120台 × 1.5トン
    w.ext["trade"]["shipments"] = [shipment]
    w.save()
    routes = {(r["from"], r["to"]): r for r in client.get("/api/world/trade").json()["routes"]}
    assert routes[(second.id, third.id)]["load"] == 180.0


def test_world_page_renders(client, world):
    _trading_world(client)
    html = client.get("/world/").content.decode()
    assert 'data-trade="/api/world/trade"' in html and 'id="world-trade"' in html


# --- 島の貿易 -----------------------------------------------------------------------------

OWNER_KEYS = {
    "other_blocs",
    "contracts",
    "traders",
    "fleet",
    "shipments",
    "merchant",
    "partners",
    "goods",
    "cancel_turns",
}


def test_trade_api_for_others_shows_only_country_numbers(client, world):
    own, second, _ = _trading_world(client)
    client.logout()
    data = client.get(f"/api/islands/{own.id}/trade").json()
    assert data["mine"] is False and data["started"] is True
    assert not OWNER_KEYS & set(data)
    assert set(data["stats"]) <= {"trade.exports", "trade.imports", "trade.balance", "ships"}
    assert "ships" in data["stats"]
    assert [b["name"] for b in data["blocs"]] == ["北の圏"]
    assert "goods" not in data["blocs"][0] and "rate" not in data["blocs"][0]


def test_trade_api_for_owner(client, world):
    own, second, third = _trading_world(client)
    config = get_game().config
    data = client.get(f"/api/islands/{own.id}/trade").json()
    assert data["mine"] is True and OWNER_KEYS <= set(data)
    assert "trade.unpaid" in data["stats"]

    bloc = data["blocs"][0]
    assert bloc["is_rep"] is False and bloc["rep_inactive"] is False
    assert bloc["rate"] > 0 and bloc["applicants"] == [] and bloc["leaving"] is False
    # 圏の値段の行（値段のつくのは、どこかの加盟国に買い手のいる財だけ。FX-101）
    assert bloc["goods"] and len(bloc["goods"]) == len({g["good"] for g in bloc["goods"]})
    assert all({"price", "price_own", "home_price", "gap"} <= set(g) for g in bloc["goods"])
    assert data["other_blocs"] == []

    # 2つ目の島からの申し込み: こちらは買う側で、受けられる
    [contract] = data["contracts"]
    assert contract["state"] == "proposed" and contract["state_name"] == "申し込み中"
    assert contract["side"] == "buy" and contract["partner"] == second.id
    assert contract["proposed_by_me"] is False and contract["can_accept"] is True
    assert contract["quantity"] == 50.0 and contract["price"] == 20
    assert contract["currency_name"] == second.names["currency"]
    # 届いた物の行き先は買う側が決める（決める前は市場に出す）
    assert contract["delivery"] == "market" and contract["delivery_name"] == "市場に出す"

    assert data["traders"] and {"number", "name", "goods"} <= set(data["traders"][0])
    fleet = data["fleet"]
    assert fleet["shipping"]["ships"] == config.get("trade.start_ships")
    assert fleet["shipping"]["fuel"][0]["good"] == "coal"
    assert fleet["port"]["capacity"] == config.get("trade.port_capacity") * 25  # 見せるトン
    assert fleet["port"]["fee"] > 0

    merchant = data["merchant"]
    turn = m.World.objects.get().turn
    since = merchant["since"]
    assert merchant["active"] is True
    assert merchant["turns_left"] == since + config.get("foreign_merchant.turns") - (turn + 1)
    assert {g["good"] for g in merchant["goods"]} == set(config.get("foreign_merchant.goods"))
    assert {p["id"] for p in data["partners"]} == {second.id, third.id}
    assert "coal" in {g["good"] for g in data["goods"]}
    assert "electricity" not in {g["good"] for g in data["goods"]}  # 運べない財

    # 申し込んだ側からは、売る側で、受けられない（取り下げられる）
    second.owner = _login(client, "other")
    second.save()
    [contract] = client.get(f"/api/islands/{second.id}/trade").json()["contracts"]
    assert contract["side"] == "sell" and contract["proposed_by_me"] is True
    assert contract["can_accept"] is False and contract["can_cancel"] is True
    assert contract["delivery"] == "" and contract["delivery_name"] == ""
    # 代表の島の持ち主には、自分の圏の設定（代表）の欄が出る
    html = client.get(f"/islands/{second.id}/trade/blocs/").content.decode()
    assert 'data-order="bloc_settings"' in html and 'data-order="transfer_bloc"' in html


def test_merchant_tapering_on_trade_page_and_alerts(client, world):
    """海外の商人が量を減らし始める前と減っている間、貿易の API が割合を出し、持ち主の国の要約の
    注意に出る（タブ 9 FX-27）。"""
    from hakoniwa_core.trade import KEY
    from server.web import overview

    config = get_game().config
    start, end = config.get("foreign_merchant.taper_from"), config.get("foreign_merchant.turns")
    own = _own_island(client)
    run_turn(force=True)  # 移し替えの段が港・海運業・商社を置き、商人が来始める
    own.refresh_from_db()
    coming = m.World.objects.get().turn + 1

    def alerts_at(age: int) -> tuple[dict, list[str]]:
        own.ext[KEY]["merchant_from"] = coming - age
        own.save()
        data = client.get(f"/api/islands/{own.id}/trade").json()["merchant"]
        return data, [a for a in overview.island_alerts(own, True)[0] if "海外の商人" in a]

    data, alerts = alerts_at(10)  # 減らし始めるのはまだ先
    assert data["share"] == 100 and data["tapering"] is False and alerts == []

    outside = (
        "。どの貿易圏にも入っていないので、その後の輸入は二国間の契約だけになります。"
        "貿易圏を作るか、できた貿易圏に入ると、圏の市場からも買えます"
    )
    data, alerts = alerts_at(start - 10)
    assert data["share"] == 100 and data["taper_start"] == coming - (start - 10) + start
    assert alerts == [
        f"海外の商人は 12 ターン後から持ってくる量と買っていく量を減らし始めます"
        f"（あと {end - start + 10} ターン来て、その後は来なくなります）{outside}"
    ]

    data, alerts = alerts_at(start + (end - start) // 2)  # 半分まで減った
    assert data["tapering"] is True and data["share"] == 50
    assert alerts == [
        "海外の商人が持ってくる量と買っていく量が減っています"
        f"（今は初めの 50%。あと {(end - start) // 2} ターン来て、その後は来なくなります）{outside}"
    ]

    data, alerts = alerts_at(end)  # 去った
    assert data["active"] is False and data["goods"] == [] and alerts == []


def test_merchant_multipliers_include_the_price_level(client, world):
    """商人の買い値の倍率も、売り値の倍率と同じく島の物価を入れて出す（買い値だけ物価を入れる前の
    倍率が出て、下の表の買い値と食い違っていた）。"""
    config = get_game().config
    own = _own_island(client)
    run_turn(force=True)  # 商人が来始める
    here = load_island(own)
    here.economy.cpi_history = [200.0]  # 物価が建国の時の 2 倍
    here.economy.ext.pop(SPENDING, None)  # 払った代金の記録（FX-118）があると、指数より先に使う
    view = trade_views.merchant_view(here, m.World.objects.get().turn)
    assert view["active"] is True
    for name in ("multiplier", "buy_multiplier"):
        assert view[name] == round(config.get(f"foreign_merchant.{name}") * 2, 2)
    row = next(g for g in view["goods"] if g["buy_price"] and g["price"] >= 100)
    assert row["buy_price"] / row["price"] == pytest.approx(
        view["buy_multiplier"] / view["multiplier"], rel=0.02
    )


def test_food_merchant_on_merchant_page_and_alerts(client, world):
    """物がないときの海外の食料商人（FX-73。W-239）が来ていると、貿易の「海外の商人」のタブと持ち主の
    国の要約の注意に出る。"""
    from hakoniwa_core.trade import KEY
    from server.web import overview

    own = _own_island(client)
    run_turn(force=True)
    own.refresh_from_db()
    turn = m.World.objects.get().turn
    own.ext[KEY]["food_merchant"] = {
        "active": True,
        "since": turn,
        "last": {"qty": 5000, "price": 90000, "sold": 4000, "cut": False},
    }
    own.save()
    html = client.get(f"/islands/{own.id}/trade/merchant/").content.decode()
    assert "食料が足りないため" in html and "運んできています" in html
    alerts = [a for a in overview.island_alerts(own, True)[0] if "海外の商人" in a]
    assert any("割高で売りに来ています" in a for a in alerts)
    data = client.get(f"/api/islands/{own.id}/trade").json()["merchant"]
    assert data["food"]["since"] == turn and data["food"]["cut"] is False


def test_representative_on_break_can_be_taken_over(client, world, monkeypatch):
    """休止中の代表は引き継げる。見本の代表は持ち主もいない（休止中と持ち主なしの両方の印）ので、
    切り替え trade.bloc_take_over_unowned が切でも入でも、休止中の文を出す（FX-13）。"""
    own, second, _ = _trading_world(client)
    assert second.owner_id is None
    m.Island.objects.filter(pk=second.pk).update(inactive=True)
    for switch in (False, True):
        monkeypatch.setitem(get_game().config.raw["trade"], "bloc_take_over_unowned", switch)
        data = client.get(f"/api/islands/{own.id}/trade").json()
        assert data["blocs"][0]["rep_inactive"] is True
        assert data["blocs"][0]["can_take_over"] is True
        html = client.get(f"/islands/{own.id}/trade/blocs/").content.decode()
        assert 'data-order="take_over_bloc"' in html and "休止中です" in html
        assert "持ち主のいない国です" not in html


def _bloc_state() -> dict:
    from hakoniwa_core.trade import KEY

    (bloc,) = m.World.objects.get().ext[KEY]["blocs"]
    return bloc


def test_an_unowned_representative_can_be_taken_over_with_the_switch(client, world, monkeypatch):
    """持ち主のいない国が代表の圏（FX-13。公開世界の掲示板 t/25 #161・#162、本人のカード
    2026-12-21「持ち主なしでも引き継げる」）: 切り替え trade.bloc_take_over_unowned が入のときだけ、
    貿易の画面と API に引き継ぐ命令の欄を出し、命令を出した国が代表になる。決済通貨は自動では
    替わらず、引き継ぎの後に並べた設定の命令で替えられる。"""
    own, second, third = _trading_world(client)
    assert second.owner_id is None and not second.inactive  # 見本の島は持ち主なし（代表）
    assert _bloc_state()["rep"] == second.id and _bloc_state()["currency"] == second.id
    url = f"/api/islands/{own.id}/trade"
    page = f"/islands/{own.id}/trade/blocs/"
    # 切: 今までどおり休止中の代表だけ（既定が替わっても落ちないよう、切り替えは試験の中で入れる）
    switch = get_game().config.raw["trade"]
    monkeypatch.setitem(switch, "bloc_take_over_unowned", False)
    bloc = client.get(url).json()["blocs"][0]
    assert bloc["can_take_over"] is False and bloc["rep_inactive"] is False
    assert 'data-order="take_over_bloc"' not in client.get(page).content.decode()
    help_html = client.get("/help/").content.decode()
    assert "代表の国が休止中のときは、加盟国が命令で代表を引き継げます。" in help_html

    monkeypatch.setitem(switch, "bloc_take_over_unowned", True)
    bloc = client.get(url).json()["blocs"][0]
    assert bloc["can_take_over"] is True and bloc["rep_inactive"] is False
    html = client.get(page).content.decode()
    assert 'data-order="take_over_bloc"' in html and "持ち主のいない国です" in html
    assert "休止中か持ち主のいない国のときは" in client.get("/help/").content.decode()
    # 一人用（持ち主のいない島を NPC ユーザーが動かし、印を付けない）では出さない
    with override_settings(HAKONIWA_CARETAKER_UNOWNED=False):
        assert client.get(url).json()["blocs"][0]["can_take_over"] is False
        assert "休止中か持ち主のいない国のときは" not in client.get("/help/").content.decode()
    # 持ち主のいる代表は引き継げない
    rep_owner = get_user_model().objects.create_user("rep_owner", password="a-long-pass-123")
    m.Island.objects.filter(pk=second.pk).update(owner=rep_owner)
    assert client.get(url).json()["blocs"][0]["can_take_over"] is False
    m.Island.objects.filter(pk=second.pk).update(owner=None)

    # 引き継ぐ命令と、決済通貨を自国の通貨に替える命令を並べる
    body = {
        "orders": [
            {"kind": "take_over_bloc", "payload": {"bloc": 1}},
            {"kind": "bloc_settings", "payload": {"bloc": 1, "currency": own.id}},
        ]
    }
    res = client.put(f"/api/islands/{own.id}/orders", body, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    run_turn(force=True)
    assert _bloc_state()["rep"] == own.id
    if _bloc_state()["currency"] != own.id:  # 行政力が 1 なら設定の命令は次のターン
        run_turn(force=True)
    assert _bloc_state()["currency"] == own.id
    assert set(Order.objects.filter(island=own).values_list("status", flat=True)) == {"done"}
    bloc = client.get(url).json()["blocs"][0]
    assert bloc["is_rep"] is True and bloc["can_take_over"] is False


def test_single_player_turns_the_unowned_take_over_off(monkeypatch):
    """一人用（設定 HAKONIWA_CARETAKER_UNOWNED が切。持ち主のいない島に印を付けない）では、
    サーバーが切り替え trade.bloc_take_over_unowned を切にする（FX-13。入のままだと断るわけの文が
    NPC ユーザーの国と合わない。ネオンの見直し #9657）。公開の世界（設定が入）では game.yaml の
    まま。"""
    from server import game as server_game

    base = get_game().config

    def load(*_args):
        raw = copy.deepcopy(base.raw)
        raw["trade"]["bloc_take_over_unowned"] = True
        return SimpleNamespace(config=dataclasses.replace(base, raw=raw))

    monkeypatch.setattr(server_game, "load_game", load)
    monkeypatch.setattr(server_game, "world_scale", lambda: None)
    build = server_game.get_game.__wrapped__  # 覚えておいた物でなく、組み立て直す
    with override_settings(HAKONIWA_CARETAKER_UNOWNED=False):
        assert build().config.get("trade.bloc_take_over_unowned") is False
    assert build().config.get("trade.bloc_take_over_unowned") is True


# --- 為替 ---------------------------------------------------------------------------------


def test_fx_api_for_owner_and_others(client, world):
    own, second, third = _trading_world(client)
    # 外貨の持ち高（中央銀行と商社）と、2つ目の島の政府が持つ自国通貨（非居住者の預金）を置く
    trader = own.facilities.filter(kind="trading").first()
    ext = own.ext
    ext["trade"]["fx"] = {
        "cb": {str(second.id): [3000, 2900]},
        f"fac:{trader.number}": {str(second.id): [1000, 1000]},
    }
    m.Island.objects.filter(pk=own.pk).update(ext=ext)
    name = ledger.nonresident_account(ledger.nonresident(second.id, ledger.GOV))
    Account.objects.create(island=own, name=name, balance=1234)

    data = client.get(f"/api/islands/{own.id}/fx").json()
    [rate] = data["rates"]
    assert rate["currency"] == second.id and rate["rate"] > 0 and rate["inverse"] > 0
    # 2つ目の島が申し込んだ契約も、2つ目の島の通貨で払う
    assert rate["uses"] == ["貿易圏「北の圏」の決済通貨", "契約（1 番）の通貨"]
    assert [c["currency"] for c in data["cross"]] == [third.id]
    assert data["band"] == get_game().config.get("fx.band")
    assert {"trade.balance", "fx.holdings", "money.nonresident"} <= set(data["stats"])
    history = data["history"]
    key = f"fx.{second.id}"
    assert key in history["series"] and history["units"][key] == "fx"
    assert second.names["currency"] in history["labels"][key]
    assert "trade.balance" in history["series"]

    holdings = {h["holder"]: h for h in data["holdings"]}
    assert set(holdings) == {"cb", "facilities"}
    [cb] = holdings["cb"]["currencies"]
    assert cb["amount"] == 3000 and cb["book_value"] == 2900
    assert cb["value"] == 3000 * round(rate["rate"] * 10000) // 10000
    assert holdings["facilities"]["name"] == "商社など（合計）"
    assert data["nonresident"] == [
        {
            "island": second.id,
            "name": second.name,
            "gov": 1234,
            "cb": 0,
            "facilities": 0,
            "total": 1234,
        }
    ]

    client.logout()
    data = client.get(f"/api/islands/{own.id}/fx?from=0").json()
    assert data["mine"] is False and data["rates"]
    assert "holdings" not in data and "nonresident" not in data
    assert data["history"]["from"] == 0


# --- 画面 ---------------------------------------------------------------------------------


def test_fx_page_shows_the_traders_deposit_in_the_reserves(client, world):
    """中央銀行の外貨のうち、計画経済の国営の商社の預かり（FX-83。中央銀行は使わない）を分けて出す。
    手元にない分（貸し出し中）は入れない。預かりがなければ、今までどおり。"""
    own, second, _ = _trading_world(client)
    page, note = f"/islands/{own.id}/fx/", "うち国営の商社の預かり"

    def held(deposit):
        ext = m.Island.objects.get(pk=own.pk).ext
        ext["trade"]["fx"] = {"cb": {str(second.id): [3000, 2900]}}
        claims = {"fac:1": {str(second.id): deposit}} if deposit else {}
        ext.setdefault("plan", {})["export"] = {"deposit": claims}
        m.Island.objects.filter(pk=own.pk).update(ext=ext)
        [cb] = client.get(f"/api/islands/{own.id}/fx").json()["holdings"]
        [row] = cb["currencies"]
        assert row["amount"] == 3000
        return row.get("deposits"), client.get(page).content.decode()

    kept, html = held(1200)
    assert kept == 1200 and f"{note} 1,200" in html and "預かりは商社の物なので" in html
    assert held(5000)[0] == 3000
    kept, html = held(0)
    assert kept is None and note not in html and "預かりは商社の物なので" not in html


def test_fx_page_shows_the_treasury_run_traders_part_on_its_own_row(client, world):
    """政府の外貨を、国庫直轄の商社の分と分けて持つ島（FX-115）では、その分を政府の次の行に出す。
    外国の国庫直轄の商社が持つ自国通貨は、商社などに数える。"""
    own, second, _ = _trading_world(client)
    ext = m.Island.objects.get(pk=own.pk).ext
    ext["trade"]["fx"] = {
        "cb": {str(second.id): [3000, 2900]},
        "gov": {str(second.id): [500, 500]},
        "gov:trade": {str(second.id): [700, 690]},
    }
    m.Island.objects.filter(pk=own.pk).update(ext=ext)
    name = ledger.nonresident_account(ledger.nonresident(second.id, "gov:trade"))
    Account.objects.create(island=own, name=name, balance=90)
    data = client.get(f"/api/islands/{own.id}/fx").json()
    [row] = data["nonresident"]
    assert (row["gov"], row["facilities"]) == (0, 90)
    rows = data["holdings"]
    assert [(r["holder"], r["name"], r["currencies"][0]["amount"]) for r in rows] == [
        ("gov", "政府", 500),
        ("gov:trade", "政府（国庫直轄の商社の分）", 700),
        ("cb", "中央銀行（外貨準備）", 3000),
    ]
    page = client.get(f"/islands/{own.id}/fx/").content.decode()
    assert "政府（国庫直轄の商社の分）" in page


# 貿易の入口のタブ（W-247）と、持ち主に出す命令の欄
TRADE_TAB_ORDERS = {
    "trade": ("propose_contract",),
    "trade/contracts": ("accept_contract", "cancel_contract", "set_tariff", "send_aid"),
    "trade/blocs": ("leave_bloc", "create_bloc"),
    "trade/fleet": ("set_ship_lending",),
    "trade/merchant": (),
}


@pytest.mark.parametrize("page", [*TRADE_TAB_ORDERS, "fx"])
def test_trade_pages_for_owner_and_others(client, world, page):
    own, _, _ = _trading_world(client)
    url = f"/islands/{own.id}/{page}/"
    res = client.get(url)
    assert res.status_code == 200 and res.context["mine"] is True
    html = res.content.decode()
    assert f'href="{url}" aria-current="page"' in html
    if page in TRADE_TAB_ORDERS:
        for kind in TRADE_TAB_ORDERS[page]:
            assert f'data-order="{kind}"' in html, (page, kind)
        if TRADE_TAB_ORDERS[page]:
            assert 'id="orders"' in html and 'data-heading="貿易の命令"' in html
    if page == "trade":
        # よく使う契約の申し込みは打てる手の箱に（W-247 (7)）
        assert 'class="panel action-box" id="actions"' in html
    elif page == "trade/contracts":
        # 買う側として受ける契約には、届いた物の行き先を選ぶ欄が付く
        assert '<select name="delivery"' in html and "届いた物は国の倉庫に置く" in html
        # 条件の変更の申し込み欄は、有効な契約にだけ出る（この世界の契約は申し込み中）
        assert 'data-order="propose_contract_change"' not in html
    elif page == "trade/merchant":
        assert 'id="merchant"' in html
    elif page == "fx":
        assert 'id="holdings"' in html and f'data-names="fx.volume.{own.id + 1}"' in html
    client.logout()
    res = client.get(url)
    assert res.status_code == 200 and res.context["mine"] is False
    html = res.content.decode()
    assert "他国の島のため" in html and 'id="orders"' not in html
    assert "data-order=" not in html and 'id="holdings"' not in html


def test_fx_page_starts_with_the_currencies_in_use(client, world):
    """UI-130（掲示板 t/25 #195）: 為替の画面は、使っている通貨（貿易圏の決済通貨と契約の通貨）の
    レートとグラフだけを初めに出し、ほかの通貨はたたんでおく。"""
    own, second, third = _trading_world(client)
    turn = own.world.turn
    others = [third.id, *range(third.id + 100, third.id + 145)]  # 島のない番号も「通貨 n」と出る
    for key in others:
        own.stats.update_or_create(turn=turn, name=f"fx.{key}", defaults={"value": 1.5})
    res = client.get(f"/islands/{own.id}/fx/")
    currencies = res.context["chart_currencies"]
    assert [c["id"] for c in currencies] == [second.id, *others]
    assert [c["id"] for c in currencies if c["used"] and c["shown"]] == [second.id]
    html = res.content.decode()
    picker = html[html.index('id="chart-currencies"') : html.index("</fieldset>")]
    front, folded = picker.split("<details>")
    assert front.count("checkbox") == 1 and f'value="{second.id}"' in front and " checked>" in front
    assert folded.count("checkbox") == len(others) and "checked" not in folded
    assert f"ほかの通貨を選ぶ（{len(others)}）" in folded
    assert f'data-volume="{second.id}" data-names="fx.volume.{second.id}">' in html
    for key in others:
        assert f'data-volume="{key}" data-names="fx.volume.{key}" hidden>' in html
    # レートの表も、使っている通貨だけを初めに出す
    rates = res.context["fx"]["rates"]
    assert [r["currency"] for r in res.context["rates_used"]] == [second.id]
    idle = [r["currency"] for r in rates if not r["uses"]]
    assert [r["currency"] for r in res.context["rates_idle"]] == idle
    assert ('<details class="idle-rates">' in html) is bool(idle)


def test_fx_page_opens_the_picker_when_no_currency_is_in_use(client, world):
    """使っている通貨が 1 つも無い国では、選べる物がたたんだ中にしかないので、初めから開いておく
    （ネオンの見直し #9945）。"""
    _, second, third = _trading_world(client)
    third.stats.update_or_create(
        turn=third.world.turn, name=f"fx.{second.id}", defaults={"value": 1.5}
    )
    res = client.get(f"/islands/{third.id}/fx/")
    assert [(c["id"], c["used"]) for c in res.context["chart_currencies"]] == [(second.id, False)]
    html = res.content.decode()
    picker = html[html.index('id="chart-currencies"') : html.index("</fieldset>")]
    assert "<details open>" in picker and "checked" not in picker
    assert "見たい通貨を選ぶ" in picker and "選んであります" not in picker


def test_fx_charts_fit_in_one_read_of_the_series(client, world):
    """UI-130: 為替の画面のグラフが頼む統計の名前は、選べる通貨をいっぱいに選んでも、系列の API が
    1 回に読む数に収まる（前は国が 26 を超えると、後ろのグラフが黙って空になった）。"""
    own, second, _ = _trading_world(client)
    html = client.get(f"/islands/{own.id}/fx/").content.decode()
    charts = html[html.index('id="charts"') :]
    parts = re.findall(r'data-names="([^"]*)"', charts)
    names = {n for part in parts for n in part.split(",") if n}
    whole = {n for n in names if not n.startswith("fx.volume.")}
    per_currency = 1 + len(re.findall(r'data-currencies="', charts))  # 売買量は通貨ごとの 1 枚
    assert per_currency == 4 and f"fx.volume.{second.id}" in names
    total = len(whole) + per_currency * trade_views.CHART_CURRENCIES
    assert total <= reports.MAX_NAMES and total <= reports.MAX_SERIES
    assert f'data-limit="{trade_views.CHART_CURRENCIES}"' in charts


def test_chart_currencies_open_at_most_the_limit(world, monkeypatch):
    """使っている通貨が上限より多くても、初めに出すのは上限まで。残りも使っている通貨として前に並ぶ。"""
    island = m.Island.objects.order_by("id").first()
    count = trade_views.CHART_CURRENCIES + 3
    monkeypatch.setattr(
        trade_views, "rate_names", lambda _: [f"fx.{n}" for n in range(1, count + 2)]
    )
    rates = [
        {"currency": n, "name": f"通貨{n}", "uses": ["契約"] if n > 1 else []}
        for n in range(1, count + 2)
    ]
    got = trade_views.chart_currencies(island, {"rates": rates, "cross": []})
    assert [c["id"] for c in got] == [*range(2, count + 2), 1]
    assert sum(c["shown"] for c in got) == trade_views.CHART_CURRENCIES
    assert sum(c["used"] for c in got) == count


def test_the_trader_table_shows_each_bloc_an_import_is_split_over(client, world, monkeypatch):
    """輸入の注文をいくつもの圏に分ける財（FX-108）は、商社の表（画面・JSON API・MCP で同じ中身）
    に、圏ごとの狙う量を出す。1 つの圏で足りる財と、切り替えが切のとき（切に戻した最初のターンは、
    分ける圏が財に残っている）は、今までどおり圏の名前だけ。"""
    from hakoniwa_core.trade import KEY, traders
    from server.web.templatetags.display_tags import qty

    trade = get_game().config.raw["trade"]
    monkeypatch.setitem(trade, "fresh_bloc_choice", True)
    monkeypatch.setitem(trade, "second_bloc_import", True)
    own, _, _ = _trading_world(client)
    w = m.World.objects.get()
    [first] = w.ext[KEY]["blocs"]
    w.ext[KEY]["blocs"].append({**first, "id": 2, "name": "南の圏"})
    w.save()
    url = f"/api/islands/{own.id}/trade"
    number = client.get(url).json()["traders"][0]["number"]
    row = m.Facility.objects.get(island=own, number=number)
    steel = {"dir": "m", "x": 0, "m": 4_000, "held": [0, 0], "transit": 0, "age": 0, "bm": 1}
    row.economy["trade"] = {
        "goods": {
            "steel": {**steel, traders.SOURCES: [[1, 600], [2, 9_000]]},  # 1,000 と 3,000
            "wood": {**steel, traders.SOURCES: [[1, 5_000], [2, 9_000]]},  # 1 つの圏で足りる
        }
    }
    row.save()
    goods = {g["good"]: g for g in client.get(url).json()["traders"][0]["goods"]}
    parts = goods["steel"]["sources"]
    assert [(p["bloc"], p["bloc_name"]) for p in parts] == [(1, "北の圏"), (2, "南の圏")]
    assert sum(p["target"] for p in parts) == goods["steel"]["target"]
    assert parts[1]["target"] == 3 * parts[0]["target"]
    assert goods["wood"]["sources"] == [] and goods["wood"]["bloc_name"] == "北の圏"
    html = client.get(f"/islands/{own.id}/trade/fleet/").content.decode()
    shown = [f"{p['bloc_name']} {qty(p['target'])}" for p in parts]
    assert "<br>".join(shown) in html
    monkeypatch.setitem(trade, "second_bloc_import", False)
    goods = {g["good"]: g for g in client.get(url).json()["traders"][0]["goods"]}
    assert goods["steel"]["sources"] == [] and goods["steel"]["bloc_name"] == "北の圏"


def test_help_tells_of_the_second_bloc_only_with_the_switches(client, world, monkeypatch):
    """2 つ目の圏にも注文する（FX-108）は、2 つの切り替えがどちらも入のときだけ手引きに出す。"""
    text = "一番よい圏で買いきれないと見込んだ分を、次によい圏に注文します"
    trade = get_game().config.raw["trade"]
    for fresh, second in ((False, False), (True, False), (False, True), (True, True)):
        monkeypatch.setitem(trade, "fresh_bloc_choice", fresh)
        monkeypatch.setitem(trade, "second_bloc_import", second)
        assert (text in client.get("/help/").content.decode()) is (fresh and second)


def test_help_tells_of_whole_cargoes_only_with_the_switch(client, world, monkeypatch):
    """圏の荷は最低 1 単位（MK-53）は、切り替えが入の世界だけ手引きに出す。"""
    trade = get_game().config.raw["trade"]
    for least, shown in ((0, None), (1, "1 単位"), (0.5, "0.5 単位")):
        monkeypatch.setitem(trade, "min_shipment", least)
        page = client.get("/help/").content.decode()
        assert ("貿易圏の市場で売り買いする荷は" in page) is (shown is not None)
        if shown:
            assert f"荷は、{shown}（" in page and "（自分で航海して届く船を除く）" in page


def test_every_import_shortfall_reason_has_a_name():
    """商社が輸入の狙う量を買えなかったわけ（貿易の段の WHY_*）は、どれも貿易の画面に名前がある。"""
    from hakoniwa_core.modules import trade as trade_stage

    reasons = {v for k, v in vars(trade_stage).items() if k.startswith("WHY_")}
    assert reasons and reasons == set(trade_views.WHY_NAMES)


def test_trade_screen_shows_both_reasons_when_the_order_also_went_unfilled():
    """W-308 案 4a: 注文を出す前のわけと、板寄せで約定しきらなかったわけが違えば、両方を出す。"""
    from hakoniwa_core.modules import trade as trade_stage

    cap = trade_views.WHY_NAMES[trade_stage.WHY_CAPACITY]
    sellers = trade_views.WHY_NAMES[trade_stage.WHY_SELLERS]
    both = {"why": trade_stage.WHY_CAPACITY, trade_stage.MARKET_WHY: trade_stage.WHY_SELLERS}
    text = trade_views._why_text(both)
    assert cap in text and sellers in text
    assert trade_views._why_text({"why": trade_stage.WHY_CAPACITY}) == cap
    same = {"why": trade_stage.WHY_SELLERS, trade_stage.MARKET_WHY: trade_stage.WHY_SELLERS}
    assert trade_views._why_text(same) == sellers


def test_island_pages_link_to_trade_and_fx(client, world):
    island = m.Island.objects.order_by("id").first()
    for url in (f"/islands/{island.id}/", f"/islands/{island.id}/finance/"):
        html = client.get(url).content.decode()
        assert f'href="/islands/{island.id}/trade/"' in html
    # 為替は入口「貿易」の中のタブ（UI-71）
    html = client.get(f"/islands/{island.id}/trade/").content.decode()
    assert f'href="/islands/{island.id}/fx/"' in html
    assert client.get(f"/islands/{island.id}/trade/").status_code == 200
    assert client.get(f"/islands/{island.id}/fx/").status_code == 200
    # 島を作った時点で港と商社が置かれるので、最初の更新の前から貿易は始まっている（W-140）
    assert client.get(f"/api/islands/{island.id}/trade").json()["started"] is True


def test_help_explains_trade_and_fx(client, world):
    config = get_game().config
    html = client.get("/help/").content.decode()
    assert "<h2>貿易と為替</h2>" in html
    assert f"{config.get('foreign_merchant.turns')} ターンのあいだ" in html
    assert f"{config.get('foreign_merchant.taper_from')} ターンを過ぎると" in html
    assert f"1ターンに {config.get('fx.band') * 100:g}% までしか動きません" in html
    assert "二国間契約の申し込み" in html  # 命令の表は定義データから


def test_help_has_two_guides(client, world):
    """ふつうの手引きと箱庭民向けの手引きがあり、互いにリンクし、更新の間隔が出る（W-149）。"""
    config = get_game().config
    hours = f"{config.get('turn.interval_minutes') / 60:g}"
    general = client.get("/help/").content.decode()
    hakoniwa = client.get("/help/hakoniwa/").content.decode()
    assert "/help/hakoniwa/" in general
    assert '<a href="/help/topics/">詳しい決まりを知りたい方は' in hakoniwa
    assert f"{hours} 時間おき" in general and f"{hours} 時間おき" in hakoniwa


# --- 命令の説明と統計の表示名 ---------------------------------------------------------------

ISLAND_KEYS = ("currency", "approve", "to", "partner")  # 命令の中身のうち、島の番号を持つ項目


@pytest.mark.parametrize(
    ("kind", "payload", "text"),
    [
        ("create_bloc", {"name": "北の圏"}, "貿易圏を作る: 「北の圏」（誰でも入れる）"),
        ("create_bloc", {"name": "南", "open": False}, "貿易圏を作る: 「南」（加盟は承認制）"),
        ("join_bloc", {"bloc": 2}, "貿易圏に入る: 貿易圏 2 番"),
        ("leave_bloc", {"bloc": 2}, "貿易圏を抜ける: 貿易圏 2 番"),
        ("take_over_bloc", {"bloc": 2}, "貿易圏の代表を引き継ぐ: 貿易圏 2 番"),
        (
            "bloc_settings",
            {"bloc": 1, "open": False, "currency": 1, "approve": 2},
            "貿易圏の設定: 貿易圏 1 番 加盟は承認制・決済通貨をサンプル島1通貨に・"
            "サンプル島2の加盟を承認",
        ),
        ("transfer_bloc", {"bloc": 1, "to": 3}, "貿易圏の代表を譲る: 貿易圏 1 番 → サンプル島3"),
        (
            "propose_contract",
            {
                "partner": 2,
                "side": "buy",
                "good": "coal",
                "quantity": 2.5,
                "price": 900,
                "turns": 6,
            },
            "二国間契約の申し込み: サンプル島2に石炭を毎ターン 62.5 トン買う"
            "（1トン 36・自国通貨・6 ターン）",
        ),
        (
            "propose_contract",
            {
                "partner": 2,
                "side": "buy",
                "good": "coal",
                "quantity": 1,
                "price": 900,
                "turns": 6,
                "delivery": "warehouse",
            },
            "二国間契約の申し込み: サンプル島2に石炭を毎ターン 25 トン買う"
            "（1トン 36・自国通貨・6 ターン・届いた物は国の倉庫に置く）",
        ),
        (
            "propose_contract",
            {
                "partner": 2,
                "side": "buy",
                "good": "coal",
                "quantity": 1,
                "price": 900,
                "indefinite": True,
            },
            "二国間契約の申し込み: サンプル島2に石炭を毎ターン 25 トン買う"
            "（1トン 36・自国通貨・無期限）",
        ),
        ("accept_contract", {"contract": 4}, "二国間契約を受ける: 契約 4 番"),
        (
            "accept_contract",
            {"contract": 4, "delivery": "market"},
            "二国間契約を受ける: 契約 4 番（届いた物は市場に出す）",
        ),
        ("cancel_contract", {"contract": 4}, "二国間契約をやめる: 契約 4 番"),
        ("set_ship_lending", {"lend": False}, "船の貸し出し: 貸さない"),
        ("set_ship_lending", {"lend": True}, "船の貸し出し: 貸す"),
    ],
)
def test_describe_trade_orders(world, kind, payload, text):
    # 島の番号は「サンプル島n」の n で書き、本当の番号に置き換える
    # （PostgreSQL では、テストごとに番号が 1 から始まるとは限らない）
    payload = {
        key: m.Island.objects.get(name=f"サンプル島{value}").id if key in ISLAND_KEYS else value
        for key, value in payload.items()
    }
    assert display.describe_order(kind, payload) == text


def test_describe_bloc_orders_by_name(world):
    """貿易圏が世界の貿易の状態にあれば、命令の説明は番号でなく名前で出す。"""
    world.ext = {**(world.ext or {}), "trade": {"blocs": [{"id": 2, "name": "北の圏"}]}}
    world.save()
    assert display.describe_order("join_bloc", {"bloc": 2}) == "貿易圏に入る: 「北の圏」"
    assert display.describe_order("leave_bloc", {"bloc": 3}) == "貿易圏を抜ける: 貿易圏 3 番"


def test_currencies_with_the_same_name_show_the_country(world):
    """通貨の名前が重なる島は、国名を前に付けて見分ける（重ならない通貨はそのまま）。"""
    first, second, third = m.Island.objects.order_by("id")
    for island, currency in ((first, "クレジット"), (second, "クレジット"), (third, "ドル")):
        island.names = {**(island.names or {}), "currency": currency}
        island.save()
    assert display.currency_name(first.id) == f"{first.name}のクレジット"
    assert display.currency_name(third.id) == "ドル"
    entries = trade_views.directory(world)
    assert entries[second.id]["currency"] == f"{second.name}のクレジット"
    assert entries[third.id]["currency"] == "ドル"


@pytest.mark.parametrize("path", ["check", "items", "replace"])
def test_duplicate_bloc_name_is_refused_before_queueing(client, world, path):
    island = _own_island(client)
    run_turn(force=True)
    world.refresh_from_db()
    world.ext["trade"]["blocs"] = [{"id": 1, "name": "Sea A"}]
    world.save()
    url = f"/api/islands/{island.id}/orders"
    order = {"kind": "create_bloc", "payload": {"name": "　ＳＥＡ  a "}}
    reason = display.message("reason_bloc_name_taken")
    if path == "replace":
        response = client.put(url, {"orders": [order]}, content_type="application/json")
        assert response.status_code == 400
        assert response.json()["errors"][0]["text"] == reason
    else:
        response = client.post(f"{url}/{path}", order, content_type="application/json")
        if path == "check":
            assert response.status_code == 200
            assert not response.json()["ok"] and response.json()["text"] == reason
        else:
            assert response.status_code == 400
            assert response.json()["error"] == reason
    assert not island.orders.filter(kind="create_bloc").exists()


def test_trade_orders_are_accepted(client, world):
    """貿易の命令はどれも並べられる（決められるかは貿易の段で決まり、ログに出る）。"""
    island = _own_island(client)
    other = m.Island.objects.exclude(pk=island.pk).order_by("id").first()
    orders = [
        ("create_bloc", {"name": "北の圏", "open": True}),
        ("join_bloc", {"bloc": 1}),
        ("bloc_settings", {"bloc": 1, "currency": island.id}),
        ("transfer_bloc", {"bloc": 1, "to": other.id}),
        ("take_over_bloc", {"bloc": 1}),
        ("leave_bloc", {"bloc": 1}),
        (
            "propose_contract",
            {
                "partner": other.id,
                "side": "sell",
                "good": "coal",
                "quantity": 1,
                "price": 1,
                "turns": 3,
            },
        ),
        ("accept_contract", {"contract": 1}),
        ("cancel_contract", {"contract": 1}),
        ("propose_contract_change", {"contract": 1, "quantity": 2}),
        ("accept_contract_change", {"change": 1}),
        ("refuse_contract_change", {"change": 2, "note": "今の条件のままで"}),
    ]
    # 圏を抜ける・契約をやめるは戻せない命令なので、確かめた印を付ける（UI-75）
    body = {"orders": [{"kind": k, "payload": p} for k, p in orders], "confirm": True}
    res = client.put(f"/api/islands/{island.id}/orders", body, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    assert res.json()["warnings"] == []
    bad = {"orders": [{"kind": "bloc_settings", "payload": {"bloc": 1}}]}  # 変える項目がない
    res = client.put(f"/api/islands/{island.id}/orders", bad, content_type="application/json")
    assert res.status_code == 400


def test_stat_labels_for_trade_and_fx(world):
    island = m.Island.objects.order_by("id").first()
    currency = island.names["currency"]
    assert reports.stat_label(f"fx.{island.id}") == (
        f"為替レート（{currency} 1 が自国通貨でいくらか）",
        "fx",
    )
    assert reports.stat_label(f"fx.volume.{island.id}")[0] == f"為替の売買量（{currency}の額）"
    assert reports.stat_label(f"fx.dealt.{island.id}")[0].startswith("中央銀行が買った外貨")
    assert reports.stat_label("fx.holdings")[1] == "money"
    assert reports.stat_label("trade.balance") == ("貿易収支（輸出 − 輸入）", "money")
    assert reports.stat_label("fx.unknown") == ("fx.unknown", "")
    assert display.stat_text("fx.2", 1.5, "fx") == "1.5000"
    assert display.stat_text("ships", 2.0, " 隻") == "2 隻"


def test_chartered_and_lent_ships_on_the_trade_page(world):
    """運ぶ途中の荷に、ほかの国から借りた船ならその国を出し、ほかの国に貸した船で運ぶ荷は「貸した
    船」の行にする。船の貸し借りの運賃は統計の名前を持つ。"""
    islands = trade_views.directory(m.World.objects.get())
    a, b, c = sorted(islands)[:3]
    s = {
        "id": 7,
        "from": a,
        "to": b,
        "carrier": c,
        "kind": "bloc",
        "good": "coal",
        "batches": [[0, 1000]],
        "load": 1000,
        "loaded": 1,
        "arrive": 3,
    }
    [incoming] = trade_views.shipment_rows([s], b, islands)
    assert incoming["direction_name"] == "輸入" and incoming["carrier_name"] == islands[c]["name"]
    [lent] = trade_views.shipment_rows([s], c, islands)
    assert lent["direction"] == "lent" and lent["partner"] == b and not lent["carrier_name"]
    [outgoing] = trade_views.shipment_rows([{**s, "carrier": b}], a, islands)
    assert outgoing["direction_name"] == "輸出" and not outgoing["carrier_name"]
    assert reports.stat_label("trade.charter_income")[1] == "money"
    assert reports.stat_label("trade.charter_paid")[1] == "money"


def test_ships_on_order_show_on_the_trade_page_and_api(client, world):
    """島の造船所に前注文した輸送船（FX-60）は、持ち主の船団の欄と API に出る（LAN の世界では
    造船所のある島で船が足りなくなる時期に当たらないと出ないので、注文を置いて見る）。"""
    own, _, _ = _trading_world(client)
    config = get_game().config
    shipping = m.Facility.objects.get(island=own, kind=config.get("trade.shipping_facility"))
    used = set(m.Facility.objects.filter(island=own).values_list("x", "y"))
    x, y = next((x, y) for x in range(own.size) for y in range(own.size) if (x, y) not in used)
    number = m.Facility.objects.filter(island=own).order_by("-number").first().number + 1
    order = {"buyer": shipping.number, "payer": f"fac:{shipping.number}", "item": "", "qty": 2000}
    order.update({"built": 0, "price": 1000, "paid": 400, "placed": 1, "due": 9})
    m.Facility.objects.create(
        island=own,
        number=number,
        kind="shipyard",
        x=x,
        y=y,
        built=True,
        economy={"ship_orders": [order]},
    )
    data = client.get(f"/api/islands/{own.id}/trade").json()
    assert data["fleet"]["shipping"]["on_order"] == 2
    html = client.get(f"/islands/{own.id}/trade/fleet/").content.decode()
    assert "島の造船所に 2 隻を注文しています。" in html


def test_help_explains_how_traders_price_imported_goods(client, world):
    """手引き（FX-63〜FX-67）: 輸入した物の売り値の下限・持つ量・持ちすぎの分の値下げを書く。"""
    html = client.get("/help/").content.decode()
    assert "今仕入れ直したときの値" in html
    assert "「持つ量」（貿易の画面の商社の表）" in html


def test_help_explains_the_food_merchant_for_a_famine(client, world):
    """手引き（W-239）: 備蓄を輸入で積むことと、物がないときの海外の食料商人（FX-73）を書く。"""
    html = client.get("/help/").content.decode()
    assert "商社の輸入で備蓄を積み増します" in html
    assert "貿易圏に入っていない島にも、上の期間を過ぎた後にも来ます" in html


def test_an_indefinite_contract_row_can_be_cancelled_and_shows_no_end():
    """無期限の契約（FX-68）の行: 終わりのターンは出さず、いつでもやめられる。やめる命令の後は
    終わりのターンが出て、もうやめる命令は出せない。"""
    islands = {1: {"name": "A", "currency": "a"}, 2: {"name": "B", "currency": "b"}}
    c = {
        "id": 7,
        "seller": 2,
        "buyer": 1,
        "proposer": 1,
        "good": "coal",
        "qty": 1000,
        "price": 10,
        "currency": 1,
        "turns": None,
        "indefinite": True,
        "state": "active",
        "created": 3,
        "start": 4,
        "end": None,
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": "market",
    }
    [row] = trade_views.contract_rows([c], 1, 500, islands)
    assert row["indefinite"] and row["end"] is None and row["turns"] is None
    assert row["active"] and row["can_cancel"]
    c["end"] = 504
    [row] = trade_views.contract_rows([c], 1, 500, islands)
    assert row["end"] == 504 and not row["can_cancel"]


def test_contract_change_form_only_for_changeable_active_contracts():
    """条件の変更の申し込み欄（FX-70）: 有効で、物の援助でも条約の契約でもなく、やめる命令も
    出ていない契約にだけ出す（core の propose_change の判定に合わせる）。"""
    islands = {1: {"name": "A", "currency": "a"}, 2: {"name": "B", "currency": "b"}}
    base = {
        "id": 7,
        "seller": 2,
        "buyer": 1,
        "proposer": 1,
        "good": "coal",
        "qty": 1000,
        "price": 10,
        "currency": 1,
        "turns": 12,
        "state": "active",
        "created": 3,
        "start": 4,
        "end": 16,
        "delivered": 0,
        "paid": 0,
        "short": 0,
        "delivery": "market",
    }

    def flag(**over):
        [row] = trade_views.contract_rows([{**base, **over}], 1, 500, islands)
        return row["can_propose_change"]

    assert flag() is True
    assert flag(state="proposed") is False
    assert flag(state="ended") is False
    assert flag(aid=True) is False
    assert flag(treaty=1) is False
    assert flag(cancelled_by=1) is False


def test_contract_change_form_on_an_active_contract(client, world):
    """有効な契約にはページ下に変更の申し込み欄が出て、送ると propose_contract_change が入り、
    次のターンに自分の変更の申し込みとして契約の行に出る。"""
    own, second, _ = _trading_world(client)
    body = {"orders": [{"kind": "accept_contract", "payload": {"contract": 1}}]}
    res = client.put(f"/api/islands/{own.id}/orders", body, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    run_turn(force=True)

    [contract] = client.get(f"/api/islands/{own.id}/trade").json()["contracts"]
    assert contract["state"] == "active" and contract["can_propose_change"] is True
    html = client.get(f"/islands/{own.id}/trade/contracts/").content.decode()
    assert 'data-order="propose_contract_change"' in html
    for name in ("contract", "quantity", "price", "turns", "indefinite"):
        assert f'name="{name}"' in html
    # 変更の申し込み欄は表の中ではなく、ページ下の「二国間契約の変更」の欄にあり、
    # 表の契約番号からその契約の欄へアンカーで飛べる
    assert "<h2>二国間契約の変更</h2>" in html
    assert 'id="contract-change-1"' in html
    assert 'href="#contract-change-1"' in html
    assert html.index('data-order="propose_contract_change"') > html.index("</table>")

    body = {
        "orders": [
            {
                "kind": "propose_contract_change",
                "payload": {"contract": 1, "quantity": 3, "price": 600},
            }
        ]
    }
    res = client.put(f"/api/islands/{own.id}/orders", body, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    assert res.json()["warnings"] == []
    order = Order.objects.get(island=own, kind="propose_contract_change", status="pending")
    # API は見せる単位で受け取る（石炭は 25 倍）: 量 3・値段 600 は計算の単位に直って保存される
    assert order.payload == {"contract": 1, "quantity": 0.12, "price": 15000}

    run_turn(force=True)
    [contract] = client.get(f"/api/islands/{own.id}/trade").json()["contracts"]
    [change] = contract["changes"]
    assert change["mine"] is True and change["quantity"] == 3.0 and change["price"] == 600


def test_contract_change_from_the_screen_keeps_its_values_and_can_be_answered(client, world):
    """画面の欄から送る変更の申し込み（G-1）: 欄の値は文字列で、trade.js が形を直してから
    1 件ずつの入り口へ送る。見せる単位（石炭は 25 倍）の量 400・値段 33,000 がずれない値で
    保存され、相手の変更を受ける命令が列に入り、受けた変更が契約に効くところまでを通す。次に届いた
    変更は断れて、すぐ消える（FX-119）。"""
    own, second, _ = _trading_world(client)
    body = {"orders": [{"kind": "accept_contract", "payload": {"contract": 1}}]}
    res = client.put(f"/api/islands/{own.id}/orders", body, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    run_turn(force=True)

    items = f"/api/islands/{own.id}/orders/items"
    res = client.post(
        items,
        {
            "kind": "propose_contract_change",
            "payload": {"contract": 1, "quantity": 400, "price": 33000},
        },
        content_type="application/json",
    )
    assert res.status_code == 200, res.content.decode()
    order = Order.objects.get(island=own, kind="propose_contract_change", status="pending")
    # 財は契約（石炭）から引き、計算の単位に直って保存される（量は 25 分の 1、値段は 25 倍）
    assert order.payload == {"contract": 1, "quantity": 16.0, "price": 825000}

    run_turn(force=True)
    [contract] = client.get(f"/api/islands/{own.id}/trade").json()["contracts"]
    [change] = contract["changes"]
    assert change["mine"] is True and change["quantity"] == 400 and change["price"] == 33000

    # 相手（売り手）が自分の変更を出す（core へは計算の単位のまま: 量 8・値段 500,000）
    Order.objects.create(
        island=second,
        seq=1,
        kind="propose_contract_change",
        payload={"contract": 1, "quantity": 8, "price": 500000},
    )
    run_turn(force=True)
    [contract] = client.get(f"/api/islands/{own.id}/trade").json()["contracts"]
    [theirs] = [c for c in contract["changes"] if not c["mine"]]
    assert theirs["quantity"] == 200 and theirs["price"] == 20000

    # 受ける命令: 変更の番号は整数で送る（文字列のままだと reason_invalid_payload で 400 になり、
    # 命令が列に入らなかった）
    res = client.post(
        items,
        {"kind": "accept_contract_change", "payload": {"change": theirs["id"]}},
        content_type="application/json",
    )
    assert res.status_code == 200, res.content.decode()
    assert Order.objects.filter(
        island=own, kind="accept_contract_change", status="pending"
    ).exists()

    run_turn(force=True)
    [contract] = client.get(f"/api/islands/{own.id}/trade").json()["contracts"]
    assert contract["quantity"] == 200 and contract["price"] == 20000
    assert contract["changes"] == []

    # 断る: 届いた変更の横に「変更を受ける」と「変更を断る」が並ぶ。断ると次の更新で消え、前の
    # 条件のまま続く
    Order.objects.create(
        island=second, seq=1, kind="propose_contract_change", payload={"contract": 1, "price": 1}
    )
    run_turn(force=True)
    [contract] = client.get(f"/api/islands/{own.id}/trade").json()["contracts"]
    [theirs] = contract["changes"]
    html = client.get(f"/islands/{own.id}/trade/contracts/").content.decode()
    for kind, label in (("accept", "変更を受ける"), ("refuse", "変更を断る")):
        form = html.split(f'data-order="{kind}_contract_change">')[1].split("</form>")[0]
        assert f'name="change" value="{theirs["id"]}"' in form and label in form
    order = {"kind": "refuse_contract_change", "payload": {"change": theirs["id"]}}
    res = client.post(items, order, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    pending = Order.objects.get(island=own, kind="refuse_contract_change", status="pending")
    assert display.describe_order(pending.kind, pending.payload).endswith(
        f": 変更 {theirs['id']} 番"
    )
    run_turn(force=True)
    [contract] = client.get(f"/api/islands/{own.id}/trade").json()["contracts"]
    assert contract["changes"] == [] and contract["price"] == 20000
    log = client.get(f"/islands/{own.id}/log/").content.decode()
    assert f"条件の変更の申し込み（{theirs['id']}番）を断りました" in log


def test_help_explains_the_export_plan_and_shop_prices(client, world):
    """手引き（PL-62・FX-76・FX-77・MK-42）: 輸出の計画と、店の付け値（粗利と上限）を書く。"""
    config = get_game().config
    html = client.get("/help/").content.decode()
    assert "輸出の計画（計画経済）" in html
    assert "命令「輸出の計画」" in html
    assert "原料と部品・消費財の輸入に蓄えを使いません" in html
    assert f"{config.get('retail.markup') * 100:g}% の粗利を乗せた値札" in html
    assert f"屋台の値段の {config.get('retail.posted_cap') * 100:g}% まで" in html

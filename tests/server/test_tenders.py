"""入札（W-268）の画面と API: 受付中の入札は誰にでも、札は自分の札だけ見え、落とした国と値段は
誰にでも見える。命令の API で出せ、命令の説明と手引きがある。"""

from __future__ import annotations

import json

import pytest
from django.contrib.auth.models import User
from django.test import Client

from server.accounts import keys
from server.turns.services import run_turn
from server.web import display
from server.world import models as m
from tests.server.test_ai_parity import _tool
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db


def _tender_world(client) -> tuple[m.Island, m.Island, m.Island, int, Client, Client]:
    """持ち主の島が石炭の入札を命令の API で出し、ほかの2島が札を入れた世界（締め切りの前）。"""
    own = _own_island(client)
    second, third = m.Island.objects.exclude(pk=own.pk).order_by("id")
    second.owner = User.objects.create_user("tender-bidder")
    second.save(update_fields=["owner"])
    _, token = keys.issue(second.owner, "tender")
    ai = Client(HTTP_AUTHORIZATION=f"Bearer {token}")
    third.owner = User.objects.create_user("tender-winner")
    third.save(update_fields=["owner"])
    other_browser = Client()
    other_browser.force_login(third.owner)
    run_turn(force=True)  # 移し替えの段が港・海運業・商社を置く
    tender = {"good": "coal", "quantity": 2, "turns": 6, "cap": 40, "deadline": 2}
    body = {"orders": [{"kind": "open_tender", "payload": tender}]}
    res = client.put(f"/api/islands/{own.id}/orders", body, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    run_turn(force=True)
    data = client.get(f"/api/islands/{own.id}/trade").json()
    [row] = data["tenders"]["open"]
    assert row["mine"] and row["cap"] == 40 and row["quantity"] == 2.0
    tender_id = row["id"]
    # 値段は見せる単位で書く（石炭の上限 40 は、計算の単位では 1000。札の下限は 7 割の 28）
    added = json.loads(
        _tool(
            ai,
            "add_order",
            kind="bid_tender",
            payload={"tender": tender_id, "good": "coal", "price": 34.04},
        )
    )
    assert added["orders"][0]["payload"]["price"] == 34.04
    payload = {"tender": tender_id, "good": "coal", "price": 30}
    res = other_browser.post(
        f"/api/islands/{third.id}/orders/items",
        {"kind": "bid_tender", "payload": payload},
        content_type="application/json",
    )
    assert res.status_code in (200, 201), res.content
    assert "bid_tender" not in str(client.get(f"/api/islands/{second.id}/orders").json())
    run_turn(force=True)
    return own, second, third, tender_id, ai, other_browser


def test_bids_are_hidden_and_the_winner_is_shown_to_everyone(client, world):
    own, second, third, tender_id, ai, other_browser = _tender_world(client)
    mine = client.get(f"/api/islands/{own.id}/trade").json()["tenders"]
    [row] = mine["open"]
    assert row["id"] == tender_id and row["my_bid"] is None and row["can_withdraw"]
    assert "bids" not in row  # 出した国にも札は見せない
    path = f"/api/islands/{second.id}/trade"
    theirs = json.loads(_tool(ai, "report", page="trade", island=second.id))["tenders"]
    assert theirs == ai.get(path).json()["tenders"]
    [row] = theirs["open"]
    assert row["my_bid"] == 34.04 and row["can_bid"] and not row["mine"]
    assert row["can_withdraw_bid"]
    assert row["delivery_name"] == ""  # 届いた物の行き先は出した国だけに見せる
    public = client.get(path).json()["tenders"]
    [row] = public["open"]
    assert row["id"] == tender_id and row["my_bid"] is None and not row["can_bid"]
    assert not row["can_withdraw"] and not row["can_withdraw_bid"]
    assert "bids" not in row
    html = client.get(f"/islands/{second.id}/trade/contracts/").content.decode()
    assert 'id="tenders"' in html and 'data-order="bid_tender"' not in html
    html = other_browser.get(f"/islands/{third.id}/trade/contracts/").content.decode()
    assert 'data-order="bid_tender"' in html
    # 締め切りのターンに、いちばん安い札の国と結ぶ
    run_turn(force=True)
    mine = client.get(f"/api/islands/{own.id}/trade").json()
    [result] = mine["tenders"]["results"]
    assert result["winner"] == third.id and result["price"] == 30
    contract = next(c for c in mine["contracts"] if c["tender"] == tender_id)
    assert contract["partner"] == third.id and contract["side"] == "buy"
    assert contract["can_set_delivery"] and not contract["can_propose_change"]
    [public_result] = client.get(path).json()["tenders"]["results"]
    assert public_result["winner_name"] == result["winner_name"]
    assert public_result["price"] == result["price"]
    # 札は、実行した後も札を入れた国だけに見える（命令の一覧とターンログ）
    second_orders = client.get(f"/api/islands/{second.id}/orders").json()
    assert "bid_tender" not in str(second_orders)
    bid_turn = mine["world_turn"] - 1
    log_path = f"/api/islands/{second.id}/log?to={bid_turn}"
    log = client.get(log_path).content.decode()
    assert "札を入れました" not in log and "tender_bid" not in log
    assert "bid_tender" not in log and "入札に札を入れる" not in log
    assert "札を入れました" in ai.get(log_path).content.decode()
    assert "札を入れました" in display.message(
        "tender_bid",
        tender=tender_id,
        buyer="島",
        good="coal",
        amount=2,
        turns=6,
        cap=1000,
        deadline=1,
        currency="通貨",
        price=850,
    )
    html = client.get(f"/islands/{own.id}/trade/contracts/").content.decode()
    assert 'id="tenders"' in html and 'data-order="open_tender"' in html
    assert f"入札 {tender_id}番で結んだ" in html


def test_bid_amounts_are_shown_in_the_bidders_own_currency(client, world):
    """札を入れる国には、上限・札の下限・自分の札を今のレートで自国の通貨にした額と、入力欄の
    レートが出る。出した国と、ログインしていない人には出ない（W-322④）。"""
    from hakoniwa_core.trade import fx as fxrates

    own, second, third, tender_id, ai, other_browser = _tender_world(client)
    path = f"/api/islands/{second.id}/trade"
    [row] = ai.get(path).json()["tenders"]["open"]
    here = display.island_for_naming(second)
    expected = fxrates.rate(here, own.id) / 10_000 if fxrates.has_rate(here, own.id) else None
    assert row["own_rate"] > 0 and row["own_estimate"] is (expected is None)
    if expected is not None:
        assert row["own_rate"] == pytest.approx(expected)
    assert row["own_cap"] == pytest.approx(row["cap"] * row["own_rate"])
    assert row["own_floor"] == pytest.approx(row["floor"] * row["own_rate"])
    assert row["own_my_bid"] == pytest.approx(34.04 * row["own_rate"])
    html = other_browser.get(f"/islands/{third.id}/trade/contracts/").content.decode()
    assert "data-own-rate=" in html and "tender-own-bid" in html and "自国の通貨で約" in html
    [mine] = client.get(f"/api/islands/{own.id}/trade").json()["tenders"]["open"]
    assert "own_rate" not in mine  # 出した国の通貨なので換算しない
    [public] = Client().get(path).json()["tenders"]["open"]
    assert "own_rate" not in public and "own_cap" not in public


def test_pending_penalty_is_private_and_links_to_its_decision_form(client, world):
    own = _own_island(client)
    payer = world.islands.exclude(id=own.id).first()
    world.ext = {
        **world.ext,
        "trade": {
            "tender_claims": [
                {
                    "id": 1,
                    "contract": 5,
                    "payer": payer.id,
                    "payee": own.id,
                    "amount": 10,
                    "currency": own.id,
                    "why": "goods",
                    "turn": 1,
                }
            ]
        },
    }
    world.save(update_fields=["ext"])
    trade_path = f"/api/islands/{own.id}/trade"
    trade = client.get(trade_path).json()
    [claim] = trade["tenders"]["claims_to_decide"]
    assert claim["contract"] == 5 and claim["collect_turn"] == 13
    [todo] = [row for row in trade["todo"] if row["kind"] == "tender_claim"]
    assert todo["url"] == f"/islands/{own.id}/trade/contracts/#tenders"
    html = client.get(f"/islands/{own.id}/trade/contracts/").content.decode()
    assert 'data-order="settle_tender_default"' in html
    assert Client().get(trade_path).json()["tenders"]["claims_to_decide"] == []


def test_describe_tender_orders(world):
    assert display.describe_order("cancel_tender", {"tender": 3}) == "入札を取り下げる: 入札 3 番"
    text = display.describe_order("settle_tender_default", {"contract": 5, "choice": "forgive"})
    assert "契約 5 番" in text and "許す" in text
    text = display.describe_order(
        "open_tender", {"good": "coal", "quantity": 2, "turns": 6, "cap": 40, "deadline": 2}
    )
    assert "石炭" in text and "上限" in text


def test_help_explains_tenders(client, world):
    html = client.get("/help/").content.decode()
    assert "一般競争入札" in html and "指名停止" in html

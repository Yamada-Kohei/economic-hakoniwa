"""ホームの「今月すべきこと」（UI-76・UI-77）と国のまとめの貿易の 1 行（W-247 (8)）。

もとからある値（止まった施設・品不足・失業率・破綻した銀行・条約の提案・二国間契約・貿易圏・体制の
選び直し・注意・次にすること）を DB に置き、ホーム・国の要約の JSON・MCP の summary に同じ並びで
出ること、急ぐ順・行き先・数の上限、持ち主だけに出すことを確かめる。
"""

from __future__ import annotations

import html
import json

import pytest
from django.core.cache import cache
from django.test import Client

from hakoniwa_core import facilities as fac
from hakoniwa_core.trade import KEY as TRADE_KEY
from server.accounts import keys
from server.game import get_game
from server.orders.models import Order
from server.web import display, overview, todo
from server.world import models as m
from server.world.repository import facility_from_row
from tests.server.test_ai_players import _keyed, _players, _set_turn, _tool
from tests.server.test_reports import _stats

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_calls():
    cache.clear()
    yield
    cache.clear()


def _summary(token: str, island: m.Island) -> dict:
    return _keyed(token).get(f"/api/islands/{island.id}/summary").json()


def _mcp(token: str, island: m.Island) -> dict:
    text, error = _tool(_keyed(token), "summary", island=island.id)
    assert not error, text
    return json.loads(text)


def _stop(row: m.Facility) -> None:
    row.built = True
    row.status = "workers"
    row.operating_rate = 0
    row.save()


def _signals(world, island: m.Island, other: m.Island) -> dict:
    """島に、今月すべきことの元になる値を 1 つずつ置く（建国から 1 年を過ぎた島）。"""
    _set_turn(world, overview.GUIDE_TURNS + 5)
    turn = world.turn
    farm = island.facilities.filter(kind="farm").order_by("number").first()
    _stop(farm)
    bank = island.facilities.filter(kind=get_game().config.get("banking.facility")).first()
    bank.economy = {**(bank.economy or {}), "failed": turn}
    bank.save()
    economy = island.economy or {}
    least = get_game().config.get("records.shortage")["turns"]
    # 続いたターン数の多い順。知らせのターン数に届かない財は出さない
    shortage = {"wood": least, "grain": least + 2, "coal": least - 1}
    island.economy = {**economy, "ext": {**economy.get("ext", {}), "shortage": shortage}}
    island.save(update_fields=["economy"])
    _stats(island, turn - 2, {"unemployment": 0.04})
    _stats(island, turn - 1, {"unemployment": 0.04 + todo.UNEMPLOYMENT_RISE})
    treaty = {
        "id": 7,
        "title": "不可侵条約",
        "parties": [other.id, island.id],
        "proposer": other.id,
        "clauses": [{"type": "non_aggression"}],
        "created": turn - 1,
        "state": "proposed",
    }
    contract = {
        "id": 3,
        "seller": other.id,
        "buyer": island.id,
        "proposer": other.id,
        "good": "wood",
        "qty": 50_000,
        "price": 20,
        "currency": other.id,
        "turns": 12,
        "state": "proposed",
        "created": turn - 1,
        "start": 0,
        "end": 0,
        "delivered": 0,
        "paid": 0,
        "short": 0,
    }
    ext = world.ext or {}
    world.ext = {
        **ext,
        "diplomacy": {"treaties": [treaty], "wars": []},
        TRADE_KEY: {**(ext.get(TRADE_KEY) or {}), "contracts": [contract]},
    }
    world.save(update_fields=["ext"])
    return {"farm": farm, "bank": bank, "treaty": treaty, "contract": contract}


def test_each_signal_is_a_row_in_urgency_order_with_a_link_to_act(world):
    """銀行・条約・契約・止まった施設・品不足・失業率の行が、決めた急ぐ順に並び、それぞれ打てる手の
    ある所へ飛ぶ。同じことを言う「注意」の件数の文は、1 件ずつの行に代わる。"""
    (owner, _, _), (island, other, _) = _players(world)
    made = _signals(world, island, other)
    _, token = keys.issue(owner)
    data = _summary(token, island)
    rows = data["todo"]
    kinds = [r["kind"] for r in rows]
    picked = [k for k in kinds if k in todo.RANK]
    assert picked == sorted(picked, key=todo.RANK.__getitem__)  # 急ぐ順
    wanted = ["bank", "treaty", "contract", "stopped", "shortage", "shortage", "unemployment"]
    assert [k for k in kinds if k in set(wanted)] == wanted
    by_kind = {}
    for r in rows:
        by_kind.setdefault(r["kind"], []).append(r)
    base = f"/islands/{island.id}"
    farm, bank = made["farm"], made["bank"]
    assert by_kind["bank"][0]["url"] == f"{base}/facilities/{bank.number}/"
    assert "破綻" in by_kind["bank"][0]["text"]
    assert by_kind["treaty"][0]["url"] == f"{base}/diplomacy/#proposals"
    assert "不可侵条約" in by_kind["treaty"][0]["text"]
    assert by_kind["contract"][0]["url"] == f"{base}/trade/contracts/#contracts"
    assert other.name in by_kind["contract"][0]["text"]
    assert (
        "木材" in by_kind["contract"][0]["text"]
        and "こちらが買う" in by_kind["contract"][0]["text"]
    )
    assert "・期間 12 ターン）" in by_kind["contract"][0]["text"]  # 期間も書く（W-395）
    assert any(r["url"] == f"{base}/facilities/{farm.number}/" for r in by_kind["stopped"])
    assert [r["url"] for r in by_kind["shortage"]] == [
        f"{base}/market/grain/",
        f"{base}/market/wood/",
    ]
    assert by_kind["unemployment"][0]["url"] == f"{base}/fiscal/"
    assert all(r["link_text"] for r in rows if r["url"])
    # 件数だけの注意（止まった施設・条約の提案）は、今月すべきことでは 1 件ずつの行に代わる
    assert any("止まっている施設が" in a for a in data["alerts"])
    assert any("返事をしていない条約の提案" in a for a in data["alerts"])
    texts = [r["text"] for r in rows]
    assert not any(t.startswith(("止まっている施設が", "返事をしていない条約")) for t in texts)


def test_long_lists_are_capped_and_answered_orders_drop_rows(world):
    """止まった施設は CAP 件までと「ほか N か所」の 1 行。契約・条約・銀行は、返事や処理の命令を
    命令の列に入れたら出さない（条約の件数の注意も出さない）。"""
    (owner, _, _), (island, other, _) = _players(world)
    made = _signals(world, island, other)
    rows = list(island.facilities.exclude(kind__in=["housing", "bank"]).order_by("number"))
    for row in rows[: todo.CAP + 2]:
        _stop(row)
    stopped = overview.facility_state(island, True)["stopped_count"]
    assert stopped > todo.CAP
    _, token = keys.issue(owner)
    lines = [r for r in _summary(token, island)["todo"] if r["kind"] == "stopped"]
    assert len(lines) == todo.CAP + 1
    assert lines[-1]["text"] == f"ほかに止まっている施設が {stopped - todo.CAP} か所あります"
    assert lines[-1]["url"] == f"/islands/{island.id}/facilities/"

    bank = made["bank"]
    for seq, (kind, payload) in enumerate(
        [
            ("accept_contract", {"contract": made["contract"]["id"]}),
            ("refuse_treaty", {"treaty": made["treaty"]["id"]}),
            ("resolve_bank", {"x": bank.x, "y": bank.y, "method": "bailout"}),
        ],
        start=1,
    ):
        Order.objects.create(island=island, seq=seq, kind=kind, payload=payload)
    kinds = {r["kind"] for r in _summary(token, island)["todo"]}
    assert not kinds & {"contract", "treaty", "bank"}


def test_only_the_owner_sees_the_list_and_screen_json_and_mcp_match(world):
    """今月すべきことは持ち主にだけ。ホームの行と国の要約の JSON・MCP の todo は同じ。ほかの人の
    ホームは今までどおり注意を出す。"""
    (owner, visitor, _), (island, other, _) = _players(world)
    _signals(world, island, other)
    _, token = keys.issue(owner)
    rows = _summary(token, island)["todo"]
    assert rows and _mcp(token, island)["todo"] == rows
    browser = Client()
    browser.force_login(owner)
    page = browser.get(f"/islands/{island.id}/home/").content.decode()
    assert 'id="todo"' in page and "今月すべきこと" in page
    shown = page.split('id="todo"')[1].split("</section>")[0]
    for r in rows:
        assert html.escape(r["text"]) in shown
        assert f'href="{r["url"]}"' in shown
    # ほかの人と、ログインしていない人には出さない
    _, other_token = keys.issue(visitor)
    assert "todo" not in _summary(other_token, island)
    assert "todo" not in _mcp(other_token, island)
    assert "todo" not in Client().get(f"/api/islands/{island.id}/summary").json()
    for client in (Client(), _logged_in(visitor)):
        page = client.get(f"/islands/{island.id}/home/").content.decode()
        # 見出しで見る（更新履歴の文にも「今月すべきこと」の語が出ることがある。2026-12-19 の更新）
        assert 'id="todo-title"' not in page and 'id="todo"' not in page
        assert "止まっている施設が" in page  # 誰にでも出す注意は今までどおり


def _logged_in(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def test_rare_but_important_things_are_surfaced_when_needed(world):
    """UI-77: 体制の選び直し待ち・代表をしている貿易圏への加盟の申し込み・どの圏にも入っていない
    ことは、もとの値が要ると言うときだけ出す。"""
    (owner, _, third_owner), (island, other, third) = _players(world)
    _set_turn(world, overview.GUIDE_TURNS + 5)
    island.ext = {
        **(island.ext or {}),
        "politics": {
            **((island.ext or {}).get("politics") or {}),
            "reselect": {"from": "democracy"},
            "transition": {"since": world.turn - 1, "until": world.turn + 6},
        },
    }
    island.save(update_fields=["ext"])
    third.ext = {
        **(third.ext or {}),
        TRADE_KEY: {**(third.ext or {}).get(TRADE_KEY, {}), "since": 1},
    }
    third.save(update_fields=["ext"])
    bloc = {
        "id": 1,
        "name": "南の海",
        "rep": island.id,
        "members": [island.id],
        "open": False,
        "currency": island.id,
        "applicants": [other.id],
    }
    ext = world.ext or {}
    world.ext = {**ext, TRADE_KEY: {**(ext.get(TRADE_KEY) or {}), "blocs": [bloc]}}
    world.save(update_fields=["ext"])
    _, token = keys.issue(owner)
    rows = {r["kind"]: r for r in _summary(token, island)["todo"]}
    assert rows["regime"]["url"] == f"/islands/{island.id}/military/"
    assert "体制を選び直します" in rows["regime"]["text"]
    assert rows["bloc_applicants"]["url"] == f"/islands/{island.id}/trade/blocs/#blocs"
    assert "南の海" in rows["bloc_applicants"]["text"] and "1 件" in rows["bloc_applicants"]["text"]
    assert "bloc" not in rows  # 圏に入っている
    _, third_token = keys.issue(third_owner)
    third_rows = {r["kind"]: r for r in _summary(third_token, third)["todo"]}
    assert third_rows["bloc"]["url"] == f"/islands/{third.id}/trade/blocs/#other-blocs"
    assert "regime" not in third_rows and "bloc_applicants" not in third_rows
    # 体制の選び直し待ちは飢え・戦争の次、圏の案内はいちばん下の方
    assert todo.RANK["regime"] < todo.RANK["bank"] < todo.RANK["bloc"]


def test_first_year_steps_replace_the_matching_alert(world):
    """建国から 1 年は「次にすること」の行が今月すべきことに入り、同じ種類の注意の行に代わる。
    ホームには「次にすること」の言葉も出る。"""
    (owner, _, _), (island, _, _) = _players(world)
    _stats(island, world.turn, {"food.ratio": 0.5})
    _, token = keys.issue(owner)
    data = _summary(token, island)
    assert any(s["key"] == "food" for s in data["next_steps"])
    food = [r for r in data["todo"] if r["kind"] == "food"]
    step = next(s for s in data["next_steps"] if s["key"] == "food")
    assert [r["text"] for r in food] == [step["text"]] and food[0]["url"] == step["url"]
    assert any(a.startswith("食料が足りていません") for a in data["alerts"])
    assert data["todo"][0]["kind"] == "first_update"
    page = _logged_in(owner).get(f"/islands/{island.id}/home/").content.decode()
    assert "次にすること" in page


def test_trade_line_is_on_the_home_and_in_the_summary(world):
    """国のまとめに貿易の 1 行（輸出・輸入と、そのうち海外の商人に払った額）。誰にでも出す。"""
    (_, _, _), (island, _, _) = _players(world)
    _stats(
        island,
        world.turn,
        {"population": 1000, "trade.exports": 1200, "trade.imports": 3400, "trade.merchant": 900},
    )
    public = Client()
    line = public.get(f"/api/islands/{island.id}/summary").json()["trade"]
    assert line["exports"] == 1200 and line["imports"] == 3400 and line["merchant"] == 900
    assert line["text"] == (
        f"輸出 {line['exports_text']}・輸入 {line['imports_text']}"
        f"（うち海外の商人に払った額 {line['merchant_text']}）"
    )
    assert "3,400" in line["imports_text"]
    page = public.get(f"/islands/{island.id}/home/").content.decode()
    assert html.escape(line["text"]) in page and "貿易（1ターン）" in page
    # 地図の画面は変えない
    assert "貿易（1ターン）" not in public.get(f"/islands/{island.id}/").content.decode()


def test_bonds_due_next_turn_is_not_a_thing_to_do(world):
    """次のターンに満期の国債は、今月すべきことに出さない（自動で借り換え、売れ残りも中央銀行が
    買い支えるので打つ手がない。毎月出て読み飛ばされていた。倭国さん、掲示板 #34/16）。島の画面の
    「注意」には残る。"""
    (_, _, _), (island, _, _) = _players(world)
    alerts = [
        todo.Alert("bonds_due", "次のターンに満期になる国債が 1 本あります"),
        todo.Alert("unmet", "品不足の財: 木材"),
    ]
    facilities = {"stopped": [], "stopped_count": 0}
    rows = todo.rows(island, alerts, [], facilities, [], {}, {}, {})
    kinds = [r["kind"] for r in rows]
    assert "bonds_due" not in kinds
    assert "unmet" in kinds


def test_unmet_goods_get_a_row_each_with_what_to_build(world):
    """品不足の財は、買いたかった量に売りが足りなかった割合の大きい順に、作る施設の名前と地図への
    リンクつきで 1 件ずつ出る（少しの取りこぼしと、売りが残っていて指値が届かなかっただけの財は
    出さない。島で作れない財は貿易の画面へ）。2026-12-06 Steam 版の試しと UI-133 から。"""
    (_, _, _), (island, _, _) = _players(world)
    defs = get_game().defs
    wood = defs.name("goods", "wood", "ja")
    goods = [
        dict(good="grain", name="穀物", demand=100.0, unmet=1.0, lacking=1.0, short=False),
        dict(good="crude_oil", name="原油", demand=100.0, unmet=70.0, lacking=30.0, short=True),
        dict(good="wood", name=wood, demand=100.0, unmet=64.0, lacking=62.0, short=True),
        dict(good="fish", name="魚", demand=100.0, unmet=80.0, lacking=0.0, short=False),
    ]
    rows = todo._unmet_goods(island, goods)
    # 足りなかった割合の大きい順（買えなかった量の多い順ではない）。1% の穀物と、物のある魚は出ない
    assert [r["good"] for r in rows] == ["wood", "crude_oil"]
    first = rows[0]
    assert first["kind"] == "unmet_good" and "買いたかった量の 38% でした" in first["text"]
    assert first["makers"] and all(n in first["text"] for n in first["makers"])
    assert first["url"].endswith("#island-map")
    assert todo.RANK["unmet"] < todo.RANK["unmet_good"] < todo.RANK["unemployment"]


def _fuel_change_tender_world(world) -> dict:
    """2 つ目の島（農場 2 か所）に、燃料が足りず畑の一部を手作業で動かしている農場（国営の独立採算と
    民営）・相手からの契約の条件の変更の申し込み・札を入れられる入札を置く（掲示板 t/25 #133）。"""
    (_, owner, _), (first, island, third) = _players(world)
    _set_turn(world, overview.GUIDE_TURNS + 5)
    turn = world.turn
    state_farm, private_farm = island.facilities.filter(kind="farm").order_by("number")
    for row, fuel in ((state_farm, 300), (private_farm, 960)):
        row.status = ""
        row.operating_rate = 1000
        row.ext = {**(row.ext or {}), "grade": 1}  # 機械化
        row.economy = {**(row.economy or {}), "fuel_share": fuel}
        row.save()
    state_farm.owner, state_farm.accounting = "state", "self_supporting"
    state_farm.save(update_fields=["owner", "accounting"])
    contract = {
        "id": 4,
        "seller": first.id,
        "buyer": island.id,
        "proposer": island.id,
        "good": "wood",
        "qty": 50_000,
        "price": 20,
        "currency": first.id,
        "turns": 24,
        "state": "active",
        "created": turn - 3,
        "start": turn - 2,
        "end": turn + 22,
        "delivered": 0,
        "paid": 0,
        "short": 0,
    }
    theirs = {
        "id": 1,
        "contract": 4,
        "proposer": first.id,
        "qty": 80_000,
        "price": 25,
        "turns": None,
        "indefinite": True,
        "created": turn - 1,
        "accepted": None,
    }
    mine = {**theirs, "id": 2, "proposer": island.id, "price": 18, "indefinite": False}

    def tender(tid: int, buyer: int, good: str, deadline: int, bids: dict) -> dict:
        return {
            "id": tid,
            "buyer": buyer,
            "good": good,
            "qty": 2000,
            "turns": 6,
            "cap": 40,
            "deadline": turn + deadline,
            "delivery": "market",
            "created": turn - 1,
            "state": "open",
            "bids": bids,
            "winner": None,
            "price": None,
            "contract": None,
            "closed": None,
        }

    tenders = [
        tender(1, third.id, "coal", 3, {}),
        tender(2, first.id, "wood", 2, {}),
        tender(3, third.id, "steel", 1, {str(island.id): 30}),  # もう札を入れた
        tender(4, island.id, "coal", 1, {}),  # 自分の入札
    ]
    ext = world.ext or {}
    world.ext = {
        **ext,
        TRADE_KEY: {
            **(ext.get(TRADE_KEY) or {}),
            "contracts": [contract],
            "contract_changes": [theirs, mine],
            "tenders": tenders,
        },
    }
    world.save(update_fields=["ext"])
    return {
        "owner": owner,
        "island": island,
        "first": first,
        "state_farm": state_farm,
        "private_farm": private_farm,
        "change": theirs,
    }


def test_fuel_short_farms_contract_changes_and_open_tenders_are_rows(world):
    """燃料が足りず手作業の農場・相手からの契約の条件の変更の申し込み・札を入れられる入札は、今月
    すべきことの行になり（掲示板 t/25 #133、倭国さん）、打てる手のある所へ飛ぶ。少しの燃料の不足・
    自分の変更の申し込み・札を入れた入札と自分の入札は出さない。貿易の画面のいますべきことにも同じ行。"""
    made = _fuel_change_tender_world(world)
    island, first = made["island"], made["first"]
    _, token = keys.issue(made["owner"])
    rows = _summary(token, island)["todo"]
    kinds = [r["kind"] for r in rows]
    assert [k for k in kinds if k in todo.RANK] == sorted(
        [k for k in kinds if k in todo.RANK], key=todo.RANK.__getitem__
    )
    base = f"/islands/{island.id}"
    # 燃料: 国営の独立採算の農場は国庫直轄に変える手と施設のページ。4% 足りない民営の農場は出さない
    [farm] = [r for r in rows if r["kind"] == "farm_fuel"]
    assert farm["url"] == f"{base}/facilities/{made['state_farm'].number}/"
    assert "石油燃料が要る量の 30% しかなく" in farm["text"] and "国庫直轄" in farm["text"]
    # 条件の変更: 相手の申し込みだけ。変える項目だけを書く
    [change] = [r for r in rows if r["kind"] == "contract_change"]
    assert change["url"] == f"{base}/trade/contracts/#contracts"
    assert first.name in change["text"] and "契約 4番（こちらが買う: 木材）" in change["text"]
    [c] = _keyed(token).get(f"/api/islands/{island.id}/trade").json()["contracts"]
    [ch] = [ch for ch in c["changes"] if not ch["mine"]]  # 契約のタブと同じ見せる単位で書く
    prefix = display.currency_prefix(c["currency_symbol"])
    terms = f"1ターン {ch['quantity']:,g} {c['unit']}・1単位 {prefix}{ch['price']:,g}・無期限"
    assert f"（変えた後: {terms}）" in change["text"]
    assert "受けるか断るかを選べます" in change["text"]
    assert "返事をしなければ、申し込みから 12 ターンで消えます" in change["text"]
    # 入札: 札を入れられる 2 件を 1 行に（締め切りの早い物の日付も）
    [tender] = [r for r in rows if r["kind"] == "tender_open"]
    assert tender["url"] == f"{base}/trade/contracts/#tenders"
    assert "札を入れられる入札が 2 件あります（石炭・木材。" in tender["text"]
    assert display.turn_text(world.turn + 2) in tender["text"]
    # 貿易の画面のいますべきことにも同じ行（燃料の農場は貿易の行ではない）
    trade_rows = _keyed(token).get(f"/api/islands/{island.id}/trade").json()["todo"]
    assert trade_rows == [r for r in rows if r["kind"] in todo.TRADE_KINDS]
    assert {"contract_change", "tender_open"} <= {r["kind"] for r in trade_rows}
    # 命令を列に入れると消える（国庫直轄に変える・変更を受ける・札を入れる）
    farm_row = made["state_farm"]
    for seq, (kind, payload) in enumerate(
        [
            ("set_accounting", {"x": farm_row.x, "y": farm_row.y, "accounting": "treasury"}),
            ("accept_contract_change", {"change": made["change"]["id"]}),
            ("bid_tender", {"tender": 1, "good": "coal", "price": 35}),
        ],
        start=1,
    ):
        Order.objects.create(island=island, seq=seq, kind=kind, payload=payload)
    rows = _summary(token, island)["todo"]
    assert not [r for r in rows if r["kind"] in ("farm_fuel", "contract_change")]
    [tender] = [r for r in rows if r["kind"] == "tender_open"]
    assert "札を入れられる入札が 1 件あります（木材。" in tender["text"]
    # 急ぐ順: 申し込まれた契約の次に条件の変更、燃料の注意の次に燃料の農場、圏の申し込みの次に入札
    assert todo.RANK["contract"] < todo.RANK["contract_change"] < todo.RANK["tender_claim"]
    assert todo.RANK["fuel"] < todo.RANK["farm_fuel"] < todo.RANK["on_sale"]
    assert todo.RANK["bloc_applicants"] < todo.RANK["tender_open"] < todo.RANK["bloc"]


def test_fuel_short_farm_rows_point_others_to_the_fuel_page_and_are_capped(world):
    """国庫直轄・民営の農場は会計方式を変えても買い方が同じか変えられないので、石油燃料の品目の
    ページへ。燃料の不足が FUEL_SHORT_MIN に届かない農場と機械化していない農場は出さない。多いときは
    CAP 件と「ほか N か所」。"""
    (_, _, _), (island, _, _) = _players(world)
    farm = {"x": 1, "y": 2, "name": "東農場", "fuel_percent": 40}
    listed = [
        {**farm, "number": 10, "owner": "state", "accounting": "treasury"},
        {**farm, "number": 11, "owner": "private", "accounting": "self_supporting"},
    ]
    facilities = {"fuel_short": listed, "fuel_short_count": 2}
    rows = todo._fuel_farms(island, facilities, set())
    assert [r["url"] for r in rows] == [f"/islands/{island.id}/market/fuel/"] * 2
    assert all("石油燃料の値段と買えなかった量" in r["text"] for r in rows)
    many = [{**listed[1], "number": n, "x": n} for n in range(todo.CAP + 3)]
    rows = todo._fuel_farms(island, {"fuel_short": many, "fuel_short_count": 40}, {(0, 2)})
    assert len(rows) == todo.CAP + 1
    more = 40 - 1 - todo.CAP  # 40 か所から、国庫直轄に変える命令を入れた 1 か所と出した行を引く
    assert rows[-1]["text"] == f"ほかに燃料が足りず手作業で動いている農場が {more} か所あります"
    assert rows[-1]["url"] == f"/islands/{island.id}/facilities/"
    # 機械化していない・燃料が少し足りないだけの農場は None
    f = facility_from_row(island.facilities.filter(kind="farm").first())
    f.economy["fuel_share"] = 300
    assert overview.fuel_in_hand(f) is None  # 機械化していない
    f.ext["grade"] = 1
    assert overview.fuel_in_hand(f) == 300
    f.economy["fuel_share"] = fac.FULL - overview.FUEL_SHORT_MIN + 1
    assert overview.fuel_in_hand(f) is None
    f.economy["fuel_share"] = fac.FULL - overview.FUEL_SHORT_MIN
    assert overview.fuel_in_hand(f) == fac.FULL - overview.FUEL_SHORT_MIN


def test_rows_stay_for_orders_that_do_not_answer_and_go_with_a_cancel(world):
    """国庫直轄に変えない会計方式の命令や札の取り下げ（値段のない札）を列に入れても、燃料の農場と
    入札の行は消えない。断る命令（FX-119）を列に入れた条件の変更の申し込みと、契約をやめる命令を
    列に入れた契約の物は出さない（やめると申し込みも消える）。止まった農場は燃料の農場の行に出さず、止まった施設の行に出す（ネオンの見直し
    #9502・#9504）。"""
    made = _fuel_change_tender_world(world)
    island = made["island"]
    _, token = keys.issue(made["owner"])
    farm_row = made["state_farm"]
    farm_url = f"/islands/{island.id}/facilities/{farm_row.number}/"
    for seq, (kind, payload) in enumerate(
        [
            ("set_accounting", {"x": farm_row.x, "y": farm_row.y, "accounting": "self_supporting"}),
            ("bid_tender", {"tender": 1, "good": "coal", "price": None}),
        ],
        start=1,
    ):
        Order.objects.create(island=island, seq=seq, kind=kind, payload=payload)
    rows = _summary(token, island)["todo"]
    [farm] = [r for r in rows if r["kind"] == "farm_fuel"]
    assert farm["url"] == farm_url
    [tender] = [r for r in rows if r["kind"] == "tender_open"]
    assert "札を入れられる入札が 2 件あります（石炭・木材。" in tender["text"]
    assert [r for r in rows if r["kind"] == "contract_change"]
    answer = {"change": made["change"]["id"]}
    refuse = Order.objects.create(
        island=island, seq=3, kind="refuse_contract_change", payload=answer
    )
    assert not [r for r in _summary(token, island)["todo"] if r["kind"] == "contract_change"]
    refuse.delete()
    Order.objects.create(island=island, seq=3, kind="cancel_contract", payload={"contract": 4})
    rows = _summary(token, island)["todo"]
    assert not [r for r in rows if r["kind"] == "contract_change"]
    assert [r for r in rows if r["kind"] == "farm_fuel"]  # やめる命令は農場の行に関わらない
    _stop(farm_row)
    rows = _summary(token, island)["todo"]
    assert not [r for r in rows if r["kind"] == "farm_fuel"]
    assert [r for r in rows if r["kind"] == "stopped" and r["url"] == farm_url]


def test_tender_row_names_three_goods_and_leaves_out_tenders_it_cannot_bid(world):
    """札を入れられる入札の品目は TENDER_GOODS まで名前を出し、残りは「など」。罰金を 1 度払い
    きれずに入札に加われない間は、行を出さない（契約のタブの can_bid と同じ。ネオンの見直し
    #9504）。"""
    made = _fuel_change_tender_world(world)
    island = made["island"]
    _, token = keys.issue(made["owner"])
    assert todo.TENDER_GOODS == 3
    state = world.ext[TRADE_KEY]
    wood = state["tenders"][1]
    state["tenders"] += [
        {**wood, "id": 5, "good": "grain", "deadline": world.turn + 4},
        {**wood, "id": 6, "good": "steel", "deadline": world.turn + 5},
    ]
    world.save(update_fields=["ext"])
    [tender] = [r for r in _summary(token, island)["todo"] if r["kind"] == "tender_open"]
    assert "札を入れられる入札が 4 件あります（石炭・木材・穀物など。" in tender["text"]
    assert "鋼鉄" not in tender["text"]
    debt = {
        "id": 1,
        "contract": 9,
        "payer": island.id,
        "payee": made["first"].id,
        "amount": 100,
        "due": world.turn,
        "late": True,
        "turn": world.turn - 1,
    }
    state["tender_debts"] = [debt]
    world.save(update_fields=["ext"])
    assert not [r for r in _summary(token, island)["todo"] if r["kind"] == "tender_open"]

"""管財人の歯止めと期限（設計書 5 の BK-56・BK-57・FM-78・FM-79）の、画面と手引き。

倒産した施設が、いつまでに立て直せなければ清算に移るか、いつまでに売れなければ取り壊すかを、歯止め
firms.receiver_limits が入の世界だけに出す。
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.test.utils import override_settings

from server.game import get_game
from server.web import display
from server.world.repository import facility_from_row, island_from_row
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db


def _switch(monkeypatch, on, budget=True):
    limits = get_game().config.raw["firms"]["receiver_limits"]
    monkeypatch.setitem(limits, "enabled", on)
    monkeypatch.setitem(limits, "budget", budget)


@pytest.fixture
def limits_on(monkeypatch):
    _switch(monkeypatch, True)


@pytest.fixture
def limits_off(monkeypatch):
    _switch(monkeypatch, False)


@pytest.fixture
def seized(client, world):
    """銀行が管財人として動かしている農場。(島, 農場, 差し押さえの記録を置く関数) を返す。"""
    island = _own_island(client)
    farm = island.facilities.filter(kind="farm", owner="private", built=True).first()
    bank = island.facilities.filter(kind="bank").first()
    plain = dict(farm.economy)

    def put(**record):
        base = {"bank": f"bank:{bank.number}", "since": world.turn, "price": 1500, "book": 3000}
        farm.economy = {**plain, "foreclosed": {**base, "run": True, **record}}
        farm.save()
        url = f"/api/islands/{island.id}/tiles/{farm.x},{farm.y}"
        return client.get(url).json()["facility"]["foreclosed"]

    return island, farm, put


def _rows(info):
    return {note["label"]: note["text"] for note in info["notes"]}


def test_running_facility_shows_when_its_term_ends(client, world, seized, limits_on):
    """期限（FM-78）は、歯止めが初めて当たったターンから数えたターンを出す。過ぎても動いている施設は、
    自分の稼ぎで払えている間だけ動かすと出す。まだ当たっていない施設には出さない。"""
    island, farm, put = seized
    term = get_game().config.get("firms.receiver_limits.loan_turns")
    info = put(limits_from=world.turn)
    end = display.turn_text(world.turn + term)
    assert _rows(info)["管財人の期限"].startswith(f"{end}まで。") and info["wind_up"] is None
    html = client.get(f"/islands/{island.id}/facilities/{farm.number}/").content.decode()
    assert "管財人の期限" in html and end in html
    late = _rows(put(since=world.turn - term - 1, limits_from=world.turn - term - 1))
    assert "期限を過ぎました" in late["管財人の期限"]
    assert put()["notes"] == []


def test_unpaid_months_are_shown_to_the_owner_only(world, seized, limits_on):
    """賃金か税を払いきれない月が続いている数と、清算に移る数（FM-79）は、施設の帳簿と同じく持ち主に
    だけ出す。期限（FM-78）はだれにでも出す。"""
    island, farm, put = seized
    limit = get_game().config.get("firms.receiver_limits.unpaid_turns")
    text = _rows(put(limits_from=world.turn, unpaid_months=2))["賃金と税の未払い"]
    assert "2 か月続いています" in text and f"{limit} か月続くと清算" in text
    url = f"/api/islands/{island.id}/tiles/{farm.x},{farm.y}"
    assert list(_rows(Client().get(url).json()["facility"]["foreclosed"])) == ["管財人の期限"]


def test_unpaid_months_are_not_shown_without_the_budget(world, seized, monkeypatch):
    """資金計画（BK-57）だけが切の世界では、数えた月が残っていても清算には移らないので、期限だけを
    出す。"""
    _, _, put = seized
    _switch(monkeypatch, True, budget=False)
    assert list(_rows(put(limits_from=world.turn, unpaid_months=2))) == ["管財人の期限"]


def test_liquidated_facility_shows_when_it_is_demolished(client, world, seized, limits_on):
    """清算に移った施設は、売れなければ取り壊すターンを、施設のページにも短い説明にも出す。運ぶ途中の
    荷を待つ商社（FM-83）は、荷が着くのを待つと出す。"""
    island, farm, put = seized
    info = put(run=False, wind_up=world.turn + 12)
    end = display.turn_text(world.turn + 12)
    assert info["wind_up"] == world.turn + 12 and info["running"] is False
    assert _rows(info) == {"取り壊し": f"売れなければ、遅くとも{end}に取り壊します。"}
    html = client.get(f"/islands/{island.id}/facilities/{farm.number}/").content.decode()
    assert f"遅くとも{end}に取り壊します" in html
    farm.refresh_from_db()
    sale = display.sale_text(farm, facility_from_row(farm), island_from_row(island))
    assert sale.endswith(f"、売れなければ{end}に取り壊す")
    waiting = put(run=False, wind_up=world.turn + 12, await_cargo=world.turn)
    assert waiting["wind_up"] is None
    assert "荷が着くのを待って" in _rows(waiting)["取り壊し"]


def test_nothing_new_is_shown_when_switched_off(client, world, seized, limits_off):
    """切の世界では、期限も取り壊すターンも出さず、手引きにも書かない。"""
    _, _, put = seized
    info = put(limits_from=world.turn, wind_up=world.turn + 12, unpaid_months=2)
    assert info["notes"] == [] and info["wind_up"] is None
    assert "清算に移り" not in client.get("/help/").content.decode()


def test_the_guide_reads_the_numbers_from_the_settings(client, world, monkeypatch):
    """手引きの「差し押さえと管財人」に、期限・払えない月の数・売りに出すターン数を設定から出す。資金計画
    （BK-57）が切なら、払えない月の行は出さない。"""
    config = get_game().config
    _switch(monkeypatch, True)
    page = client.get("/help/").content.decode()
    assert f"待つのは {config.get('firms.receiver_limits.loan_turns')} ターンまで" in page
    assert f"{config.get('firms.receiver_limits.unpaid_turns')} か月続いたときも、清算" in page
    assert f"{config.get('firms.sale_turns')} ターンのうちに売れなければ取り壊します" in page
    _switch(monkeypatch, True, budget=False)
    page = client.get("/help/").content.decode()
    assert "ターンまでです" in page and "か月続いたときも、清算" not in page


@override_settings(LANGUAGES=[("ja", "日本語"), ("en", "English")])
def test_the_lines_are_translated(client, world, seized, limits_on):
    """英語の画面と手引きでも、期限の文が訳で出る。"""
    island, farm, put = seized
    put(limits_from=world.turn, unpaid_months=1)
    url = f"/islands/{island.id}/facilities/{farm.number}/"
    html = client.get(url, HTTP_ACCEPT_LANGUAGE="en").content.decode()
    assert "Receiver&#x27;s Deadline" in html and "goes into liquidation" in html
    assert "管財人の期限" not in html and "清算に移ります" not in html
    page = client.get("/help/", HTTP_ACCEPT_LANGUAGE="en").content.decode()
    assert "The receiver waits up to" in page and "清算に移り" not in page

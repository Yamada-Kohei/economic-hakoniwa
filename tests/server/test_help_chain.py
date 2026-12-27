"""手引き「産業のつながり」（/help/chain/。UI-61）。"""

from __future__ import annotations

import json
import re

import pytest

from server.game import get_game
from server.web import chain_map

# get_game() は初めの1回だけ、保存した世界の倍を DB から読む。どの試験が先でもよいように付ける
pytestmark = pytest.mark.django_db


def test_every_good_made_or_used_by_a_facility_has_a_column():
    """作り方に出る品目はみな図の列に並ぶ（新しい品目を足したら chain_map.COLUMNS にも足す）。"""
    data = chain_map.chain_data()
    placed = {g for col in data["cols"] for g in col}
    used = {g for f in data["facs"] for r in f["r"] for g, _ in (*r["in"], *r["out"])}
    assert used <= placed, sorted(used - placed)
    assert all(g in get_game().defs.goods for g in placed)


def test_amounts_are_the_shown_amounts_from_the_recipes():
    """量は施設 1 つの全力の 1 ターン分を、画面と同じ単位で（例: 製鉄所の鋼鉄）。"""
    defs = get_game().defs
    mill = next(f for f in chain_map.chain_data()["facs"] if f["id"] == "steel_mill")
    default = next(r for r in mill["r"] if r["id"] == "default")
    milli = defs.facilities["steel_mill"]["recipes"]["default"]["outputs"]["steel"]
    assert default["out"] == [["steel", round(milli / 1000 * defs.display_scale("steel"), 1)]]
    inputs = defs.facilities["steel_mill"]["recipes"]["default"]["inputs"]
    assert {g for g, _ in default["in"]} == set(inputs)


def test_small_amounts_are_not_rounded():
    """回収業者の石油燃料 0.05 トンが、倍の 0.1 トンに見えない（ネオンの見回り #9957）。"""
    yard = next(f for f in chain_map.chain_data()["facs"] if f["id"] == "scrap_yard")
    default = next(r for r in yard["r"] if r["id"] == "default")
    assert dict(default["in"]) == {"fuel": 0.05, "electricity": 0.25}
    assert default["out"] == [["iron_scrap", 6.25]]


def test_automated_recipes_carry_the_mark_for_dotted_lines(monkeypatch):
    """電子機器で自動化した作り方には auto の印を付け、図はその作り方だけが使う物の線を点線にする。
    切のときは automated だけ。入のとき（既定）はアルミ版の自動化（MI-70）にも付く。"""
    from tests.core.test_aluminium_automation import _game

    def marks() -> dict[tuple[str, str], bool]:
        data = chain_map.chain_data()
        return {(f["id"], r["id"]): r["auto"] for f in data["facs"] for r in f["r"]}

    on = marks()
    monkeypatch.setattr(chain_map, "get_game", lambda: _game(False))
    off = marks()
    assert {k for k, auto in off.items() if auto} == {k for k in off if k[1] == "automated"}
    for kind in ("shipyard", "auto_parts_plant"):
        assert on[(kind, "aluminium_automated")] and on[(kind, "automated")], kind
        assert not on[(kind, "aluminium")] and not on[(kind, "default")], kind


def test_chain_guide_page_carries_the_data_and_is_linked(client, world):
    page = client.get("/help/chain/").content.decode()
    assert "手引き：産業のつながり" in page
    found = re.search(r'<script id="chain-data" type="application/json">(.*?)</script>', page, re.S)
    data = json.loads(found.group(1))
    assert {"goods", "facs", "cols", "sinks"} <= set(data)
    assert "js/help-chain.js" in page
    assert "{%" not in page and "{{" not in page
    assert "/help/chain/" in client.get("/help/").content.decode()


def test_every_guide_and_the_island_chain_screen_lead_to_the_chain_guide(client, world):
    """入口が奥に隠れないように、どの手引きの一覧にも図へのリンクを出し、初めて読む入門と島の
    「産業の鎖」の画面には帯も出す（11-29 の会議: ほかの手引きでは帯が本文を押し下げ、一覧の
    リンクと重なる）。"""
    for url in ("/help/start/", "/help/", "/help/ai/", "/help/hakoniwa/"):
        page = client.get(url).content.decode()
        assert 'class="help-guides"' in page, url
        assert 'href="/help/chain/"' in page, url
        banner = 'class="help-chain-banner" href="/help/chain/"' in page
        assert banner == (url == "/help/start/"), url
    from server.web.context import SCREEN_HELP

    assert SCREEN_HELP["island_chain"] == ("help_chain", "")


def test_island_chain_screen_shows_the_way_to_the_chain_guide(client, world):
    from tests.server.test_phase3_2 import _own_island

    island = _own_island(client)
    page = client.get(f"/islands/{island.id}/chain/").content.decode()
    assert 'class="help-chain-banner" href="/help/chain/"' in page
    assert "品目ごとの鎖" in page

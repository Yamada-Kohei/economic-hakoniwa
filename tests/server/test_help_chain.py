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
    アルミ版の自動化（MI-70）は入のとき（既定）だけにあり、
    化学品寄りの自動化（MI-71）と同じく印が付く。"""
    from tests.core.test_aluminium_automation import _game

    def marks() -> dict[tuple[str, str], bool]:
        data = chain_map.chain_data()
        return {(f["id"], r["id"]): r["auto"] for f in data["facs"] for r in f["r"]}

    on = marks()
    monkeypatch.setattr(chain_map, "get_game", lambda: _game(False))
    off = marks()
    cracked = ("refinery", "petrochemical_automated")
    always = {k for k in off if k[1] == "automated"} | {cracked}
    assert {k for k, auto in off.items() if auto} == always
    assert on[cracked] and not on[("refinery", "petrochemical")]
    for kind in ("shipyard", "auto_parts_plant"):
        assert on[(kind, "aluminium_automated")] and on[(kind, "automated")], kind
        assert not on[(kind, "aluminium")] and not on[(kind, "default")], kind


def _part(text: str, good: str) -> list[str]:
    """文字にした物のうち、品目 good の分の行。"""
    start = text.index(chain_map.find_heading(good))
    return text[start:].split("\n\n")[0].split("\n")


def test_chain_text_lists_makers_users_and_sinks_of_every_good():
    """図と表はブラウザの側で描くので、AI の道具 guide（which=chain）には同じ中身を文字で渡す
    （W-385）。作る施設・使う施設・最後に使う所が、図の元と 1 つも違わない。"""
    data, text = chain_map.chain_data(), chain_map.chain_text()
    for good, v in data["goods"].items():
        lines = _part(text, good)
        assert lines[0] == f"■ {v['n']}（{good}）"  # 名前が前に重なる品目（copper_ore）に当たらない
        assert chain_map.find_heading(v["n"]) == lines[0]
        makers = [f["n"] for f in data["facs"] for r in f["r"] if good in dict(r["out"])]
        made = [line for line in lines if line.startswith("作る: ")]
        assert len(made) == len(makers)
        for name, line in zip(makers, made, strict=True):
            assert line.startswith(f"作る: {name}")
        users = [f["n"] for f in data["facs"] if any(good in dict(r["in"]) for r in f["r"])]
        used = next((line for line in lines if line.startswith("使う: ")), "")
        assert all(name in used.removeprefix("使う: ").split("・") for name in users)
        sinks = [s["n"] for s in data["sinks"] if good in s["g"]]
        assert ("最後に使う所: " + "・".join(sinks) in lines) == bool(sinks)
    mill = next(f for f in data["facs"] if f["id"] == "steel_mill")
    default = next(r for r in mill["r"] if r["id"] == "default")
    [line] = [x for x in _part(text, "steel") if x.startswith(f"作る: 製鉄所（{default['rn']}）")]
    assert f"鋼鉄 {dict(default['out'])['steel']:,.0f} トン" in line
    assert "材料: " in line and "鉄鉱石" in line
    assert "製鉄所（原料に混ぜる）" in "".join(_part(text, "iron_scrap"))
    assert chain_map.find_heading("電力の線") == "電力の線"  # 品目でない言葉はそのまま探す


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

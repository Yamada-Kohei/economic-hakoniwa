"""画面の見やすさ（倭国さんのまとめ t/36 の Q.2054・Q.2076〜2080・Q.2093。受け口 W-343〜W-345）。

- UI-116: 量と数の書き方（10 以上は整数に四捨五入して三桁区切り、10 未満は小数第 1 位まで）、
  命令や契約に書いた量は書いたとおり（三桁区切り、1e+06 と書かない）、貿易の概要に中央銀行
  どうしの融通の残り、画面の中の移るリンクは「〜へ →」の形
- UI-117: 推移のグラフを折りたたむボタン（動きは tests/js/quantity.test.mjs）
- UI-118: 送電線を引く入口は地図の「インフラの工事」だけ（地図のボタンは
  tests/js/power-line-entry.test.mjs）
- UI-121: 幅の広い表は、スマホでは表の中だけを横に送る（英語の表示で画面ごと横に動いていた）
"""

from __future__ import annotations

import re

import pytest
from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from hakoniwa_core.trade import KEY as TRADE_KEY
from server.game import get_game
from server.web import display, views
from server.web.templatetags.display_tags import exact, qty
from tests.server.test_ai_players import _players
from tests.server.test_official_ranking import _set_official, _world_with_gdp
from tests.server.test_reports import _stats

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _clear_calls():
    cache.clear()
    yield
    cache.clear()


def _client(user) -> Client:
    client = Client()
    client.force_login(user)
    return client


def test_quantity_filter_and_stat_text():
    assert qty(1234.5) == "1,235" and qty(0.049) == "0.049" and qty(7) == "7"
    # 数でない物はそのまま返す（{{ x|default:"-"|qty }} の default が効く）
    assert qty(None) is None and qty("") == "" and qty("-") == "-"
    assert display.stat_text("population", 12345.6, "人") == "12,346人"
    assert display.stat_text("x", 1234.5, " 隻") == "1,235 隻"
    defs = get_game().defs
    per_unit = defs.shown_amount("grain", 1)
    unit = defs.unit_name("grain", display.defs_lang(defs))
    assert display.stat_text("stock.grain", 1_234_567.0, "good:grain") == (
        f"{round(1_234_567 * per_unit):,} {unit}"
    )
    # 幸福度のような単位の無い点数は、今までどおり小数第 1 位まで
    assert display.stat_text("happiness", 61.24, "") == "61.2"


def test_order_amounts_are_written_as_entered():
    assert display.exact_number_text(1_234_567) == "1,234,567"
    assert display.exact_number_text(1e6) == "1,000,000"
    assert display.exact_number_text(1234.5) == "1,234.5"
    assert display.exact_number_text(0.125) == "0.125"
    assert display.exact_number_text("abc") == "abc"
    # 小数第 6 位までに丸め、それで 0 になる小さな数は 0（"-0" にしない。#9530・#9638）
    assert display.exact_number_text(1e-7) == "0"
    assert display.exact_number_text(-4e-7) == "0"
    assert display.exact_number_text(-1.5e-6) == "-0.000002"
    assert display.exact_number_text(-0.0) == "0"
    assert display.exact_number_text(float("inf")) == "inf"
    assert display.exact_number_text(float("nan")) == "nan"
    assert display.exact_number_text(True) == "True", "真偽値は数として書かない"
    # 契約や入札の量のテンプレートのフィルター（丸めない）
    assert exact(62.5) == "62.5" and exact(1_234_567) == "1,234,567" and exact(None) is None
    text = display.describe_order(
        "warehouse_trade", {"good": "grain", "side": "buy", "quantity": 1_234_567}
    )
    shown = display.shown("grain", 1_234_567)
    assert display.exact_number_text(shown) in text and "e+" not in text
    assert re.search(r"\d{1,3}(,\d{3})+ ", text), text
    # 輸出の計画の名指しの量も同じ書き方（:, の 1e-05 のような書き方にしない。#9530）
    plan = display.describe_order(
        "set_export_plan", {"plans": [{"good": "grain", "quantity": 1_234_567}]}
    )
    assert display.exact_number_text(display.shown("grain", 1_234_567)) in plan, plan
    assert "e-" not in plan and "e+" not in plan
    # 見せる単位で :, なら 2.5e-05 のように書かれる小さな量も、書いたとおりの小数で（#9638）
    tiny = 0.000001
    assert "e-" in f"{get_game().defs.shown_amount('grain', tiny):,}"
    small = display.describe_order(
        "set_export_plan", {"plans": [{"good": "grain", "quantity": tiny}]}
    )
    assert re.search(r" 0\.0000\d+ ", small) and "e-" not in small, small


def test_trade_overview_shows_the_swap_room_to_the_owner(world):
    """貿易の概要に、為替のタブの頭と同じ融通の残り（借りている額・まだ借りられる額と限度額・
    貸している額）の行を出し、為替の画面へつなぐ。JSON API も同じ数。ほかの国の人には出さない。"""
    (owner, other_owner, _), (island, other, _) = _players(world)
    ext = dict(island.ext or {})
    ext[TRADE_KEY] = {
        **ext.get(TRADE_KEY, {}),
        "swap_owed": {str(other.id): {str(other.id): 120_000}},
    }
    island.ext = ext
    island.save(update_fields=["ext"])
    browser = _client(owner)
    swap = browser.get(f"/api/islands/{island.id}/trade").json()["overview"]["swap"]
    fx = browser.get(f"/api/islands/{island.id}/fx").json()["swaps"]
    assert swap == {
        "borrowed": fx["borrowed"],
        "room": fx["room"],
        "limit": fx["limit"],
        "lent": fx["lent_total"],
    }
    assert swap["borrowed"] > 0
    page = browser.get(f"/islands/{island.id}/trade/").content.decode()
    row = re.search(r'<tr id="swap-summary">.*?</tr>', page, re.S).group(0)
    assert "中央銀行どうしの融通" in row and "借りている額" in row
    assert f'<a class="go" href="/islands/{island.id}/fx/#swap-room">為替の画面へ →</a>' in row
    others = _client(other_owner)
    assert "swap" not in others.get(f"/api/islands/{island.id}/trade").json()["overview"]
    assert 'id="swap-summary"' not in others.get(f"/islands/{island.id}/trade/").content.decode()


def test_links_to_other_screens_end_with_an_arrow(world):
    (owner, _, _), (island, _, _) = _players(world)
    page = _client(owner).get(f"/islands/{island.id}/home/").content.decode()
    assert f'<a class="go" href="/islands/{island.id}/orders/">命令の列へ →</a>' in page
    assert f'<a class="go" href="/islands/{island.id}/log/">ターンログへ →</a>' in page


def test_wide_tables_scroll_inside_their_own_box(world):
    """ホームの資源の表と経済の GDP の内訳の表は、狭い画面では表の中だけを横に送る（英語のスマホで
    表が画面の幅を超え、画面ごと横に動いていた）。"""
    (owner, _, _), (island, _, _) = _players(world)
    values = {"stock.grain": 1_000, "gdp": 100, "gdp.spending": 100, "gdp.spend.households": 100}
    _stats(island, 1, values)
    world.turn = 1
    world.save(update_fields=["turn"])
    browser = _client(owner)
    home = browser.get(f"/islands/{island.id}/home/").content.decode()
    assert re.search(r'<div class="table-scroll">\s*<table class="goods wrap-heads">', home)
    economy = browser.get(f"/islands/{island.id}/economy/").content.decode()
    tables = re.findall(r'<table class="goods money-table" aria-labelledby="gdp-side-', economy)
    boxed = re.findall(
        r'<div class="table-scroll">\s*<table class="goods money-table" aria-labelledby="gdp-side-',
        economy,
    )
    assert tables and len(boxed) == len(tables)


@override_settings(LANGUAGES=[("ja", "日本語"), ("en", "English")])
def test_the_ranking_table_scrolls_and_the_reason_text_wraps(world):
    """順位の表も横に送る箱に入れ、為替レートのない国のわけの文は折り返す（英語のスマホで、画面ごと
    横に動いていた）。英語は「修理できない」でなく「換算していない」の意味の文（W-371）。"""
    w, (a, _, _) = _world_with_gdp()
    _set_official(w, 1, a.id, {a.id: 1.0})  # ほかの国には為替レートがない
    reasons = {"ja": "為替レートがなく直せない", "en": "Not converted (no exchange rate)"}
    for lang, text in reasons.items():
        page = Client().get("/rankings/", HTTP_ACCEPT_LANGUAGE=lang).content.decode()
        tables = page.count('<table class="goods ranking-table">')
        boxed = re.findall(
            r'<div class="table-scroll">\s*<table class="goods ranking-table">', page
        )
        assert tables and len(boxed) == tables
        assert f'<span class="muted no-rate">{text}</span>' in page
    css = (settings.BASE_DIR / "server" / "static" / "css" / "site.css").read_text(encoding="utf-8")
    assert "table.ranking-table .no-rate { white-space: normal; }" in css


def test_chart_pages_have_the_fold_button(world):
    (owner, _, _), (island, _, _) = _players(world)
    page = _client(owner).get(f"/islands/{island.id}/economy/").content.decode()
    button = re.search(r'<button type="button" class="chart-fold"[^>]*>', page).group(0)
    assert "hidden" in button and 'data-fold-key="island_economy"' in button
    assert "js/chart-fold.js" in page


def test_power_line_hints_point_to_the_infrastructure_works(client):
    no_grid = dict(views.STATUS_HELP)["no_grid"]
    assert "「インフラの工事」で種類の「送電線」を選びます" in str(no_grid)
    assert "送電線の敷設" not in str(no_grid)
    page = client.get("/help/").content.decode()
    assert "「インフラの工事」で種類の「送電線」を選んで引きます" in page

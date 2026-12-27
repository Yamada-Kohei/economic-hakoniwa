"""画面の見やすさ（倭国さんのまとめ t/36 の Q.2054・Q.2076〜2080・Q.2093。受け口 W-343〜W-345）。

- UI-116: 量と数の書き方（10 以上は整数に四捨五入して三桁区切り、10 未満は小数第 1 位まで）、
  命令や契約に書いた量は書いたとおり（三桁区切り、1e+06 と書かない）、貿易の概要に中央銀行
  どうしの融通の残り、画面の中の移るリンクは「〜へ →」の形
- UI-117: 推移のグラフを折りたたむボタン（動きは tests/js/quantity.test.mjs）
- UI-118: 送電線を引く入口は地図の「インフラの工事」だけ（地図のボタンは
  tests/js/power-line-entry.test.mjs）
- UI-121: 幅の広い表は、スマホでは表の中だけを横に送る（英語の表示で画面ごと横に動いていた）
- 表の欄には、欄を箱の形に変える組（`.warning` など）を付けない（掲示板 t/24 #55）
"""

from __future__ import annotations

import re
from pathlib import Path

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

SERVER = Path(__file__).resolve().parents[2] / "server"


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
    # 施設のページの表も、長い英語の項目の名前を折り返す（値の欄が細くならないように）
    number = island.facilities.filter(kind="farm").first().number
    facility = browser.get(f"/islands/{island.id}/facilities/{number}/").content.decode()
    assert re.search(r'<div class="table-scroll">\s*<table class="info wrap-heads">', facility)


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


# 表を入れない親。この中だけの組は、表の欄に付いても効かない
NO_TABLES = {".world-grid", ".capacity-bar"}


def _box_classes(css: str) -> set[str]:
    """css で、付けた物を欄（table-cell）でない形に変える組の名前。`a.go` のように欄でない要素だけの
    組と、`.world-grid .cell` のように表を入れない親（NO_TABLES）の中だけの組は、表の欄に付いても
    効かないので入れない。ほかの親は、表を入れるかもしれないので親を見ずに入れる。`.world-grid + .x`
    の `.x` は、中でなく後ろに並ぶ物なので入れる。"""
    keeps = {"table-cell", "none", "inherit", "unset", "revert", "revert-layer"}
    names: set[str] = set()
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        shown = re.search(r"(?<![-\w])display\s*:\s*([\w-]+)", body)
        if not shown or shown[1] in keeps:
            continue
        for selector in re.sub(r":(?:not|nth-[\w-]+)\([^)]*\)", "", selectors).split(","):
            # `A + B` と `A ~ B` の A は B の親でないので、消してから親を見る
            selector = re.sub(r"[^\s>+~]+\s*[+~]\s*", "", selector.strip())
            *parents, last = re.split(r"[\s>]+", selector)
            element = re.match(r"[a-z][a-z0-9]*", last)
            if element and element[0] not in ("td", "th"):
                continue
            if not NO_TABLES.intersection(parents):
                names.update(re.findall(r"\.([\w-]+)", last))
    return names


def _classes_that_make_boxes() -> set[str]:
    """server/static/css の全部のファイルの _box_classes。"""
    paths = (SERVER / "static" / "css").rglob("*.css")
    return set().union(*(_box_classes(path.read_text(encoding="utf-8")) for path in paths))


@pytest.mark.parametrize(
    "css, expected",
    [
        (".warning { display: block; }", {"warning"}),
        ("td.flag, .plain { display: inline-flex }", {"flag", "plain"}),
        # 親に表の名前が無くても、その親が表を入れるかもしれない
        (".chain-page .title { display: flex; }", {"title"}),
        # 表を入れない親の中でなく、後ろに並ぶ物。かっこの中の + は、並びの印ではない
        (".capacity-bar + .summary { display: flex; }", {"summary"}),
        (".capacity-bar ~ table .total { display: block; }", {"total"}),
        (".mark:nth-child(2n+1) { display: flex; }", {"mark"}),
        # 表を入れない親、欄でない要素、欄の形のまま、消した決まり
        (".world-grid .cell { display: flex; }", set()),
        (".world-grid > .row + .cell { display: flex; }", set()),
        ("a.go { display: inline-block; }", set()),
        (".warning-cell { display: table-cell; }", set()),
        ("/* .old { display: block; } */", set()),
    ],
)
def test_the_cell_check_reads_the_styles_that_can_reach_a_cell(css, expected):
    assert _box_classes(css) == expected


# JavaScript の ${...}（中の {...} は 1 段まで）と、テンプレートの {{ ... }}
EXPRESSION = r"\$\{(?:[^{}]|\{[^{}]*\})*\}|\{\{.*?\}\}"


def _class_names(value: str) -> set[str]:
    """class="…" に書いた組の名前。JS の ${...} とテンプレートの {{ ... }} の中は、引用符の中の文字
    だけを見る（`${r.warning ? 'warning-cell' : ''}` の r.warning は組の名前ではない）。` ` の中に
    もう 1 つ ${...} がある形は、内側を先に同じように読む。"""

    def words(match: re.Match[str]) -> str:
        inside = re.sub(EXPRESSION, words, match[0][2:], flags=re.S)
        return " ".join(re.findall(r"""["'`]([^"'`]*)["'`]""", inside))

    return set(re.findall(r"[\w-]+", re.sub(EXPRESSION, words, value, flags=re.S)))


def _cells_with(text: str, classes: set[str]) -> list[str]:
    """text（テンプレートか JavaScript）で、表の欄（td・th）に classes のどれかを付けた所。"""
    # {% if ... %} の条件は組の名前でなく、中の引用符で class="…" が切れるので、同じ長さの空白にする
    text = re.sub(r"\{%.*?%\}", lambda m: re.sub(r"[^\n]", " ", m[0]), text, flags=re.S)
    found = []
    # ${...} と {{ ... }} の中に外と同じ引用符があっても、そこで切らない
    for match in re.finditer(rf"""class=(["'])((?:{EXPRESSION}|(?!\1).)*)\1""", text, flags=re.S):
        # 組を付けた札の名前。${...} の中に書いた組も、すぐ前の（閉じていない）札の物と見る。
        # `a<b` のように英数字のすぐ後ろにある物は、比べる式で、開き札ではない
        before = text[max(0, match.start() - 600) : match.start()]
        tags = re.findall(r"(?:(?<![\w$])|(?=</))<(/?[a-z][a-z0-9]*)", before, flags=re.A)
        if tags and tags[-1] in ("td", "th"):
            line = text.count("\n", 0, match.start()) + 1
            found += [f"{line} {name}" for name in sorted(classes & _class_names(match[2]))]
    return found


@pytest.mark.parametrize(
    "text, expected",
    [
        ('<td class="warning">1</td>', ["1 warning"]),
        ('<th class="warning">見出し</th>', ["1 warning"]),
        ('<td class="num">1</td><td class="num warning">2</td>', ["1 warning"]),
        ("""\n<td${r.short > 0 ? ' class="warning"' : ""}>""", ["2 warning"]),
        ("""<td class="${r.short > 0 ? 'warning' : ''}">""", ["1 warning"]),
        ("""<td class="num{% if k == "x" %} warning{% endif %}">""", ["1 warning"]),
        ("""<td class="{{ flag|yesno:'warning,' }}">""", ["1 warning"]),
        # ${...} と {{ ... }} の中に、外と同じ引用符や、もう 1 段の {...} がある形
        ("""<td class="${r.short > 0 ? "warning" : ""}">""", ["1 warning"]),
        ("""<td class="{{ flag|yesno:"warning," }}">""", ["1 warning"]),
        ("""<td class="${r.short > 0 ? `warning ${r.kind}` : ""}">""", ["1 warning"]),
        ("""<td class="${a ? `num ${b ? 'warning' : ''}` : ''}">""", ["1 warning"]),
        # 詰めて書いた比べる式（<b は札ではない）
        ("""<td${a<b ? ' class="warning"' : ""}>""", ["1 warning"]),
        # 欄用の組と、組の名前でない変数の名前
        ('<td class="{% if warning %}warning-cell{% endif %}">', []),
        ("""<td class="${r.warning ? 'warning-cell' : ''}">""", []),
        ("""<td class="${a ? `num ${r.warning}` : ''}">""", []),
        # 欄の中の別の札と、閉じた欄の後ろ
        ('<td><small class="warning">1</small></td>', []),
        ('<td>約<small class="warning">1</small></td>', []),
        ("""<td>1</td>`; const mark = ' class="warning"';""", []),
    ],
)
def test_the_cell_check_reads_classes_as_written(text, expected):
    assert _cells_with(text, {"warning"}) == expected


def test_table_cells_keep_their_columns():
    """表の欄（td・th）に、欄の形を変える組を付けない。付いた欄が 2 つ続くと 1 つの欄に
    まとまって縦に並び、後ろの列が 1 つずつ左にずれる（品目のページの「買い手と売り手の別」の表で、
    「うち品物が足りなかった」の数が左の「買えなかった量」の欄に入っていた。掲示板 t/24 #55）。
    欄の注意の色は、段落用の `.warning` でなく `.warning-cell` を使う。"""
    boxes = _classes_that_make_boxes()
    assert {"warning", "inline-form"} <= boxes
    assert not boxes & {"warning-cell", "cell", "go", "facilities"}
    found = []
    for folder, pattern in (("templates", "*.html"), ("static/js", "*.js")):
        for path in sorted((SERVER / folder).rglob(pattern)):
            text = path.read_text(encoding="utf-8")
            found += [f"{path.relative_to(SERVER)}:{at}" for at in _cells_with(text, boxes)]
    assert not found

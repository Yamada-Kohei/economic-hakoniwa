"""飢えの前の合図（UI-98）: 食べ物を輸入に頼る割合・外貨の残り・食べ物の作る量の落ちを、国の画面と
国の要約（JSON・MCP）に同じ中身で出し、線を越えたら「注意」に知らせる。

前は、食べ物の作る量が落ちたのを外貨の壁で輸入で埋められない飢えが、起きるまで合図が無かった
（1200 ターンの長い遊びの後半の飢え、2026-12）。数の出し方は統計だけから組み立てる。
"""

from __future__ import annotations

import json

import pytest

from server.accounts import keys
from server.web import food_signal, overview
from tests.server.test_ai_players import _keyed, _players, _set_turn, _tool
from tests.server.test_reports import _stats

pytestmark = pytest.mark.django_db

TURN = 30


def _history(island, *, imported=400, price=10, holdings=2000, imports=500, recent=70, ago=100):
    """ターン 1〜TURN の統計。毎ターン食べた栄養 100・輸入した穀物の額 imported（値段 price）・
    輸入全体 imports。穀物の生産は、直近の 3 ターンが recent・1 年前の同じ時期（16〜18）と
    それ以外が ago。"""
    island.stats.all().delete()
    for turn in range(1, TURN + 1):
        _stats(
            island,
            turn,
            {
                "food.supplied": 100.0,
                "import.grain": float(imported),
                "price.grain": float(price),
                "trade.imports": float(imports),
                "fx.holdings": float(holdings),
                "production.grain": float(recent if turn > TURN - 3 else ago),
            },
        )


def test_the_three_numbers_are_built_from_the_stats(world):
    (_, _, _), (a, _, _) = _players(world)
    _history(a)
    values = food_signal.numbers(a, TURN)
    # 輸入した穀物 40 単位（額 400 ÷ 値段 10）× 栄養 1 ÷ 食べた 100
    assert values["import_share"] == pytest.approx(0.4)
    assert values["fx_turns"] == pytest.approx(4.0)  # 外貨 2000 ÷ 1 ターンの輸入 500
    assert values["production"] == pytest.approx(0.7)  # 直近 70 ÷ 1 年前の同じ時期 100
    data = food_signal.brief(a, TURN)
    assert data["warnings"] == ["import_share", "fx_turns", "production"] and data["alert"]
    assert [(r["key"], r["text"], r["warn"]) for r in data["rows"]] == [
        ("import_share", "40%", True),
        ("fx_turns", "輸入の 4 ターン分", True),
        ("production", "1 年前の 70%", True),
    ]


def test_a_use_in_other_production_is_not_counted_as_food_made(world):
    (_, _, _), (a, _, _) = _players(world)
    _history(a)
    # 直近の 3 ターンは穀物 70 作って 20 を原料に使った → 残り 50 は 1 年前の 100 の半分
    for turn in range(TURN - 2, TURN + 1):
        a.stats.create(turn=turn, name="use.grain", value=20.0)
    assert food_signal.numbers(a, TURN)["production"] == pytest.approx(0.5)


def test_no_notice_while_the_numbers_stay_inside_the_lines(world):
    (_, _, _), (a, _, _) = _players(world)
    _history(a, imported=100, holdings=9000, recent=95)
    data = food_signal.brief(a, TURN)
    assert data["warnings"] == []
    assert food_signal.alerts(data) == []
    assert [r["warn"] for r in data["rows"]] == [False, False, False]


def test_the_notice_comes_only_when_all_three_lines_are_crossed(world):
    """測り（長い世界）で、1 つや 2 つの合図は島×ターンの 3 割に出て出すぎだった。3 つ同時の
    ときだけ注意に出す。1 つ 2 つのときは数字だけで、行に色（warn）を付けない。"""
    (_, _, _), (a, _, _) = _players(world)
    _history(a)  # 作る量が落ち、輸入に頼り、外貨も細い
    data = food_signal.brief(a, TURN)
    assert data["alert"] is True and all(r["warn"] for r in data["rows"])
    (alert,) = food_signal.alerts(data)
    assert alert.kind == "food_signal"
    assert alert.text.startswith("食べ物の作る量が 1 年前の 70% に落ち、輸入に 40% 頼っているのに")
    assert "外貨の残りは輸入の 4 ターン分しかありません" in alert.text
    for kwargs in (
        {"recent": 100},  # 作る量は落ちていない
        {"holdings": 9000},  # 外貨は足りる
        {"imported": 50},  # 輸入に頼る割合が線の下
    ):
        _history(a, **kwargs)
        data = food_signal.brief(a, TURN)
        assert data["alert"] is False
        assert food_signal.alerts(data) == []
        assert not any(r["warn"] for r in data["rows"])
    _history(a, recent=100, holdings=9000)  # 輸入に頼るだけ: 数字は出すが注意はない
    data = food_signal.brief(a, TURN)
    assert data["warnings"] == ["import_share"] and food_signal.alerts(data) == []
    assert [r["text"] for r in data["rows"]][0] == "40%"


def test_a_thin_foreign_currency_does_not_matter_when_the_island_does_not_import_food(world):
    (_, _, _), (a, _, _) = _players(world)
    _history(
        a, imported=0, recent=100
    )  # 食べ物を輸入していない島は外貨が細くても飢えには関係しない
    data = food_signal.brief(a, TURN)
    assert data["warnings"] == []
    assert data["import_share"] == 0.0 and data["fx_turns"] == pytest.approx(4.0)
    assert "いまは飢えに関係しません" in data["rows"][1]["text"]


def test_lines_are_judged_by_the_shown_number(world):
    (_, _, _), (a, _, _) = _players(world)
    _history(a, imported=299)  # 29.9% は線 30% の手前（29.9% と出し、線を越えたとは言わない）
    data = food_signal.brief(a, TURN)
    assert "import_share" not in data["warnings"]
    assert data["rows"][0]["text"] == "29.9%"
    _history(a, recent=89)  # 89% は線 90% を下回った
    data = food_signal.brief(a, TURN)
    assert "production" in data["warnings"]


def test_nothing_to_show_before_the_first_stats_and_before_a_year_has_passed(world):
    (_, _, _), (a, _, _) = _players(world)
    a.stats.all().delete()
    assert food_signal.brief(a, None) is None
    assert food_signal.brief(a, TURN) is None
    # 建国の最初の半年: 1 年前が無いので作る量の比は出さず、輸入に頼る割合と外貨の残りだけ
    _stats(a, 5, {"food.supplied": 100.0, "trade.imports": 100.0, "fx.holdings": 900.0})
    data = food_signal.brief(a, 5)
    assert data["production"] is None
    assert [r["key"] for r in data["rows"]] == ["import_share", "fx_turns"]


def test_summary_page_and_mcp_show_the_same_signal(client, world):
    (alice, bob, _), (a, _, _) = _players(world)
    _history(a)
    _set_turn(world, TURN)
    _, token = keys.issue(alice)
    data = _keyed(token).get(f"/api/islands/{a.id}/summary").json()
    brief = food_signal.brief(a, TURN)
    assert data["food_security"] == json.loads(json.dumps(brief))
    told = [x for x in data["alerts"] if x.startswith("食べ物の作る量が 1 年前の 70% に落ち")]
    assert len(told) == 1
    assert [r["kind"] for r in data["todo"] if r["kind"] == "food_signal"] == ["food_signal"]
    text, error = _tool(_keyed(token), "summary")
    assert not error and json.loads(text)["food_security"] == data["food_security"]
    client.force_login(alice)
    page = client.get(f"/islands/{a.id}/home/").content.decode()
    assert "食べ物の見張り" in page and "輸入の 4 ターン分" in page and told[0] in page
    # ほかの人が見る島にも、同じ値と注意が出る（統計は誰にでも見える）
    client.force_login(bob)
    other = client.get(f"/islands/{a.id}/home/").content.decode()
    assert "食べ物の見張り" in other and told[0] in other
    assert told[0] in overview.island_alerts(a, False)[0]

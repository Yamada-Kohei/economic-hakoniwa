"""知らせ・わけ・状態の文（packs/base/locale/*/messages.yaml）の英語（W-412・UI-129）。

文は {名前} の引数で組み立てるので、英語の文に引数の抜けや書き間違いがあると、英語の画面だけで
値が消えたり、文を組み立てられずに落ちたりする。日本語の文と 1 つずつ突き合わせる。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace
from string import Formatter
from types import SimpleNamespace

import pytest

from hakoniwa_core import i18n
from hakoniwa_core.economy import companies
from hakoniwa_core.founding import found_island
from hakoniwa_core.game import load_game
from hakoniwa_core.log import OFF_MAP_FROM, OFF_MAP_TO, format_log
from hakoniwa_core.naming import facility_name, place_styles
from hakoniwa_core.state import OWNER_STATE
from tests.core.test_founding import plan_for

JAPANESE = re.compile(r"[぀-ヿ㐀-鿿（）、。「」：；！？・～〜]")


@pytest.fixture(scope="module")
def defs():
    return load_game().defs


@pytest.fixture(autouse=True)
def _language():
    """計算側の言語（区切りの「・」などを引く言語）を、試験の前の値に戻す。"""
    before = i18n.get_language()
    yield
    i18n.set_language(before)


def _fields(text: str) -> Counter:
    """文の引数（名前・書式・変換）と、それぞれの出てくる数。"""
    return Counter(
        (name, spec, conversion)
        for _, name, spec, conversion in Formatter().parse(text)
        if name is not None
    )


def test_every_message_is_in_english(defs):
    ja, en = (defs.locales[lang]["messages"] for lang in ("ja", "en"))
    assert len(ja) > 1000
    assert sorted(set(ja) ^ set(en)) == []
    assert [key for key, text in en.items() if not text.strip()] == []
    assert [key for key, text in en.items() if JAPANESE.search(text)] == []


def test_english_messages_take_the_same_arguments(defs):
    """引数の名前と書式は両方の言語で同じ。1 単位の値段だけは、日本語は「1{unit}あたり」、英語は
    単位の名前を使わず per unit と書く（英語の単位は複数形なので per tons になるため）。"""
    ja, en = (defs.locales[lang]["messages"] for lang in ("ja", "en"))
    per_unit = {key: ja[key].count("1{unit}") for key in ja}
    assert {key for key in ja if en[key].count("per unit") != per_unit[key]} == set()
    different = {
        key: (dict(_fields(ja[key])), dict(_fields(en[key])))
        for key in ja
        if _fields(ja[key].replace("1{unit}", "1")) != _fields(en[key])
    }
    assert different == {}


def test_facilities_without_a_tile_are_on_the_island(defs):
    """マスを持たない施設（運送業など）の文は、場所の所を「島の」に替える。替える元の書き方が
    文にないと、英語の画面だけに (-1, -1) が出る。"""
    ja, en = (defs.locales[lang]["messages"] for lang in ("ja", "en"))
    placed = [k for k, t in ja.items() if "{facility}" in t and ja[OFF_MAP_FROM] in t]
    assert len(placed) > 50
    assert [k for k in placed if en[OFF_MAP_FROM] not in en[k]] == []
    args = {"facility": "transport", "x": -1, "y": -1}
    text = format_log(defs, "facility_stopped_riot", args, "en")
    assert en[OFF_MAP_TO] in text and "-1" not in text
    text = format_log(defs, "facility_stopped_riot", {**args, "x": 3, "y": 4}, "en")
    assert "at (3, 4)" in text and en[OFF_MAP_TO] not in text


def _scaled_good(defs) -> str:
    """見せる量が計算の量と違う財（display_scale が 1 でない物）。"""
    return next(g for g in defs.goods if defs.display_scale(g) != 1)


def _numbers(text: str) -> list[str]:
    """文に出た 2 けた以上の数（日本語だけに出る「1 トンあたり」の 1 は数えない）。"""
    return sorted(n for n in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text) if len(n) > 1)


def test_amounts_and_prices_are_the_same_in_both_languages(defs):
    """量と値段は見せる単位に直して書く。どの引数を直すかは日本語の文で見分けるので、英語の語順でも
    同じ数になる。"""
    good, ja = _scaled_good(defs), defs.locales["ja"]["messages"]
    checked = 0
    for key, source in ja.items():
        names = {name for name, _, _ in _fields(source)}
        if not {"good", "unit"} <= names | {"good"} or "unit" not in names:
            continue
        args = {name: 7300 + 11 * i for i, name in enumerate(sorted(names))}
        args = {k: v for k, v in args.items() if k not in ("unit", "facility", "x", "y")}
        args |= {"good": good, "facility": "farm", "x": 3, "y": 4}
        shown = []
        for lang in ("ja", "en"):
            i18n.set_language(lang)
            shown.append(_numbers(format_log(defs, key, args, lang)))
        assert shown[0] == shown[1], key
        checked += 1
    assert checked > 5


def test_lowest_price_in_the_cap_notice_is_scaled(defs):
    """売り手が 1 人もいない公定の上限の知らせは「1 単位あたり約 {lowest}」と書くので、値段の
    見分けにかからず、見せる単位に直していなかった（display_scale の分だけ高く出ていた）。"""
    good = _scaled_good(defs)
    scale = defs.display_scale(good)
    args = {"good": good, "cap": 1000 * scale, "lowest": 3000 * scale}
    for lang in ("ja", "en"):
        text = format_log(defs, "price_cap_no_sellers", args, lang)
        assert "3,000" in text and f"{3000 * scale:,}" not in text.replace("3,000", "")


def test_message_without_english_is_shown_in_japanese(defs):
    """MOD が日本語の文だけを足したときは、名前（鍵）でなく日本語の文を出す。"""
    ja = {**defs.locales["ja"]}
    ja["messages"] = {**ja["messages"], "mod_notice": "{facility}が光りました"}
    defs = replace(defs, locales={**defs.locales, "ja": ja})
    farm = defs.name("facilities", "farm", "en")
    assert format_log(defs, "mod_notice", {"facility": "farm"}, "en") == f"{farm}が光りました"
    assert defs.name("messages", "no_such_message", "en") == "no_such_message"


def test_state_firms_are_named_in_the_readers_language(defs):
    firm = {companies.OWNER: OWNER_STATE, companies.SECTOR: "power"}
    island = SimpleNamespace(name="倭国", economy=SimpleNamespace(firms={"3": firm}))
    i18n.set_language("ja")
    assert companies.display_name(island, defs, 3) == "倭国国営電力"
    i18n.set_language("en")
    assert companies.display_name(island, defs, 3) == "倭国 State Power"
    i18n.set_language(None)  # ターンの処理など、言語の渡っていない所は日本語
    assert companies.display_name(island, defs, 3) == "倭国国営電力"
    firm[companies.NAME] = "日の出電力"  # 付けた名前はどの言語でもそのまま
    i18n.set_language("en")
    assert companies.display_name(island, defs, 3) == "日の出電力"


def test_towns_and_the_government_office_are_named_in_the_readers_language(defs):
    """町の段階（村・町）と、種類の名前をそのまま使う庁舎だけ読む人の言語で出し、地名の入る名前と
    人の付けた名前はどの言語でも同じ。"""
    game = load_game()
    island = found_island(defs, game.config, plan_for(game, "market"), 1, 0, 0)
    home = next(f for f in island.facilities if f.kind == "housing")
    office = island.facility_at(*island.capital)
    farm = next(f for f in island.facilities if f.kind == "farm")

    def names(lang: str | None) -> list[str]:
        i18n.set_language(lang)
        return [facility_name(defs, game.config, island, f) for f in (home, office, farm)]

    level = home.ext["level"]
    ja, en = names("ja"), names("en")
    assert ja[:2] == [defs.name("settlements", level), "中央省庁"]
    assert en[:2] == [
        defs.name("settlements", level, "en"),
        defs.name("facilities", office.kind, "en"),
    ]
    assert not any(JAPANESE.search(name) for name in en[:2])
    assert en[2] == ja[2] and JAPANESE.search(ja[2])
    assert names(None) == names("fr") == ja  # 渡っていない言語・表示名のない言語は世界の言語
    office.name = "白い館"
    assert names("en")[1] == "白い館"


def test_place_name_styles_have_english_labels(defs):
    config = load_game().config
    ja, en = place_styles(defs, config), place_styles(defs, config, "en")
    assert list(ja) == list(en) == list(defs.naming["ja"]["places"])
    assert ja["nordic"] == "北欧風" and en["nordic"] == "Nordic"
    assert not any(JAPANESE.search(label) for label in en.values())
    assert set(defs.locales["en"]["place_styles"]) == set(en)  # 使われない訳を残さない
    assert place_styles(defs, config, "fr") == ja

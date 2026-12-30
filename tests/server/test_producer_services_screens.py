"""企業向けサービス（W-341。設計書 17 PS-11）の画面・JSON API・AI の道具。

切り替え producer_services.enabled が入の世界（2026-12-30 から既定）では、施設のページ・地図の
マスの窓・JSON API・MCP の道具が、設備の保守と事業所の売れ行きを同じ文で持ち主だけに出し、
買えなかった月も品不足に数えない。
切の世界では、財も節も統計もどこにも出ない。施設の数は、市場の段と決算の段が残す形で直に置く
（ターンは回さない）。その形が計算の側とずれていないことは、本物のターンを回した島で 1 本だけ見る。
"""

from __future__ import annotations

import argparse
import contextlib
import html
import io
import json
from pathlib import Path

import pytest
import yaml
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from hakoniwa_core.economy import producer_services as ps
from hakoniwa_core.founding import found_island
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE, IslandState
from hakoniwa_core.state.generate import generate_world
from server.accounts import keys
from server.economy.models import MarketRecord
from server.game import get_game
from server.web import chain, display, mcp, producer_services, reports, slowdown, todo
from server.world import models as m
from server.world.repository import create_island, facility_from_row
from tests.core.test_finance import run
from tests.core.test_founding import plan_for
from tests.server.test_ai_players import _hk, _keyed, _tool

pytestmark = pytest.mark.django_db

REPO = Path(__file__).resolve().parents[2]
GOOD, OFFICE = "business_services", "service_office"
NAMES = ("企業向けサービス", "サービス事業所")
STATS = {
    "upkeep.hours": 40,
    "upkeep.paid": 68_000,
    "upkeep.spared": 150_000,
    "upkeep.share": 0.09,
    "producer_services.unused": 60,
}
# 1000 分の 1 人月・お金・1000 分の 1
NOTE = {
    "need": 100_000,
    "asked": 60_000,
    "unpaid": 5_000,
    "hours": 40_000,
    "paid": 68_000,
    "share": 90,
    "spared": 150_000,
}


@pytest.fixture
def switched_off(tmp_path, settings):
    """切り替えが切の世界（既定を入にする前の形。財と施設は、定義を読む時に外れる）。"""
    raw = yaml.safe_load((REPO / "game.yaml").read_text(encoding="utf-8"))
    raw["producer_services"]["enabled"] = False
    raw["packs_dirs"], raw["schemas_dir"] = [str(REPO / "packs")], str(REPO / "schemas")
    path = tmp_path / "game.yaml"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    usual, settings.HAKONIWA_GAME_CONFIG = settings.HAKONIWA_GAME_CONFIG, str(path)
    get_game.cache_clear()
    yield get_game()
    # ふつうの設定で読み直しておく（空のままだと、次に来た DB を使わない試験が、世界の倍を読めない）
    settings.HAKONIWA_GAME_CONFIG = usual
    get_game.cache_clear()
    get_game()


def _island(economy: str, name: str):
    """建国の島に、保守を買った国営と民営の施設と、事業所を 1 つずつ置く（島, 国営, 民営,
    事業所）。"""
    cache.clear()
    game = get_game()
    world = m.World.objects.first() or m.World.objects.create(turn=2, seed=1)
    place = m.Island.objects.count()  # 島ごとに違う区画
    state = found_island(game.defs, game.config, plan_for(game, economy=economy), 0, place, 0)
    held = [f for f in state.facilities if ps.has_upkeep(game.defs, game.config, f)]
    public, private, office = held[:3]
    office.kind, office.recipe, office.owner = OFFICE, "default", OWNER_PRIVATE
    office.stock, office.status = {}, ""
    office.economy = {"sales": {GOOD: [200_000, 140_000, 0]}, "ask": {GOOD: 1_700}}
    public.owner, private.owner = OWNER_STATE, OWNER_PRIVATE
    for f in (public, private):
        f.economy[ps.UPKEEP] = dict(NOTE)
    state.economy.prices[GOOD] = 1_700
    user = User.objects.create_user(name, password="a-long-pass-123")
    island = create_island(world, state, owner=user)
    for turn in (0, 1, 2):  # 3 か月続けて、買いたい量の 2 割しか買えていない
        MarketRecord.objects.create(
            island=island,
            turn=turn,
            good=GOOD,
            price=1_700,
            volume=140_000,
            demand=700_000,
            supply=200_000,
            kind="trade",
        )
    stats = {**STATS, f"production.{GOOD}": 200}
    m.StatRecord.objects.bulk_create(
        m.StatRecord(island=island, turn=2, name=k, value=v) for k, v in stats.items()
    )
    rows = [island.facilities.get(number=f.id) for f in (public, private, office)]
    return island, *rows


def _state(island: m.Island, without: int | None = None) -> IslandState:
    """画面が読む島の状態（番号 without の施設を除ける）。"""
    state = display.island_for_naming(island)
    state.facilities = [f for f in state.facilities if f.id != without]
    return state


def _browser(name: str) -> Client:
    client = Client()
    assert client.login(username=name, password="a-long-pass-123")
    return client


def _page(client: Client, url: str) -> str:
    res = client.get(url)
    assert res.status_code == 200, (url, res.status_code)
    return html.unescape(res.content.decode())


def test_the_screens_read_what_a_real_turn_leaves():
    """市場の段と決算の段が残した数の名前と単位が、画面の側と合う。事業所の建つまで本物のターンを
    回した島を、データベースを通して読む。"""
    game = get_game()
    state_world = generate_world(1, 1, game.config, game.defs)
    run(game, state_world, 13)
    (state,) = state_world.islands.values()
    office = next(f for f in state.facilities if f.kind == OFFICE and f.built)
    buyer = max(state.facilities, key=lambda f: f.economy.get(ps.UPKEEP, {}).get("hours", 0))
    user = User.objects.create_user("real-turn", password="a-long-pass-123")
    row = create_island(m.World.objects.create(turn=13, seed=1), state, owner=user)
    owner, api = _browser("real-turn"), f"/api/islands/{row.id}/facilities"
    shown = owner.get(f"{api}/{buyer.id}").json()["facility"]["upkeep"]
    note = buyer.economy[ps.UPKEEP]
    for key in ("need", "asked", "unpaid", "hours"):
        assert shown[key] == display.amount(note[key], GOOD), key
    assert shown["share"] == note["share"] / 1000 > 0
    assert shown["hours"] > 0 and f"{shown['hours']:g} 人月を" in shown["text"]
    sales = owner.get(f"{api}/{office.id}").json()["facility"]["office"]
    offered, sold, _ = office.economy["sales"][GOOD]
    assert (sales["offered"], sales["sold"]) == tuple(
        display.amount(q, GOOD) for q in (offered, sold)
    )
    assert offered >= sold > 0 and "が売れました" in sales["text"]
    # 国全体の 1 行は、施設ごとの合計と合う
    total = producer_services.island_info(state.stats, "¤")
    hours = sum(f.economy.get(ps.UPKEEP, {}).get("hours", 0) for f in state.facilities)
    assert total["hours"] == display.amount(hours, GOOD) == display.amount(sold, GOOD)
    assert total["unused"] == display.amount(offered - sold, GOOD)


def test_owners_read_the_same_text_everywhere_and_others_do_not():
    island, public, private, office = _island("market", "upkeep-owner")
    _island("mixed", "upkeep-other")
    owner, other = _browser("upkeep-owner"), _browser("upkeep-other")
    _, token = keys.issue(island.owner, "upkeep-test")
    agent = _keyed(token)
    bought = "要る手間 100 人月のうち 40 人月を ¤68,000 で買い、設備の傷みを 9.0% 減らしました"
    dear = "減る傷みの値打ちより料金が高い（40 人月）"
    why = f"買わなかったわけ: {dear}・{{}}（5 人月）・{{}}（15 人月）。"
    short = "サービス事業所の人月が足りない"
    texts = {
        public.number: ("upkeep", why.format("公共事業費が足りない", short)),
        private.number: ("upkeep", why.format("手元のお金が足りない", short)),
        office.number: (
            "office",
            "料金は 1 人月 ¤1,700。売りに出した 200 人月のうち 140 人月が売れました。",
        ),
    }
    for row in (public, private, office):
        key, expected = texts[row.number]
        url = f"islands/{island.id}/facilities/{row.number}"
        text = owner.get(f"/api/{url}").json()["facility"][key]["text"]
        assert expected in text and (key == "office" or text.startswith(bought))
        # 施設のページ・地図のマスの窓・AI の道具（マスを読む tile）が、API と同じ文
        assert text in _page(owner, f"/{url}/")
        tile = owner.get(reverse("api_tile", args=[island.id, row.x, row.y])).json()
        assert tile["facility"][key]["text"] == text
        answer, failed = _tool(agent, "tile", island=island.id, x=row.x, y=row.y)
        assert not failed and text in json.loads(answer)["facility"][key]["text"]
        # ほかの国の人とログインしていない人には出さない（帳簿と同じ）
        for viewer in (other, Client()):
            data = viewer.get(f"/api/{url}").json()
            assert "upkeep" not in data["facility"] and "office" not in data["facility"]
            assert text not in _page(viewer, f"/{url}/")


def test_reasons_when_nothing_was_bought():
    """事業所のない島の施設。見せる桁で 0 になる端数は書かない。"""
    island, public, _, office = _island("planned", "no-office")
    f = facility_from_row(public)
    f.economy[ps.UPKEEP] = {**NOTE, "asked": 99_999, "unpaid": 0, "hours": 0, "paid": 0, "share": 0}
    state = _state(island, without=office.number)
    text = producer_services.facility_info(state, f, "¤")["upkeep"]["text"]
    assert text == (
        "要る手間 100 人月を買っていません。"
        "買わなかったわけ: 島にサービス事業所がない（100 人月）。"
    )
    f.economy[ps.UPKEEP] = {**NOTE, "need": 0, "asked": 0, "unpaid": 0, "hours": 0}
    assert producer_services.facility_info(state, f, "¤") == {}


def test_an_office_that_offered_nothing_says_so():
    island, _, _, office = _island("market", "nothing-offered")
    state, f = _state(island), facility_from_row(office)
    f.economy["sales"] = {}
    text = producer_services.facility_info(state, f, "¤")["office"]["text"]
    assert text == "このターンは売りに出した手間がありません。"


def test_an_office_at_the_official_price_shows_its_sales():
    """公定価格の国は指値を付けずに出すので、売れ行きは late_sales に残る（計算の側は、
    tests/core/test_producer_services.py の test_a_state_office_sells_at_the_official_price）。"""
    island, _, _, office = _island("planned", "official-price")
    state, f = _state(island), facility_from_row(office)
    f.economy["late_sales"] = {GOOD: f.economy.pop("sales")[GOOD][:2]}
    shown = producer_services.facility_info(state, f, "¤")["office"]
    assert (shown["offered"], shown["sold"]) == (200, 140)
    assert shown["text"] == (
        "料金は 1 人月 ¤1,700。売りに出した 200 人月のうち 140 人月が売れました。"
    )


def test_going_without_is_never_shown_as_a_shortage():
    island, public, private, office = _island("market", "no-alarm")
    owner = _browser("no-alarm")
    stats = {**STATS, f"production.{GOOD}": 200}
    row = next(r for r in reports.market_table(island, stats, "¤", True) if r["good"] == GOOD)
    assert row["demand"] > row["volume"] and "unmet" not in row
    assert "足りない財には数えません" in row["note"]
    assert row["note"] in _page(owner, f"/islands/{island.id}/market/{GOOD}/")
    api = f"/api/islands/{island.id}/market"
    data = owner.get(f"{api}/{GOOD}").json()
    assert data["note"] == row["note"] and "unmet" not in data["latest"]
    assert "note" not in owner.get(f"{api}/steel").json()
    # 産業の鎖: 使った量と使う施設は出し、品不足の印は付けない
    view = chain.chain_view(island, stats, "¤", True)
    cell = next(g for t in view["tiers"] for g in t["goods"] if g["good"] == GOOD)
    assert cell["short"] is False and (cell["made"], cell["used"]) == (200, 40)
    assert {k["kind"] for k in cell["makers"]} == {OFFICE}
    assert {public.kind, private.kind} <= {k["kind"] for k in cell["users"]}
    # 今月すべきこと・国の要約の助言・AI の要約
    data = owner.get(f"/api/islands/{island.id}/summary").json()
    shown = json.dumps(
        [data.get("advice"), data.get("alerts"), data.get("todo")], ensure_ascii=False
    )
    assert NAMES[0] not in shown
    assert NAMES[0] not in json.dumps(todo._unmet_goods(island, [row]), ensure_ascii=False)
    assert "short" not in row and "lacking" not in row
    steel = {**row, "lacking": 560, "short": True, "good": "steel", "name": "鋼鉄"}
    assert todo._unmet_goods(island, [steel])


def test_hints_name_only_what_can_be_done():
    """ためておけず運べない財の売れ残りに、国の倉庫での買い取りや輸出を勧めない。"""
    island, _, _, office = _island("market", "hints")
    facts, f = slowdown.Facts(island), facility_from_row(office)
    service = slowdown._hint(facts, f, ["unsold"], GOOD)
    assert service == "「補助金の変更」で生産補助を出して費用の下限を下げることができます。"
    steel = slowdown._hint(facts, f, ["unsold"], "steel")
    assert "国の倉庫" in steel and "輸出" in steel
    assert "国の倉庫" not in slowdown._hint(facts, f, ["unsold"], "retail")


def _hk_facilities(client: Client, island: m.Island) -> tuple[int, list[str]]:
    """試し遊びの道具 hk.py facilities の（終わりの番号, 画面に出た行）。"""

    class Reader:
        def get(self, path):
            res = client.get(path)
            return res.status_code, res.content.decode(), path

    out = io.StringIO()
    args = argparse.Namespace(island=island.id, json=False, status=None)
    with contextlib.redirect_stdout(out):
        code = _hk().cmd_facilities(Reader(), args)
    return code, out.getvalue().splitlines()


def _report_spec() -> str:
    """AI の道具 report の説明。"""
    return next(s for s in mcp._tool_specs() if s["name"] == "report")["description"]


def test_statistics_guide_and_chain_picture():
    island, *_ = _island("market", "stats")
    owner = _browser("stats")
    _, token = keys.issue(island.owner, "stats-test")
    url = f"islands/{island.id}/facilities"
    answer, failed = _tool(_keyed(token), "report", island=island.id, page="facilities")
    text = json.loads(answer)["upkeep"]["text"]
    assert not failed and text == owner.get(f"/api/{url}").json()["upkeep"]["text"]
    assert text == (
        "設備の保守（企業向けサービス）: 国全体で 40 人月を ¤68,000 で買い、設備の傷みを 9.0% "
        "減らしました（防いだ分 ¤150,000）。売れ残った手間は 60 人月です。"
    )
    assert text in _page(owner, f"/{url}/")
    # 試し遊びの道具（文字だけの一覧）と、AI の道具の説明にも
    code, printed = _hk_facilities(owner, island)
    assert code == 0 and printed[-1] == text
    assert "設備の保守" in _report_spec() and "note" in _report_spec()
    # ほかの国の人には、ほかの統計と同じ形で数だけ
    abroad = _page(Client(), f"/{url}/")
    assert "設備の保守で防いだ傷みの割合" in abroad and "9%" in abroad and text not in abroad
    assert "upkeep" not in Client().get(f"/api/{url}").json()
    guide = _page(owner, "/help/")
    assert 'id="upkeep"' in guide and "その月の設備の傷みが最大 15% 減ります" in guide
    assert "に 20% を足した値段です" in guide
    data = json.loads(
        _page(owner, "/help/chain/")
        .split('id="chain-data" type="application/json">')[1]
        .split("<")[0]
    )
    assert GOOD in {g for col in data["cols"] for g in col}
    assert [s["g"] for s in data["sinks"] if s["id"] == "upkeep"] == [[GOOD]]
    used = {g for f in data["facs"] for r in f["r"] for g, _ in (*r["in"], *r["out"])}
    assert used <= {g for col in data["cols"] for g in col}


def test_nothing_is_shown_while_it_is_off(client, switched_off, world):
    """切の世界では、財・節・統計・図のどこにも出ない。

    /api/defs のテーマ（地図の絵のファイルと色の一覧）だけは見ない。画面に出ない描く側の一覧で、
    切り替えによらず、使わない絵の名前も並ぶ（docs/map-art.md）。
    """
    assert not ps.enabled(get_game().config)
    island = m.Island.objects.first()
    place, api = f"/islands/{island.id}", f"/api/islands/{island.id}"
    number = island.facilities.first().number
    urls = ["/help/", "/help/chain/", "/api/defs", f"{api}/summary", f"{api}/facilities/{number}"]
    urls += [f"{place}/{page}/" for page in ("facilities", "market", "chain")]
    for url in urls:
        page = _page(client, url)
        if url == "/api/defs":
            page = json.dumps({**json.loads(page), "theme": None}, ensure_ascii=False)
        for word in (*NAMES, 'id="upkeep"', "設備の保守で防いだ", GOOD, OFFICE):
            assert word not in page, (url, word)
    assert client.get(f"{place}/market/{GOOD}/").status_code == 404
    assert "設備の保守" not in _report_spec()

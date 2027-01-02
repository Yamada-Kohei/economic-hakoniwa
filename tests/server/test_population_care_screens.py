"""病院（PO-76）と子育ての手当（PO-77）の画面・JSON API・AI の道具（UI-145）。

切り替え population.health・population.child_allowance が切の世界では、施設も欄も説明もどこにも
出ない。入の世界では、病院の受け持てる人数と医療の届いた人・建てる前の見込み・地図の重ね
表示・医療費の目安・手当の額の見込みが、画面と API と AI の道具で同じ数と同じ文になる。
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest
import yaml
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from hakoniwa_core import facilities as fac
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import HEALTH, family, health
from hakoniwa_core.founding import found_island
from hakoniwa_core.geo import distance
from hakoniwa_core.state import OWNER_STATE, Facility
from server.accounts import keys
from server.game import get_game
from server.web import budget_guide, display
from server.world import models as m
from server.world.repository import create_island, facility_from_row, load_island
from tests.core.test_founding import plan_for
from tests.server.test_ai_players import _keyed, _tool

pytestmark = pytest.mark.django_db

REPO = Path(__file__).resolve().parents[2]
KIND = "hospital"
RATE = 700  # 稼働率（1000 分の 1）
WORDS = ("病院", "医療", "子育ての手当")
PLAIN_BIRTHS = ["population.births", "population.deaths", "population.starved"]


def _restarted(tmp_path, settings, on: bool):
    """2 つの切り替えを on にして、サーバーを起動し直した世界。"""
    raw = yaml.safe_load((REPO / "game.yaml").read_text(encoding="utf-8"))
    raw["population"]["health"]["enabled"] = on
    raw["population"]["child_allowance"]["enabled"] = on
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


@pytest.fixture
def switched_on(tmp_path, settings):
    yield from _restarted(tmp_path, settings, True)


@pytest.fixture
def switched_off(tmp_path, settings):
    yield from _restarted(tmp_path, settings, False)


def _island(name: str, hospital: bool = True, economy: str = "market") -> m.Island:
    """建国の島。hospital が真なら、人のいちばん多いマスのそばに、7 割で動く病院を 1 つ。"""
    cache.clear()
    game = get_game()
    world = m.World.objects.first() or m.World.objects.create(turn=2, seed=1)
    place = m.Island.objects.count()  # 島ごとに違う区画
    state = found_island(game.defs, game.config, plan_for(game, economy=economy), 0, place, 0)
    if hospital:
        x, y = _free(game, state)
        f = Facility(
            id=max(f.id for f in state.facilities) + 1,
            kind=KIND,
            x=x,
            y=y,
            owner=OWNER_STATE,
            built=True,
            recipe="default",
        )
        f.operating_rate = RATE
        f.workers = 70
        state.facilities.append(f)
    user = User.objects.create_user(name, password="a-long-pass-123")
    island = create_island(world, state, owner=user)
    stats = {
        "population.births": 100,
        "population.deaths": 50,
        "health.reach": 41.8,
        "health.saved": 12.4,
        "child_allowance.paid": 5_000,
        "spent.child_allowance": 5_000,
        "spent.health": 300,
    }
    if hospital:
        m.StatRecord.objects.bulk_create(
            m.StatRecord(island=island, turn=2, name=k, value=v) for k, v in stats.items()
        )
    return island


def _free(game, state) -> tuple[int, int]:
    """人のいちばん多いマスにいちばん近い、病院を建てられる空いた平地。"""
    people = health.residents(state)
    town = max(people, key=people.__getitem__)
    sites = [
        (t.x, t.y)
        for t in state.tiles
        if fac.placement_problem(game.defs, state, KIND, t.x, t.y) is None
    ]
    return min(sites, key=lambda pos: (distance(pos, town), pos))


def _browser(name: str) -> Client:
    client = Client()
    assert client.login(username=name, password="a-long-pass-123")
    return client


def _agent(island: m.Island) -> Client:
    return _keyed(keys.issue(island.owner, "care-test")[1])


def _page(client: Client, url: str) -> str:
    res = client.get(url)
    assert res.status_code == 200, (url, res.status_code)
    return html.unescape(res.content.decode())


def _hospital(island: m.Island) -> m.Facility:
    return island.facilities.get(kind=KIND)


# --- 切の世界 -----------------------------------------------------------------------------


def test_nothing_is_shown_while_the_switches_are_off(switched_off):
    island = _island("care-off", hospital=False)
    owner, agent = _browser("care-off"), _agent(island)
    defs = owner.get(reverse("api_defs")).json()
    assert KIND not in defs["facilities"]
    policy = owner.get(f"/api/islands/{island.id}/orders").json()["policy"]
    assert "health" not in policy["budget"]
    assert not [key for key in policy if key.startswith("child_allowance")]
    # 命令の中身の形にも、書いても断られる項目は出さない
    assert _order_items(owner) == (False, False)
    assert _birth_lines(owner, island) == PLAIN_BIRTHS
    assert "health" not in owner.get(f"/api/islands/{island.id}/summary").json()
    assert "health" not in owner.get(f"/api/islands/{island.id}/map?health=1").json()
    answer, failed = _tool(agent, "map", overlay="health")
    assert failed and "health" not in answer
    for url in ("/help/", "/help/start/", f"/islands/{island.id}/fiscal/"):
        text = _page(owner, url)
        assert not [word for word in WORDS if word in text], url


# --- 病院 ---------------------------------------------------------------------------------


def test_a_hospital_shows_the_same_reach_everywhere(switched_on):
    game = switched_on
    island = _island("care-owner")
    row = _hospital(island)
    spec = game.defs.facilities[KIND]["health"]
    owner, agent = _browser("care-owner"), _agent(island)
    tile = owner.get(reverse("api_tile", args=[island.id, row.x, row.y])).json()
    care = tile["facility_health"]
    state = load_island(island)
    near = health.patients(state, game.defs, KIND, (row.x, row.y))
    assert care["near"] == sum(near.values()) > 0
    assert care["full"] == spec["capacity"] and care["seats"] == spec["capacity"] * RATE / 1000
    # 病院が 1 つなら、届いた人は受け持てる人数か範囲に住む人の少ないほう
    assert care["reached"] == pytest.approx(min(care["seats"], care["near"]), abs=1)
    assert care["percent"] == round(100 * care["reached"] / care["near"])
    texts = [r["text"] for r in care["rows"]]
    assert [r["label"] for r in care["rows"]] == [
        "受け持てる人数",
        "届く範囲に住む人",
        "そのうち医療の届いた人",
    ]
    assert f"{care['seats']:,} 人（全力なら {care['full']:,} 人）" in texts
    # 施設のページ・施設の API・AI の道具が、同じ文
    url = f"islands/{island.id}/facilities/{row.number}"
    page = _page(owner, f"/{url}/")
    data = owner.get(f"/api/{url}").json()
    answer, failed = _tool(agent, "tile", island=island.id, x=row.x, y=row.y)
    assert not failed
    assert json.loads(answer)["facility_health"] == care == data["facility"]["health"]
    assert all(text in page for text in texts)


def test_the_build_check_says_how_many_people_a_new_hospital_reaches(switched_on):
    game = switched_on
    island = _island("care-build")
    owner, agent = _browser("care-build"), _agent(island)
    state = load_island(island)
    best = health.best_sites(state, game.defs, KIND, 3)
    (x, y), people = best[0]
    payload = {"facility": KIND, "x": x, "y": y}
    url = f"/api/islands/{island.id}/orders/check"
    body = json.dumps({"kind": "build", "payload": payload})
    data = owner.post(url, body, content_type="application/json").json()
    assert data["ok"], data
    care = data["health"]
    assert (care["people"], care["radius"]) == (
        people,
        game.defs.facilities[KIND]["health"]["radius"],
    )
    assert [(b["x"], b["y"], b["people"]) for b in care["best"]] == [
        (bx, by, count) for (bx, by), count in best
    ]
    # 勧める所どうしは、範囲の幅より離れている（隣のマスばかり並べない）
    spots = [pos for pos, _ in best]
    assert all(distance(a, b) > care["radius"] for i, a in enumerate(spots) for b in spots[i + 1 :])
    assert f"新しく {people:,} 人に医療が届く見込み" in care["text"]
    assert f"新しく届く人の多いマス: ({x}, {y}) {people:,} 人" in care["text"]
    answer, failed = _tool(agent, "check_order", kind="build", payload=payload)
    assert not failed and json.loads(answer)["health"] == care
    # ほかの施設の確かめには出ない
    body = json.dumps({"kind": "build", "payload": {**payload, "facility": "school"}})
    assert "health" not in owner.post(url, body, content_type="application/json").json()


def test_the_build_check_says_what_a_hospital_costs_until_the_budget_covers_it(switched_on):
    """医療費は建国の値が 0 なので、足りないうちは、全力で動かすのに要る額を建てる前に知らせる。"""
    game = switched_on
    island = _island("care-cost")
    owner = _browser("care-cost")
    state = load_island(island)
    (x, y), _ = health.best_sites(state, game.defs, KIND, 1)[0]
    url = f"/api/islands/{island.id}/orders/check"

    def notes(kind=KIND):
        body = json.dumps({"kind": "build", "payload": {"facility": kind, "x": x, "y": y}})
        data = owner.post(url, body, content_type="application/json").json()
        assert data["ok"], data
        return [n for n in data["notes"] if "医療費" in n]

    need = budget_guide.staffed_year(state, HEALTH, KIND)
    staff = fac.workers_needed(game.defs, KIND) * state.economy.average_wage
    now = budget_guide.guide(island)[HEALTH]["limit"]  # 今ある病院の分
    assert now > staff * TURNS_PER_YEAR and need - now > staff * TURNS_PER_YEAR
    island.policy["budget"][HEALTH] = need - 1
    island.save()
    (text,) = notes()
    cur = (island.names or {}).get("currency_symbol", "")
    assert all(display.money_text(v, cur) in text for v in (need, need - 1))
    assert notes("school") == []
    island.policy["budget"][HEALTH] = need
    island.save()
    assert notes() == []


def test_the_map_overlay_matches_the_core(switched_on):
    game = switched_on
    island = _island("care-map")
    owner, agent = _browser("care-map"), _agent(island)
    state = load_island(island)
    reached = health.reach(state, game.defs)
    shown = owner.get(f"/api/islands/{island.id}/map?health=1").json()["health"]
    assert shown == [
        round(100 * reached.get((t.x, t.y), 0.0)) if t.population else None for t in state.tiles
    ]
    assert max(v for v in shown if v is not None) > 0
    # ふだんは読まない（選んだときだけ）
    assert "health" not in owner.get(f"/api/islands/{island.id}/map").json()
    answer, failed = _tool(agent, "map", overlay="health")
    assert not failed and "重ね表示: 医療の届いた割合" in answer
    rows = [r for r in answer.splitlines() if re.match(r"^\s*\d+ ", r)]
    (x, y), share = max(reached.items(), key=lambda item: item[1])
    percent = round(100 * share)
    assert rows[y][4 + x] == ("*" if percent >= 100 else str(percent // 10))


def test_a_hospital_that_cannot_afford_medicine_does_not_talk_about_schools(switched_on):
    island = _island("care-price")
    row = _hospital(island)
    f = facility_from_row(row)
    f.status, f.operating_rate = "public_price:consumer_goods", 0
    assert display.status_text(f) == "薬の元が高くて買えない（消費財）"
    assert "医療費" in display.status_hint(f) and "教育費" not in display.status_hint(f)
    f.kind = "school"
    assert display.status_text(f) == "教材が高くて買えない（消費財）"
    assert "教育費" in display.status_hint(f)
    # 買うお金が無い時も、公務の施設には選べない「補助金」でなく、年の予算の項目を勧める
    f.status = "funds:consumer_goods"
    assert "教育費" in display.status_hint(f) and "補助金" not in display.status_hint(f)
    f.kind = KIND
    assert "医療費" in display.status_hint(f) and "補助金" not in display.status_hint(f)
    f.kind = "consumer_goods_factory"
    assert "補助金" in display.status_hint(f)


# --- 医療費と子育ての手当 ---------------------------------------------------------------------


def test_the_fiscal_screen_shows_the_budget_and_the_allowance(switched_on):
    game = switched_on
    island = _island("care-fiscal")
    island.policy = {**island.policy, "child_allowance": 550}
    island.save()
    owner, agent = _browser("care-fiscal"), _agent(island)
    policy = owner.get(f"/api/islands/{island.id}/orders").json()["policy"]
    guide = policy["budget"]["health"]["guide"]
    assert policy["budget"]["health"]["name"] == "医療費" and guide["limit"] != "—"
    assert (policy["child_allowance"], policy["child_allowance_max"]) == (5.5, 10)
    state = load_island(island)
    top = round(game.config.get("population.child_allowance.max") * 10_000)
    cost = family.monthly_cost(state, game.config, top) * TURNS_PER_YEAR
    assert policy["child_allowance_max_cost"] == cost > 0
    assert f"{cost:,}" in policy["child_allowance_text"]
    assert "税を上げずに払うと、物価が上がりやすくなります。" in policy["child_allowance_text"]
    assert _order_items(owner) == (True, True)
    page = _page(owner, f"/islands/{island.id}/fiscal/")
    assert "医療費" in page and "子ども 1 人に平均賃金の 5.5%" in page
    # 1 か月に使った額（予算の項目の外の支出）と、統計の名前
    assert "子育ての手当" in page
    names = {c["name"]: c["label"] for c in _choices(owner, island)}
    assert names["health.reach"] == "医療の届いた人の割合"
    assert names["child_allowance.paid"] == "子育ての手当に払った額（1ターン）"
    # 経済の画面の出生数と死亡数のグラフに、2 つの手の効き目の線を足す
    assert _birth_lines(owner, island) == [*PLAIN_BIRTHS, "health.saved", "child_allowance.births"]
    # 命令の文（画面と AI の道具で同じ）
    order = {"child_allowance": 7.5}
    text = display.describe_order("set_labor_policy", order)
    assert text.endswith("子育ての手当 7.5%")
    answer, failed = _tool(agent, "check_order", kind="set_labor_policy", payload=order)
    assert not failed and json.loads(answer)["ok"]
    answer, _ = _tool(
        agent, "check_order", kind="set_labor_policy", payload={"child_allowance": 50}
    )
    assert not json.loads(answer)["ok"]


def _order_items(client: Client) -> tuple[bool, bool]:
    """命令の中身の形に、予算の医療費・労働の政策の子育ての手当が出ているか。"""
    orders = client.get("/api/defs/orders").json()["orders"]
    budget = orders["set_budget"]["payload"]["propertyNames"]["enum"]
    labor = orders["set_labor_policy"]["payload"]["properties"]
    return "health" in budget, "child_allowance" in labor


def _birth_lines(client: Client, island: m.Island) -> list[str]:
    charts = client.get(f"/api/islands/{island.id}/economy/overview").json()["charts"]
    return next(c["names"] for c in charts if "population.births" in c["names"])


def _choices(client: Client, island: m.Island) -> list[dict[str, str]]:
    return client.get(f"/api/islands/{island.id}/economy/overview").json()["choices"]


def test_the_summary_and_the_guides_explain_both(switched_on):
    island = _island("care-help")
    owner, agent = _browser("care-help"), _agent(island)
    care = owner.get(f"/api/islands/{island.id}/summary").json()["health"]
    assert (care["reach"], care["hospitals"]) == (41.8, 1)
    assert care["text"] == (
        "医療の届いた人は住民の 41.8%（病院 1 か所）で、このターンに 12 人が助かりました。"
    )
    answer, failed = _tool(agent, "summary")
    assert not failed and json.loads(answer)["health"] == care
    guide = _page(owner, "/help/")
    assert "病院の医療が届いた人は、亡くなる割合が40%下がります" in guide
    assert "平均賃金の10%を払うと、生まれる割合は10%増えます" in guide
    assert "公共事業費・住宅費・教育費・医療費・治安費だけに出ます" in guide
    assert "病院を建てて亡くなる人を減らし" in _page(owner, "/help/start/")
    data = json.loads(
        _page(owner, "/help/chain/")
        .split('id="chain-data" type="application/json">')[1]
        .split("<")[0]
    )
    sink = next(s for s in data["sinks"] if s["id"] == "hospital")
    assert sink["g"] == ["consumer_goods"]

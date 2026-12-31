"""施設のページ（UI-72・UI-73・UI-78）: 1 施設に 1 ページ、上に「見る」所、下に「打てる手」の箱。

持ち主には帳簿の推移と命令の箱を、ほかの人とログインしていない人には地図のマスの窓と同じ公開の
中身だけを出す。隠した施設（MI-62）は見える国のほかには 404。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.contrib.auth.models import User
from django.test import Client

from hakoniwa_core import facilities as fac
from hakoniwa_core.economy import equipment
from hakoniwa_core.state import Facility
from server.game import get_game
from server.orders.models import Order
from server.turns.services import run_turn
from server.web import display, facility_page, mcp, overview
from server.world import models as m
from server.world.repository import facility_from_row
from tests.server.test_phase1 import _own_island

pytestmark = pytest.mark.django_db

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def owned(client, world):
    """持ち主がログインした島（1 ターン回して帳簿を作る）と、ほかの国の人の Client。"""
    island = _own_island(client)
    other_island = m.Island.objects.exclude(pk=island.id).order_by("id").first()
    other_island.owner = User.objects.create_user("someone", password="a-long-pass-123")
    other_island.save()
    run_turn(world.id)
    stranger = Client()
    stranger.force_login(other_island.owner)
    return island, other_island, stranger


def _farm(island: m.Island) -> m.Facility:
    return island.facilities.filter(kind="farm", x__gte=0).order_by("number").first()


def test_owner_page_has_view_book_and_action_boxes(client, owned):
    island, _, _ = owned
    farm = _farm(island)
    Order.objects.create(
        island=island, seq=1, kind="set_priority", payload={"x": farm.x, "y": farm.y, "priority": 8}
    )
    res = client.get(f"/islands/{island.id}/facilities/{farm.number}/")
    assert res.status_code == 200
    html = res.content.decode()
    # 見る: 状態・人手と、帳簿の推移（この施設の番号をはじめから読む）・前のターンの結果
    assert "稼働率" in html and "従業者" in html
    assert f'id="book-detail" data-url="/api/islands/{island.id}/facilities/0/book"' in html
    assert f'data-number="{farm.number}"' in html and 'id="last-turn"' in html
    assert f'href="/islands/{island.id}/?x={farm.x}&amp;y={farm.y}"' in html
    # 打てる手: 1 色の枠の箱に、この施設に出せる命令と出ている命令
    box = html.split('class="panel action-box"')[1]
    for kind in ("set_priority", "rename_facility", "demolish"):
        assert f'data-order="{kind}"' in box
    assert "優先度" in box.split("この施設に出ている命令")[1].split("</ul>")[0]
    assert 'id="orders"' in box and "js/reports/facilities.js" in html
    # 入口は「施設」
    nav = re.search(r'<nav class="island-nav".*?</nav>', html, re.S).group(0)
    assert re.search(r'aria-current="page">施設</a>', nav)
    # JSON API も同じ中身
    data = client.get(f"/api/islands/{island.id}/facilities/{farm.number}").json()
    assert data["number"] == farm.number and data["has_books"] is True
    assert "set_priority" in data["actions"] and data["orders"][0]["kind"] == "set_priority"
    assert data["facility"]["books"]["rows"]


def test_tile_less_facility_has_a_page_without_map_rows(client, owned):
    island, _, _ = owned
    shipping = island.facilities.filter(x__lt=0).exclude(kind="housing").first()
    assert shipping is not None
    html = client.get(f"/islands/{island.id}/facilities/{shipping.number}/").content.decode()
    assert "マスを持たない施設です" in html
    assert "地図でマス" not in html and "data-order=" not in html
    assert "この施設に出せる命令はありません。" in html
    data = client.get(f"/api/islands/{island.id}/facilities/{shipping.number}").json()
    assert data["on_map"] is False and data["actions"] == [] and data["logs"] == []


def test_the_crew_line_of_firms_without_a_fixed_crew(client, owned):
    """運送会社・海運会社は運ぶ荷に合わせて雇うので、「26 / 0 人」と稼働率 0% を出さない。
    商業・サービス業は、施設のページも一覧も、同じ「雇う人数の目安」と比べる。"""
    island, _, _ = owned
    table = client.get(f"/api/islands/{island.id}/facilities").json()["table"]
    rows = {r["number"]: r for r in table["rows"]}

    def page(kind: str) -> tuple[m.Facility, str]:
        f = island.facilities.get(kind=kind)
        html = client.get(f"/islands/{island.id}/facilities/{f.number}/").content.decode()
        return f, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))

    for kind in ("transport", "shipping"):
        f, text = page(kind)
        assert f"従業者 {f.workers:,} 人（運ぶ荷の量に合わせて雇います）" in text
        assert "/ 0 人" not in text and "稼働率" not in text
        assert rows[f.number]["workers_needed"] == 0 and rows[f.number]["operating_rate"] is None
        info = client.get(f"/api/islands/{island.id}/facilities/{f.number}").json()["facility"]
        assert info["workers_needed"] == 0 and info["operating_rate"] is None
    f, text = page("services")
    seats = f.economy["seats"]
    assert seats > 0 and rows[f.number]["workers_needed"] == seats
    assert f"従業者 {f.workers:,} / {seats:,} 人" in text and "稼働率" in text
    # 売れる物が途絶えて目安が 0 の月は、人数だけ（荷を運ぶ会社の文は出さない）
    island.facilities.filter(pk=f.pk).update(economy=f.economy | {"seats": 0})
    f, text = page("services")
    assert f"従業者 {f.workers:,} 人" in text and "運ぶ荷" not in text and "稼働率" not in text


def test_others_see_a_reduced_view(owned):
    island, _, stranger = owned
    farm = _farm(island)
    for viewer in (stranger, Client()):
        res = viewer.get(f"/islands/{island.id}/facilities/{farm.number}/")
        assert res.status_code == 200
        html = res.content.decode()
        assert "他国の施設のため" in html and "稼働率" in html
        for owner_only in ('id="book-detail"', "action-box", "data-order=", 'id="orders"'):
            assert owner_only not in html
        data = viewer.get(f"/api/islands/{island.id}/facilities/{farm.number}").json()
        assert data["mine"] is False and "actions" not in data and "books" not in data["facility"]
        book = viewer.get(f"/api/islands/{island.id}/facilities/{farm.number}/book")
        assert book.status_code == 403


def test_hidden_facility_is_a_404_for_others(client, owned):
    island, other, stranger = owned
    farm = _farm(island)
    farm.ext = {**farm.ext, "hidden": True}
    farm.save()
    page = f"/islands/{island.id}/facilities/{farm.number}/"
    api = f"/api/islands/{island.id}/facilities/{farm.number}"
    for viewer in (stranger, Client()):
        assert viewer.get(page).status_code == 404
        assert viewer.get(api).status_code == 404
    assert client.get(page).status_code == 200
    farm.ext = {**farm.ext, "found": [other.id]}  # 見つけた国には見える
    farm.save()
    assert stranger.get(page).status_code == 200


def test_towns_and_missing_numbers_have_no_page(client, owned):
    island, _, _ = owned
    town = island.facilities.filter(kind="housing").first()
    assert client.get(f"/islands/{island.id}/facilities/{town.number}/").status_code == 404
    assert client.get(f"/islands/{island.id}/facilities/99999/").status_code == 404


def test_facility_names_link_to_the_page(client, owned):
    island, _, _ = owned
    farm = _farm(island)
    link = f'href="/islands/{island.id}/facilities/{farm.number}/"'
    assert link in client.get(f"/islands/{island.id}/facilities/").content.decode()
    # 原料を買えずに止まった施設（市場）と、止まっている工場（産業の鎖）
    farm.status = "input:coal"
    farm.save()
    assert link in client.get(f"/islands/{island.id}/market/").content.decode()
    assert link in client.get(f"/islands/{island.id}/chain/").content.decode()
    # 地図のマスの窓（UI-78）: 施設のページの URL を渡し、窓の施設の見出しの下にリンクを出す
    page = client.get(f"/islands/{island.id}/").content.decode()
    assert f'data-facility-url="/islands/{island.id}/facilities/0/"' in page
    panel = (REPO / "server/static/js/island/panel.js").read_text(encoding="utf-8")
    assert "${this.facilityLink(f)}" in panel and "施設のページを開く" in panel
    assert mcp.SCREENS["facility_page"] == ("api_get", "tile", "set_orders")


# 地図のマスの窓から施設のページへ移した、施設ごとの細かい命令（UI-78）
MOVED_FROM_MAP = (
    "set_priority",
    "change_recipe",
    "set_accounting",
    "nationalize",
    "privatize",
    "set_subsidy",
    "emergency_loan",
    "resolve_bank",
    "rename_facility",
    "demolish",
)


def test_facility_orders_moved_from_the_map_are_on_the_page(client, owned):
    """地図の窓から外した命令は、どれも施設のページの打てる手の箱に入力欄がある（UI-77・UI-78）。"""
    island, _, _ = owned
    template = (REPO / "server/templates/web/facility.html").read_text(encoding="utf-8")
    for kind in MOVED_FROM_MAP:
        assert kind in facility_page.FACILITY_ORDERS
        assert f'"{kind}" in actions' in template or kind in ("nationalize", "privatize")
    # 地図の窓には施設ごとの入力欄を残さず、施設のページへのリンクを出す
    panel = (REPO / "server/static/js/island/panel.js").read_text(encoding="utf-8")
    for form in ("rename", "priority", "accounting", "recipe", "ownership", "subsidy"):
        assert f'data-form="{form}"' not in panel
    for form in ("emergency", "resolve", "build", "expand", "housing", "shop", "place"):
        assert (f'data-form="{form}"' in panel) is (form not in ("emergency", "resolve"))
    assert "施設のページで命令を出す" in panel
    # 出せる命令（actions）には、どの施設でも箱に入力欄がある
    seen = set()
    for row in island.facilities.exclude(kind="housing").filter(x__gte=0).order_by("number"):
        html = client.get(f"/islands/{island.id}/facilities/{row.number}/").content.decode()
        box = html.split('class="panel action-box"')[1]
        data = client.get(f"/api/islands/{island.id}/facilities/{row.number}").json()
        for kind in data["actions"]:
            assert f'data-order="{kind}"' in box, (row.kind, kind)
        seen |= set(data["actions"])
    assert {"set_priority", "change_recipe", "nationalize", "set_subsidy", "emergency_loan"} <= seen
    assert {"set_accounting", "rename_facility", "demolish"} <= seen


def test_recipe_form_on_the_page_names_the_effects(client, owned):
    """生産方式の切り替えの候補は、地図の建設の欄と同じく効果を添え、電子機器の注意を出す。"""
    island, _, _ = owned
    school = island.facilities.filter(kind="school", owner="state").first()
    html = client.get(f"/islands/{island.id}/facilities/{school.number}/").content.decode()
    form = html.split('data-order="change_recipe"')[1].split("</form>")[0]
    assert re.search(r'value="digital">[^<]*・育ち \+20%', form)
    assert "ほとんど手に入らないまま続くと、電子機器を使わない元の作り方に戻ります" in form
    data = client.get(f"/api/islands/{island.id}/facilities/{school.number}").json()
    assert data["recipe_form"]["choices"][0]["label"].endswith("育ち +20%")
    # 民営の施設は企業が替えるので、画面からは替えられないとだけ出す
    farm = _farm(island)
    html = client.get(f"/islands/{island.id}/facilities/{farm.number}/").content.decode()
    assert 'data-order="change_recipe"' not in html and "画面からは替えられません" in html
    assert facility_page.recipe_label("school", "basic", "基本") == "基本"


def test_a_state_facility_can_be_paused_and_resumed_from_the_page(client, owned, world):
    """国営の施設の休止と再開（FM-102）: 出す前に、残る人・離れる人・手当の見込みを見せる。休止の間
    は、だれにでも休止と見せ、持ち主には再開の欄を出す。直す物の一覧（止まった施設）には入れない。"""
    island, _, stranger = owned
    office = island.facilities.get(kind="government_office")
    here = {"x": office.x, "y": office.y}
    page = f"/islands/{island.id}/facilities/{office.number}/"
    api = f"/api/islands/{island.id}/facilities/{office.number}"

    def form():
        html = client.get(page).content.decode()
        return html.split('data-order="pause_facility"')[1].split("</form>")[0]

    data = client.get(api).json()
    pause = data["facility"]["pause"]
    assert "pause_facility" in data["actions"] and pause["resume"] is False
    assert pause["crew"] + pause["leaving"] == office.workers and pause["severance"] >= 0
    assert f"見回りの {pause['crew']:,} 人だけを残し" in pause["text"] and "行政力" in pause["text"]
    assert "休止する（命令に追加）" in form() and 'name="resume"' not in form()
    Order.objects.create(island=island, seq=1, kind="pause_facility", payload=here)
    assert client.get(api).json()["orders"][0]["text"].endswith("→ 休止する")
    run_turn(world.id)
    office.refresh_from_db()
    assert (office.workers, office.status) == (pause["crew"], "paused")
    data = client.get(api).json()
    assert data["facility"]["pause"]["resume"] is True
    assert "再開する（命令に追加）" in form() and 'name="resume" value="true" data-bool' in form()
    for viewer in (client, stranger):
        seen = viewer.get(api).json()
        rows = {r["label"]: r["text"] for r in seen["rows"]}
        assert f"見回りの {pause['crew']:,} 人" in rows["休止"]
        assert rows["状態"] == "国の命令で休止中"
        assert seen["facility"]["paused"]["since"] == world.turn + 2
    assert "pause" not in stranger.get(api).json()["facility"]
    stopped = overview.facility_state(island)["stopped"]
    assert office.number not in [f["number"] for f in stopped]
    Order.objects.create(
        island=island, seq=2, kind="pause_facility", payload={**here, "resume": True}
    )
    assert client.get(api).json()["orders"][0]["text"].endswith("→ 再開する")
    run_turn(world.id)
    office.refresh_from_db()
    assert office.workers > pause["crew"] and office.status != "paused"


def test_pausing_a_short_handed_facility_does_not_say_zero_people_leave(client, owned):
    """今いる人が見回りの人数より多くない施設（人手不足など）は、残す人数だけを書く。"""
    island, _, _ = owned
    office = island.facilities.get(kind="government_office")
    office.workers = 0
    office.save()
    pause = client.get(f"/api/islands/{island.id}/facilities/{office.number}").json()
    pause = pause["facility"]["pause"]
    assert (pause["leaving"], pause["severance"]) == (0, 0) and pause["crew"] > 0
    assert f"働く人は、見回りの {pause['crew']:,} 人だけにします。" in pause["text"]
    assert "離れ" not in pause["text"] and "いつでも再開できます。" in pause["text"]


def test_kinds_that_cannot_be_paused_have_no_form(client, owned):
    """港や民営の施設には、休止の欄を出さない（FM-102）。"""
    island, _, _ = owned
    for row in island.facilities.exclude(kind="housing").filter(x__gte=0):
        data = client.get(f"/api/islands/{island.id}/facilities/{row.number}").json()
        shown = "pause_facility" in data["actions"]
        assert shown == ("pause" in data["facility"])
        if row.owner != "state" or row.kind in ("port", "bank", "shop"):
            assert not shown


def _view_info(**over):
    info = {
        "kind_name": "工場",
        "owner_name": "国営",
        "accounting_name": "国庫直轄",
        "built": True,
        "workers": 10,
        "workers_needed": 10,
        "operating_rate": 1.0,
        "equipment": 1.0,
    }
    info.update(over)
    return info


def test_small_amounts_are_not_rounded_away():
    """作り方の量は丸めず、文では 1 に満たない量を有効数字 2 桁で書く（回収業者の石油燃料 0.05 トン
    が倍の 0.1 トンに、ごくわずかに混ぜた鉄くずが 0.0 トンにならない。ネオンの見回り #9957）。"""
    yard = get_game().defs.facilities["scrap_yard"]["recipes"]["default"]
    inputs, outputs = (display.goods_list(yard[k]) for k in ("inputs", "outputs"))
    assert {g["good"]: g["amount"] for g in inputs} == {"fuel": 0.05, "electricity": 0.25}
    assert [g["amount"] for g in outputs] == [6.25]
    rows = facility_page.view_rows(_view_info(inputs=inputs, outputs=outputs))
    texts = {r["label"]: r["text"] for r in rows}
    assert texts["投入（1ターン）"] == "電力 0.25 MWh、石油燃料 0.05 トン"
    assert texts["産出（1ターン）"] == "鉄くず 6.3 トン"
    pinch = display.goods_list({"iron_scrap": 1, "iron_ore": 98_765})
    assert facility_page._goods(pinch) == "鉄鉱石 2,469 トン、鉄くず 0.025 トン"


def test_a_mill_mixing_scrap_says_so(client, owned):
    """製鉄所が鉄くずを混ぜて作っているときは、投入に鉄くずが加わり、鉄鉱石・石炭と要る従業者が
    減るわけを、施設のページと API に書く。混ぜていなければ出さない（ネオンの見回り #9957）。"""
    island, _, _ = owned
    farm = _farm(island)
    m.Facility.objects.filter(pk=farm.pk).update(
        kind="steel_mill", recipe="default", economy={fac.CHARGE_SHARE: 600}
    )
    url = f"/islands/{island.id}/facilities/{farm.number}/"
    html = client.get(url).content.decode()
    note = "鉄くず（作る量の 12% をこれで作り、その分、鉄鉱石・石炭と働き手が少なくて済みます）"
    assert "混ぜている原料" in html and note in html
    info = client.get(f"/api{url}".rstrip("/")).json()["facility"]
    assert info["mixing"] == {"label": "混ぜている原料", "text": note}
    needs = {g["good"]: g["amount"] for g in info["inputs"]}
    # 鋼鉄 125 トンの 12% を鉄くず 1.1 倍から。鉄鉱石 250 トンはその分減る
    assert needs["iron_scrap"] == 16.5 and needs["iron_ore"] == 220
    assert info["workers_needed"] < sum(get_game().defs.facilities["steel_mill"]["staff"].values())
    m.Facility.objects.filter(pk=farm.pk).update(economy={})
    assert "混ぜている原料" not in client.get(url).content.decode()


def test_equipment_percent_is_floored_below_100():
    """設備の割合は 100 未満を切り捨てる（99.7% が「100%（傷んだ分は作れません）」と出ない）。"""
    rows = {r["label"]: r["text"] for r in facility_page.view_rows(_view_info(equipment=0.997))}
    assert rows["設備"] == "99%（傷んだ分は作れません）"
    rows = {r["label"]: r["text"] for r in facility_page.view_rows(_view_info(equipment=1.0))}
    assert rows["設備"] == "100%"
    # 浮動小数の誤差で 58% が 57% にならないこと
    assert facility_page._pct(0.58) == "58%"


def _worn_plant(share: int, kind: str = "thermal_power_plant", **economy) -> Facility:
    """設備がどれも新品の share（1000 分の 1）まで傷んだ、国営の施設（決めなければ火力発電所）。"""
    f = Facility(id=900, kind=kind, x=1, y=1, built=True)
    kit = equipment.kit_of(get_game().defs, f)
    have = {good: qty * share // 1000 for good, qty in kit.items()}
    f.economy = {"equipment": have, "condition": share, **economy}
    return f


def test_worn_equipment_lists_the_materials_it_needs():
    """UI-124: 傷んだ設備を直すのに要る資材と量を、次の更新で買う分と、新品まで直す分で出す。直し
    始めるほど傷んでいない施設と、閉鎖中の施設は、今は直さないわけも書く。"""
    defs, config = get_game().defs, get_game().config
    kit = equipment.kit_of(defs, _worn_plant(1000))

    def shown(rows):
        return {m["good"]: m["amount"] for m in rows}

    def part(share: int):
        return {g: pytest.approx(defs.shown_amount(g, q * share / 1e6)) for g, q in kit.items()}

    assert display.equipment_repair(defs, config, _worn_plant(1000)) is None  # 新品
    full = display.equipment_repair(defs, config, _worn_plant(800))  # 全力なら、新品まで直す
    assert shown(full["now"]) == shown(full["full"]) == part(200)
    machinery = next(m for m in full["full"] if m["good"] == "machinery")
    text = f"{machinery['name']} {display.quantity_text(machinery['amount'])} {machinery['unit']}"
    assert text in full["text"] and "新品" not in full["text"]
    # 操業目標 60% なら 70% までを買い、新品までの分も並べる
    some = display.equipment_repair(defs, config, _worn_plant(500, target=600))
    assert shown(some["now"]) == part(200) and shown(some["full"]) == part(500)
    assert some["goal"] == 0.7 and "新品まで直すなら" in some["text"]
    # 量が違っても、画面に出す桁で同じなら 2 度並べない（機械 2.175 台と 2.2 台など）
    near = display.equipment_repair(defs, config, _worn_plant(120, "scrap_yard", target=899))
    assert shown(near["now"]) != shown(near["full"])
    assert near["text"].count("機械") == 1 and "新品まで直すなら" not in near["text"]
    # 操業目標 50% では、60% を下回るまで直さない
    later = display.equipment_repair(defs, config, _worn_plant(800, target=500))
    assert later["now"] == [] and "60% を下回ってから" in later["text"]
    closing = display.equipment_repair(defs, config, _worn_plant(800, closing=3))
    assert closing["now"] == [] and "閉鎖中の施設は直しません" in closing["text"]
    # 1 か月に傷む分のような小さな量も 0 と書かない
    little = display.equipment_repair(defs, config, _worn_plant(999))
    assert all(m["amount"] > 0 for m in little["full"]) and " 0 " not in little["text"]


def test_only_the_owner_sees_the_repair_materials(client, owned):
    """UI-124: 施設のページとマスの窓（API）の「設備を直す資材」は、島の持ち主だけに出る。"""
    island, _, stranger = owned
    farm = _farm(island)
    farm.economy = {**farm.economy, "equipment": {}, "condition": 1000}
    kit = equipment.kit_of(get_game().defs, facility_from_row(farm))
    farm.economy["equipment"] = {good: qty // 2 for good, qty in kit.items()}
    farm.economy["condition"] = 500
    farm.save()
    page, tile = (
        f"/islands/{island.id}/facilities/{farm.number}/",
        f"/api/islands/{island.id}/tiles/{farm.x},{farm.y}",
    )
    text = client.get(tile).json()["facility"]["equipment_repair"]["text"]
    html = client.get(page).content.decode()
    assert "設備を直す資材" in html and text in html
    assert "equipment_repair" not in stranger.get(tile).json()["facility"]
    assert "設備を直す資材" not in stranger.get(page).content.decode()

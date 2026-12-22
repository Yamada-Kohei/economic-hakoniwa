"""命令の列の帯・命令のページ・1 件ずつの保存（UI-74）。画面・JSON API・MCP で同じ列を扱う。"""

from __future__ import annotations

import json

import pytest

from server.game import get_game
from server.orders.models import Order
from server.turns import services as turn_services
from server.web.templatetags.order_tags import bar_text
from server.world.models import Island
from tests.server.test_ai_parity import _call, _tool
from tests.server.test_ai_parity import played as played  # noqa: F401
from tests.server.test_phase1 import _login, _own_island

pytestmark = pytest.mark.django_db

RENAME = {"kind": "rename_island", "payload": {"name": "新しい名前"}}
SEA_FARM = {"kind": "build", "payload": {"facility": "farm", "x": 0, "y": 0}}


def _url(island, tail=""):
    return f"/api/islands/{island.id}/orders{tail}"


def _post(client, url, body):
    return client.post(url, body, content_type="application/json")


def test_add_one_keeps_orders_added_elsewhere_and_checks_like_the_list(client, world):
    """1 件足す API は列の最後に足すので、ほかの画面で足した命令を消さない。形の誤りは 400、今は
    実行できない命令は警告、確かめの要る命令（UI-75）は 428。持ち主だけ。"""
    island = _own_island(client)
    first = _post(client, _url(island, "/items"), RENAME)
    assert first.status_code == 200, first.content.decode()
    added = first.json()["added"]
    # 別の画面（古い列を持ったまま）で足しても、先の命令は残る
    second = _post(client, _url(island, "/items"), SEA_FARM).json()
    assert [o["kind"] for o in second["orders"]] == ["rename_island", "build"]
    assert second["orders"][0]["id"] == added
    assert second["warning"]  # 海には建てられない（前の命令しだいで変わるので受け付ける）
    assert [w["index"] for w in second["warnings"]] == [1]
    assert list(island.orders.order_by("seq").values_list("seq", flat=True)) == [1, 2]

    bad = _post(client, _url(island, "/items"), {"kind": "launch_rocket", "payload": {}})
    assert bad.status_code == 400 and bad.json()["error"]
    site = island.facilities.exclude(kind="housing").first()
    demolish = {"kind": "demolish", "payload": {"x": site.x, "y": site.y}}
    asked = _post(client, _url(island, "/items"), demolish)
    assert asked.status_code == 428 and "取り壊します" in asked.json()["confirm"][0]["notes"][0]
    assert island.orders.count() == 2
    assert _post(client, _url(island, "/items"), {**demolish, "confirm": True}).status_code == 200

    limit = client.get(_url(island)).json()["max_queue"]
    Order.objects.bulk_create(
        [Order(island=island, seq=10 + i, kind="rename_island") for i in range(limit)]
    )
    assert _post(client, _url(island, "/items"), RENAME).status_code == 400
    _login(client, "other")
    assert _post(client, _url(island, "/items"), RENAME).status_code == 403


def test_add_one_rechecks_queue_limit_after_lock(client, world, monkeypatch):
    island = _own_island(client)
    monkeypatch.setitem(get_game().config.raw["orders"], "base_queue", 1)
    monkeypatch.setitem(get_game().config.raw["orders"], "queue_months", 0)  # 上限 1 件
    lock_queue = turn_services.order_write_blocked

    def lock_after_another_append(island: Island) -> bool:
        Order.objects.create(island=island, seq=1, kind=RENAME["kind"], payload=RENAME["payload"])
        return lock_queue(island)

    monkeypatch.setattr(turn_services, "order_write_blocked", lock_after_another_append)
    assert _post(client, _url(island, "/items"), RENAME).status_code == 400
    assert island.orders.filter(status="pending").count() == 1


def test_queue_limit_follows_admin_power(client, world):
    """並べておける命令の数は、次のターンの行政力の orders.queue_months か月分で、少なくとも
    orders.base_queue 件（OV-30・W-350）。命令の API と国の要約（MCP の summary）で同じ値を出し、
    上限に届くと足せず、断る文に上限・行政力・月数を書く。ほかの国の人には出さない。"""
    island = _own_island(client)
    config = get_game().config
    base, months = config.get("orders.base_queue"), config.get("orders.queue_months")
    high = config.get("orders.max_admin_power")
    assert high * months > base  # 行政力の高い国は前の決まり（どの国も base 件）より多く並べられる
    island.stats.all().delete()
    island.stats.create(turn=1, name="admin_power", value=1)
    assert client.get(_url(island)).json()["max_queue"] == max(base, months)  # 低い国も base 件
    island.stats.create(turn=2, name="admin_power", value=high)
    limit = high * months
    data = client.get(_url(island)).json()
    assert data["admin_power"] == high and data["max_queue"] == limit
    assert client.get(f"/api/islands/{island.id}/summary").json()["orders"]["max_queue"] == limit
    Order.objects.bulk_create(
        [Order(island=island, seq=i + 1, kind="rename_island") for i in range(limit - 1)]
    )
    last = _post(client, _url(island, "/items"), RENAME)
    assert last.status_code == 200 and last.json()["max_queue"] == limit  # 上限までは足せる
    full = _post(client, _url(island, "/items"), RENAME)
    assert full.status_code == 400
    text = full.json()["error"]
    assert f"{limit} 件まで" in text and f"行政力 {high} の {months} か月分" in text, text
    assert f"少なくとも {base} 件" in text
    assert island.orders.filter(status="pending").count() == limit
    _login(client, "other")
    assert "max_queue" not in client.get(_url(island)).json()


def test_queue_over_the_limit_keeps_orders_and_refuses_more(client, world):
    """行政力が下がって列が上限を超えても、並べてある命令は消さず、新しく足せないだけ（OV-30）。
    丸ごとの置き換えは今の列の数までなら通り（並べ替え・入れ替え）、増やす置き換えは断る。
    消して上限を下回れば、また足せる。"""
    island = _own_island(client)
    config = get_game().config
    base, months = config.get("orders.base_queue"), config.get("orders.queue_months")
    high = config.get("orders.max_admin_power")
    island.stats.all().delete()
    island.stats.create(turn=1, name="admin_power", value=high)
    count = high * months
    names = [f"名{i}" for i in range(count)]
    for i, name in enumerate(names):
        Order.objects.create(island=island, seq=i + 1, kind="rename_island", payload={"name": name})
    island.stats.create(turn=2, name="admin_power", value=1)  # 行政力が下がった
    low = max(base, months)
    assert low < count
    data = client.get(_url(island)).json()
    assert data["max_queue"] == low and len(data["orders"]) == count  # 消さない
    assert _post(client, _url(island, "/items"), RENAME).status_code == 400
    # 丸ごとの置き換え: 同じ数なら通る（逆の順に並べ替え、1 つを別の命令に入れ替える）
    swapped = [{"kind": "rename_island", "payload": {"name": n}} for n in reversed(names)]
    swapped[0] = RENAME
    res = client.put(_url(island), {"orders": swapped}, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    assert [o["payload"]["name"] for o in res.json()["orders"]][:2] == ["新しい名前", names[-2]]
    more = client.put(_url(island), {"orders": [*swapped, RENAME]}, content_type="application/json")
    assert more.status_code == 400 and f"{low} 件まで" in more.json()["error"]
    assert island.orders.filter(status="pending").count() == count
    # 減らす置き換えは、まだ上限より多くても通る（例 60 → 45）。足すのはまだ断る
    fewer = (count + low) // 2
    assert low < fewer < count
    res = client.put(_url(island), {"orders": swapped[:fewer]}, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    assert island.orders.filter(status="pending").count() == fewer
    assert _post(client, _url(island, "/items"), RENAME).status_code == 400
    # 消して上限を下回れば、また足せる
    pending = island.orders.filter(status="pending")
    drop = list(pending.order_by("-seq").values_list("pk", flat=True)[: fewer - low + 1])
    Order.objects.filter(pk__in=drop).delete()
    assert pending.count() == low - 1
    assert _post(client, _url(island, "/items"), RENAME).status_code == 200


def test_replace_rechecks_queue_limit_after_lock(client, world, monkeypatch):
    """丸ごとの置き換えも、島の命令の鎖を取った後で上限と今の列の数を見直す（OV-30、ネオンの
    見直し #9506）。上限を超えた列を同じ数で置き換える間に、ほかの画面で待ちが減ったら、断って
    列を増やさない。"""
    island = _own_island(client)
    monkeypatch.setitem(get_game().config.raw["orders"], "base_queue", 2)
    monkeypatch.setitem(get_game().config.raw["orders"], "queue_months", 0)  # 上限 2 件
    names = [f"名{i}" for i in range(5)]
    for i, name in enumerate(names):  # 上限を超えた列（行政力が下がった後と同じ）
        Order.objects.create(island=island, seq=i + 1, kind="rename_island", payload={"name": name})
    pending = island.orders.filter(status="pending")
    lock_queue = turn_services.order_write_blocked

    def lock_after_another_delete(island: Island) -> bool:
        pending.filter(pk=pending.order_by("seq").first().pk).delete()  # ほかの画面で 1 件消した
        return lock_queue(island)

    monkeypatch.setattr(turn_services, "order_write_blocked", lock_after_another_delete)
    same = [{"kind": "rename_island", "payload": {"name": n}} for n in reversed(names)]
    res = client.put(_url(island), {"orders": same}, content_type="application/json")
    assert res.status_code == 400 and "2 件まで" in res.json()["error"]
    assert pending.count() == len(names) - 1  # 消えた分は戻さず、列は増えない


def test_add_and_replace_recheck_admin_power_after_lock(client, world, monkeypatch):
    """確かめの間にターンが進んで行政力が下がったら、鎖を取った後に取り直した上限で断る（1 件足す
    受付と丸ごとの置き換えの両方。OV-30、ネオンの見直し #9506）。"""
    island = _own_island(client)
    config = get_game().config
    base, months = config.get("orders.base_queue"), config.get("orders.queue_months")
    high = config.get("orders.max_admin_power")
    island.stats.all().delete()
    island.stats.create(turn=1, name="admin_power", value=high)
    low = max(base, months)  # 行政力 1 の上限
    assert low < high * months
    lock_queue = turn_services.order_write_blocked

    def lock_after_a_turn(island: Island) -> bool:
        island.stats.update_or_create(turn=2, name="admin_power", defaults={"value": 1})
        return lock_queue(island)

    monkeypatch.setattr(turn_services, "order_write_blocked", lock_after_a_turn)
    # 丸ごとの置き換え: 確かめの時の上限には収まるが、鎖の後の行政力 1 の上限を超える
    many = [{"kind": "rename_island", "payload": {"name": f"名{i}"}} for i in range(low + 1)]
    res = client.put(_url(island), {"orders": many}, content_type="application/json")
    assert res.status_code == 400 and f"{low} 件まで" in res.json()["error"]
    assert not island.orders.filter(status="pending").exists()
    # 1 件足す: 列が鎖の後の上限（行政力 1）に届いていれば断る
    island.stats.filter(turn=2).delete()
    Order.objects.bulk_create(
        [Order(island=island, seq=i + 1, kind="rename_island") for i in range(low)]
    )
    res = _post(client, _url(island, "/items"), RENAME)
    assert res.status_code == 400 and f"{low} 件まで" in res.json()["error"]
    assert island.orders.filter(status="pending").count() == low


def test_new_country_queue_limit_is_the_base(client, world):
    """建国の直後（最初の更新の前で統計が無い）は、行政力が最低（権威主義でも +1）なので、
    並べておける数は orders.base_queue 件（OV-30。前の決まりの数を割らない）。"""
    island = _own_island(client)
    config = get_game().config
    base, months = config.get("orders.base_queue"), config.get("orders.queue_months")
    first = config.get("orders.base_admin_power") + 1  # 権威主義の足し分まで
    assert first * months <= base
    island.stats.all().delete()
    assert client.get(_url(island)).json()["max_queue"] == base
    island.regime = {**island.regime, "politics": "authoritarian"}
    island.save()
    data = client.get(_url(island)).json()
    assert data["admin_power"] == first and data["max_queue"] == base
    assert client.get(f"/api/islands/{island.id}/summary").json()["orders"]["max_queue"] == base


def test_remove_and_reorder_one_at_a_time(client, world):
    """消すのは番号で 1 つ。もうなければ 404 と今の列。並べ替えは番号の順を送り、もうない番号は
    飛ばし、送らなかった命令（ほかの画面で足した）は後ろに残す。"""
    island = _own_island(client)
    ids = [
        _post(
            client, _url(island, "/items"), {"kind": "rename_island", "payload": {"name": n}}
        ).json()["added"]
        for n in ("一", "二", "三")
    ]
    res = client.delete(_url(island, f"/items/{ids[0]}"))
    assert res.status_code == 200 and [o["id"] for o in res.json()["orders"]] == ids[1:]
    gone = client.delete(_url(island, f"/items/{ids[0]}"))
    assert gone.status_code == 404 and [o["id"] for o in gone.json()["orders"]] == ids[1:]
    later = _post(client, _url(island, "/items"), RENAME).json()["added"]
    res = _post(client, _url(island, "/sequence"), {"ids": [ids[2], ids[0], ids[1]]})
    assert res.status_code == 200
    assert [o["id"] for o in res.json()["orders"]] == [ids[2], ids[1], later]
    assert _post(client, _url(island, "/sequence"), {"ids": "1,2"}).status_code == 400
    _login(client, "other")
    assert client.delete(_url(island, f"/items/{ids[1]}")).status_code == 403
    assert island.orders.count() == 3


def test_replacing_the_whole_list_refuses_an_old_version(client, world):
    """丸ごとの置き換え（AI の道具が使う PUT）は、読んだ版（version）が今と違えば 409 で断る。
    版を省けば今までどおり置き換える。"""
    island = _own_island(client)
    seen = client.get(_url(island)).json()
    assert seen["version"] and seen["orders"] == []
    _post(client, _url(island, "/items"), RENAME)  # 別の画面で足した
    body = {"orders": [SEA_FARM], "version": seen["version"]}
    stale = client.put(_url(island), body, content_type="application/json")
    assert stale.status_code == 409
    assert stale.json()["version"] == client.get(_url(island)).json()["version"]
    assert [o.kind for o in island.orders.all()] == ["rename_island"]
    body["version"] = stale.json()["version"]
    assert client.put(_url(island), body, content_type="application/json").status_code == 200
    plain = client.put(_url(island), {"orders": [RENAME]}, content_type="application/json")
    assert plain.status_code == 200
    # ほかの国の人には番号と版を見せない
    _login(client, "other")
    other = client.get(_url(island)).json()
    assert "version" not in other and "id" not in other["orders"][0]


def test_bar_on_owner_pages_and_the_orders_page(client, world):
    """帯は持ち主の島の画面と統計の画面の上に出て、命令のページへ飛ぶ。命令のページはほかの人も
    開ける（中身は API が公表する命令だけを返す）。"""
    island = _own_island(client)
    _post(client, _url(island, "/items"), RENAME)
    _post(client, _url(island, "/items"), SEA_FARM)
    page = f"/islands/{island.id}/orders/"
    for url in (f"/islands/{island.id}/", f"/islands/{island.id}/market/", page):
        html = client.get(url).content.decode()
        assert f'class="orders-bar" href="{page}"' in html, url
        assert "data-orders-bar-text>次のターンの命令 2 件（行政力 1／" in html, url
    html = client.get(page).content.decode()
    assert 'id="orders-page"' in html and 'aria-current="page"' in html
    _login(client, "other")
    assert client.get(page).status_code == 200
    assert "orders-bar" not in client.get(f"/islands/{island.id}/market/").content.decode()


def test_first_turn_admin_power_counts_the_regime(client, world):
    """最初の更新の前（統計が無い）も、行政力は実際の計算と同じく体制の分を足す: 権威主義は
    最低 + 1。帯・命令の API・国の要約（MCP の summary）で同じ値（公開世界の掲示板 #32）。"""
    island = _own_island(client)
    island.stats.all().delete()
    island.regime = {**island.regime, "politics": "authoritarian"}
    island.save()
    expect = get_game().config.get("orders.base_admin_power") + 1
    _post(client, _url(island, "/items"), RENAME)
    html = client.get(f"/islands/{island.id}/").content.decode()
    assert f"data-orders-bar-text>次のターンの命令 1 件（行政力 0／{expect}）" in html
    assert client.get(_url(island)).json()["admin_power"] == expect
    summary = client.get(f"/api/islands/{island.id}/summary").json()
    assert summary["orders"]["admin_power"] == expect

    # デモの最中は −1（最低は割らない）。更新の後は記録の値をそのまま出す
    island.ext = {**island.ext, "politics": {"level": "demo"}}
    island.save()
    assert client.get(_url(island)).json()["admin_power"] == expect - 1
    island.stats.create(turn=1, name="admin_power", value=5)
    assert client.get(_url(island)).json()["admin_power"] == 5


def test_bar_text_matches_the_screen():
    """帯の文はサーバーと画面（orders.js の queueSummary）で同じ数え方。"""
    text = "次のターンの命令 2 件（行政力 4／2）・1 件は次のターン以降に回ります"
    assert bar_text([3, 1], 2) == text
    assert bar_text([], 5) == "次のターンの命令 0 件（行政力 0／5）"


def test_mcp_add_and_remove_one_order(played):
    """AI も 1 件ずつ足す・消す: add_order は added（番号）を返し、remove_order は summary の
    orders.pending の id で消す。確かめの要る命令は saved: false。"""
    browser, ai, own, _ = played
    Order.objects.filter(island=own).delete()
    added = json.loads(_tool(ai, "add_order", **RENAME))
    assert added["orders"][0]["id"] == added["added"]
    browser_added = browser.post(
        _url(own, "/items"), SEA_FARM, content_type="application/json"
    ).json()["added"]
    summary = json.loads(_tool(ai, "summary"))
    assert [o["id"] for o in summary["orders"]["pending"]] == [added["added"], browser_added]
    # 並べておける命令の数（OV-30）も、画面の API と同じ値を AI の道具に出す
    shown = browser.get(_url(own)).json()["max_queue"]
    assert added["max_queue"] == summary["orders"]["max_queue"] == shown
    site = own.facilities.exclude(kind="housing").first()
    asked = json.loads(_tool(ai, "add_order", kind="demolish", payload={"x": site.x, "y": site.y}))
    assert asked["saved"] is False and "confirm: true" in asked["next"]
    left = json.loads(_tool(ai, "remove_order", id=added["added"]))
    assert [o["id"] for o in left["orders"]] == [browser_added]
    text, is_error = _call(ai, "remove_order", id=added["added"])
    assert is_error and "もうありません" in text


def test_orders_added_with_an_ai_key_carry_the_ai_mark(played):
    """AI 用の鍵で入れた命令には by_ai の印が付き、人が列を丸ごと送り直しても印は残る。"""
    browser, ai, own, _ = played
    Order.objects.filter(island=own).delete()
    assert _post(ai, _url(own, "/items"), RENAME).status_code == 200
    rename_land = {"kind": "rename_island", "payload": {"name": "人の付けた名前"}}
    assert _post(browser, _url(own, "/items"), rename_land).status_code == 200
    rows = browser.get(_url(own)).json()["orders"]
    assert [o["by_ai"] for o in rows] == [True, False]
    # 人が順番を逆にして丸ごと送り直す
    items = [{"kind": o["kind"], "payload": o["payload"]} for o in reversed(rows)]
    version = browser.get(_url(own)).json()["version"]
    body = json.dumps({"orders": items, "version": version})
    res = browser.put(_url(own), body, content_type="application/json")
    assert res.status_code == 200, res.content.decode()
    assert [o["by_ai"] for o in browser.get(_url(own)).json()["orders"]] == [False, True]
    # MCP の道具で足した命令にも付く
    _tool(ai, "add_order", kind="rename_island", payload={"name": "AI の名前"})
    assert browser.get(_url(own)).json()["orders"][-1]["by_ai"] is True

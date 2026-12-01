"""GDP の内訳を、国の画面・JSON API・MCP が同じ値で返すことを確かめる。"""

from __future__ import annotations

import json

from server.accounts import keys
from tests.server.test_ai_players import _keyed, _players, _tool
from tests.server.test_reports import _stats


def test_gdp_breakdown_matches_island_pages_and_mcp(client, world):
    (owner, viewer, _), (island, anchor, _) = _players(world)
    island.names = {**island.names, "currency": "島ドル", "currency_symbol": "D"}
    island.save(update_fields=["names"])
    anchor.names = {**anchor.names, "currency": "基準円", "currency_symbol": "¥"}
    anchor.save(update_fields=["names"])
    world.turn = 2
    world.ext = {
        **world.ext,
        "rankings": {"official": {"2": {"anchor": anchor.id, "rates": {str(island.id): 2.5}}}},
    }
    world.save(update_fields=["turn", "ext"])
    _stats(island, 1, {"gdp": 100, "gdp.spending": 100})
    _stats(
        island,
        2,
        {
            "gdp": 240,
            "gdp.spending": 200,
            "gdp.spend.households": 230,
            "gdp.spend.imports": -30,
            "gdp.prod.agriculture": 200,
            "gdp.prod.manufacturing": 40,
            "gdp.prod.power": 0,
        },
    )

    api = f"/api/islands/{island.id}/economy"
    data = client.get(f"{api}/overview").json()["gdp_breakdown"]
    assert data["currency"] == {"symbol": "¥", "name": "基準円", "official": True, "factor": 2.5}
    spending, production = data["sides"]
    imports = spending["rows"][1]
    assert (imports["key"], imports["text"], imports["share"]) == (
        "gdp.spend.imports",
        "-¥75",
        "-15.0%",
    )
    assert spending["total"]["value"] == 500
    assert production["total"]["value"] == 600

    for user in (owner, viewer):
        client.force_login(user)
        page = client.get(f"/islands/{island.id}/economy/")
        assert page.status_code == 200
        assert page.context["gdp_breakdown"] == data
        html = page.content.decode()
        assert 'id="gdp-breakdown"' in html and "-15.0%" in html and "基準円" in html
        for side in data["sides"]:
            assert f'data-names="{side["names"]}"' in html
        home = client.get(f"/islands/{island.id}/home/").content.decode()
        assert f'href="/islands/{island.id}/economy/#gdp-breakdown"' in home

    _, token = keys.issue(viewer)
    ai = _keyed(token)
    for tool, kwargs in (("summary", {}), ("report", {"page": "economy"})):
        result, error = _tool(ai, tool, island=island.id, **kwargs)
        assert not error
        assert json.loads(result)["gdp_breakdown"] == data

    names = "gdp,gdp.spend.*,gdp.prod.*"
    local = client.get(api, {"names": names}).json()
    assert local["currency"] == "D"
    assert local["series"]["gdp.spend.imports"] == [None, -30]
    converted, error = _tool(ai, "stats", island=island.id, names=names, currency="official")
    assert not error
    trend = json.loads(converted)
    assert trend["currency_basis"] == data["currency"]
    assert trend["turns"] == [1, 2]
    assert trend["series"]["gdp.spend.imports"] == [None, -75]
    assert trend["series"]["gdp.prod.power"] == [None, 0]
    assert trend["units"]["gdp.prod.manufacturing"] == "money"


def test_gdp_breakdown_distinguishes_old_data_and_zero(client, world):
    island = world.islands.order_by("id").first()
    path = f"/islands/{island.id}/economy/"
    _stats(island, 1, {"gdp": 20, "gdp.spending": 20})
    page = client.get(path)
    assert "この月の内訳はまだ記録されていません。" in page.content.decode()
    assert all(not side["rows"] for side in page.context["gdp_breakdown"]["sides"])

    _stats(island, 2, {"gdp": 0, "gdp.prod.power": 0})
    breakdown = client.get(path).context["gdp_breakdown"]
    assert breakdown["currency"]["official"] is False
    _, production = breakdown["sides"]
    [power] = production["rows"]
    assert power["value"] == 0 and power["share_value"] is None
    assert power["share"] == "—" and production["total"]["value"] == 0

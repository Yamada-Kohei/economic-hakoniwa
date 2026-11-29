"""施設の一覧の並び: 種別（定義の順）→生産方式（定義の順）→建てた順（番号）。

台帳 P2、倭国さん #34 の 7。計算は変えず、見せる順だけを確かめる。
"""

from __future__ import annotations


def test_facility_rows_sorted_by_kind_recipe_number(world):
    from server import game as server_game
    from server.web import reports
    from server.world.models import Island

    island = Island.objects.order_by("id").first()
    rows = reports.facility_rows(island, "")["rows"]
    assert rows
    defs = server_game.get_game().defs
    kind_order = {kind: i for i, kind in enumerate(defs.facilities)}
    by_number = {f.number: f for f in island.facilities.all()}

    def key(number: int) -> tuple[int, int, int]:
        f = by_number[number]
        recipes = defs.facilities.get(f.kind, {}).get("recipes", {})
        effective = f.recipe or ("default" if "default" in recipes else None)
        recipe_order = list(recipes).index(effective) if effective in recipes else len(recipes)
        return (kind_order.get(f.kind, len(kind_order)), recipe_order, f.number)

    numbers = [r["number"] for r in rows]
    assert numbers == sorted(numbers, key=key)

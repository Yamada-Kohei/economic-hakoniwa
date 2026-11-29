"""公式順位を入れる前から動いている世界の、基準の通貨の初めの状態を過去の統計から作る（C-2）。

公式の係数表はターン確定のときから数え始めるので、何もしないと動いている世界でも初めの
数ターンは取引が足りないと判定され、人口のいちばん多い国の通貨が基準になる。保存してある
過去の為替の取引の統計（fx.volume.*）で窓を埋めて、いちばん流通している通貨を基準にする。
世界がない・取引が足りない・もう基準があるときは何もしない。
"""

from django.db import migrations


def forward(apps, schema_editor):
    World = apps.get_model("world", "World")
    if not World.objects.exists():
        return
    from hakoniwa_core.economy import official
    from server.game import get_game
    from server.web import rankings
    from server.world import models as m
    from server.world.models import StatRecord

    world = m.World.objects.order_by("id").first()
    state = (world.ext or {}).get("rankings") or {}
    if (state.get("anchor") or {}).get("current") is not None or world.turn <= 0:
        return
    config = get_game().config
    window = int(config.get("rankings.anchor_window_turns"))
    counts = rankings.comparable_counts(world)
    if not counts:
        return
    base = min(i for i, n in counts.items() if n == max(counts.values()))
    factors = rankings._factors(world, base)
    rows = []
    records = StatRecord.objects.filter(
        turn__gt=world.turn - window, turn__lte=world.turn, name__startswith="fx.volume."
    ).values_list("island_id", "turn", "name", "value")
    for board, turn, name, value in records:
        suffix = name.removeprefix("fx.volume.")
        if suffix.isdigit():
            rows.append((board, turn, int(suffix), value))
    seeded = official.seed(
        rows, factors, window, int(config.get("rankings.anchor_min_trade_turns"))
    )
    if seeded is None:
        return
    ext = dict(world.ext or {})
    ext["rankings"] = {**(ext.get("rankings") or {}), **seeded}
    world.ext = ext
    world.save(update_fields=["ext"])


class Migration(migrations.Migration):
    dependencies = [("world", "0007_farm_grade_from_recipe")]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]

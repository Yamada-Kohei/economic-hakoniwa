"""称号と世界の順位は建国の後に積んだ経験で比べる（FM-81。公開世界の掲示板 t/25 #135）。

建国のときの経験（founding.experience_turns）は生産性には効くが、称号と世界の順位では数えない。
建国の施設に繊維工場を足した（PO-72）後、建国したばかりの国が、繊維を自分で動かして 240 ターン分も
積んでいない前からの国を超えて、いきなり繊維の称号を取った。
"""

from __future__ import annotations

import pytest

from hakoniwa_core.dates import is_year_end
from hakoniwa_core.economy import experience
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import experience as rankings
from hakoniwa_core.state.generate import generate_world
from tests.core.test_finance import context

FULL = experience.FULL


@pytest.fixture(scope="module")
def game():
    return load_game()


def _head(game) -> int:
    return round(game.config.get("founding.experience_turns") * FULL)


def test_founding_keeps_the_head_start_apart(game):
    """建国した島は、建国の施設の産業の累積と同じ量を建国のときの経験の残りに持ち、建国の後に積んだ
    経験は 0 から始まる。"""
    world = generate_world(2, 2, game.config, game.defs)
    head = _head(game)
    for island in world.islands.values():
        rows = experience.table(island)
        begun = island.ext[experience.START]
        assert begun and set(begun) == set(rows)
        assert all(amount == head and rows[i][0] == head for i, amount in begun.items())
        assert experience.earned_amounts(island.ext) == {}
        assert experience.factor(island, game.config, "textile") > 1  # 生産性には効く


def test_drop_removes_the_head_start_with_the_total(game):
    island = generate_world(2, 1, game.config, game.defs).islands[1]
    experience.drop(island, "textile")
    assert "textile" not in experience.table(island)
    assert "textile" not in island.ext[experience.START]


def test_a_new_country_does_not_take_a_title_with_its_head_start(game):
    world = generate_world(3, 2, game.config, game.defs)
    ctx = context(game, world)
    old, new = world.islands[1], world.islands[2]
    head = _head(game)
    # 前からの国: 繊維の建国のときの経験はなく（PO-72 の前の建国）、自分で動かして 100 ターン分
    # 積んだ
    old.ext[experience.KEY]["textile"] = [100 * FULL, 0]
    old.ext[experience.START].pop("textile", None)
    # 建国したばかりの国: 繊維の建国のときの経験 240 ターン分に、建国の後の 2 ターン分
    new.ext[experience.KEY]["textile"] = [head + 2 * FULL, 0]
    new.ext[experience.START]["textile"] = head
    rankings.update(world, ctx)
    assert world.ext[experience.RANKINGS]["titles"]["textile"] == old.id
    assert old.stats["experience_rank.textile"] == 1.0
    assert new.stats["experience_rank.textile"] == 2.0
    # 建国の後に積んだ経験で超えれば、新しい国も称号を取る
    new.ext[experience.KEY]["textile"] = [head + 101 * FULL, 0]
    rankings.update(world, ctx)
    assert world.ext[experience.RANKINGS]["titles"]["textile"] == new.id
    assert any(e.kind == "title_lost" for e in old.log)


def test_head_start_alone_gives_no_title_nor_rank(game):
    world = generate_world(5, 2, game.config, game.defs)
    ctx = context(game, world)
    rankings.update(world, ctx)
    assert world.ext[experience.RANKINGS]["titles"] == {}
    for island in world.islands.values():
        assert not any(k.startswith("experience_rank.") for k in island.stats)
        assert island.stats["titles"] == 0.0


def test_island_without_the_record_compares_its_total(game):
    """建国のときの経験の残りの印のない島（コアだけで回す世界の前からの島）は、累積をそのまま比べる。"""
    island = generate_world(2, 1, game.config, game.defs).islands[1]
    island.ext.pop(experience.START)
    head = _head(game)
    assert experience.earned_amounts(island.ext)["textile"] == head


def test_the_head_start_fades_with_the_total(game):
    """使わない年の終わりには、建国のときの経験の残りも累積と同じ割合で減り、建国の後に積んだ経験も
    同じ割合で減る。累積が消えた産業は残りも消える。"""
    island = generate_world(2, 1, game.config, game.defs).islands[1]
    keep = 1 - game.config.get("experience.decay")
    head = _head(game)
    rows = experience.table(island)
    begun = island.ext[experience.START]
    rows["textile"] = [head + 50 * FULL, 0]  # その年は動かさなかった
    busy = game.config.get("experience.base_turns") * FULL
    rows["agriculture"] = [head + 50 * FULL, busy]  # その年も動かした
    faded = experience.close_year(island, game.config)
    assert "textile" in faded and "agriculture" not in faded
    assert rows["textile"][0] == int((head + 50 * FULL) * keep)
    assert begun["textile"] == int(head * keep)
    assert begun["agriculture"] == head
    assert abs(experience.earned_amounts(island.ext)["textile"] - 50 * FULL * keep) <= 1
    rows["textile"] = [1, 0]
    begun["textile"] = 1
    experience.close_year(island, game.config)
    assert "textile" not in rows and "textile" not in begun


def test_start_from_history_reads_the_first_record_and_the_fades(game):
    config = game.config
    head = _head(game)
    keep = 1 - config.get("experience.decay")
    total = head + 30 * FULL

    def find(series, first=1, now=total):
        return experience.start_from_history(series, first, now, config)

    # 建国から一度も更新していない島は、今の累積を建国のときの経験の量まで建国のときの経験とみる
    assert experience.start_from_history([], None, head, config) == head
    assert experience.start_from_history([], None, 5 * FULL, config) == 5 * FULL
    # 建国のときの経験があった産業（最初の記録で 240 ターン分と、その月の産出）
    assert find([(1, head + 1300), (2, head + 2600)]) == head
    # 使わない年の終わりに 2 回減った（12 と 24 の年の終わり。生産の段は見直しの後に書く）
    once = int(head * keep)
    twice = int((once + 500) * keep)
    assert find([(1, head), (11, head), (12, once), (23, once + 500), (24, twice)]) == int(
        once * keep
    )
    # 1 年の伸びが境に届いた年の終わりは減らない
    busy = round(
        config.get("experience.base_turns") * config.get("experience.dormant_share") * FULL
    )
    assert find([(1, head), (12, head + busy), (24, head + 2 * busy)]) == head
    # 最初の記録が年の終わりで、その月に減っていた（建国の年は建国のときの経験からの伸びで見る）
    assert find([(12, int((head + 300) * keep))], first=12) == int(head * keep)
    # 建国の後に 0 から始めた産業（最初の記録が小さい）と、最初の記録より後に現れた産業は 0
    assert find([(1, 1300), (2, 2600)]) == 0
    assert find([(5, head + 100)], first=1) == 0
    assert find([]) == 0
    # 今の累積より多くはしない
    assert find([(1, head)], now=100 * FULL) == 100 * FULL


def _simulate(game, island, amounts, founded: int, turns: int):
    """建国（ターン founded の後）から turns ターン、産業ごとの 1 ターンの量 amounts(産業, ターン)
    を足し、生産の段と同じ順（産出を足す → 年の終わりの見直し → 記録）で回す。記録（産業 →
    [(ターン, 累積)]）と、建国のときの経験の残りが減った年の終わり（産業 → ターン）を返す。"""
    series: dict[str, list[tuple[int, int]]] = {}
    faded: dict[str, list[int]] = {}
    for turn in range(founded + 1, founded + turns + 1):
        for industry in sorted(experience.table(island)):
            experience.add(island, industry, amounts(industry, turn))
        if is_year_end(turn):
            before = dict(island.ext[experience.START])
            experience.close_year(island, game.config)
            for industry, amount in before.items():
                if island.ext[experience.START].get(industry, 0) < amount:
                    faded.setdefault(industry, []).append(turn)
        for industry, (amount, _) in sorted(experience.table(island).items()):
            series.setdefault(industry, []).append((turn, amount))
    return series, faded


@pytest.mark.parametrize("founded", [0, 11, 17])
def test_start_from_history_matches_what_close_year_kept(game, founded):
    """生産の段と同じ順で回した記録から求めた建国のときの経験の残りは、年の終わりの見直しが持ってきた
    残りとそろう。長く使わず累積が小さくなった産業が、年の終わりの月に 1 年分の境より少し少なく
    動かした年は、減っても記録の値が上がる（値が下がった回で数えると見落とす。コデックスの見直し）。"""
    config = game.config
    island = generate_world(2, 1, config, game.defs).islands[1]
    head = _head(game)
    dormant = round(
        config.get("experience.base_turns") * config.get("experience.dormant_share") * FULL
    )
    names = ("agriculture", "mining", "energy", "textile")
    island.ext[experience.KEY] = {name: [head, 0] for name in names}
    island.ext[experience.START] = {name: head for name in names}
    years = 40
    wake = founded + 34 * 12  # 繊維は 34 年使わず、その年の終わりの月にだけ少し動かす
    wake += -wake % 12

    def amounts(industry: str, turn: int) -> int:
        if industry == "agriculture":
            return 3 * FULL  # 毎月よく動かす
        if industry == "energy":
            return dormant // 12 - 50  # 毎月少し（1 年で境に届かない）
        if industry == "textile":
            if turn == wake:
                return dormant - 10
            return 2 * FULL if turn > wake else 0
        return 0  # 鉱業は動かさない

    series, faded = _simulate(game, island, amounts, founded, years * 12)
    first = min(rows[0][0] for rows in series.values())
    assert first == founded + 1
    for name in names:
        rows = series[name]
        found = experience.start_from_history(rows, first, rows[-1][1], config)
        assert found == island.ext[experience.START].get(name, 0), name
    # 繊維は wake の年の終わりに減ったのに、記録の値は前の月より上がっている
    assert wake in faded["textile"]
    value = dict(series["textile"])
    assert value[wake] > value[wake - 1]
    assert "agriculture" not in faded

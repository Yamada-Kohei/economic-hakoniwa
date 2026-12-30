"""自然条件（フェーズ3-2）: 気候帯と肥沃度。

気候帯: 世界マップの行を上から game.yaml の climate.zones の順に、climate.shares の割合で分けます
（寒冷・温帯・熱帯）。島の気候は建国したときの区画で決まり、``island.ext["climate"]`` に持ちます。
気候帯ごとの産出の倍率と家計の電力の倍率は climate.yaml にあり、作り方の factors に climate が
あるときに、作る物の倍率を生産性に掛けます（economy/productivity.py）。倍率が 0 の作り方は、その
気候の島では使えません（placement_problem と usable）。

水（W-148）: 水力発電所のように作り方の factors に water がある施設は、川の水の量で
出力が決まります。水は周り（facilities.yaml の water.radius 以内）の陸のマスに降った雨が集まった
ものです。マスの地形ごとに集める量が違い（山は多く、森は土にしみこませて少なく、平地はわずか）、同じマスの水は、近くの
水力発電所どうしで等分に分け合います。出力は「集まった水 × 気候帯の雨の多さ × その年の
雨のぶれ」が water.full に届けば全力で、届かなければ割合で下がります。雨のぶれは年に1度（12月）
島ごとに引き、島の ``ext["rain"]`` に持ちます。出力が water.min に届かないマスには建てられません
（placement_problem）。

季節の流れとダムの湖（W-154。game.yaml の climate.seasonal_flow が入のとき）: 川の流れは月ごとに
変わり（climate.yaml の flow。寒冷は雪解けの 5〜6 月に多く凍る冬に少ない、熱帯は雨季に多く乾季に
少ない）、水力発電所はダムの湖（facilities.yaml の water.storage。全力の水の何か月分か）にためて
使います。毎月、その年の平均の流れ（全力まで）を出し続け、湖からあふれる分は全力まで多く使い、
湖が空になれば流れ込む分だけで動きます。湖の水は施設の ``ext["lake"]``、その月に使う水と使える
水は ``ext["water_flow"]`` に持ちます（生産の段の初めに決め、終わりに売れた分だけ湖から引く）。
建てたばかりの発電所の湖は空で、流れ込む水でたまります（日本のダムは動かす前の試験湛水で、湖を
一番上まで上げてから一番下まで下げる）。途中から入にした世界で、前から動いている発電所の湖は、
その年の雨の多さで動かし続けてきたときの、その月の水から始めます。建てる前の見込みと、計画が数える
作る量は、平年の月ごとの流れで湖を使って出せる年の平均です（water_outlook）。
切のときは定義を読むときに flow と storage を外すので、湖が季節の流れを全部ならしたものとみて、
年に1度の雨のぶれだけを見ます（W-148 のまま）。

前のフェーズから移し替えた島（migrate）は、気候帯を世界マップの区画（島が world.default_islands の
ときの区画の数で数える）から決め、倍率を climate.blend_turns ターンかけて 1 から効かせます
（``island.ext["climate_blend"]``: 残りのターン数）。肥沃度は 1 のままです。

肥沃度: 平地のマスに、島を作るときに climate.fertility の幅でまとまりにして配ります
（``tile.ext["fertility"]``。1000 分の 1。書いていなければ 1）。作り方の factors に fertility が
あるとき（農場と牧場）に、施設のマスの肥沃度を掛けます。汚染のあるマスは、汚染のあったターンが
1年分たまるごとに climate.fertility_loss だけ下がります（下限 climate.fertility_floor）。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.dates import is_year_end, month_of
from hakoniwa_core.defs import Defs
from hakoniwa_core.state import IslandState, LogEntry, Tile

VERSION = 1  # economy.ext["nature"]: 1 はフェーズ3-2 の自然条件を置いた島
CLIMATE = "climate"  # island.ext: 気候帯の名前
BLEND = "climate_blend"  # island.ext: 倍率を効かせ終わるまでの残りのターン数（移し替えた島）
FERTILITY = "fertility"  # tile.ext: 肥沃度（1000 分の 1）
FALLOUT = "fallout"  # tile.ext: 核の汚染の残り（1000 分の 1。半減期で減る。MI-46）
POLLUTED = "polluted_turns"  # tile.ext: 肥沃度が下がるまでにたまった、汚染のあったターン数
RAIN = "rain"  # island.ext: その年の雨の倍率 {"factor": 1000 分の 1, "turn": 引いたターン}
LAKE = "lake"  # facility.ext: ダムの湖の水（全力の水の何か月分かの 1000 分の 1。W-154）
# facility.ext: その月に使う水と使える水（全力の水を 1000 とする）
# {"release": .., "avail": ..}（W-154）
FLOW = "water_flow"
FULL = 1000
STRETCH = 1.5  # 肥沃度の点の間をならすと幅が狭まるので、真ん中から広げる倍率


def zone_of(wy: int, grid: int, config: GameConfig) -> str:
    """世界マップの行 wy（区画の1辺が grid）の気候帯。"""
    settings = config.get("climate")
    position = (wy + 0.5) / max(1, grid)
    total = 0.0
    for zone, share in zip(settings["zones"], settings["shares"], strict=True):
        total += share
        if position < total:
            return zone
    return settings["zones"][-1]


def climate_of(island: IslandState) -> str | None:
    return island.ext.get(CLIMATE)


def _zone_spec(defs: Defs, island: IslandState) -> Mapping[str, Any]:
    zone = climate_of(island)
    return defs.climate.get(zone, {}) if zone else {}


def output_multiplier(defs: Defs, island: IslandState, good: str) -> float:
    """気候帯の、財 good の産出の倍率（定義の値。移し替えの途中でも効かせ終えた値）。"""
    return float(_zone_spec(defs, island).get("outputs", {}).get(good, 1.0))


def recipe_multiplier(
    defs: Defs, config: GameConfig, island: IslandState, recipe: Mapping[str, Any]
) -> float:
    """作り方の産出に掛ける気候の倍率（作る物の倍率の小さい方。移し替えの途中は 1 から寄せる）。"""
    values = [output_multiplier(defs, island, g) for g in recipe["outputs"]]
    value = min(values, default=1.0)
    left = island.ext.get(BLEND, 0)
    turns = config.get("climate.blend_turns")
    if left > 0 and turns > 0 and value > 0:
        value = 1 + (value - 1) * max(0.0, 1 - left / turns)
    return value


def usable(defs: Defs, island: IslandState, recipe: Mapping[str, Any]) -> bool:
    """気候が合って、この島で使える作り方か（気候の効く作り方で、作る物の倍率が 0 でない）。"""
    if not (recipe.get("factors") or {}).get("climate"):
        return True
    return all(output_multiplier(defs, island, g) > 0 for g in recipe["outputs"])


def household_power(defs: Defs, island: IslandState) -> float:
    """家計の電力の要る量の倍率（寒冷の島は多い）。"""
    return float(_zone_spec(defs, island).get("household_power", 1.0))


def fertility(tile: Tile) -> int:
    """マスの肥沃度（1000 分の 1）。"""
    return tile.ext.get(FERTILITY, FULL)


def spread_fertility(island: IslandState, config: GameConfig, seed: int) -> None:
    """平地のマスに肥沃度を配る。値は climate.fertility の幅で、climate.fertility_cell マスおきの
    格子の点に種と位置から決めた値を置いて間をならす（近いマスどうしが似た値のまとまりになる）。"""
    settings = config.get("climate")
    low, high = settings["fertility"]
    cell = settings["fertility_cell"]
    plain = settings["fertility_terrain"]
    for tile in island.tiles:
        if tile.terrain != plain:
            tile.ext.pop(FERTILITY, None)
            continue
        gx, gy = tile.x / cell, tile.y / cell
        x0, y0 = int(gx), int(gy)
        fx, fy = gx - x0, gy - y0
        value = (
            _noise(seed, x0, y0) * (1 - fx) * (1 - fy)
            + _noise(seed, x0 + 1, y0) * fx * (1 - fy)
            + _noise(seed, x0, y0 + 1) * (1 - fx) * fy
            + _noise(seed, x0 + 1, y0 + 1) * fx * fy
        )
        value = min(1.0, max(0.0, 0.5 + (value - 0.5) * STRETCH))  # ならして狭まった幅を広げる
        tile.ext[FERTILITY] = round((low + (high - low) * value) * FULL)


def _noise(seed: int, x: int, y: int) -> float:
    """種と格子の点だけで決まる 0 以上 1 未満の数。"""
    key = f"fertility:{seed}:{x},{y}".encode()
    return int.from_bytes(hashlib.blake2b(key, digest_size=8).digest(), "big") / 2**64


def decay_fallout(tile: Tile, config: GameConfig) -> int:
    """マスに残る核の汚染を 1 ターン分減らし、今の濃さ（1000 分の 1）を返す。薄まりきったら消す。"""
    left = tile.ext.get(FALLOUT, 0)
    if left <= 0:
        return 0
    left = int(left * 0.5 ** (1 / config.get("military.nuclear.half_life")))
    if left < 1000 // 20:
        tile.ext.pop(FALLOUT, None)
        return 0
    tile.ext[FALLOUT] = left
    return left


def wear_fertility(island: IslandState, config: GameConfig) -> None:
    """汚染のあるマスの、汚染のあったターンを数え、1年分たまるごとに肥沃度を下げる。"""
    settings = config.get("climate")
    loss = round(settings["fertility_loss"] * FULL)
    floor = round(settings["fertility_floor"] * FULL)
    for tile in island.tiles:
        if FERTILITY not in tile.ext or tile.pollution <= 0:
            continue
        turns = tile.ext.get(POLLUTED, 0) + 1
        if turns >= YEAR:
            tile.ext[FERTILITY] = max(floor, tile.ext[FERTILITY] - loss)
            turns = 0
        tile.ext[POLLUTED] = turns


def begin_blend(island: IslandState, config: GameConfig) -> None:
    """移し替えた島の気候の倍率を、climate.blend_turns ターンかけて効かせ始める。"""
    turns = config.get("climate.blend_turns")
    if turns > 0:
        island.ext[BLEND] = turns


def step_blend(island: IslandState) -> None:
    """気候の倍率を効かせる残りのターンを1つ進める。"""
    left = island.ext.get(BLEND, 0) - 1
    if left > 0:
        island.ext[BLEND] = left
    else:
        island.ext.pop(BLEND, None)


def migrate(island: IslandState, config: GameConfig) -> None:
    """前のフェーズの島に気候帯を置き、倍率を効かせ始める（1度だけ）。"""
    from hakoniwa_core.state.generate import world_grid_size  # generate がこのモジュールを読むため

    economy = island.economy
    if economy.ext.get("nature", 0) >= VERSION:
        return
    economy.ext["nature"] = VERSION
    if climate_of(island) is None:
        grid = world_grid_size(config.get("world.default_islands"), config)
        island.ext[CLIMATE] = zone_of(island.wy, grid, config)
    begin_blend(island, config)
    island.log.append(LogEntry("nature_started", {"climate": climate_of(island)}))


# --- 水（W-148）-----------------------------------------------------------------------


def rainfall(defs: Defs, island: IslandState) -> float:
    """気候帯の雨の多さの倍率（climate.yaml の rainfall。書かなければ 1）。"""
    return float(_zone_spec(defs, island).get("rainfall", 1.0))


def rain_year(island: IslandState) -> float:
    """その年の雨のぶれの倍率（まだ引いていなければ 1）。"""
    return island.ext.get(RAIN, {}).get("factor", FULL) / FULL


def draw_rain(island: IslandState, config: GameConfig, rng: Any, turn: int) -> float:
    """12月に、次の年の雨のぶれを引いて島に持たせる。倍率を返す（climate.rain の幅）。"""
    spec = config.get("climate.rain")
    value = min(spec["max"], max(spec["min"], rng.gauss(1.0, spec["sigma"])))
    island.ext[RAIN] = {"factor": round(value * FULL), "turn": turn}
    return value


def water_spec(recipe: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """作り方の出力が川の水で決まるなら、その施設の水の決まり（facilities.yaml の water）。"""
    return recipe.get("water") if (recipe.get("factors") or {}).get("water") else None


def catchment(
    island: IslandState, spec: Mapping[str, Any], x: int, y: int
) -> dict[tuple[int, int], float]:
    """(x, y) に水力発電所を置いたときの集水域: 周りのマスと、マスが集める水（山を 1 とする）。"""
    radius, runoff = spec["radius"], spec["runoff"]
    out: dict[tuple[int, int], float] = {}
    for py in range(y - radius, y + radius + 1):
        for px in range(x - radius, x + radius + 1):
            if island.in_bounds(px, py):
                weight = runoff.get(island.tile(px, py).terrain, 0.0)
                if weight > 0:
                    out[(px, py)] = weight
    return out


def water_share(island: IslandState, defs: Defs, spec: Mapping[str, Any], x: int, y: int) -> float:
    """(x, y) の水力発電所が使える水の量（山のマス何個分か）。同じマスの水は、集水域の重なる
    ほかの水力発電所（工事中も数える）と等分に分け合う。(x, y) に今ある施設は数えない。"""
    from hakoniwa_core.economy import is_shut  # economy は nature を使うので、ここで読む

    mine = catchment(island, spec, x, y)
    rivals = []
    for f in island.facilities:
        if f.x < 0 or f.y < 0 or (f.x, f.y) == (x, y) or is_shut(f):
            continue  # 閉鎖中・差し押さえ中・休止中（FM-102）の発電所は水を使わない
        other = water_spec(defs.facilities[f.kind]["recipes"][f.recipe])
        if other is not None:
            rivals.append(catchment(island, other, f.x, f.y))
    return sum(w / (1 + sum(1 for c in rivals if pos in c)) for pos, w in mine.items())


def water_ratio(
    island: IslandState, defs: Defs, spec: Mapping[str, Any], x: int, y: int, weather: bool = True
) -> float:
    """(x, y) の水力発電所に流れ込む水の年の平均（全力の水を 1 として。1 を超えることもある）。
    weather が偽なら、その年の雨のぶれは見ない。"""
    rain = rainfall(defs, island) * (rain_year(island) if weather else 1.0)
    return water_share(island, defs, spec, x, y) * rain / spec["full"]


def flow_of(defs: Defs, island: IslandState, month: int) -> float | None:
    """気候帯の、月 month（1〜12）の川の流れの倍率（年の平均を 1 に直した値。W-154）。季節の流れを
    見ないとき（climate.yaml に flow がないか、切り替えが切で外したとき）は None。"""
    values = _zone_spec(defs, island).get("flow")
    total = sum(values) if values else 0
    if total <= 0:
        return None
    return values[(month - 1) % len(values)] * len(values) / total


def lake_release(inflow: float, lake: float, mean: float, storage: float) -> tuple[float, float]:
    """ダムの湖の使い方（W-154）: その月に使う水と使える水（全力の水を 1 として）。使える水は
    湖の水とその月に流れ込む水。その年の平均の流れ mean（全力まで）を出し続け、湖（storage）から
    あふれる分は全力まで多く使い、湖が空になれば使える分だけ使う。"""
    avail = lake + inflow
    return min(1.0, avail, max(min(mean, 1.0), avail - storage)), avail


def _run_lake(
    defs: Defs, island: IslandState, mean: float, storage: float, months: int
) -> tuple[list[float], float]:
    """年の平均の流れ込みが mean の場所で、季節の流れのとおりに 1 月に空の湖から months か月動かした
    ときの、月ごとに使った水と、最後に湖に残る水（W-154）。"""
    lake, used = 0.0, []
    for step in range(months):
        flow = flow_of(defs, island, step % YEAR + 1)
        use, avail = lake_release(mean * (1.0 if flow is None else flow), lake, mean, storage)
        lake = min(storage, avail - use)
        used.append(use)
    return used, lake


def normal_year(defs: Defs, island: IslandState, mean: float, storage: float) -> float:
    """平年の月ごとの流れで、湖を使って出せる出力の年の平均（全力を 1 として。W-154）。湖が空の
    ところから 3 年回した最後の年の平均（湖の水の初めの量が消える）。"""
    used, _ = _run_lake(defs, island, mean, storage, 3 * YEAR)
    return sum(used[-YEAR:]) / YEAR


def normal_lake(defs: Defs, island: IslandState, mean: float, storage: float, month: int) -> float:
    """年の平均の流れ込みが mean の場所で動かし続けてきた発電所の、月 month（1〜12）の初めの湖の水
    （全力の水の何か月分か。mean にその年の雨のぶれを入れて渡せば、その年の雨での水。W-154）。"""
    return _run_lake(defs, island, mean, storage, 2 * YEAR + month - 1)[1]


def _runs_before_flow(f: Any) -> bool:
    """水力発電所 f が、季節の流れを見るようになる前から動いていたか（途中から入にした世界。前の月に
    動いたのに湖の記録がない。W-154）。建てたばかりの発電所はまだ動いていないので偽。"""
    return LAKE not in f.ext and f.operating_rate > 0


def _plant_at(island: IslandState, defs: Defs, x: int, y: int) -> Any:
    """(x, y) に建っている、川の水で動く施設（なければ None）。"""
    for f in island.facilities:
        if f.x == x and f.y == y and f.built:
            recipe = defs.facilities[f.kind]["recipes"].get(f.recipe)
            if recipe is not None and water_spec(recipe) is not None:
                return f
    return None


def water_outlook(
    island: IslandState,
    defs: Defs,
    spec: Mapping[str, Any],
    x: int,
    y: int,
    weather: bool = True,
) -> float:
    """(x, y) の水力発電所の、年の平均の出力の見込み（全力を 1 として 1 まで）。weather が偽なら、
    その年の雨のぶれは見ない。

    季節の流れを見るとき（W-154）は、平年の月ごとの流れで湖を使って出せる年の平均。建てる前の
    見込みと、計画が発電所の作る量を数えるとき（月ごとの水で計画が揺れないように）に使う。"""
    mean = water_ratio(island, defs, spec, x, y, weather)
    storage = spec.get("storage")
    if storage is None or flow_of(defs, island, 1) is None:
        return min(1.0, mean)
    return normal_year(defs, island, mean, storage)


def water_factor(
    island: IslandState,
    defs: Defs,
    spec: Mapping[str, Any],
    x: int,
    y: int,
    weather: bool = True,
) -> float:
    """(x, y) の水力発電所の出力の倍率（全力を 1 として 1 まで）。weather が偽なら、その年の
    雨のぶれは見ない（建てられるかを決めるときと、画面の見込み）。

    季節の流れを見るとき（W-154）は、建っている発電所の weather が真の値はその月に使う水（生産の
    段の初めに決めたもの）。まだ決めていない発電所と、建てる前の見込みは water_outlook。"""
    if weather and spec.get("storage") is not None:
        f = _plant_at(island, defs, x, y)
        if f is not None and FLOW in f.ext:
            return f.ext[FLOW]["release"] / FULL
    return water_outlook(island, defs, spec, x, y, weather)


def lake_of(
    island: IslandState, defs: Defs, spec: Mapping[str, Any], x: int, y: int
) -> float | None:
    """(x, y) に建っている水力発電所のダムの湖の水（全力の水の何か月分か。W-154）。季節の流れを
    見ないときと、発電所がないときと、途中から入にした世界でまだ決めていないときは None。"""
    if spec.get("storage") is None or flow_of(defs, island, 1) is None:
        return None
    f = _plant_at(island, defs, x, y)
    if f is None or _runs_before_flow(f):  # 前から動いていた物の湖は、次の月に決まる
        return None
    return f.ext.get(LAKE, 0) / FULL


def months_ahead(
    island: IslandState, defs: Defs, x: int, y: int, turn: int, months: int = YEAR
) -> list[float]:
    """(x, y) に建っている水力発電所が、ターン turn の後の months か月に使える水の見込み（月ごと。
    全力を 1 として。W-404 の画面の見込み）。今の湖の水から全力で動かし続けるとみて、雨の多さは
    年末までがその年のぶれ、年が明けた後は平年とみる。季節の流れを見ないときと、湖の水が決まって
    いないときは空。"""
    f = _plant_at(island, defs, x, y)
    spec = water_spec(defs.facilities[f.kind]["recipes"][f.recipe]) if f is not None else None
    lake = lake_of(island, defs, spec, x, y) if spec is not None else None
    if lake is None:
        return []
    usual = water_ratio(island, defs, spec, x, y, weather=False)
    mean, out = usual * rain_year(island), []
    for coming in range(turn + 1, turn + months + 1):
        flow = flow_of(defs, island, month_of(coming)) or 0.0
        use, avail = lake_release(mean * flow, lake, mean, spec["storage"])
        lake = min(spec["storage"], avail - use)
        out.append(use)
        if is_year_end(coming):  # 次の年の雨のぶれは、年の終わりに引く（events）
            mean = usual
    return out


def start_flow(island: IslandState, defs: Defs, f: Any, month: int) -> None:
    """生産の段の初めに、水力発電所 f のその月に使う水と使える水を決めて ext["water_flow"] に置く
    （W-154。季節の流れを見ないとき・建っていないときは置かない）。"""
    recipe = defs.facilities[f.kind]["recipes"].get(f.recipe)
    spec = water_spec(recipe) if recipe is not None else None
    flow = flow_of(defs, island, month)
    if spec is None or spec.get("storage") is None or flow is None or not f.built or f.x < 0:
        f.ext.pop(FLOW, None)
        return
    mean = water_ratio(island, defs, spec, f.x, f.y)
    lake = f.ext.get(LAKE, 0) / FULL
    if _runs_before_flow(f):
        lake = normal_lake(defs, island, mean, spec["storage"], month)
    use, avail = lake_release(mean * flow, lake, mean, spec["storage"])
    f.ext[FLOW] = {"release": round(use * FULL), "avail": round(avail * FULL)}


def next_month_output(
    island: IslandState, defs: Defs, f: Any, month: int, rate: int, output: int
) -> int:
    """水力発電所 f が次の月に全力で出せる量の見込み（power.staffing、MK-57）。output は、その月
    （month）に使う水で全力で出せる量で、rate はその月の稼働率（1000 分の 1）。

    湖には、その月に使える水から動いた分を引いた水が残り、次の月は平年の流れにその年の雨のぶれを
    掛けた水が流れ込むと見る。川の流れは暦で決まるので、発電所を動かす人は、水の減る月を前もって
    知っている。季節の流れを見ない発電所（燃料で動く物も）は output のまま。"""
    flow = f.ext.get(FLOW)
    recipe = defs.facilities[f.kind]["recipes"].get(f.recipe)
    spec = water_spec(recipe) if recipe is not None else None
    later = flow_of(defs, island, month % YEAR + 1)
    if flow is None or spec is None or later is None or flow["release"] <= 0:
        return output
    storage = spec["storage"]
    used = flow["release"] * max(0, min(FULL, rate)) / FULL
    lake = max(0.0, min(storage, (flow["avail"] - used) / FULL))
    mean = water_ratio(island, defs, spec, f.x, f.y)
    use, _ = lake_release(mean * later, lake, mean, storage)
    weight = recipe["factors"]["water"]
    now = 1 + weight * (flow["release"] / FULL - 1)
    return round(output * (1 + weight * (use - 1)) / now) if now > 0 else output


def end_flow(defs: Defs, f: Any, rate: int) -> None:
    """生産の段の終わりに、水力発電所 f の湖の水を、その月に使える水から動いた分（使う水 × 稼働率
    rate（1000 分の 1））を引いた量にする（湖に入りきらない分はあふれる。W-154）。"""
    flow = f.ext.get(FLOW)
    if flow is None:
        return
    spec = water_spec(defs.facilities[f.kind]["recipes"][f.recipe]) or {}
    room = round(spec.get("storage", 0) * FULL)
    used = flow["release"] * max(0, min(FULL, rate)) // FULL
    f.ext[LAKE] = max(0, min(room, flow["avail"] - used))

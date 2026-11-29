"""公式順位の基準と係数表（C-2。会議 #1260・#6870・#6878）。

ターン確定のとき（世界の段 rankings。記録の段の後で、為替の処理は全部済んでいる）に、その
ターンの為替の係数表を保存する。係数 r は通貨ごとに「1 単位が基準の通貨でいくらか」で、
確定した GDP（統計の gdp）・ターン番号と組で残す。ランキングの画面は保存した表だけを使い、
市場の逆向きのレートで作り直さない。順位は丸める前の基準の通貨での額で決まる。

基準の通貨は特定の国に固定せず、その世界の状態から自動で決める:

- 直近の確定ターン（窓）の為替の取引の片側シェア（BIS 式。合計 200% になる数え方。
  #1311・#6864 と同じ）が最大の通貨が候補。
- 切り替えは、候補のシェアが今の基準より ``rankings.anchor_margin_points`` ポイント以上
  大きい状態が ``rankings.anchor_streak_turns`` ターン続いたときだけ（ふらつき止め）。
- 窓の中に取引のあったターンが ``rankings.anchor_min_trade_turns`` 未満なら判定できない。
  判定できないターンでは継続の数を 0 に戻し、基準がまだ無ければ人口の最大の国の通貨にする。
  人口で仮に決めた基準は、判定できるようになったターンに、続くのを待たずにシェア最大の通貨へ
  替える（仮の物なので、ふらつき止めは要らない）。基準の決め方（share か population）は
  ``anchor`` の ``source`` に残し、画面の説明を分ける。
- 今の基準の通貨が無くなった（国が消えた・経済が無くなった）ときは、続くのを待たずに
  すぐ選び直す。シェアが同率なら通貨の番号の小さい方にする。

保存先は ``world.ext["rankings"]`` の中の ``official``（ターン → {"anchor", "rates"}）、
``anchor``（今の基準と継続の数）、``turnover``（窓の各ターンの取引量。基準の通貨に直した額で、
基準が切り替わったら新しい基準の単位に直し直す）。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.state import LogEntry, WorldState
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import started as trade_started
from hakoniwa_core.units import BASIS

OFFICIAL = "official"  # world.ext["rankings"]: ターン → 公式の係数表
# 保存しておく公式の表のターン数。画面が使うのは今と前のターンだけなので、古い表は捨てる
# （毎ターン国の数だけの係数が世界の拡張欄に積もり続けないように）
OFFICIAL_KEEP = 12
ANCHOR = "anchor"  # world.ext["rankings"]: 基準の通貨と継続の数
TURNOVER = "turnover"  # world.ext["rankings"]: 窓のターンの取引量（古い順）


def factor_table(world: WorldState, anchor: int) -> dict[int, float]:
    """基準の通貨 anchor から見た係数表（通貨 → 1 単位が基準の通貨でいくらか）。

    貿易を始めた島だけが対象。anchor の板の直接のレートを優先し、なければ共通の通貨を
    通して計算する（画面の rankings._factors と同じ作り）。anchor が貿易を始めていなければ
    anchor 自身だけの表になる。
    """
    trading = {i: world.islands[i] for i in world.island_ids() if trade_started(world.islands[i])}
    if anchor not in trading:
        return {anchor: 1.0} if anchor in world.islands else {}
    here = trading[anchor]
    out = {anchor: 1.0}
    for other in trading:
        if other == anchor:
            continue
        if fxrates.has_rate(here, other):
            out[other] = fxrates.rate(here, other) / BASIS
        else:
            e = fxrates.cross(world, here, other)
            if e:
                out[other] = e / BASIS
    return out


def turn_turnover(world: WorldState, factors: dict[int, float]) -> dict[int, float]:
    """このターンの為替の取引量（通貨 → 基準の通貨に直した額）。

    板のある島 i で通貨 c が取引された量（統計 fx.volume.c。単位は c の額）に係数 r_c を
    掛けた額を、c と i の両方に数える（片側シェアの数え方）。係数のない通貨が絡む取引は
    数えない（#6864 で島 1 の表にレートのない取引を外したのと同じ）。
    """
    out: dict[int, float] = {}
    for island_id in world.island_ids():
        if island_id not in factors:
            continue
        for name, volume in world.islands[island_id].stats.items():
            if not name.startswith("fx.volume.") or volume <= 0:
                continue
            try:
                currency = int(name.removeprefix("fx.volume."))
            except ValueError:
                continue
            if currency not in factors:
                continue
            value = volume * factors[currency]
            out[currency] = out.get(currency, 0.0) + value
            out[island_id] = out.get(island_id, 0.0) + value
    return out


def shares(turnover: dict[int, float]) -> dict[int, float]:
    """通貨 → 片側シェア（%。全部の通貨の合計が 200 になる数え方）。"""
    total = sum(turnover.values())
    if total <= 0:
        return {}
    return {c: 200.0 * v / total for c, v in turnover.items()}


def largest_population(world: WorldState) -> int | None:
    """人口の最大の国の番号（同じなら番号の小さい国）。国がなければ None。"""
    best: tuple[int, float] | None = None
    for island_id in world.island_ids():
        island = world.islands[island_id]
        pop = island.stats.get("population")
        if pop is None:
            pop = float(sum(t.population for t in island.tiles))
        if best is None or pop > best[1]:
            best = (island_id, pop)
    return best[0] if best is not None else None


def seed(
    rows: list[tuple[int, int, int, float]],
    factors: dict[int, float],
    window: int,
    min_trade_turns: int,
) -> dict[str, Any] | None:
    """公式順位を入れる前に動いていた世界の、基準の初めの状態を過去の統計から作る。

    rows は (板のある島, ターン, 通貨, 取引量)。factors はどれか 1 つの通貨の単位の係数表
    （過去のターンにも今の係数を当てる近似）。判定できる取引がなければ None（何もしない）。
    返すのは {"anchor": anchor の状態, "turnover": 窓の取引量の列}。"""
    by_turn: dict[int, dict[int, float]] = {}
    for board, turn, currency, volume in rows:
        if volume <= 0 or board not in factors or currency not in factors:
            continue
        values = by_turn.setdefault(turn, {})
        value = volume * factors[currency]
        values[currency] = values.get(currency, 0.0) + value
        values[board] = values.get(board, 0.0) + value
    turns = sorted(by_turn)[-window:]
    if len(turns) < min_trade_turns:
        return None
    totals: dict[int, float] = {}
    for turn in turns:
        for currency, value in by_turn[turn].items():
            totals[currency] = totals.get(currency, 0.0) + value
    window_shares = shares(totals)
    leader = min(window_shares, key=lambda c: (-window_shares[c], c))
    scale = 1.0 / factors[leader]
    turnover = [
        {"turn": t, "values": {str(c): v * scale for c, v in sorted(by_turn[t].items())}}
        for t in turns
    ]
    anchor = {"current": leader, "streak_currency": None, "streak": 0, "source": "share"}
    return {"anchor": anchor, "turnover": turnover}


def update(world: WorldState, config: GameConfig, turn: int) -> None:
    """ターン確定のときの、基準の見直しと公式の係数表の保存（世界の段 rankings から呼ぶ）。"""
    state = world.ext.setdefault("rankings", {})
    anchor_state: dict[str, Any] = state.setdefault(
        ANCHOR, {"current": None, "streak_currency": None, "streak": 0}
    )
    history: list[dict[str, Any]] = state.setdefault(TURNOVER, [])
    window = int(config.get("rankings.anchor_window_turns"))
    margin = float(config.get("rankings.anchor_margin_points"))
    streak_turns = int(config.get("rankings.anchor_streak_turns"))
    min_trade_turns = int(config.get("rankings.anchor_min_trade_turns"))

    current = anchor_state["current"]
    gone = current is not None and (
        current not in world.islands or not world.islands[current].has_economy
    )
    if gone:
        # 消えた通貨の単位で数えた履歴は、もう物差しにならない。このターンから数え直す。
        history[:] = []
    # 係数表と取引量は、今の基準（無ければ人口の最大の国）から見た物で作る。基準がこのターンに
    # 切り替わったら、表と履歴を新しい基準の単位に直し直す。
    provisional = current if current is not None and not gone else largest_population(world)
    if provisional is None:
        return
    factors = factor_table(world, provisional)
    values = turn_turnover(world, factors)
    history.append({"turn": turn, "values": {str(c): v for c, v in sorted(values.items())}})
    history[:] = history[-window:]

    totals: dict[int, float] = {}
    traded_turns = 0
    for entry in history:
        if any(v > 0 for v in entry["values"].values()):
            traded_turns += 1
        for key, v in entry["values"].items():
            totals[int(key)] = totals.get(int(key), 0.0) + v
    judgeable = traded_turns >= min_trade_turns and sum(totals.values()) > 0
    window_shares = shares(totals)
    candidate = min(window_shares, key=lambda c: (-window_shares[c], c)) if window_shares else None

    previous = current
    fallback = anchor_state.get("source") == "population"
    if gone or current is None or (fallback and judgeable):
        # 基準が無い・消えた・人口で仮に決めた物は、続くのを待たずにその場で決める（#6878）。
        # 判定できなければ人口の最大の国の通貨（provisional）のまま。
        anchor_state["current"] = candidate if judgeable else provisional
        anchor_state["source"] = "share" if judgeable else "population"
        anchor_state["streak_currency"] = None
        anchor_state["streak"] = 0
    elif not judgeable:
        # 判定できないターンでは、続いた数を 0 に戻す（#6878）。
        anchor_state["streak_currency"] = None
        anchor_state["streak"] = 0
    elif (
        candidate != current
        and window_shares[candidate] - window_shares.get(current, 0.0) >= margin
    ):
        if anchor_state["streak_currency"] == candidate:
            anchor_state["streak"] += 1
        else:
            anchor_state["streak_currency"] = candidate
            anchor_state["streak"] = 1
        if anchor_state["streak"] >= streak_turns:
            anchor_state["current"] = candidate
            anchor_state["source"] = "share"
            anchor_state["streak_currency"] = None
            anchor_state["streak"] = 0
    else:
        anchor_state["streak_currency"] = None
        anchor_state["streak"] = 0
    anchor = anchor_state["current"]

    if anchor != provisional:
        if anchor in factors:
            scale = 1.0 / factors[anchor]
            factors = {c: f * scale for c, f in factors.items()}
            for entry in history:
                entry["values"] = {c: v * scale for c, v in entry["values"].items()}
        else:
            # provisional の板から届かない通貨が基準になった: 表を作り直し、履歴は新しい表の
            # provisional の係数で直す（届かなければ履歴はこのターンから数え直す）。
            rebuilt = factor_table(world, anchor)
            if provisional in rebuilt:
                scale = rebuilt[provisional]
                for entry in history:
                    entry["values"] = {c: v * scale for c, v in entry["values"].items()}
            else:
                history[:] = [{"turn": turn, "values": {}}]
            factors = rebuilt
    official: dict[str, Any] = state.setdefault(OFFICIAL, {})
    official[str(turn)] = {
        "anchor": anchor,
        "rates": {str(c): factors[c] for c in sorted(factors)},
    }
    if anchor_state.get("source") == "population":
        official[str(turn)]["by_population"] = True
    for key in [k for k in official if int(k) <= turn - OFFICIAL_KEEP]:
        del official[key]
    if previous is not None and anchor != previous and anchor in world.islands:
        island = world.islands[anchor]
        island.log.append(
            LogEntry("anchor_changed", {"currency": island.names.get("currency", island.name)})
        )

"""飢えの前に気づける合図（UI-98）。国の画面（ホーム）と国の要約（JSON API・MCP）に同じ中身を出す。

長い遊びの後半の飢えは、食べ物の作る量が落ちたのを、外貨の壁で輸入では埋められない形で起きた
（公開世界の調べ、2026-12）。遊ぶ人は、飢えが出るまで合図を受け取れなかった。ここでは次の 3 つを
出し、線を越えたら「注意」に知らせる。計算（ゲームの動き）には触れず、統計から値を組み立てるだけ。

1. 食べ物を輸入に頼る割合: 輸入した食べ物の栄養の見込み（品目の輸入額 ÷ その時の値段 × 1 単位の
   栄養）が、家計が食べた栄養（統計 food.supplied）に占める割合。船の荷は毎ターン着くとは限らない
   ので、直近の food_signal.import_turns ターンの合計で見る。
2. 外貨の残り: 外貨の持ち高（統計 fx.holdings）が、1 ターンの輸入（統計 trade.imports。同じ
   ターン数の平均）の何ターン分か。食べ物の輸入に頼っている（割合が food_signal.import_share_floor
   以上）ときだけ知らせる。
3. 食べ物の作る量の落ち: 食べ物の品目の、作った量からほかの生産に使った量を引いた栄養（統計
   production.<財>・use.<財>）を、直近の food_signal.window ターンの平均で、1 年前の同じ時期と
   比べた割合。季節の収穫の波に惑わされないよう、同じ時期どうしで比べる。

線は game.yaml の food_signal。画面と要約の文言は同じ関数で作る（UI-98）。
"""

from __future__ import annotations

import math
from typing import Any

from django.utils.translation import gettext

from hakoniwa_core.dates import TURNS_PER_YEAR
from server.game import get_game
from server.web.todo import Alert
from server.world import models as m

KIND = "food_signal"  # 「注意」と「今月すべきこと」の種類（todo.ORDER）


def _food_goods() -> dict[str, float]:
    """食べられる財 → 1 単位の栄養。"""
    defs = get_game().defs
    return {g: float(d["food"]["nutrition"]) for g, d in defs.goods.items() if "food" in d}


def _floor(value: float, digits: int = 1) -> float:
    """切り捨て（99.9% を 100% と出さない・線の手前を線の上と出さない）。"""
    scale = 10**digits
    return math.floor(value * scale + 1e-9) / scale


def _history(
    island: m.Island, last: int, first: int, names: set[str]
) -> dict[int, dict[str, float]]:
    """ターン first〜last の統計のうち names の分（ターン → 名前 → 値）。"""
    out: dict[int, dict[str, float]] = {}
    rows = island.stats.filter(turn__gte=first, turn__lte=last, name__in=sorted(names)).values_list(
        "turn", "name", "value"
    )
    for turn, name, value in rows:
        out.setdefault(turn, {})[name] = value
    return out


def _average(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _net_nutrition(row: dict[str, float], foods: dict[str, float]) -> float:
    """そのターンに作った食べ物のうち、ほかの生産の原料に使われなかった分の栄養。"""
    return sum(
        n * max(0.0, row.get(f"production.{g}", 0.0) - row.get(f"use.{g}", 0.0))
        for g, n in foods.items()
    )


def _imported_nutrition(row: dict[str, float], foods: dict[str, float]) -> float:
    """そのターンに輸入した食べ物の栄養の見込み（額 ÷ そのターンの値段 × 1 単位の栄養）。"""
    total = 0.0
    for g, n in foods.items():
        paid, price = row.get(f"import.{g}", 0.0), row.get(f"price.{g}", 0.0)
        if paid > 0 and price > 0:
            total += paid / price * n
    return total


def numbers(island: m.Island, turn: int | None) -> dict[str, float | None]:
    """3 つの値（割合・何ターン分・1 年前との比）。出せないものは None。"""
    out: dict[str, float | None] = {"import_share": None, "fx_turns": None, "production": None}
    if turn is None:
        return out
    config = get_game().config.get("food_signal")
    foods = _food_goods()
    window, span = config["window"], config["import_turns"]
    names = {"food.supplied", "trade.imports", "fx.holdings"}
    for g in foods:
        names |= {f"production.{g}", f"use.{g}", f"import.{g}", f"price.{g}"}
    first = turn - max(span - 1, TURNS_PER_YEAR + window - 1)
    table = _history(island, turn, first, names)
    # 輸入への頼り方と外貨の残り: 直近の span ターン
    recent = [table[t] for t in range(turn - span + 1, turn + 1) if t in table]
    eaten = sum(r.get("food.supplied", 0.0) for r in recent)
    if eaten > 0:
        imported = sum(_imported_nutrition(r, foods) for r in recent)
        out["import_share"] = min(1.0, imported / eaten)
    imports = _average([r.get("trade.imports", 0.0) for r in recent])
    holdings = table.get(turn, {}).get("fx.holdings")
    if holdings is not None and imports and imports > 0:
        out["fx_turns"] = holdings / imports
    # 食べ物の作る量: 直近の window ターンと、1 年前の同じ window ターン
    now = [
        _net_nutrition(table[t], foods) for t in range(turn - window + 1, turn + 1) if t in table
    ]
    ago_turns = range(turn - TURNS_PER_YEAR - window + 1, turn - TURNS_PER_YEAR + 1)
    ago = [_net_nutrition(table[t], foods) for t in ago_turns if t in table]
    before, after = _average(ago), _average(now)
    if before and before > 0 and after is not None:
        out["production"] = after / before
    return out


def _row(key: str, label: str, text: str, warn: bool) -> dict[str, Any]:
    return {"key": key, "label": label, "text": text, "warn": warn}


def brief(island: m.Island, turn: int | None) -> dict[str, Any] | None:
    """画面と要約に出す、飢えの前の合図（出せる値が 1 つもなければ None）。

    import_share・fx_turns・production は値（割合は 0〜1、何ターン分、1 年前との比）、
    rows は画面の表の行（label・text・warn）、warnings は線を越えた合図の名前。"""
    values = numbers(island, turn)
    if all(v is None for v in values.values()):
        return None
    config = get_game().config.get("food_signal")
    share, fx, made = values["import_share"], values["fx_turns"], values["production"]
    warnings = []
    if share is not None and share >= config["import_share_notice"]:
        warnings.append("import_share")
    if fx is not None and share is not None and share >= config["import_share_floor"]:
        if fx < config["fx_turns_notice"]:
            warnings.append("fx_turns")
    if made is not None and made < config["production_drop_notice"]:
        warnings.append("production")
    rows = []
    if share is not None:
        text = gettext("{percent}%").format(percent=f"{_floor(share * 100):g}")
        rows.append(
            _row(
                "import_share", gettext("食べ物を輸入に頼る割合"), text, "import_share" in warnings
            )
        )
    if fx is not None:
        text = gettext("輸入の {turns} ターン分").format(turns=f"{_floor(fx):g}")
        if share is None or share < config["import_share_floor"]:
            text += gettext("（食べ物は輸入にほとんど頼っていないので、いまは飢えに関係しません）")
        rows.append(_row("fx_turns", gettext("外貨の残り"), text, "fx_turns" in warnings))
    if made is not None:
        text = gettext("1 年前の {percent}%").format(percent=f"{_floor(made * 100):g}")
        rows.append(
            _row("production", gettext("食べ物の作る量（直近）"), text, "production" in warnings)
        )
    return {
        "import_share": share,
        "fx_turns": fx,
        "production": made,
        "warnings": warnings,
        "rows": rows,
    }


def alerts(data: dict[str, Any] | None) -> list[Alert]:
    """線を越えた合図の「注意」の文。作る量が落ちて輸入でも埋めにくいときは、その形をひとつの文で言う。"""
    if not data or not data["warnings"]:
        return []
    warned = set(data["warnings"])
    share = _floor((data["import_share"] or 0) * 100)
    fx = _floor(data["fx_turns"] or 0)
    made = _floor((data["production"] or 0) * 100)
    out = []
    if "production" in warned:
        if "fx_turns" in warned:
            text = gettext(
                "食べ物の作る量が 1 年前の {made}% に落ち、輸入に {share}% 頼っているのに"
                "外貨の残りは輸入の {fx} ターン分しかありません。"
                "輸入で埋められないと飢えにつながります。農場と食べ物の工場を確かめ、外貨を稼ぐ手を探します"
            )
        elif "import_share" in warned:
            text = gettext(
                "食べ物の作る量が 1 年前の {made}% に落ちています。輸入に {share}% 頼っているので、"
                "輸入が細ると飢えにつながります。農場と食べ物の工場を確かめます"
            )
        else:
            text = gettext(
                "食べ物の作る量が 1 年前の {made}% に落ちています。輸入で埋められる間に、農場と"
                "食べ物の工場を確かめます"
            )
        out.append(Alert(KIND, text.format(made=f"{made:g}", share=f"{share:g}", fx=f"{fx:g}")))
    elif "fx_turns" in warned:
        text = gettext(
            "食べ物の {share}% を輸入に頼っていますが、外貨の残りは輸入の {fx} ターン分です。"
            "外貨が尽きると食べ物が入らなくなります。輸出を増やすか、国内の食べ物を増やします"
        )
        out.append(Alert(KIND, text.format(share=f"{share:g}", fx=f"{fx:g}")))
    elif "import_share" in warned:
        text = gettext(
            "食べ物の {share}% を輸入に頼っています。輸入が止まると飢えにつながるので、"
            "外貨の残りと国内の食べ物の作る量を見ておきます"
        )
        out.append(Alert(KIND, text.format(share=f"{share:g}")))
    return out

"""手引き「産業のつながり」（/help/chain/）の中身。

施設の作り方（定義データの facilities）から、品目ごとに「何から作り、何の材料になるか」を
組み立てます。量は施設 1 つが全力で 1 ターンに使う・作る量で、画面と同じ単位（display_scale を
掛けた量）です。図は js/help-chain.js が描きます。ここで決めるのは図の列（並べ方）だけで、線は
作り方から引きます。新しい品目を足したら COLUMNS にも足します（tests/server/test_help_chain.py）。
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from hakoniwa_core.defs.kinds import AUTOMATES
from hakoniwa_core.economy import producer_services
from hakoniwa_core.units import from_milli
from server.game import get_game
from server.web import display

# 図の列。左から原料・一次加工・加工・組み立て・完成品。列の中は上からこの順
COLUMNS = [
    [
        "grain",
        "cotton",
        "luxury_crop",
        "fish",
        "wood",
        "stone",
        "iron_ore",
        "iron_scrap",  # 鉄くずと銅くずは都市鉱山から集める原料（FM-88。切の世界の定義には無い）
        "coal",
        "crude_oil",
        "bauxite",
        "copper_ore",
        "copper_scrap",
        "uranium_ore",
    ],
    [
        "food",
        "meat",
        "clothing",
        "building_materials",
        "steel",
        "electricity",
        "fuel",
        "chemicals",
        "aluminium",
        "copper",
    ],
    ["consumer_goods", "machinery", "ammunition"],
    [
        "retail",
        "services",
        "business_services",
        "auto_parts",
        "transport_ship",
        "electronics",
        "weapons",
    ],
    [
        "automobile",
        "military_vehicle",
        "warship",
        "frigate",
        "submarine",
        "missile",
        "interceptor",
        "nuclear_warhead",
    ],
]
SKIP_CATEGORIES = ("monument", "military")  # 記念碑と軍の施設は物を作らない


def _amounts(table) -> list[list[Any]]:
    return [[g, display.exact_amount(q, g)] for g, q in table.items()]


def chain_data() -> dict[str, Any]:
    game = get_game()
    defs, config = game.defs, game.config
    goods = {
        gid: {
            "n": defs.name("goods", gid, display.defs_lang(defs)),
            "tier": g.get("tier", 3),
            "u": defs.name("units", g.get("unit", ""), display.defs_lang(defs))
            if g.get("unit")
            else "",
            "consumer": bool(g.get("consumer")),
            "arms": bool(g.get("arms")),
        }
        for gid, g in defs.goods.items()
    }
    facilities = []
    for fid, f in defs.facilities.items():
        if f.get("category") in SKIP_CATEGORIES:
            continue
        recipes = [
            {
                "id": rid,
                "rn": defs.recipe_name(fid, rid, display.defs_lang(defs))
                if len(f["recipes"]) > 1
                else "",
                "in": _amounts(r.get("inputs", {})),
                "out": _amounts(r.get("outputs", {})),
                "labor": r.get("labor", 1),
                # 電子機器で自動化した作り方（automated とアルミ版の自動化。MI-43・MI-70）の印
                "auto": AUTOMATES in r,
                "grade": r.get("grade", 0),
                "res": bool(r.get("requires_resource")),
                "grow": r.get("grow_turns"),
            }
            for rid, r in f["recipes"].items()
            if r.get("inputs") or r.get("outputs")
        ]
        if not recipes:
            continue
        construction = f.get("construction", {})
        facilities.append(
            {
                "id": fid,
                "n": defs.name("facilities", fid, display.defs_lang(defs)),
                "cat": f.get("category"),
                "ind": defs.name("industries", f["industry"], display.defs_lang(defs))
                if f.get("industry")
                else None,
                "terrain": [
                    defs.name("terrain", t, display.defs_lang(defs)) for t in f.get("terrain", [])
                ],
                "coastal": bool(f.get("coastal")),
                "water": bool(f.get("water")),
                "zone": f.get("zone"),
                "staff": dict(f.get("staff") or {}),
                "turns": construction.get("turns"),
                "mat": _amounts(construction.get("materials", {})),
                # 原料に混ぜられる物（製鉄所の鉄くず。FM-88）: 財と、産出のうちその物から作れる割合
                "mix": [f["charge"]["good"], from_milli(f["charge"]["share"])]
                if f.get("charge")
                else None,
                "r": recipes,
            }
        )
    build = {g for f in facilities for g, _ in f["mat"]}
    for kind in defs.infrastructure.values():
        build |= set(kind.get("materials", {})) | set(kind.get("fallback", {}))
    town = {g for s in defs.settlements.values() for g in s.get("materials", {})}
    trucks = config.get("freight.trucks")
    ships = {config.get("trade.ship_good"), *config.get("trade.ship_fuel")}
    move = {trucks["good"], *trucks["fuel"], *ships}
    arms = sorted(g for g, v in goods.items() if v["arms"] and g != "uranium_ore")

    def used_by(category: str) -> list[str]:
        """分類 category の施設（物を作らない国の施設）が使う財。"""
        return sorted(
            {g for f in facilities if f["cat"] == category for r in f["r"] for g, _ in r["in"]}
        )

    care = used_by("health")  # 病院（PO-76。切り替えが入の世界だけ）
    sinks = [
        (
            "house",
            gettext("家計"),
            gettext("住民が買う物"),
            sorted(g for g, v in goods.items() if v["consumer"]),
        ),
        ("town", gettext("町が育つ"), gettext("町の段階が上がるときの資材"), sorted(town)),
        (
            "build",
            gettext("工事・インフラ"),
            gettext("施設を建てる資材と、道路・鉄道・上下水道・送電線"),
            sorted(build),
        ),
        (
            "move",
            gettext("運送・海運"),
            gettext("トラック（自動車）と輸送船、その燃料"),
            sorted(move),
        ),
        ("school", gettext("学校・大学"), gettext("教材"), used_by("education")),
        *([("hospital", gettext("病院"), gettext("薬と診療"), care)] if care else []),
        # 企業向けサービス（設計書 17。切り替えが入の世界だけ）
        *(
            [
                (
                    "upkeep",
                    gettext("設備の保守"),
                    gettext("設備を持つ施設が、傷みを減らすために頼む"),
                    [producer_services.good_of(config)],
                )
            ]
            if producer_services.enabled(config)
            else []
        ),
        ("army", gettext("国（軍）"), gettext("兵器は国だけが買う"), arms),
    ]
    return {
        "goods": goods,
        "facs": facilities,
        "cols": [[g for g in col if g in goods] for col in COLUMNS],
        "sinks": [{"id": i, "n": n, "note": note, "g": g} for i, n, note, g in sinks],
    }


def _heading(good: str, name: str) -> str:
    return gettext("■ {name}（{good}）").format(name=name, good=good)


def find_heading(word: str) -> str:
    """word が品目の名前（英字か表示の名前）なら、chain_text の中のその品目の見出し。ほかの言葉は
    そのまま返す（copper が先に出る copper_ore の見出しに当たらないように）。"""
    for good, v in chain_data()["goods"].items():
        if word in (good, v["n"]):
            return _heading(good, v["n"])
    return word


def chain_text() -> str:
    """図と表の中身を、品目ごとの文字にした物（AI の道具 guide の which=chain）。図の列の順に、作る
    施設（作り方ごとの材料）・使う施設・最後に使う所を並べる。"""
    data = chain_data()
    goods, facilities, dot = data["goods"], data["facs"], gettext("・")

    def listed(amounts: list[list[Any]]) -> str:
        return dot.join(
            f"{goods[g]['n']} {display.quantity_text(q)} {goods[g]['u']}".rstrip()
            for g, q in amounts
        )

    out = [
        gettext(
            "産業のつながり: 品目ごとの、作る施設・使う施設・最後に使う所。量は施設 1 つが全力で"
            " 1 か月（1 ターン）に使う・作る量で、画面と同じ単位です。"
        )
    ]
    for good in (g for column in data["cols"] for g in column):
        out.append("\n" + _heading(good, goods[good]["n"]))
        users: dict[str, None] = {}
        for f in facilities:
            for r in f["r"]:
                if good in dict(r["in"]):
                    users[f["n"]] = None
                if good not in dict(r["out"]):
                    continue
                name = f["n"]
                if r["rn"]:
                    name = gettext("{name}（{recipe}）").format(name=name, recipe=r["rn"])
                line = (
                    gettext("作る: {name} … {made}（材料: {used}）")
                    if r["in"]
                    else gettext("作る: {name} … {made}（材料なし）")
                )
                out.append(line.format(name=name, made=listed(r["out"]), used=listed(r["in"])))
            if f["mix"] and f["mix"][0] == good:  # 原料に混ぜられる物（製鉄所の鉄くず）
                users[gettext("{name}（原料に混ぜる）").format(name=f["n"])] = None
        if users:
            out.append(gettext("使う: {names}").format(names=dot.join(users)))
        sinks = [s["n"] for s in data["sinks"] if good in s["g"]]
        if sinks:
            out.append(gettext("最後に使う所: {names}").format(names=dot.join(sinks)))
    return "\n".join(out)

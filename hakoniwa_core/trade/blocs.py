"""貿易圏（フェーズ3-1）。

貿易圏は ``world.ext["trade"]["blocs"]`` に、番号の順に辞書で持ちます。

- id・name・created（作ったターン）
- rep: 代表の島。members: 加盟国（番号の順）。applicants: 承認を待つ島。
  leaving: 次のターンに抜ける島
- open: 誰でも入れるか（False は代表の承認が要る）
- currency: 決済通貨（加盟国のどれかの通貨。通貨の番号は島の番号）
- prices: 財ごとの圏の値段（決済通貨）。history: 財ごとの直近 trade.history_turns ターンの値段
- volume・demand・supply: 財ごとの前のターンの約定した量・買い・売り
- no_tariff: 圏内の関税をなくす決まり（フェーズ3-3。true なら圏の市場で買った荷に関税がかからない）
- fixed: 財ごとの圏内の固定価格（フェーズ3-3。決済通貨。値幅 0 で板寄せし、余った側を量に比例して
  分ける）

命令（作る・入る・抜ける・設定・代表を譲る・引き継ぐ）は、命令の段で島の申し送りに積み、貿易の段の
初めに島の番号の順に決めます（requests）。決められなかったわけはその島のログに書きます。決済通貨・
加盟の決まり・代表が変わったときは、加盟国すべてのログに知らせます（決済通貨は商社の売り買いに
すぐ響くため）。

代表を引き継げるのは、代表の島が休止中のとき（印 ext["inactive"]）と、切り替え
trade.bloc_take_over_unowned が入なら代表の島が持ち主のいない島のとき（印 ext["unattended"]。留守を
預かる政府の契約の返事 FX-100 と同じ印で、サーバーが島を読むときに付ける。一人用と測りの世界には
付かない）です（FX-13。2026-12-21、公開世界の掲示板 t/25 #161・#162）。代表も決済通貨も自動では
替えず、加盟国の命令があったときだけ替わります。

圏の市場の値段は、初めは加盟国の島の値段を為替で決済通貨に直して平均したものです。売り買いのどちら
かしかない財は、出ている注文の一番よい指値の方へ値幅の中で動き、どちらもない財は、加盟国の島の値段
の平均に戻します。
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection
from typing import Any

from hakoniwa_core.config import GameConfig
from hakoniwa_core.state import IslandState, LogEntry, WorldState
from hakoniwa_core.trade import KEY, cells, currency_label, distance, next_id, world_state
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade.caretaker import UNATTENDED
from hakoniwa_core.units import BASIS, part

PLANNED_IMPORT_REFERENCES = "planned_import_references"  # 圏の様子に載せる財ごとの輸入価格の目安
# 圏の状態: 財 → 圏の荷の 1 口（lots.parcel）に足りない端を持って、たまるのを待つ売り手の数（MK-53。
# trade.min_shipment が入のときだけ。前のターンの分）
WAITING = "waiting"


def blocs(world: WorldState) -> list[dict[str, Any]]:
    return world_state(world)["blocs"]


def find(world: WorldState, bloc_id: int) -> dict[str, Any] | None:
    for b in blocs(world):
        if b["id"] == bloc_id:
            return b
    return None


def member_of(world: WorldState, island_id: int) -> list[dict[str, Any]]:
    """島が入っている圏（番号の順）。"""
    return [b for b in blocs(world) if island_id in b["members"]]


def currencies_of(world: WorldState, island_id: int) -> set[int]:
    """島が圏の市場で使う決済通貨（自国通貨を除く）。"""
    return {b["currency"] for b in member_of(world, island_id)} - {island_id}


def is_inactive(island: IslandState) -> bool:
    """休止中の島か（サーバーが読み込むときに印を付ける）。"""
    return bool(island.ext.get("inactive"))


# --- 命令の申し送り ----------------------------------------------------------------


def _tell(
    world: WorldState, bloc: dict[str, Any], kind: str, args: dict[str, Any], skip: int = -1
) -> None:
    """加盟国（skip の島を除く）のログに知らせる。"""
    for member in bloc["members"]:
        island = world.islands.get(member)
        if island is not None and member != skip:
            island.log.append(LogEntry(kind, {"bloc": bloc["name"], **args}))


def _new_rep(world: WorldState, bloc: dict[str, Any], rep: int) -> None:
    """代表を rep にして、本人と、ほかの加盟国に知らせる。"""
    bloc["rep"] = rep
    island = world.islands.get(rep)
    if island is None:
        return
    island.log.append(LogEntry("bloc_rep_received", {"bloc": bloc["name"]}))
    _tell(world, bloc, "bloc_rep_changed", {"country": island.name}, skip=rep)


def _name_key(name: str) -> str:
    """貿易圏の名前を照合するときだけ表記をそろえる。"""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def find_by_name(existing: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """既存の圏が重なるときは、標準の計画がこれまで選んでいた最後の完全一致を優先する。"""
    key = _name_key(name)
    match = None
    for bloc in reversed(existing):
        if bloc["name"] == name:
            return bloc
        if match is None and _name_key(bloc["name"]) == key:
            match = bloc
    return match


def create(world: WorldState, island: IslandState, name: str, open_: bool, turn: int) -> None:
    state = world_state(world)
    bloc = {
        "id": next_id(state, "bloc"),
        "name": name,
        "rep": island.id,
        "members": [island.id],
        "applicants": [],
        "leaving": [],
        "open": open_,
        "currency": island.id,
        "created": turn,
        "prices": {},
        "history": {},
        "volume": {},
        "demand": {},
        "supply": {},
    }
    state["blocs"].append(bloc)
    island.log.append(LogEntry("bloc_created", {"bloc": name}))


def join(world: WorldState, island: IslandState, bloc: dict[str, Any]) -> str | None:
    """入る（承認制なら申し込む）。入れなければ、そのわけ。"""
    if island.id in bloc["members"]:
        return "reason_bloc_member"
    if bloc["open"]:
        _add_member(world, bloc, island)
        return None
    if island.id not in bloc["applicants"]:
        bloc["applicants"].append(island.id)
        bloc["applicants"].sort()
    island.log.append(LogEntry("bloc_applied", {"bloc": bloc["name"]}))
    rep = world.islands.get(bloc["rep"])
    if rep is not None:
        rep.log.append(LogEntry("bloc_application", {"bloc": bloc["name"], "country": island.name}))
    return None


def approve(world: WorldState, bloc: dict[str, Any], applicant: int) -> str | None:
    if applicant not in bloc["applicants"]:
        return "reason_bloc_no_application"
    bloc["applicants"].remove(applicant)
    other = world.islands.get(applicant)
    if other is None:
        return "reason_bloc_no_application"
    _add_member(world, bloc, other)
    return None


def admit(world: WorldState, bloc: dict[str, Any], island: IslandState) -> None:
    """承認を待たずに加盟させる（条約の貿易圏の条項。フェーズ4-1 の②）。"""
    _add_member(world, bloc, island)


def _add_member(world: WorldState, bloc: dict[str, Any], island: IslandState) -> None:
    bloc["members"] = sorted({*bloc["members"], island.id})
    fxrates.ensure(world, island, bloc["currency"])
    island.log.append(LogEntry("bloc_joined", {"bloc": bloc["name"]}))


def leave(island: IslandState, bloc: dict[str, Any]) -> str | None:
    """抜ける（次のターンから。運ぶ途中の荷はそのまま届く）。"""
    if island.id not in bloc["members"]:
        return "reason_bloc_not_member"
    if island.id not in bloc["leaving"]:
        bloc["leaving"].append(island.id)
    island.log.append(LogEntry("bloc_leaving", {"bloc": bloc["name"]}))
    return None


def settle_leaves(world: WorldState) -> None:
    """抜けると決めた島を外す（貿易の段の終わり）。代表が抜けたら番号の小さい加盟国が代表に、
    決済通貨の島が抜けたら代表の通貨にする。加盟国がいなくなった圏はなくす。"""
    keep = []
    for bloc in blocs(world):
        gone = set(bloc.get("leaving", []))
        bloc["leaving"] = []
        if gone:
            bloc["members"] = [m for m in bloc["members"] if m not in gone]
            for island_id in sorted(gone):
                island = world.islands.get(island_id)
                if island is not None:
                    island.log.append(LogEntry("bloc_left", {"bloc": bloc["name"]}))
        if not bloc["members"]:
            continue
        if bloc["rep"] not in bloc["members"]:
            _new_rep(world, bloc, bloc["members"][0])
        if bloc["currency"] not in bloc["members"]:
            change_currency(world, bloc, bloc["rep"])
        keep.append(bloc)
    world_state(world)["blocs"] = keep


def change_currency(world: WorldState, bloc: dict[str, Any], currency: int) -> None:
    """決済通貨を変える。圏の値段と、各島が次の計算に使う額を同じレートで直す。"""
    old = bloc["currency"]
    if old == currency:
        return
    holder = world.islands[currency]
    fxrates.ensure(world, holder, old)
    e = fxrates.rate(holder, old)  # 古い通貨 1 単位が新しい通貨でいくらか
    _convert_prices(bloc, e)
    bloc["history"] = {}
    bloc["currency"] = currency
    for member in bloc["members"]:
        fxrates.ensure(world, world.islands[member], currency)
    _convert_observations(world, str(bloc["id"]), currency, e)
    _tell(world, bloc, "bloc_currency_changed", {"currency": currency_label(world, currency)})


def _convert_amount(amount: int, e: int) -> int:
    """圏の値段と同じく正の額は最低 1。運賃のない月の 0 は残す。"""
    return max(1, amount * e // BASIS) if amount else 0


def _convert_prices(record: dict[str, Any], e: int) -> None:
    # 計画経済の輸入の目安は複数の島で同じ辞書を参照する。元の辞書は書き換えない。
    for field in ("prices", "fixed", PLANNED_IMPORT_REFERENCES, "charter"):
        if amounts := record.get(field):
            record[field] = {g: _convert_amount(p, e) for g, p in amounts.items()}


def _convert_observations(world: WorldState, key: str, currency: int, e: int) -> None:
    from hakoniwa_core.trade import traders

    # 圏外から買う島や、今は買っていなくても運賃の記録が残っている島も見る。
    for island in world.islands.values():
        state = island.ext.get(KEY, {})
        for field in ("blocs", traders.FAR):
            view = state.get(field, {}).get(key)
            if view is not None:
                fxrates.ensure(world, island, currency)
                view["currency"] = currency
                _convert_prices(view, e)
        averages = state.get(traders.PRICE_AVERAGE, {})
        if key in averages:
            averages[key] = {g: _convert_amount(p, e) for g, p in averages[key].items()}
        for name, history in state.get(traders.CHARTER, {}).items():
            if name.startswith(f"{key}:"):
                for row in history:
                    row[0] = _convert_amount(row[0], e)


def settings(
    world: WorldState, bloc: dict[str, Any], open_: bool | None, currency: int | None
) -> str | None:
    if currency is not None:
        if currency not in bloc["members"]:
            return "reason_bloc_currency"
        change_currency(world, bloc, currency)
    if open_ is not None and open_ != bloc["open"]:
        bloc["open"] = open_
        _tell(world, bloc, "bloc_opened" if open_ else "bloc_closed", {})
    return None


def no_tariff(bloc: dict[str, Any]) -> bool:
    """圏内の関税をなくす決まりがあるか（フェーズ3-3）。"""
    return bool(bloc.get("no_tariff"))


def fixed_price(bloc: dict[str, Any], good: str) -> int | None:
    """財の圏内の固定価格（決済通貨。決めていなければ None）。"""
    return bloc.get("fixed", {}).get(good)


def set_no_tariff(world: WorldState, bloc: dict[str, Any], value: bool) -> None:
    if bool(bloc.get("no_tariff")) == value:
        return
    if value:
        bloc["no_tariff"] = True
    else:
        bloc.pop("no_tariff", None)
    _tell(world, bloc, "bloc_no_tariff" if value else "bloc_tariff_allowed", {})


def set_fixed(world: WorldState, bloc: dict[str, Any], good: str, price: int) -> None:
    """財の圏内の固定価格を決める（price 0 でやめる）。"""
    fixed = bloc.setdefault("fixed", {})
    if price > 0:
        fixed[good] = int(price)
        args = {
            "good": good,
            "price": int(price),
            "currency": currency_label(world, bloc["currency"]),
        }
        _tell(world, bloc, "bloc_price_fixed", args)
    elif fixed.pop(good, None) is not None:
        _tell(world, bloc, "bloc_price_unfixed", {"good": good})
    if not fixed:
        bloc.pop("fixed", None)


def transfer(world: WorldState, bloc: dict[str, Any], to: int) -> str | None:
    if to not in bloc["members"] or to == bloc["rep"]:
        return "reason_bloc_not_member"
    _new_rep(world, bloc, to)
    return None


def can_take_over(inactive: bool, unattended: bool, config: GameConfig) -> bool:
    """代表の島をほかの加盟国が引き継げるか（FX-13）: 休止中の島か、切り替え
    trade.bloc_take_over_unowned が入なら持ち主のいない島（印 unattended）も。

    画面（server/web/trade.py）も同じ決まりで引き継ぐ命令の欄を出すので、印の有無を受け取る形に
    しておく（画面は島の状態でなく、島の行の休止中の欄と持ち主から見る）。"""
    return inactive or (unattended and bool(config.get("trade.bloc_take_over_unowned")))


def take_over(
    world: WorldState, island: IslandState, bloc: dict[str, Any], config: GameConfig
) -> str | None:
    """代表を引き継ぐ（FX-13）。代表の島が休止中か、切り替えが入で持ち主のいない島のときだけ。
    同じターンにいくつもの加盟国が出したら、島の番号の順に決めるので先の国が引き継ぎ、後の国は
    断られる（代表がもう遊んでいる国になるため）。"""
    rep = world.islands.get(bloc["rep"])
    if island.id not in bloc["members"]:
        return "reason_bloc_not_member"
    if rep is not None and not can_take_over(
        is_inactive(rep), bool(rep.ext.get(UNATTENDED)), config
    ):
        if config.get("trade.bloc_take_over_unowned"):
            return "reason_bloc_rep_active_unowned"
        return "reason_bloc_rep_active"
    _new_rep(world, bloc, island.id)
    return None


# --- 圏の値段と見え方 --------------------------------------------------------------


def home_average(
    world: WorldState, bloc: dict[str, Any], good: str, members: Collection[int] | None = None
) -> int | None:
    """加盟国の島の値段を決済通貨に直した平均（どの加盟国にも値段がなければ None）。

    members を渡すと、その加盟国だけで平均する（買い手のいた加盟国だけ。FX-101。W-349）。"""
    currency = bloc["currency"]
    values = []
    for member in bloc["members"]:
        if members is not None and member not in members:
            continue
        island = world.islands[member]
        price = island.economy.prices.get(good)
        if not price:
            continue
        values.append(price * BASIS // max(1, fxrates.rate(island, currency)))
    return sum(values) // len(values) if values else None


def reference(
    world: WorldState, bloc: dict[str, Any], good: str, members: Collection[int] | None = None
) -> int | None:
    """圏の市場の基準の値段（前の値段。なければ加盟国の値段の平均。members は home_average と
    同じ）。"""
    return bloc["prices"].get(good) or home_average(world, bloc, good, members)


def forget_price(bloc: dict[str, Any], good: str) -> None:
    """圏の値段を消す（加盟国のどこにも買い手がなく、圏の市場にも買いの注文がない財。FX-101）。
    約定した量・買い・売りも消し、値段の記録（history）は残す。"""
    bloc["prices"].pop(good, None)
    for name in ("volume", "demand", "supply", WAITING):
        bloc.get(name, {}).pop(good, None)


def on_sale(bloc: dict[str, Any]) -> set[str]:
    """前のターンの圏の市場に売り手のいた財: 売りに出ていた財と、圏の荷の 1 口（MK-53）に足りない
    端を持って、たまるのを待つ売り手のいた財（WAITING）。"""
    return {good for name in ("supply", WAITING) for good, q in bloc.get(name, {}).items() if q > 0}


def planned_import_reference(
    world: WorldState, bloc: dict[str, Any], good: str, members: Collection[int] | None = None
) -> int | None:
    """計画経済の輸入価格の目安（決済通貨。W-329）: 圏の値段の記録（trade.history_turns、既定 60
    ターン）全部の中央値。記録がなければ加盟国の値段の平均。

    窓の全部の中央値はおよそ半分の期間前の値段なので、計画経済の買いだけで値段を押し上げても目安は
    すぐには付いてこない（直近 24 ターンの中央値と加盟国の平均の大きい方にした下書きでは、上限が
    値幅の上端より高いままで効かず、圏の原油が 1 年で 3 割上がった。加盟国の平均も、輸入する市場の
    島の値段が圏の値段に付いて上がるので目安に使わない）。"""
    history = sorted(bloc.get("history", {}).get(good, []))
    n = len(history)
    if n:
        return (history[(n - 1) // 2] + history[n // 2]) // 2 or None
    return home_average(world, bloc, good, members)


def planned_import_limit(high: int, benchmark: int | None, margin: int) -> int:
    """圏の値幅の上端と、目安に上乗せした額のうち低い方。上乗せは1万分の1単位。"""
    if benchmark is None:
        return high
    return min(high, benchmark + part(benchmark, margin))


def view_of(world: WorldState, bloc: dict[str, Any], island_id: int) -> dict[str, Any]:
    """加盟国に見せる圏の様子（次のターンの市場の段で、商社が読む）。

    cells は、運賃の見込みに使う距離: ほかの加盟国を近い順に並べた前半分の平均（区画）。supply は、
    前のターンの圏の市場に売りに出ていた財（標準の計画が、輸入で手に入る物として見る。フェーズ3-2）。
    short は、前のターンの圏の市場で買いたい量の一部しか買えなかった財（標準の計画が、輸出向けに
    作る物として見る。フェーズ3-2）。near は一番近いほかの加盟国までの区画、traded は前のターンに
    約定した財（商社の荷の持ち方と仕入れ直しの値。FX-63・FX-66）。
    """
    here = world.islands[island_id]
    others = sorted(cells(here, world.islands[m]) for m in bloc["members"] if m != island_id)
    near = others[: max(1, (len(others) + 1) // 2)] if others else [1]
    return {
        "name": bloc["name"],
        "currency": bloc["currency"],
        "members": len(bloc["members"]),
        "rep": bloc["rep"],
        "cells": max(1, round(sum(near) / len(near))),
        # 一番近いほかの加盟国までの区画（商社の荷が届くまでのターン数の見込み。FX-66）
        "near": others[0] if others else 1,
        "prices": dict(bloc["prices"]),
        # 前のターンの圏の市場で約定した財（その値段で仕入れ直しの値を出す。FX-63）
        "traded": sorted(g for g, q in bloc.get("volume", {}).items() if q > 0),
        "supply": sorted(on_sale(bloc)),
        "short": sorted(
            g for g, q in bloc.get("demand", {}).items() if q > bloc.get("volume", {}).get(g, 0)
        ),
        # 圏内の関税をなくす決まりと、固定価格（フェーズ3-3。商社の見込みと画面に使う）
        "no_tariff": no_tariff(bloc),
        "fixed": dict(bloc.get("fixed", {})),
    }


def nearest_distance(world: WorldState, a: int, b: int) -> float:
    return distance(world.islands[a], world.islands[b])

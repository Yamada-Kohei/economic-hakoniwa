"""口座を閉じた施設に残る外貨と、その売り代金の渡し先（FX-116。2026-12-27、W-411）。

独立採算の施設のお金は、施設の名前の口座（預金と、商社などは外貨の持ち高）にあります。施設が
なくなるか国庫直轄に替わるときは、預金を未払い賃金 → 未払いの税 → 借入の順に払い、余りを
持ち主に返して口座を閉じます（modules/construction の close_accounts。差し押さえた施設の
取り壊しは modules/failures の close_foreclosure）。

外貨は、そのときには動かせません。発行した島の帳簿にある非居住者の預金なので、自分の島の帳簿しか
書けない「島ごとの段」からは払えないためです。施設の名前のまま残り、次のターンの貿易の段の為替で
売れます。前はその代金が、もう使う人のいない口座に入ったままでした。

- leave: 口座を閉じるとき、外貨が残っていれば、払いきれなかった請求と持ち主を島の記録に書き残す。
- settle: 貿易の段の終わりに、書き残した施設の口座に入った代金を、残った請求に同じ順で払い、余りを
  持ち主（もういなければ国庫）に渡す。外貨が一度に売りきれなければ、売れるたびに渡す。自国通貨で
  1 単位に満たない端数と、為替の板に firms.sale_turns 回出ても売れない外貨は、国庫が外貨のまま
  引き取る（中央銀行に預けたまま戻っていない分は、預かりの名義を国庫に替える）。
- take_unrecorded: 渡す先の書き残しがない外貨（前の版で閉じた施設の分）は、為替で売る前に、国庫が
  外貨のまま引き取る（持ち主の分からない財産が国庫に入るのと同じ）。
- payee: 前に決めた払い先（船の前注文の返金と、持ち越した価格の補助）に、いま払うときの主体。施設の
  名前の口座がもう使えなければ国庫。
- without_account: その名前の口座を使う施設がない名前。
- owners: 代金を待っている持ち主。施設のなくなった民営の企業は、待つ間は清算しない
  （modules/companies の firms_funds）。

前の版で、口座を使う施設のない名前に入ったまま残っている預金は、動かしません（2026-12-27 の本人の
選び「戻さず、漏れだけ止める」）。利子も付けないので、増えません（modules/banking）。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.economy import companies, export_plan, facility_entity, is_private_site
from hakoniwa_core.economy.households import layer_of
from hakoniwa_core.state import ACCOUNTING_SELF, Facility, IslandState, WorldState
from hakoniwa_core.trade import KEY, island_state, started
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney

# island.ext["trade"]: 外貨を残して口座を閉じた施設 → {"owner": 持ち主, "claims": 残った請求,
# "turns": 閉じてから済んだ貿易の段の数（為替の板に出た回数）}
CLOSED = "closed"
PAID = "firms.closed_accounts_paid"  # island.stats: このターンに settle で渡した額（記録だけ）


def _abroad(island: IslandState, entity: str) -> bool:
    """施設の名前の外貨がまだあるか（計画経済の国営の商社が中央銀行に預けた分を含む。FX-83）。"""
    if not started(island):  # 貿易の始まっていない島の記録に、空の外貨の欄を作らない
        return False
    return bool(fxmoney.holdings(island).get(entity)) or export_plan.has_deposit(island, entity)


def leave(island: IslandState, f: Facility, owner: str, claims: dict[str, Any]) -> None:
    """口座を閉じた施設 f に外貨が残っていれば、その売り代金を渡す先として、払いきれなかった請求
    claims（arrears.pay_claims の形）と持ち主 owner を書き残す。"""
    entity = facility_entity(f.id)
    if _abroad(island, entity):
        record = {"owner": owner, "claims": claims, "turns": 0}
        island_state(island).setdefault(CLOSED, {})[entity] = record


def _recorded(island: IslandState) -> dict[str, Any]:
    return island.ext.get(KEY, {}).get(CLOSED, {})


def has_account(f: Facility) -> bool:
    """施設の名前の口座を使う施設か（独立採算と民営。戦場や暴動で壊れて直している間も使う）。"""
    return f.accounting == ACCOUNTING_SELF or is_private_site(f)


def without_account(island: IslandState, names: Iterable[str]) -> list[str]:
    """主体の名前 names のうち、口座を使う施設がない物（なくなった施設と国庫直轄の施設の名前）。"""
    own = {facility_entity(f.id) for f in island.facilities if has_account(f)}
    return sorted(name for name in set(names) - own if name.startswith("fac:"))


def payee(island: IslandState, name: str) -> str:
    """前に決めた払い先 name に、いま払うときの主体。施設がなくなったか国庫直轄に替わっていれば、
    その名前の口座はもう使えないので国庫。外貨の売り代金を渡す先の書き残しがある施設は、名前のまま
    返す（同じ渡し先に settle が渡す）。"""
    if not name.startswith("fac:") or name in _recorded(island):
        return name
    f = island.facility(int(name.removeprefix("fac:")))
    return name if f is not None and has_account(f) else ledger.GOV


def owners(island: IslandState) -> set[str]:
    """外貨の売り代金を待っている持ち主。"""
    return {record["owner"] for record in _recorded(island).values()}


def owes(island: IslandState, entity: str) -> bool:
    """口座を閉じた施設 entity の外貨の代金を、国庫より先に渡す相手（払いきれなかった請求か、国で
    ない持ち主）がいるか。"""
    record = _recorded(island).get(entity)
    if record is None:
        return False
    claims = record["claims"].values()
    owed = any(sum(v.values()) if isinstance(v, dict) else v for v in claims)
    return owed or record["owner"] != ledger.GOV


def _present(island: IslandState, owner: str) -> bool:
    """持ち主がまだいるか（企業ごと国有化されると企業が、計画経済に移ると資産を持つ層がなくなる）。"""
    if companies.is_firm(owner):
        return companies.record(island, companies.number_of(owner)) is not None
    layer = layer_of(owner)
    return layer is None or layer in island.economy.households


def take_unrecorded(world: WorldState, island: IslandState) -> None:
    """渡す先の書き残しがない外貨を、為替で売る前に国庫が引き取る。売ると、代金がその名前の使えない
    口座に入る。"""
    names = {*fxmoney.holdings(island), *export_plan.depositors(island)}
    for entity in without_account(island, names):
        if entity not in _recorded(island):
            _to_treasury(world, island, entity)
            export_plan.move_claims(island, entity, ledger.GOV)


def settle(world: WorldState, island: IslandState, config: GameConfig) -> None:
    """書き残した施設の口座に入った代金を、残った請求と持ち主（いなければ国庫）に渡す。口座を閉じた
    ときに預金は全部払い終えているので、口座にあるのはその後に入った代金だけ。"""
    # failures はこのファイルを読むので、ここで読む
    from hakoniwa_core.modules.failures import distribute

    left = _recorded(island)
    unusable = without_account(island, left)
    for entity in unusable:
        record = left[entity]
        record["turns"] += 1
        money = ledger.money(island, entity)
        if money > 0:
            island.stats[PAID] = island.stats.get(PAID, 0) + money
            if not _present(island, record["owner"]):
                record["owner"] = ledger.GOV
            distribute(island, entity, money, record, "foreclosure_recovery")
        late = record["turns"] >= config.get("firms.sale_turns")
        if late or not _sellable(island, entity):
            _to_treasury(world, island, entity)
        if late:
            export_plan.move_claims(island, entity, ledger.GOV)
    for entity in list(left):
        # 独立採算に戻った施設は、代金を自分の口座で使う
        if entity not in unusable or not _abroad(island, entity):
            del left[entity]
    if not left:
        island.ext.get(KEY, {}).pop(CLOSED, None)


def _sellable(island: IslandState, entity: str) -> bool:
    """施設の名前の外貨に、売れる物があるか（自国通貨で 1 単位に満たない端数は約定しない）。"""
    held = fxmoney.holdings(island).get(entity, {}).items()
    return any(fxrates.to_own(island, int(key), amount) > 0 for key, (amount, _) in held)


def _to_treasury(world: WorldState, island: IslandState, entity: str) -> None:
    """施設の名前の外貨を、外貨のまま国庫に移す。"""
    here = island.id
    for key, (amount, value) in sorted(fxmoney.holdings(island).get(entity, {}).items()):
        fxmoney.transfer(
            world,
            int(key),
            (here, entity),
            (here, ledger.GOV),
            amount,
            "foreclosure_recovery",
            value,
        )

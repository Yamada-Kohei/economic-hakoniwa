"""島に貿易の仕組みを置く（フェーズ3-1。建国の後と、前のフェーズの島の移し替えの1度だけ）。

移し替えの段（modules/upgrade）が、お金の経済のある島にまだ置いていなければ呼びます。

- 海運業（マスを持たない。島に1つ）。持ち主は経済体制の既定（混合経済は基幹産業として国営）。
  輸送船 trade.start_ships 隻と、燃料 trade.start_fuel（石炭）を持たせる。
- 港: 首都に一番近い、海か浅瀬に接する空いた平地に、工事の済んだ港を1つ置く（国営。会計は体制の
  既定）。置けるマスがなければ置かずにログに書く。
- 商社: 首都の近くの空いたオフィス街のマスに1つ（空いたオフィス街がなければ、首都の近くの空いた平地
  をオフィス街にして）。持ち主は経済体制の既定（市場経済と混合経済は民営、計画経済は国営）。
- 海外の商人は、このターンから foreign_merchant.turns ターン来る。

商社と海運業は、外貨と船の費用を施設ごとに分けるため、どの経済体制でも独立採算にします。持ち主が
運転資金を出資します（商社は平均賃金の trade.trader_capital 倍、海運業は船員の賃金と燃料の
firms.operating_turns ターン分。国が出すときは、1つにつき国庫の使えるお金の GOV_SHARE まで）。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock, stops
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    CONSTRUCTION,
    OWNERS,
    Payer,
    banks,
    default_accounting,
    facility_entity,
    funds,
    household,
    is_stopped,
    owner_entity,
)
from hakoniwa_core.economy.start import init_facility, invest
from hakoniwa_core.geo import within
from hakoniwa_core.naming import assign_serial
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    OWNER_PRIVATE,
    OWNER_STATE,
    ZONE_NONE,
    ZONE_OFFICE,
    Facility,
    IslandState,
    LogEntry,
)
from hakoniwa_core.trade import (
    is_trader,
    island_state,
    lighters,
    port_of,
    shipping_of,
    ships,
    started,
    traders_of,
)
from hakoniwa_core.units import money_of, part, round_money, to_basis, to_milli

GOV_SHARE = 0.1  # 国が貿易の施設1つに出す運転資金は、国庫の使えるお金のこの割合まで
# 海運業の位置。マスを持たない施設は負の位置に置く。運送業が (-1, -1) を使い、サーバーは島の中で
# 位置が重ならないように保存するので、別の位置にする
SHIPPING_POS = (-2, -2)
# 建て増しの融資の元金を返し始めるターンの印（工事が済んだときに決める。_merge_expansion）
AFTER_WORKS = 10**9


def prepare(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> None:
    """港・海運業・輸送船・商社を置き、海外の商人を来させる。もう置いてあれば何もしない。"""
    state = island_state(island)
    if "since" in state:
        return
    settings = config.get("trade")
    if shipping_of(island, config) is None:
        place_shipping(island, defs, config, turn)
    if port_of(island, config) is None:
        place_port(island, defs, config)
    if not traders_of(island, config):
        open_trader(island, defs, config, _office_spot(island, defs, config), None)
    state["since"] = turn
    state["merchant_from"] = turn
    state.setdefault("rates", {})
    island.log.append(
        LogEntry(
            "trade_started",
            {
                "ships": settings["start_ships"],
                "turns": config.get("foreign_merchant.turns"),
            },
        )
    )


def _owner(defs: Defs, island: IslandState, kind: str) -> str:
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    state = regime.get("owner", OWNER_STATE) == OWNER_STATE or kind in regime.get("state_owned", ())
    if not state and OWNERS not in island.economy.households:
        state = True
    return OWNER_STATE if state else OWNER_PRIVATE


def _fund(island: IslandState, defs: Defs, config: GameConfig, f: Facility, amount: int) -> int:
    """持ち主が施設に運転資金を出資する（持ち主の使えるお金まで。国は国庫の使えるお金の
    GOV_SHARE まで。資本家階級は暮らしの分を残した預金まで。FM-58）。出資した額を返す。"""
    from hakoniwa_core.economy.households import owners_spare

    owner = owner_entity(f)
    payer = Payer(owner) if owner != ledger.GOV else Payer(ledger.GOV, "trade")
    have = funds.available(island, payer)
    if owner == household(OWNERS):
        have = owners_spare(island, defs, config)
    if owner == ledger.GOV:
        have = round_money(have * GOV_SHARE)
    amount = min(amount, have)
    if amount > 0:
        invest(island, owner, facility_entity(f.id), amount)
    return max(0, amount)


def _new(island: IslandState, kind: str, pos: tuple[int, int], owner: str, accounting: str):
    f = Facility(
        id=island.next_facility_id(),
        kind=kind,
        x=pos[0],
        y=pos[1],
        owner=owner,
        accounting=accounting,
        built=True,
        # マスのある施設（港・商社）は、初めて動いたときに「稼働を開始しました」と出す
        status=stops.STARTING if pos[0] >= 0 and pos[1] >= 0 else stops.NONE,
    )
    assign_serial(island, f)
    island.facilities.append(f)
    return f


def place_shipping(island: IslandState, defs: Defs, config: GameConfig, turn: int) -> Facility:
    settings = config.get("trade")
    kind = settings["shipping_facility"]
    f = _new(island, kind, SHIPPING_POS, _owner(defs, island, kind), ACCOUNTING_SELF)
    prices = island.economy.prices
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    init_facility(island, defs, config, f, dict(prices), wage)
    good = settings["ship_good"]
    count = to_milli(settings["start_ships"])
    # 建国の船団は、使い始めた年の違う船にする（実際の国の船団と同じ。みな同じターンに使い始めた
    # 船にすると、世界じゅうの船が同じターンに寿命で消えた）。n 隻の年を、寿命の
    # trade.start_ship_spread の割合の中で n 等分ずつずらし（寿命いっぱいにずらすと、早く寿命の来る
    # 船が多くて船が早く減った）、ずらしの初めは島ごとに変える（島の番号 × 黄金比の端数。乱数は
    # 使わない）。帳簿は、その年数だけ前に今の値段で買って、減価償却してきたのと同じにする
    span = settings["ship_life"] * settings["start_ship_spread"]
    n = max(1, round(settings["start_ships"]))
    phase = island.id * 0.6180339887 % 1.0
    value = money_of(prices.get(good, 0), count)
    years = config.get("firms.depreciation_turns")
    done = 0
    for k in range(n):
        age = int((k + phase) * span / n)
        ships.add_ships(f, count // n + (count % n if k == n - 1 else 0), turn - age)
        done += value // n * min(age, years) // years
    f.economy["capital"] = value
    f.economy["depreciated"] = done
    for g, qty in sorted(settings["start_fuel"].items()):
        stock.add(f.stock, g, to_milli(qty), turn, defs.goods)
    per_turn = ships.crew_wanted(config, f) * wage
    per_turn += min(  # 燃料はどれか1つで動くので、安い方の費用で見る
        (
            money_of(prices.get(g, 0), q) * settings["fuel_turns"]
            for g, q in ships.fuel_per_turn(config, ships.capacity(config, f)).items()
        ),
        default=0,
    )
    _fund(island, defs, config, f, per_turn * config.get("firms.operating_turns"))
    return f


def place_port(island: IslandState, defs: Defs, config: GameConfig) -> Facility | None:
    kind = config.get("trade.port_facility")
    center = island.capital or (island.size // 2, island.size // 2)
    for pos in within(island, center, island.size):
        if fac.placement_problem(defs, island, kind, *pos) is None:
            accounting = default_accounting(defs, island, kind, OWNER_STATE)
            f = _new(island, kind, pos, OWNER_STATE, accounting)
            wage = island.economy.average_wage or config.get("labor.initial_wage")
            init_facility(island, defs, config, f, dict(island.economy.prices), wage)
            if accounting == ACCOUNTING_SELF:
                _fund(island, defs, config, f, wage * defs.facilities[kind]["workers"] // 2)
            island.log.append(LogEntry("port_placed", {"x": pos[0], "y": pos[1]}))
            return f
    island.log.append(LogEntry("port_not_placed", {}))
    return None


def _office_spot(island: IslandState, defs: Defs, config: GameConfig) -> tuple[int, int] | None:
    """商社を置くマス: 首都の近くの空いたオフィス街。なければ首都の近くの空いた平地をオフィス街に
    する。どちらもなければ None。"""
    kind = config.get("trade.trader_facility")
    center = island.capital or (island.size // 2, island.size // 2)
    occupied = island.facilities_by_tile()
    spots = within(island, center, island.size)
    for pos in spots:
        if island.tile(*pos).zone == ZONE_OFFICE and pos not in occupied:
            if fac.placement_problem(defs, island, kind, *pos) is None:
                return pos
    terrains = defs.facilities[kind]["terrain"]
    for pos in spots:
        tile = island.tile(*pos)
        if tile.terrain in terrains and tile.zone == ZONE_NONE and pos not in occupied:
            tile.zone = ZONE_OFFICE
            return pos
    return None


def open_trader(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    pos: tuple[int, int] | None,
    owner: str | None,
) -> Facility | None:
    """商社を開く（持ち主が運転資金を出資する）。置くマスがなければ None。"""
    if pos is None:
        island.log.append(LogEntry("trader_not_placed", {}))
        return None
    kind = config.get("trade.trader_facility")
    owner = owner or _owner(defs, island, kind)
    f = _new(island, kind, pos, owner, ACCOUNTING_SELF)
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    init_facility(island, defs, config, f, dict(island.economy.prices), wage)
    _fund(island, defs, config, f, wage * config.get("trade.trader_capital"))
    return f


def owners_can_fund(island: IslandState, defs: Defs, config: GameConfig) -> bool:
    """民営の商社を開く出資が、資産を持つ層の暮らしの分を残した預金でまかなえるか（FM-58）。"""
    from hakoniwa_core.economy.households import owners_spare

    if OWNERS not in island.economy.households:
        return False
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    need = wage * config.get("trade.trader_capital")
    return owners_spare(island, defs, config) >= need


def _state_can_hire(island: IslandState, config: GameConfig) -> bool:
    """国が商社に出せるお金（国庫の使えるお金の GOV_SHARE）が、1 人分の賃金に届くか（FX-124）。"""
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    have = funds.available(island, Payer(ledger.GOV, "trade"))
    return round_money(have * GOV_SHARE) >= wage


def entry(
    island: IslandState, defs: Defs, config: GameConfig, planned: bool, turn: int
) -> Facility | None:
    """商社の開業（参入と撤退の段）。

    - 島に商社が1つもなくなったら（倒産など）、trade.entry_turns ターン後に、経済体制の既定の
      持ち主で1つ開く（民営で資産を持つ層が出資できなければ待つ）。
    - trade.trader_keeps_capital が入なら、お金も荷も尽きて人を雇えない商社
      （traders.out_of_money）も動いていない商社に数え、同じだけ待ってから、新しく開く代わりに
      持ち主が元手を出し直す（FX-124）。
    - 民営の商社: 島の商社の扱った重さが、直近 trade.entry_turns ターンの平均で上限の
      trade.entry_threshold を超えるか、取り逃した輸入の儲けが参入の線を超え（FX-62。
      _missed_pays）、商社の数が上限に届いておらず、空いたオフィス街のマスがあり、資産を持つ層が出資できれば、
      もう1つ開く。計画経済の島では開かない。
    """
    from hakoniwa_core.trade import traders  # traders.py がこのモジュールを読まないように

    if not started(island) or (port_of(island, config) is None and not lighters(island, config)):
        return None
    kind = config.get("trade.trader_facility")
    current = [f for f in island.facilities if f.kind == kind]
    # 倒産して差し押さえ中の商社は動いていないので、いないものとして開き直す（差し押さえ中のまま
    # 次の商社が開かず、島の貿易が止まったまま戻らなかった。W-140）。管財人が運ぶ途中の荷を待って
    # 畳む商社（FM-83）も仕入れないので、いないものとして数える（開き直しを待つ間に遅らせない）
    working = [
        f for f in current if f.built and not is_stopped(f) and not traders.awaiting_cargo(f)
    ]
    broke: list[Facility] = []
    if config.get("trade.trader_keeps_capital"):  # お金も荷も尽きた商社（FX-124）
        # 暴動・災害・占領で止められている商社は、動き出すのを待つ
        broke = [
            f for f in working if not fac.is_halted(f, turn) and traders.out_of_money(island, f)
        ]
    idle = {f.id for f in broke}
    if len(broke) == len(working) and all(f.built for f in current):
        return _reopen(island, defs, config, turn, broke)
    island_state(island).pop("trader_gone", None)
    limit = fac.island_limit(defs, island, kind)
    if planned or (limit is not None and len(current) >= limit):
        return None
    if any(not f.built for f in current):
        return None
    # 畳むのを待つ商社（FM-83）と、お金の尽きた商社（FX-124）は、扱った重さの平均に入れない
    active = [
        f for f in traders_of(island, config) if not traders.awaiting_cargo(f) and f.id not in idle
    ]
    busy = [traders.volume_share(config, f) for f in active]
    full = [len(traders.state_of(f).get("volume", [])) for f in active]
    if not busy or min(full) < config.get("trade.entry_turns"):
        return None
    if sum(busy) / len(busy) <= config.get("trade.entry_threshold") and not _missed_pays(
        island, defs, config
    ):
        return None
    if not owners_can_fund(island, defs, config):
        return None
    spot = _free_office(island, defs, kind)
    if spot is None:
        return None
    f = open_trader(island, defs, config, spot, OWNER_PRIVATE)
    if f is not None:
        island.log.append(LogEntry("trader_opened", {"x": spot[0], "y": spot[1]}))
    return f


def expand(
    island: IslandState,
    ctx: Any,
    planned: bool,
    borrow: Callable[..., list | None],
    supplied: Callable[[Facility], bool],
) -> Facility | None:
    """商社の建て増し（W-308。参入と撤退の段）。島で 1 ターンに 1 社まで。

    扱える重さで取り逃した引き合う輸入（trade/__init__.py の _keep_missed の missed_cap。
    お金で買えなかった分は入れない。建て増しても解けないため。建て増し 1 つで扱える分までで、
    増える人手の賃金を引いた物。traders.one_more_size）が、直近 trade.entry_turns
    ターンの半分以上のターンにあり、その儲けを年に直して、建て増しの費用（工事の資材と人手の
    1.1 倍）と取り逃した仕入れの自己資金の和で割った利回りが、民営工場の参入と同じ線（借りる
    金利 + firms.entry_margin）を超え、規模が trade.trader_max_size に届いていなければ、
    建て増しの工事を始める。始めたら、取り逃した分は数え直す。計画経済の島では建て増さない
    （第 1 版）。工事の資材が島で手に入らない間（supplied が偽）は始めない（工場の建て増しと同じ）。

    空いたオフィス街があれば、参入（entry）が先に 2 社目を開く。開いて trade.entry_turns ターンに
    ならない商社がある島では、その商社が荷を分けて運ぶのを見てから建て増す。

    民営の商社は、工場の建て増しと同じく、持ち主（資産を持つ層）の出資と建設資金の融資で工事の
    代金を賄う（2 版、2026-12-23。1 版は持ち主が全額を出す形で、工事費が持ち主の余りの何倍もあって
    建て増しが起きなかった）。borrow(施設, 要る額, 1 ターンの利益) は融資の組み立て
    [(銀行, 額, 金利)] で、審査に通らなければ None（firms の段の _trader_loans）。利益は、取り逃した
    儲けと、商社の直近 trade.entry_turns ターンの営業利益の平均（traders.margin_average）の和。
    持ち主が暮らしの分を残した預金で出資の分を出せなければ見送る。国営の商社は、国の建設の予算が
    足りなければ見送る。"""
    from hakoniwa_core.economy.households import owners_spare
    from hakoniwa_core.economy.prices import construction_cost
    from hakoniwa_core.modules.construction import start_expansion
    from hakoniwa_core.trade import traders  # traders.py がこのモジュールを読まないように

    config, defs = ctx.config, ctx.defs
    if planned or not config.get("trade.trader_expand") or not started(island):
        return None
    kind = config.get("trade.trader_facility")
    limit = config.get("trade.trader_max_size")
    turns = config.get("trade.entry_turns")
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    cost = round_money(construction_cost(defs, kind, island.economy.prices, wage))
    amount = cost + cost // 10  # 資材の値上がりに備えて 1 割多め（民営工場の工事と同じ）
    own_share = 1 - config.get("loans.trade_ratio")
    line = banks.entry_rate(island, defs, config)
    current = [f for f in traders_of(island, config) if not traders.awaiting_cargo(f)]
    if any(len(traders.state_of(f).get("volume", [])) < turns for f in current):
        return None
    for f in current:
        if "closing" in f.economy or "foreclosed" in f.economy:
            continue
        if fac.size_of(f) + fac.pending_expansions(island, f) >= limit:
            continue
        history = traders.missed_capacity(f)
        if len(history) < turns or sum(1 for p, _ in history if p > 0) * 2 < turns:
            continue
        profit = sum(p for p, _ in history) // len(history)
        missed_cost = sum(c for _, c in history) // len(history)
        capital = amount + round_money(missed_cost * own_share)
        if profit * TURNS_PER_YEAR / max(1, capital) <= line or not supplied(f):
            continue
        if f.owner != OWNER_PRIVATE:
            if funds.available(island, Payer(ledger.GOV, CONSTRUCTION)) < amount:
                continue
            traders.state_of(f)["missed_cap"] = []
            return start_expansion(island, ctx, f)
        margin = traders.margin_average(config, f)
        loans = borrow(f, amount, profit + margin) if margin is not None else None
        if loans is None:
            continue
        equity = amount - sum(piece for _, piece, _ in loans)
        owner = owner_entity(f)
        if owner == household(OWNERS):
            have = owners_spare(island, defs, config)
        else:
            have = funds.available(island, Payer(owner))
        if have < equity:
            continue
        # 民営の工事は、持ち主の出資と融資のお金で払う（民営工場の建て増しと同じ）
        traders.state_of(f)["missed_cap"] = []
        site = start_expansion(island, ctx, f)
        site.ext["private_entry"] = True
        entity = facility_entity(site.id)
        invest(island, owner, entity, equity)
        term = config.get("loans.construction_turns")
        for bank, piece, rate in loans:
            banks.lend(
                island, bank, entity, piece, banks.CONSTRUCTION, term, ctx.turn, rate, AFTER_WORKS
            )
        return site
    return None


def recount_missed(island: IslandState, config: GameConfig, site: Facility) -> None:
    """進まない建て増しの工事 site をやめるとき、元の商社の、扱える重さで取り逃した分を数え直す
    （W-308。工事の間にたまった記録で、やめたターンに同じ工事をまた始めないように）。"""
    from hakoniwa_core.trade import traders  # traders.py がこのモジュールを読まないように

    f = island.facility(fac.expansion_of(site) or -1)
    if f is not None and is_trader(config, f):
        traders.state_of(f)["missed_cap"] = []


def cover_sites(island: IslandState, ctx: Any) -> int:
    """民営の商社の建て増しの工事（W-308）が次のターンに払う分に足りないお金を、元の商社の余りから
    移す（4 版）。移した額の合計を返す。

    工事のお金は、着工のときの見積もりの 1.1 倍を別の口座に持つだけなので、資材を待つ間の利子と、
    その間の賃金と資材の値上がりで先に尽きることがあった。利子の払いが loans.arrears_limit ターン
    遅れると、元の商社がお金を持っていても、工事だけが倒産して差し押さえられた。現実の会社は、
    建て増しの払いを自分の口座から続ける。

    次のターンの払いは、融資の返済と、手元の資材で進める分の作業員の賃金と、その次に進める分の
    資材の代金（_next_month）。商社が残すのは、企業の施設どうしの融通（companies._pool）と同じく、
    次の支払いの firms.pool_floor_turns ターン分と返済の見込み。賃金・税・返済が遅れている商社と、
    閉鎖中・差し押さえ中の商社は出さない。工事が済めば、残りのお金は商社へ戻る（_merge_expansion）。
    """
    from hakoniwa_core.economy import arrears
    from hakoniwa_core.economy.start import next_payments

    config, defs = ctx.config, ctx.defs
    if not config.get("trade.trader_expand"):
        return 0
    kind = config.get("trade.trader_facility")
    moved = 0
    for site in island.facilities:
        if site.kind != kind or site.built or site.owner != OWNER_PRIVATE:
            continue
        f = island.facility(fac.expansion_of(site) or -1)
        if f is None or not f.built or f.owner != site.owner or "foreclosed" in site.economy:
            continue
        if "closing" in f.economy or "foreclosed" in f.economy:
            continue
        entity, name = facility_entity(site.id), facility_entity(f.id)
        short = _next_month(island, ctx, site) - funds.available(island, Payer(entity))
        if short <= 0:
            continue
        if arrears.total(island, name) or arrears.total(island, name, arrears.TAX_ARREARS):
            continue
        if any(x.arrears > 0 for x in banks.loans_by_borrower(island, name)):
            continue
        keep = next_payments(island, defs, config, f) * config.get("firms.pool_floor_turns")
        keep += banks.debt_service(island, name, ctx.turn)
        give = min(short, funds.available(island, Payer(name)) - keep)
        if give > 0:
            ledger.pay(island, name, entity, give, "firm_support")
            moved += give
    return moved


def _next_month(island: IslandState, ctx: Any, site: Facility) -> int:
    """工事 site が次のターンに払う見込み: 融資の返済 ＋ 手元の資材で進める分の作業員の賃金（工事は
    島の平均賃金で雇う）＋ その次に進める分に足りない資材の代金（市場の指値と運賃で）。"""
    from hakoniwa_core.economy import freight
    from hakoniwa_core.economy.prices import material_limit

    config, defs = ctx.config, ctx.defs
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    total = banks.debt_service(island, facility_entity(site.id), ctx.turn)
    total += fac.labor_demand(defs, site, ctx.turn + 1) * wage
    ready = fac.material_ratio(defs, site)
    after = min(site.progress + ready, fac.total_progress(defs, site))
    now, later = fac.step_materials(defs, site), fac.step_materials(defs, site, after)
    width = to_basis(config.get("market.band"))
    rate = freight.facility_rates(island, defs, config).get(site.id, 0)
    for good, qty in later.items():
        left = stock.total(site.stock, good) - fac.scale(now.get(good, 0), ready)
        if qty > left:
            amount = money_of(material_limit(island, config, good, width), qty - max(0, left))
            total += amount + part(amount, freight.on(rate, good))
    return total


def _missed_pays(island: IslandState, defs: Defs, config: GameConfig) -> bool:
    """取り逃した儲けでの参入（FX-62）: 島の商社が自分の担保・出資の枠か扱える重さで買えなかった
    引き合う輸入の儲けの直近 trade.entry_turns ターンの平均を年に直し、商社を開く出資
    （trade.trader_capital × 平均賃金）と取り逃した仕入れの自己資金（1 − loans.trade_ratio）の和で
    割った利回りが、民営工場の参入と同じ線（借りる金利 + firms.entry_margin）を超えるか。"""
    from hakoniwa_core.trade import traders  # traders.py がこのモジュールを読まないように

    profit = cost = 0
    for f in traders_of(island, config):
        p, c = traders.missed_average(f)
        profit += p
        cost += c
    if profit <= 0:
        return False
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    own_share = 1 - config.get("loans.trade_ratio")
    capital = wage * config.get("trade.trader_capital") + cost * own_share
    return profit * TURNS_PER_YEAR / max(1, capital) > banks.entry_rate(island, defs, config)


def _refund(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> bool:
    """お金の尽きた商社 f に、持ち主が、開業のときと同じ元手を出し直す（FX-124。出し直せたか）。"""
    from hakoniwa_core.trade import traders  # traders.py がこのモジュールを読まないように

    if f.owner == OWNER_PRIVATE and not owners_can_fund(island, defs, config):
        return False
    if f.owner != OWNER_PRIVATE and not _state_can_hire(island, config):
        return False
    wage = island.economy.average_wage or config.get("labor.initial_wage")
    _fund(island, defs, config, f, wage * config.get("trade.trader_capital"))
    if traders.out_of_money(island, f):  # 出したお金が 1 人分の賃金に届かなかった
        return False
    island.log.append(LogEntry("trader_refunded", {"x": f.x, "y": f.y}))
    return True


def _reopen(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    turn: int,
    broke: Sequence[Facility] = (),
) -> Facility | None:
    """商社がなくなった島に、trade.entry_turns ターン後に既定の持ち主で商社を開く。お金の尽きた商社
    broke があれば、新しく開かずに、持ち主が元手を出し直す（FX-124）。"""
    state = island_state(island)
    gone = state.setdefault("trader_gone", turn)
    if turn - gone < config.get("trade.entry_turns"):
        return None
    if any(_refund(island, defs, config, f) for f in sorted(broke, key=lambda f: f.id)):
        state.pop("trader_gone", None)
        return None
    kind = config.get("trade.trader_facility")
    owner = _owner(defs, island, kind)
    if owner == OWNER_PRIVATE and not owners_can_fund(island, defs, config):
        # 民間に商社を開く資金がないまま、さらに entry_turns ターンたったら、国が国営の貿易会社
        # として開く（資金のない民間に代わる、現実の国営貿易会社。W-140。民間の資金が戻れば、
        # 民間の商社が増える参入は entry の続きの条件で開く）
        if turn - gone < 2 * config.get("trade.entry_turns"):
            return None
        owner = OWNER_STATE
    if (
        owner == OWNER_STATE
        and config.get("trade.trader_keeps_capital")
        and not _state_can_hire(island, config)
    ):
        # 国庫が空の間に開くと、すぐに止まる商社が trade.entry_turns ターンごとに増えるので、国庫が
        # 1 人分の賃金を出せるまで待つ（FX-124）
        return None
    spot = _office_spot(island, defs, config)
    if spot is None:
        return None
    f = open_trader(island, defs, config, spot, owner)
    if f is not None:
        state.pop("trader_gone", None)
        key = "trader_opened" if owner == OWNER_PRIVATE else "trader_opened_state"
        island.log.append(LogEntry(key, {"x": spot[0], "y": spot[1]}))
    return f


def _free_office(island: IslandState, defs: Defs, kind: str) -> tuple[int, int] | None:
    occupied = island.facilities_by_tile()
    for tile in island.tiles:
        if tile.zone == ZONE_OFFICE and (tile.x, tile.y) not in occupied:
            if fac.placement_problem(defs, island, kind, tile.x, tile.y) is None:
                return (tile.x, tile.y)
    return None

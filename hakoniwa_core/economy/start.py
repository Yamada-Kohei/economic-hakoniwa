"""お金と経済の始まり。建国と、フェーズ1の世界の移し替えの両方がここを使います。

1. 初めの値段をレシピから解き（economy/prices.py）、政策を game.yaml の既定にする。
2. 家計の層を作り、首都の近くにオフィス街を指定して銀行を置き（混合経済は国営と民間の2つ）、
   運送業（マスを持たない）を置く。生産の基盤（インフラ・教育・技術者）の初めの値を置く
   （economy/groundwork.py）。
3. 施設ごとに賃金・希望価格・操業目標・設備の額（建設費）を決める。
4. お金を仕訳の列として作る（最初のターンから帳簿の確かめが通るように）:
   1. 政府が建国の国債を出し、中央銀行が引き受ける（国庫が増える）。
   2. 政府が家計の各層に建国の給付を払う（家計の預金と銀行の準備預金が増える）。
   3. 独立採算の施設と銀行に、持ち主が出資する（民間は資産を持つ層の預金から、国営は国庫から）。
   4. 銀行が中央銀行から国債を買う（準備預金と引き換え）。
"""

from __future__ import annotations

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stops
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    GENERAL,
    OWNERS,
    Payer,
    arrears,
    books,
    default_accounting,
    facility_entity,
    family,
    funds,
    groundwork,
    household,
    is_bank,
    is_contractor,
    is_self_supporting,
    is_transport,
    owner_entity,
    power_fuel,
    producer_services,
    services,
)
from hakoniwa_core.economy import freight as freight_rates
from hakoniwa_core.economy.banks import FINANCE_VERSION
from hakoniwa_core.economy.debt import traded, underwrite
from hakoniwa_core.economy.households import init_layers, propensity, wealth_propensity
from hakoniwa_core.economy.prices import construction_cost, initial_prices
from hakoniwa_core.economy.stats import BASE_CPI
from hakoniwa_core.geo import within
from hakoniwa_core.naming import assign_serial
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    OWNER_STATE,
    ZONE_NONE,
    ZONE_OFFICE,
    Facility,
    IslandState,
    LogEntry,
    Policy,
)
from hakoniwa_core.units import BASIS, money_of, part, round_money, to_basis


def default_policy(defs: Defs, config: GameConfig, population: int) -> Policy:
    """建国のときの政策。年の予算は fiscal.budget（住民1人あたり）× 人口。"""
    fiscal = config.get("fiscal")
    terms = config.get("bonds.auto_terms")
    return Policy(
        income_tax=to_basis(fiscal["income_tax"]),
        corporate_tax=to_basis(fiscal["corporate_tax"]),
        consumption_tax=to_basis(fiscal["consumption_tax"]),
        budget={k: round_money(v * population) for k, v in fiscal["budget"].items()},
        minimum_wage=int(fiscal["minimum_wage"]),
        unemployment_benefit=to_basis(fiscal["unemployment_benefit"]),
        child_allowance=to_basis(fiscal["child_allowance"]) if family.enabled(config) else 0,
        price_cap={},
        policy_rate=to_basis(config.get("central_bank.policy_rate")),
        deposit_rate=to_basis(config.get("banking.deposit_rate")),
        bond_terms={name: to_basis(share) for name, share in terms.items()},
    )


def start_economy(
    island: IslandState, defs: Defs, config: GameConfig, turn: int, migrated: bool = False
) -> None:
    """島のお金の経済を始める。すでに始まっていれば何もしない。"""
    if island.has_economy:
        return
    prices = initial_prices(defs, config, island.resources)
    wage = config.get("labor.initial_wage")
    economy = island.economy
    economy.started = turn
    economy.prices = dict(prices)
    economy.price_history = {g: [p] for g, p in sorted(prices.items())}
    economy.cpi_history = [BASE_CPI]
    economy.average_wage = wage
    economy.wage_history = [wage]
    economy.freight = {"surcharge": BASIS, "revenue": 0}
    economy.housing = {"want": {}, "stock": {}}
    economy.happiness_blend = config.get("population.blend_turns") if migrated else 0
    population = sum(t.population for t in island.tiles)
    island.policy = default_policy(defs, config, population)
    if (
        island.regime.get("economy") == "planned"
    ):  # 家計は住宅の資材を買わないので、国が住宅費を持つ
        for item, per_person in config.get("fiscal.budget_planned").items():
            island.policy.budget[item] = round_money(per_person * population)
    init_layers(island, defs, config)
    placed = _place_banks(island, defs, config)
    _place_transport(island, defs, config)
    for f in island.facilities:
        if defs.facilities[f.kind].get("public_service"):
            f.accounting = ACCOUNTING_TREASURY  # フェーズ1の島の中央省庁など
        init_facility(island, defs, config, f, prices, wage)
    economy.banks = [b.id for b in placed]
    groundwork.prepare(island, defs, config, turn)
    economy.finance["version"] = FINANCE_VERSION
    _open_money(island, defs, config, placed, prices, wage, turn)
    island.log.append(LogEntry("economy_started", {}))


def init_facility(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    f: Facility,
    prices: dict[str, int],
    wage: int,
) -> None:
    """施設の経済の状態（賃金・希望価格・操業目標・設備の額）を決める。"""
    if fac.is_housing(config, f):
        return
    recipe = fac.recipe_of(defs, f)
    cost = round_money(construction_cost(defs, f.kind, prices, wage)) * fac.size_of(f)
    firm = f.economy.get("firm")  # 属する企業は持ち越す（回7）
    if not f.built:
        total = fac.total_progress(defs, f)
        f.economy = {"capital": cost * min(f.progress, total) // total}
    else:
        f.economy = {
            "wage": wage,
            "target": fac.FULL,
            "ask": {g: prices.get(g, 0) for g in sorted(recipe["outputs"])},
            "capital": cost,
            "depreciated": 0,
            "staff": {},
        }
    if firm is not None:
        f.economy["firm"] = firm
    power_fuel.ensure_book(defs, f, prices)


def operating_cost(
    defs: Defs,
    config: GameConfig,
    f: Facility,
    prices: dict[str, int],
    wage: int,
    freight: int,
) -> int:
    """全力で1ターン動いたときの支払い（賃金・投入財・電気代・運賃）。"""
    power = config.get("power.good")
    recipe = fac.recipe_of(defs, f)
    total = fac.labor_cost(defs, config, f.kind, wage, f)
    for good, qty in recipe["inputs"].items():
        amount = money_of(prices.get(good, 0), qty)
        total += amount if good == power else amount + freight_rates.fee(amount, freight, good)
    for good, qty in recipe["outputs"].items():
        if good != power:
            total += freight_rates.fee(money_of(prices.get(good, 0), qty), freight, good)
    return total


def next_payments(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> int:
    """独立採算の施設が次のターンに払う見込み（操業目標の分の支払い。運送業は運賃の収入から
    充てる賃金。雇えた人数の賃金で見ると、初めに手元の資金がない運送業はずっと人を雇えない）。
    商社は、賃金に、島の市場で輸出する物を買う額の直近の平均と、次のターンの1ターン分の輸入の見込み
    のうち持っている外貨で足りない分（今のレートで自国通貨に直す。FX-61・BK-51）を足す。計画経済の
    島の商社（公定価格のある島）は外貨を買わないので、前のとおり圏の市場で輸入に払った外貨の直近の
    平均を足す（フェーズ3-1）。海運業は、買いたい輸送船の代金も足す（回6）。船の燃料の代金も足す
    （SH-08。trade.contract_carriage が入のとき）。設備を持つ民営の施設は、設備の保守の料金も足す
    （設計書 17 PS-09）。国が休止にした施設は、見回りの人の賃金だけ（FM-102）。"""
    wage = f.economy.get("wage", 0)
    if fac.is_paused(f):
        return fac.pause_crew(defs, f) * wage
    if is_transport(config, f):
        return max(f.economy.get("wanted", 0) * wage, freight_rates.payroll(island, config))
    if services.is_services(config, f):  # 商業・サービス業は雇う人数の目安の賃金（バランス調整）
        return services.next_payments(f)
    if is_contractor(config, f):  # 土木業者は雇っている人の賃金（W-270）
        return max(f.economy.get("wanted", 0), f.workers) * wage
    if "trade" in f.economy and f.kind == config.get("trade.trader_facility"):
        from hakoniwa_core.trade import fx, traders  # trade は economy を読むので、ここで読む

        spent = f.economy["trade"].get("spent", [])
        home = sum(spent) // len(spent) if spent else 0
        if traders.is_planned(island):
            keeps = traders.keeps_export_cash(island, config)
            abroad = sum(
                fx.to_own(island, int(c), traders.abroad_average(f, int(c)))
                for c in f.economy["trade"].get("abroad", {})
                # 外貨で払う輸入は、持っている外貨だけを使う（自国のお金は要らない。FX-127）
                if not keeps or int(c) == island.id
            )
            # 輸出の計画（PL-62）の財を島の市場で買う代金も、計画の量で見込む（直近の平均だけでは、
            # 計画が増えた月に買うお金が足りない）
            home = max(home, traders.plan_spend(island, f))
            if keeps:  # 買いたい量の代金（FX-127）
                home = max(home, traders.state_of(f).get(traders.BUYING, 0))
        else:
            abroad = traders.import_need_own(island, f)
        return f.economy.get("wanted", 0) * wage + home + abroad
    rate = freight_rates.facility_rates(island, defs, config).get(f.id, 0)
    cost = operating_cost(defs, config, f, island.economy.prices, wage, rate)
    # 解雇の決まりで抱えている人（LB-43。economy/dismissal.py の HELD）の賃金も払う
    held = f.economy.get("held", 0) * wage
    return (
        max(fac.scale(cost, f.economy.get("target", fac.FULL)), f.economy.get("wanted", 0) * wage)
        + held
        + ships_to_buy(island, config, f)
        + fuel_to_buy(island, defs, config, f)
        + producer_services.next_fee(island, config, f)
    )


def ships_to_buy(island: IslandState, config: GameConfig, f: Facility) -> int:
    """海運業が買いたい輸送船（市場の段で決めた ``economy["ships_wanted"]``）の代金（今の値段で）。
    次の支払いに足し、手元の資金で足りなければ運転資金を借りるか持ち主が出し、配当で外に出さない
    （回6。船の傷みの分を運賃で集めても、手元の資金の目安を超えた分は配当で出ていき、寿命の船を
    買い替えられなかった）。"""
    if f.kind != config.get("trade.shipping_facility"):
        return 0
    # 船の前注文の次のターンの代金と、払えずに注文できなかった手付け（FX-60。trade/orders.py）
    ordered = f.economy.get("ship_order_due", 0)
    want = f.economy.get("ships_wanted", 0)
    if want <= 0:
        return ordered
    # 買い注文の指値（値幅の上端。船の値段の上げ止め FX-110 が働く島では、買いに出した値段まで）で
    # 見る
    price = island.economy.prices.get(config.get("trade.ship_good"), 0)
    price += part(price, to_basis(config.get("market.band")))
    return ordered + money_of(min(price, f.economy.get("ship_bid", price)), want)


def fuel_to_buy(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> int:
    """海運業が次のターンに買いたい船の燃料（ships.fuel_wanted）の代金（SH-08。
    trade.contract_carriage が入のとき）。市場のふだんの注文と同じ、値幅の上端の指値と運賃で見る。
    次の支払いに足し、手元の資金で足りなければ、運転資金の借りと持ち主の出資で賄う。

    次の支払いを賃金と船の代金だけで見ると、お金も燃料も尽きた海運業では 0 になる。船が出ないので
    船員もいらず、借りも出資も受けられないまま、船が港で止まり続ける。"""
    from hakoniwa_core.trade import ships  # trade は economy を読むので、ここで読む

    if f.kind != config.get("trade.shipping_facility") or not ships.contract_carriage_on(config):
        return 0
    freight_rates.facility_rates(island, defs, config)  # 家計の率も一緒に置く
    rate = island.scratch["freight_household"]
    band = to_basis(config.get("market.band"))
    total = 0
    for good, qty in ships.fuel_wanted(island, config, f).items():
        price = island.economy.prices.get(good, 0)
        cost = money_of(price + part(price, band), qty)
        total += cost + freight_rates.fee(cost, rate, good)
    return total


# --- 銀行と運送業 -----------------------------------------------------------------


def _place_banks(island: IslandState, defs: Defs, config: GameConfig) -> list[Facility]:
    """首都の近くの空いたマスをオフィス街にして、経済体制の bank_owner の数だけ銀行を置く。

    首都のない島（フェーズ0の世界から残っている島など）は、島の真ん中に近いマスに置く。
    """
    kind = config.get("banking.facility")
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    owners = regime.get("bank_owner", OWNER_STATE)
    owners = [owners] if isinstance(owners, str) else list(owners)
    center = island.capital or (island.size // 2, island.size // 2)
    terrains = defs.facilities[kind]["terrain"]
    occupied = island.facilities_by_tile()
    spots = [
        pos
        for pos in within(island, center, island.size)
        if island.tile(*pos).terrain in terrains
        and pos not in occupied
        and island.tile(*pos).zone in (ZONE_NONE, ZONE_OFFICE)
    ][: max(len(owners), config.get("banking.office_tiles"))]
    for pos in spots:
        island.tile(*pos).zone = ZONE_OFFICE
    placed = []
    for i, owner in enumerate(owners):
        if i > 0 and i >= len(spots):
            break  # 2つ目からは、空いたマスがなければ置かない
        x, y = spots[i] if i < len(spots) else (-1, -1)
        if owner == OWNER_PRIVATE and OWNERS not in island.economy.households:
            owner = OWNER_STATE
        bank = Facility(
            id=island.next_facility_id(),
            kind=kind,
            x=x,
            y=y,
            owner=owner,
            accounting=ACCOUNTING_SELF,
            built=True,
            # 初めての稼働を「開始」と知らせる（「再開」と出ていた。建国の次のターン）
            status=stops.STARTING if x >= 0 else stops.NONE,
        )
        assign_serial(island, bank)
        island.facilities.append(bank)
        placed.append(bank)
    return placed


def _place_transport(island: IslandState, defs: Defs, config: GameConfig) -> Facility:
    kind = config.get("freight.facility")
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    state = regime.get("owner", OWNER_STATE) == OWNER_STATE or kind in regime.get("state_owned", ())
    f = Facility(
        id=island.next_facility_id(),
        kind=kind,
        x=-1,
        y=-1,
        owner=OWNER_STATE if state else OWNER_PRIVATE,
        accounting=default_accounting(defs, island, kind, OWNER_STATE if state else OWNER_PRIVATE),
        built=True,
    )
    assign_serial(island, f)
    island.facilities.append(f)
    return f


# --- お金 -------------------------------------------------------------------------


def _open_money(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    bank_facilities: list[Facility],
    prices: dict[str, int],
    wage: int,
    turn: int,
) -> None:
    """銀行が2つ以上なら、一般の労働者の層の預金を等分して2つ目からの銀行に移し、
    銀行ごとの自己資本と国債を、それぞれの預金から決める。"""
    settings = config.get("founding.money")
    households = island.economy.households
    population = sum(t.population for t in island.tiles)
    bank_names = [ledger.bank_entity(b.id) for b in bank_facilities]
    rates, _ = freight_rates.compute(island, defs, config)
    turns = settings["operating_turns"]

    funds: dict[int, int] = {}
    for f in island.facilities:
        if is_self_supporting(f) and not is_bank(config, f) and fac.on_map(f):
            funds[f.id] = turns * operating_cost(defs, config, f, prices, wage, rates[f.id])
        elif is_self_supporting(f) and not is_bank(config, f):
            funds[f.id] = 0
    general = founding_deposit(config) * households[GENERAL]["persons"]
    owners_keep = settings["owner_deposit"] * households.get(OWNERS, {}).get("persons", 0)
    deposits = general + owners_keep + sum(funds.values())
    moved = [0] + [general // len(bank_names)] * (len(bank_names) - 1)
    held = [deposits - sum(moved), *moved[1:]]
    capital_ratio = to_basis(config.get("banking.capital_ratio"))
    bond_ratio = to_basis(config.get("banking.bond_ratio"))
    capitals = [part(h, capital_ratio) for h in held]
    bank_bonds = [part(h, bond_ratio) for h in held]
    by_owner: dict[str, int] = {}
    for f in island.facilities:
        if f.id in funds:
            by_owner[owner_entity(f)] = by_owner.get(owner_entity(f), 0) + funds[f.id]
    for b, capital in zip(bank_facilities, capitals, strict=True):
        by_owner[owner_entity(b)] = by_owner.get(owner_entity(b), 0) + capital
    owners_grant = owners_keep + by_owner.get(household(OWNERS), 0)
    treasury = settings["treasury"] * population
    face = general + owners_grant + by_owner.get(ledger.GOV, 0) + treasury

    term = defs.bond_terms()[settings["bond"]]
    rate = island.policy.policy_rate + to_basis(term["premium"])
    bond = underwrite(island, face, term["turns"], rate, turn)
    if bond is None:  # 住民も施設もない島（フェーズ0の世界から残っている島など）: 配るお金がない
        return
    item = ledger.bond_item(bond.id)

    ledger.pay(island, ledger.GOV, household(GENERAL), general, "grant")
    if OWNERS in households:
        ledger.pay(island, ledger.GOV, household(OWNERS), owners_grant, "grant")
    for f in sorted(island.facilities, key=lambda f: f.id):
        if f.id in funds:
            invest(island, owner_entity(f), facility_entity(f.id), funds[f.id])
    for b, bank, capital in zip(bank_facilities, bank_names, capitals, strict=True):
        invest(island, owner_entity(b), bank, capital)
    for bank, amount in zip(bank_names[1:], moved[1:], strict=True):
        ledger.move_deposit(
            island, household(GENERAL), bank_names[0], bank, amount, "deposit_switch"
        )
    for bank, amount in zip(bank_names, bank_bonds, strict=True):
        traded(island, bond.id, ledger.CB, bank, amount, amount)
        ledger.transfer(island, item, ledger.GOV, ledger.CB, bank, amount, "bond_purchase")
        ledger.pay(island, bank, ledger.CB, amount, "bond_purchase")


def founding_deposit(config: GameConfig) -> int:
    """建国のときの一般の層の1人あたりの預金: 家計が持っていたい額（W-186 の直し 回1）。

    使う額は C = c1 × 所得 + c2 × 預金（economy/households.py）なので、預金が
    「(1 − c1) ÷ c2 × 所得」のとき使う額が所得と釣り合い、それより少なければ家計は貯め、多ければ
    崩す。所得は建国のときの一般の層の使う額（household.base_income）、c1 は初めの預金金利
    （banking.deposit_rate）で物価が動かないときの値とみる（一般の層で約1年分）。
    """
    c1 = propensity(config, GENERAL, config.get("banking.deposit_rate"))
    c2 = wealth_propensity(config, GENERAL)
    return round((1 - c1) / c2 * config.get("household.base_income"))


def opening_turns(config: GameConfig) -> int:
    """民営の工事が、動き出すときの手元の資金として建設費と一緒に集める、支払いのターン数（FM-98）。

    工事が仕上がるターンの賃金を払う切り替え（LB-51）が入なら firms.opening_turns、切なら
    firms.operating_turns（切では、払わずに残った賃金も手元の資金になる）。"""
    paid = config.get("labor.pay_finishing_crew")
    return config.get("firms.opening_turns" if paid else "firms.operating_turns")


def operating_capital(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility, payer: Payer
) -> int:
    """fund_facility で出資する額（firms.operating_turns ターン分の支払い。payer の手元まで）。"""
    rate = freight_rates.rate_of(island, defs, config, f)
    prices = dict(island.economy.prices)
    wage = f.economy.get("wage") or island.economy.average_wage
    want = config.get("firms.operating_turns") * operating_cost(defs, config, f, prices, wage, rate)
    return min(want, funds.available(island, payer))


def fund_facility(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility, payer: Payer
) -> int:
    """国営の独立採算の施設に、政府が運転資金（firms.operating_turns ターン分の支払い）を出資する。

    工事が済んだときと、会計の形を国庫直轄から独立採算に変えたときに使う。出資した額を返す。
    """
    return _endow(island, f, payer, operating_capital(island, defs, config, f, payer))


def fund_resume(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility, payer: Payer
) -> int:
    """国が休止をやめた独立採算の施設（FM-102）に、次の支払いと払い残し（未払いの賃金・手当・税。
    雇用の段の初めに先に払う）に足りない分を出資する。休止の間は見回りの人の賃金しか持たないので、
    そのままでは、再開した月に人を雇えず、原料も買えない。出資した額を返す。"""
    if not island.has_economy or not is_self_supporting(f):
        return 0
    entity = facility_entity(f.id)
    need = next_payments(island, defs, config, f) + arrears.total(island, entity)
    need += arrears.total(island, entity, arrears.TAX_ARREARS)
    short = need - ledger.money(island, entity)
    amount = _endow(island, f, payer, min(short, funds.available(island, payer)))
    books.add(island, f.id, books.CAPITAL, amount)
    return amount


def _endow(island: IslandState, f: Facility, payer: Payer, amount: int) -> int:
    """政府が国営の施設に amount を出資し、出資した額を返す。"""
    if amount > 0:
        funds.pay(island, payer, facility_entity(f.id), amount, "capital_injection")
        ledger.create(
            island,
            owner_entity(f),
            ledger.EQUITY,
            facility_entity(f.id),
            amount,
            "capital_injection",
        )
    return max(0, amount)


def invest(island: IslandState, owner: str, target: str, amount: int) -> None:
    """持ち主 owner が target（施設・銀行）に出資する（お金を払い、出資の持ち物を作る）。

    国が出資するときは、funds.pay と同じ払い道にする: 国庫で足りない分は、市中銀行の政府の
    預金から戻してから払う。参入の段（商社・土木業者の開業、政府引き取りの不足分など）は
    使えるお金を預金込みで確かめてから invest で払っていたので、国庫だけが空のときに出資の
    額だけ国庫がマイナスになっていた（島23 の国庫マイナス）。"""
    if amount <= 0:
        return
    if owner == ledger.GOV:  # 国庫で足りない分は、市中銀行の政府の預金から戻して払う
        funds.recall(island, amount - ledger.money(island, ledger.GOV), owed=True)
    ledger.pay(island, owner, target, amount, "capital_injection")
    ledger.create(island, owner, ledger.EQUITY, target, amount, "capital_injection")

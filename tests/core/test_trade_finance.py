"""W-269: 商社の外貨の見込みと貿易金融（FX-61・BK-51）、取り逃した儲けでの商社の参入（FX-62）。

- 外貨は前の輸入額の 1.5 倍で頭打ちにせず、輸入の見込みまで持つ。見込みは割り当て・船・扱える
  重さで縮む。買うのは賃金と輸出の仕入れの見込みを残したお金だけで、1 ターン分ずつ近づける
- 次の支払いの見込みに「1 ターン分の輸入の見込み − 持っている外貨」を入れ、荷と外貨とこれから買う
  荷を担保に loans.trade_ratio まで貸す。担保の外は断る。荷は仕入れ値と島の値段の低い方で見る
- 返す運転資金の元金は、返した後の残高で担保の枠を見て借り換えられる（BK-59、既定は切）
- 政府が持つ商社でも、借りきれない輸入の分は出資しない。計画経済の商社は前のまま
- 取り逃した儲けの利回りが参入の線を超えたら民営の商社が開き、銀行の体力の壁では数えない
"""

from __future__ import annotations

import copy

import pytest

from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import banks as bank_book
from hakoniwa_core.economy import entity_of, facility_entity
from hakoniwa_core.economy.start import next_payments
from hakoniwa_core.game import load_game
from hakoniwa_core.modules import banking as banking_stage
from hakoniwa_core.modules import trade as trade_stage
from hakoniwa_core.state.generate import generate_world
from hakoniwa_core.state.model import ACCOUNTING_TREASURY, OWNER_STATE, WorldState
from hakoniwa_core.trade import blocs, contracts, island_state, swap, traders, traders_of
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import money as fxmoney
from hakoniwa_core.trade import setup as trade_setup
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, money_of, part, to_basis

from .test_trade import run

TURNS = 30


@pytest.fixture(scope="module")
def game():
    return load_game()


@pytest.fixture(scope="module")
def traded(game):
    world = generate_world(7, 4, game.config, game.defs)
    run(game, world, TURNS)
    return world


def _context(game, world, stage="trade"):
    return StageContext(
        defs=game.defs,
        config=game.config,
        registry=game.registry,
        formulas=game.engine.formulas,
        turn=world.turn + 1,
        seed=world.seed,
        stage=stage,
        before=world if stage == "trade" else None,
    )


def _round(game, world):
    r = trade_stage._Round(world, _context(game, world))
    for i in r.ids:
        r.found[i] = traders.prospects(world.islands[i], game.defs, game.config)
    return r


def test_island_order_does_not_change_fx_lending(game, monkeypatch):
    """為替の板で買った外貨は、板寄せが終わってから融通に使える。"""
    world = generate_world(1, 3, game.config, game.defs)
    lender, borrower, issuer = world.islands.values()
    currency = issuer.id
    amount = 50_000
    monkeypatch.setitem(game.config.get("fx"), "swap_issuer_share", 0)
    for island in world.islands.values():
        island_state(island)["since"] = 0
        island.economy.gdp_history = [1_000_000]
    blocs.create(world, issuer, "試験の圏", True, 0)
    (bloc,) = blocs.blocs(world)
    for island in (lender, borrower):
        fxrates.rates(island)[str(currency)] = BASIS
        assert blocs.join(world, island, bloc) is None

    fxmoney.transfer(
        world, currency, (currency, ledger.CB), (lender.id, ledger.GOV), amount, "trade"
    )
    lender.policy.fx_intervention[str(currency)] = amount
    ledger.pay(borrower, ledger.CB, ledger.GOV, 10 * amount, "trade")
    payload = {
        "partner": currency,
        "side": "buy",
        "good": "coal",
        "quantity": 1,
        "price": amount,
        "currency": currency,
        "turns": 1,
    }
    assert contracts.propose(world, borrower, payload, 0) is None
    (contract,) = contracts.contracts(world)
    assert contracts.accept(world, issuer, contract, 0) is None

    forward, backward = copy.deepcopy(world), copy.deepcopy(world)
    _round(game, forward)._fx()
    with monkeypatch.context() as patch:
        patch.setattr(WorldState, "island_ids", lambda w: sorted(w.islands, reverse=True))
        _round(game, backward)._fx()

    def result(settled):
        return (
            fxmoney.holding(settled.islands[lender.id], ledger.CB, currency),
            fxmoney.holding(settled.islands[borrower.id], ledger.GOV, currency),
            swap.debt_in(settled.islands[borrower.id], currency),
        )

    assert result(forward) == result(backward) == (amount, 0, 0)
    assert forward == backward
    for settled in (forward, backward):
        assert trade_stage.check(settled) == []


def _importers(game, world, foreign=True):
    """輸入している財がある、市場経済の島の商社（foreign なら決済通貨が外貨の島）。今の見込みで
    輸入が引き合う財のある商社だけを選ぶ（前のターンまで輸入していても、今は引き合わない島がある。
    試しの世界の動きが少し変わるだけで選ぶ島が変わらないように）。"""
    from hakoniwa_core.trade import blocs

    for island in world.islands.values():
        if traders.is_planned(island):
            continue
        found = traders.prospects(island, game.defs, game.config)
        for f in traders_of(island, game.config):
            for good, item in traders.goods_of(f).items():
                bloc = item.get("bm")
                if item.get("dir") != traders.IMPORT or bloc is None or item["m"] <= 0:
                    continue
                p = found.get(good)
                if p is None or not traders.importable(p) or p.import_bloc != bloc:
                    continue
                currency = blocs.find(world, bloc)["currency"]
                if (currency != island.id) == foreign:
                    yield island, f, currency


def _importer(game, world, foreign=True):
    """輸入している商社（_importers）の、初めの 1 社。"""
    for found in _importers(game, world, foreign):
        return found
    pytest.skip("輸入している商社がない")


def _plan(game, world, island, f):
    r = _round(game, world)
    return r, r._import_plan(island, f, {})


# --- FX-61: 外貨の見込み -------------------------------------------------------------------


def _want_more(f, extra=5_000):
    """輸入している財の狙う量（1 ターンに流れる量）を extra にし、持つ量を手元と運ぶ途中の荷より
    extra × 4 多くする（注文は extra ＋ extra × 4 × market.inventory_adjust。FX-66）。"""
    goods = []
    for good, item in sorted(traders.goods_of(f).items()):
        if item.get("dir") == traders.IMPORT and item["m"] > 0:
            item["m"] = extra
            item["hold"] = item["held"][0] + extra * 4
            item.pop(traders.OUTLET, None)
            item.pop(traders.REEXPORT, None)
            goods.append(good)
    return goods


def test_the_import_need_is_the_targets_valued_at_the_bloc_bid(game, traded):
    """見込みは注文の量（狙う量 ＋（持つ量 − 手元と運ぶ途中の荷）× market.inventory_adjust。
    FX-66）を、圏の市場に出す指値で値を付けた額（前の輸入額の 1.5 倍の頭打ちはない）。
    fx.keep_turns ターン分は、2 ターン目から狙う量（1 ターンに流れる量）の分を足す。"""
    world = copy.deepcopy(traded)
    island, f, _ = _importer(game, world)
    # 船と扱える重さで縮まない量にする（5 単位では、試しの世界の船の空きで縮むことがある）
    _want_more(f, 1_000)
    traders.state_of(f)["abroad"] = {}  # 前の輸入額がなくても見込みは出る
    r, plan = _plan(game, world, island, f)
    assert plan
    keep = game.config.get("fx.keep_turns")
    most = max(item["m"] for item in traders.goods_of(f).values())
    _, step, _ = r._import_needs(island, f, {})
    for _, first, total, limit, _ in plan:
        # 外貨の見込みは 1 ターンに流れる分（狙う量）まで（FX-66）
        assert first == 1_000
        assert first <= total <= first + most * (keep - 1)
        assert limit > 0
    assert sum(step.values()) == sum(money_of(limit, first) for _, first, _, limit, _ in plan)


def test_the_import_need_shrinks_with_the_import_quota(game, traded):
    """見込みは輸入の割り当ての残りで縮む（買えない分の外貨と借りは持たない）。"""
    world = copy.deepcopy(traded)
    island, f, _ = _importer(game, world)
    goods = _want_more(f)
    _, plan = _plan(game, world, island, f)
    assert sum(first for _, first, _, _, _ in plan) > len(goods)
    for good in goods:
        island.policy.import_quotas[good] = 1
    _, quoted = _plan(game, world, island, f)
    assert all(
        first <= 1 and total <= 1 * game.config.get("fx.keep_turns")
        for _, first, total, _, _ in quoted
    )


def test_the_import_need_shrinks_without_ships(game, traded, monkeypatch):
    """船で運べない分（圏の空いた船の全部でも）は見込みに入れない。"""
    world = copy.deepcopy(traded)
    island, f, _ = _importer(game, world)
    monkeypatch.setattr(trade_stage._Round, "_reach", lambda self, buyer, bloc, good: 0)
    _, plan = _plan(game, world, island, f)
    heavy = {g for g in traders.goods_of(f) if trade_stage.unit_weight(game.defs, g) > 0}
    assert heavy
    assert all(first == 0 for _, first, _, _, _ in plan) or not plan


def test_fx_is_bought_one_turn_at_a_time_and_only_with_spare_money(game, traded):
    """持ち高は fx.keep_turns ターン分の見込みへ 1 ターン分ずつ近づけ、使えるお金（賃金と輸出の
    仕入れの見込みを残した分）で頭打ちになる。頭打ちになったら取り逃しに数える印を返す。"""
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    r = _round(game, world)
    entity = entity_of(game.config, f)
    full = {currency: [(1_000_000, None)]}
    step = {currency: 400_000}
    rich = fxrates.to_own(island, currency, 10**9)
    caps, limited = r._fx_caps(island, entity, full, step, rich)
    have = fxmoney.holding(island, entity, currency)
    assert caps[currency] == max(0, min(1_000_000 - have, 400_000))
    assert not limited or caps[currency] == 0
    caps, limited = r._fx_caps(island, entity, full, step, 0)
    assert caps[currency] == 0
    assert limited == (min(1_000_000 - have, 400_000) > 0)


def test_wages_and_export_purchases_are_not_turned_into_fx(game, traded, monkeypatch):
    """預金が賃金と輸出の仕入れの見込みしかない商社は、輸入のための外貨を買わない。"""
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    entity = entity_of(game.config, f)
    keep = game.config.get("fx.keep_turns")
    wage = island.economy.average_wage or game.config.get("labor.initial_wage")
    wages = traders.workers_wanted(game.config, game.defs, f) * wage * keep
    # 残すのは fx.keep_turns ターン分の賃金か、次のターンより後の分の賃金と仕入れの大きいほう
    reserve = max(wages, (wages // keep + traders.spend_estimate(f)) * (keep - 1))
    money = ledger.money(island, entity)
    if money > reserve:  # 余りを持ち主へ移して、手元を見込みちょうどにする
        ledger.pay(island, entity, ledger.GOV, money - reserve, "capital_injection")
    bought = []
    original = fxrates.add_buy

    def add_buy(island_, book, who, payer, qty, *args, **kwargs):
        if who == entity:
            bought.append(qty)
        return original(island_, book, who, payer, qty, *args, **kwargs)

    monkeypatch.setattr(fxrates, "add_buy", add_buy)
    r = _round(game, world)
    r._fx()
    assert not bought


# --- BK-51: 貿易金融 -------------------------------------------------------------------------


def test_next_payments_add_the_import_need_minus_the_fx_held(game, traded):
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    state = traders.state_of(f)
    state.pop(traders.IMPORT_NEED, None)
    base = next_payments(island, game.defs, game.config, f)
    entity = entity_of(game.config, f)
    have = fxmoney.holding(island, entity, currency)
    state[traders.IMPORT_NEED] = {str(currency): have + 500_000}
    assert next_payments(island, game.defs, game.config, f) - base == fxrates.to_own(
        island, currency, 500_000
    )
    state[traders.IMPORT_NEED] = {str(currency): max(0, have - 1)}
    assert next_payments(island, game.defs, game.config, f) == base


def test_planned_traders_keep_the_old_payments(game, traded):
    """計画経済の商社（公定価格のある島）は外貨を買わないので、見込みに輸入の分を入れない（前の
    とおり、輸入に払った外貨の直近の平均）。外貨の見込みも出さない。"""
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    island.ext.setdefault("plan", {})["prices"] = {"grain": 1}
    state = traders.state_of(f)
    state.pop(traders.IMPORT_NEED, None)
    base = next_payments(island, game.defs, game.config, f)
    state[traders.IMPORT_NEED] = {str(currency): 10**9}
    assert next_payments(island, game.defs, game.config, f) == base
    _, plan = _plan(game, world, island, f)
    assert plan == []


def _banking_context(game, world):
    return _context(game, world, "banking")


def _clear_working(island, entity):
    for loan in bank_book.loans_by_borrower(island, entity):
        if loan.purpose == bank_book.WORKING:
            bank_book.write_off(island, loan, bank_book.outstanding(island, loan))


def test_trade_finance_lends_up_to_the_collateral(game, traded):
    """利益で返す力が足りなくても、運転資金の残高が（荷 + 外貨 + この借りで買う荷）×
    loans.trade_ratio 以内なら貸す。それを超えた分は断る。"""
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    entity = facility_entity(f.id)
    _clear_working(island, entity)
    have = fxmoney.holding(island, entity, currency)
    traders.state_of(f)[traders.IMPORT_NEED] = {str(currency): have + 2_000_000}
    imports = fxrates.to_own(island, currency, 2_000_000)
    held, transit, fx_value = traders.trade_collateral(island, f)
    ratio = to_basis(game.config.get("loans.trade_ratio"))
    room = part(held + transit + fx_value + imports, ratio)
    stage = banking_stage.Banking()
    ctx = _banking_context(game, world)
    got = stage._trade_secured(island, ctx, f, 10**12)
    assert got in (0, room)  # 借入の割合の審査に通れば担保の分まで
    assert stage._trade_secured(island, ctx, f, room // 2) in (0, room // 2)
    # 担保を超えて借りている商社には貸さない
    bank = bank_book.active_banks(island)[0]
    bank_book.lend(island, bank, entity, room + 1, bank_book.WORKING, 6, world.turn, 0)
    assert stage._trade_secured(island, ctx, f, 1_000) == 0


def _rollover(game, monkeypatch, on=True):
    monkeypatch.setitem(game.config.get("loans"), "trade_rollover", on)


def _full_to_the_limit(game, world, need=0):
    """担保の枠いっぱいに運転資金を借りた商社（次の輸入の見込みは need）と、返す元金。"""
    island, f, currency = _importer(game, world)
    entity = facility_entity(f.id)
    _clear_working(island, entity)
    have = fxmoney.holding(island, entity, currency)
    traders.state_of(f)[traders.IMPORT_NEED] = {str(currency): have + need}
    imports = fxrates.to_own(island, currency, need)
    worth = sum(traders.trade_collateral(island, f)) + imports
    room = part(worth, to_basis(game.config.get("loans.trade_ratio")))
    assert room > 0
    bank = bank_book.active_banks(island)[0]
    bank_book.lend(island, bank, entity, room, bank_book.WORKING, 6, world.turn, 0)
    return island, f, entity, room


def test_a_trader_at_its_limit_may_roll_over_what_it_repays(game, traded, monkeypatch):
    """枠いっぱいに借りた商社も、返す元金の分は、返した後の残高で枠を見て借り換えられる（BK-59）。
    輸入の見込みがないターンも同じ。切なら前のとおり断る。"""
    world = copy.deepcopy(traded)
    ctx = _banking_context(game, world)
    stage = banking_stage.Banking()
    island, f, _, room = _full_to_the_limit(game, world)
    due = room // 6
    for on, got in ((False, 0), (True, due)):
        _rollover(game, monkeypatch, on)
        assert stage._trade_secured(island, ctx, f, due, due) == got
        assert stage._trade_secured(island, ctx, f, due) == 0  # 返す元金がなければ枠は前のまま
    # 借り換えるのは返す元金の分まで（枠を超えて新しく借りられない）
    assert stage._trade_secured(island, ctx, f, 3 * due, due) == due


def test_the_roll_over_lends_no_more_than_the_principal_it_repays(game, traded, monkeypatch):
    """枠に余裕がある商社や、次の輸入の見込みがある商社も、返済の段で借りられるのは返す運転資金の
    元金の分まで（利子や建設資金の元金を運転資金に付け替えない。ネオン #9857）。これから買う荷は
    担保に入れない。返済の段でない借り（次の輸入の代金）は前のまま。"""
    world = copy.deepcopy(traded)
    ctx = _banking_context(game, world)
    stage = banking_stage.Banking()
    island, f, currency = _importer(game, world)
    entity = facility_entity(f.id)
    _clear_working(island, entity)
    have = fxmoney.holding(island, entity, currency)
    ratio = to_basis(game.config.get("loans.trade_ratio"))
    worth = part(sum(traders.trade_collateral(island, f)), ratio)
    need = fxrates.to_foreign(island, currency, 2 * worth)
    traders.state_of(f)[traders.IMPORT_NEED] = {str(currency): have + need}
    bank = bank_book.active_banks(island)[0]
    bank_book.lend(island, bank, entity, worth // 2, bank_book.WORKING, 6, world.turn, 0)
    due = worth // 12
    ask = 3 * due  # 運転資金の元金のほかに、利子と建設資金の元金も足りない
    for on, got in ((False, ask), (True, due)):  # 枠には余裕がある
        _rollover(game, monkeypatch, on)
        assert stage._trade_secured(island, ctx, f, ask, due) == got
        assert stage._trade_secured(island, ctx, f, ask) == ask
    assert stage._trade_secured(island, ctx, f, ask, 0) == 0
    # 手元の荷も外貨もなければ、輸入の見込みがあっても借り換えられない
    monkeypatch.setattr(traders, "trade_collateral", lambda island, f: (0, 0, 0))
    assert stage._trade_secured(island, ctx, f, ask, due) == 0


def test_the_roll_over_shrinks_with_the_collateral(game, traded, monkeypatch):
    """荷の値打ちが下がれば、借り換えられるのは担保の枠に収まる分だけ（売れない荷の借りを
    延ばし続けない）。"""
    _rollover(game, monkeypatch)
    world = copy.deepcopy(traded)
    ctx = _banking_context(game, world)
    stage = banking_stage.Banking()
    island, f, _, room = _full_to_the_limit(game, world)
    due = room // 6
    ratio = to_basis(game.config.get("loans.trade_ratio"))
    values = traders.trade_collateral(island, f)

    def worth(share):
        """担保の値打ちが元の share / 100 倍のとき。"""
        cut = tuple(v * share // 100 for v in values)
        monkeypatch.setattr(traders, "trade_collateral", lambda island, f: cut)
        return max(0, part(sum(cut), ratio) - (room - due))

    left = worth(90)
    assert 0 < left < due
    assert stage._trade_secured(island, ctx, f, due, due) == left
    assert worth(80) == 0
    assert stage._trade_secured(island, ctx, f, due, due) == 0


def test_only_market_traders_roll_over(game, traded, monkeypatch):
    """計画経済の島の商社と、商社でない施設は対象外。"""
    _rollover(game, monkeypatch)
    world = copy.deepcopy(traded)
    ctx = _banking_context(game, world)
    stage = banking_stage.Banking()
    island, f, _, room = _full_to_the_limit(game, world)
    other = next(
        x for x in island.facilities if x.built and x not in traders_of(island, game.config)
    )
    assert stage._trade_secured(island, ctx, other, room, room) == 0
    island.ext.setdefault("plan", {})["prices"] = {"grain": 1}
    assert traders.is_planned(island)
    assert stage._trade_secured(island, ctx, f, room // 6, room // 6) == 0


def test_a_solvent_trader_without_cash_does_not_fall_behind(game, traded, monkeypatch):
    """荷がまだ売れずに手元のお金が足りない商社: 切なら元金の返済が遅れ（続けば倒産）、入なら
    足りない分だけ借り換えて遅れず、借りは増えない。"""
    result = {}
    for on in (False, True):
        _rollover(game, monkeypatch, on)
        world = copy.deepcopy(traded)
        island, _, entity, room = _full_to_the_limit(game, world)
        monkeypatch.setattr(banking_stage.Banking, "_creditworthy", lambda *a, **k: False)
        spare = ledger.money(island, entity) - room // 12  # 手元には返す元金の半分だけ残す
        assert spare > 0
        ledger.pay(island, entity, ledger.GOV, spare, "capital_injection")
        world.turn += 1
        ctx = _banking_context(game, world)
        lent = {b: [0, 0] for b in bank_book.bank_list(island)}

        def balance(island=island, entity=entity):
            return sum(
                bank_book.outstanding(island, x)
                for x in bank_book.loans_by_borrower(island, entity)
            )

        before = balance()
        banking_stage.Banking()._service_loans(island, ctx, lent)
        rows = bank_book.loans_by_borrower(island, entity)
        result[on] = max(x.arrears for x in rows), balance() - before
    assert result[False][0] == 1
    assert result[True][0] == 0
    assert result[True][1] <= 0


@pytest.mark.parametrize("works_first", [False, True])
def test_interest_and_the_works_loan_are_not_paid_by_a_new_working_loan(
    game, traded, monkeypatch, works_first
):
    """枠に余裕があり、輸入の見込みもある商社が、運転資金の元金・利子・建設資金の元金を払えないとき:
    入なら借り換えるのは運転資金の元金の分までで、残りは遅れる。建設資金を先に借りていても
    （works_first）、借り換えたお金は運転資金の元金に充て、運転資金の残高は増えない。"""
    _rollover(game, monkeypatch)
    monkeypatch.setattr(banking_stage.Banking, "_creditworthy", lambda *a, **k: False)
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    entity = facility_entity(f.id)
    _clear_working(island, entity)
    have = fxmoney.holding(island, entity, currency)
    ratio = to_basis(game.config.get("loans.trade_ratio"))
    worth = part(sum(traders.trade_collateral(island, f)), ratio)
    need = fxrates.to_foreign(island, currency, 2 * worth)
    traders.state_of(f)[traders.IMPORT_NEED] = {str(currency): have + need}
    bank = bank_book.active_banks(island)[0]
    kinds = [(bank_book.WORKING, 6), (bank_book.CONSTRUCTION, 12)]
    for purpose, months in reversed(kinds) if works_first else kinds:
        bank_book.lend(island, bank, entity, worth // 3, purpose, months, world.turn, 0)
    ledger.pay(island, entity, ledger.GOV, ledger.money(island, entity), "capital_injection")
    world.turn += 1
    ctx = _banking_context(game, world)

    rows = bank_book.loans_by_borrower(island, entity)
    due = sum(x.installment for x in rows if x.purpose == bank_book.WORKING)
    lent = {b: [0, 0] for b in bank_book.bank_list(island)}
    [works] = [x for x in rows if x.purpose == bank_book.CONSTRUCTION]
    owed = bank_book.outstanding(island, works)
    banking_stage.Banking()._service_loans(island, ctx, lent)
    assert sum(new for new, _ in lent.values()) == due > 0
    assert works.arrears == 1 and bank_book.outstanding(island, works) >= owed


def test_collateral_takes_the_lower_of_cost_and_island_price(game, traded):
    world = copy.deepcopy(traded)
    island, f, _ = _importer(game, world)
    good, item = next(
        (g, it) for g, it in traders.goods_of(f).items() if it.get("dir") == traders.IMPORT
    )
    for other, it in traders.goods_of(f).items():
        if other != good:
            it["dir"] = traders.EXPORT
    stock.take_batches(f.stock, good, stock.total(f.stock, good))
    item["transit"] = 1000
    item["held"] = [1000, 300]  # 1 単位 300
    island.economy.prices[good] = 900
    entity = facility_entity(f.id)
    for key in list(fxmoney.holdings(island).get(entity, {})):
        fxmoney.holdings(island)[entity].pop(key)
    held, transit, fx_value = traders.trade_collateral(island, f)
    assert (held, transit, fx_value) == (0, 300, 0)
    island.economy.prices[good] = 100  # 島の値段が仕入れ値より安い
    assert traders.trade_collateral(island, f)[1] == 100


def test_assets_count_fx_and_cargo_in_transit(game, traded):
    world = copy.deepcopy(traded)
    island, f, _ = _importer(game, world)
    entity = facility_entity(f.id)
    _, transit, fx_value = traders.trade_collateral(island, f)
    base = (
        bank_book.book_capital(f)
        + ledger.money(island, entity)
        + bank_book.inventory_value(island, f)
    )
    assert bank_book.assets_of(island, f, entity) == base + transit + fx_value


def test_a_state_trader_gets_no_capital_for_imports_it_cannot_borrow(game, traded, monkeypatch):
    """国営の商社は、借りきれない輸入の分を政府の出資で埋めない（賃金・仕入れの分だけ）。"""
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    f.owner = "state"
    entity = facility_entity(f.id)
    have = fxmoney.holding(island, entity, currency)
    traders.state_of(f)[traders.IMPORT_NEED] = {str(currency): have + 5_000_000}
    monkeypatch.setattr(
        banking_stage.Banking, "_borrow", lambda self, island, ctx, f, amount, *a, **k: amount
    )
    ctx = _banking_context(game, world)
    payments = next_payments(island, game.defs, game.config, f)
    imports = traders.import_need_own(island, f)
    before = ledger.money(island, entity)
    lent = {b: [0, 0] for b in bank_book.bank_list(island)}
    stage = banking_stage.Banking()
    for other in island.facilities:  # この商社だけを見る
        if other is not f:
            other.economy["closing"] = True
    stage._working_capital(island, ctx, lent)
    injected = ledger.money(island, entity) - before
    assert injected <= max(0, payments - imports - before)


# --- FX-62: 取り逃した儲けでの参入 -----------------------------------------------------------


def test_missed_profit_above_the_entry_line_opens_a_trader(game, traded):
    world = copy.deepcopy(traded)
    island, f, _ = _importer(game, world)
    keep = game.config.get("trade.entry_turns")
    for g in traders_of(island, game.config):
        traders.state_of(g)["missed"] = [[0, 0]] * keep
    assert not trade_setup._missed_pays(island, game.defs, game.config)
    traders.state_of(f)["missed"] = [[10**12, 10**6]] * keep
    assert trade_setup._missed_pays(island, game.defs, game.config)


def test_money_missed_behind_a_bank_wall_is_not_counted(game, traded):
    """前のターンの銀行の段で銀行の体力に断られた商社の、お金で買えなかった分は数えない（扱える
    重さで買えなかった分は数える）。外貨を自分のお金で買いきれなかった商社の分は数える。"""
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    r = _round(game, world)
    entity = entity_of(game.config, f)
    terms = trade_stage._ImportTerms(100, 0, 0, 50, 50)
    r.fx_limited[island.id] = {entity}
    traders.state_of(f)["bank_wall"] = r.turn - 1
    r._note_missed(island, f, entity, "clothing", terms, 0, 1000, currency)
    assert (island.id, f.id) not in r.missed
    r._note_missed(island, f, entity, "clothing", terms, 300, 1000, currency)
    assert r.missed[(island.id, f.id)]["clothing"][0] == 300
    traders.state_of(f).pop("bank_wall")
    r._note_missed(island, f, entity, "clothing", terms, 0, 1000, currency)
    assert r.missed[(island.id, f.id)]["clothing"][0] == 1000
    r.fx_limited[island.id] = set()  # 外貨の注文は出しきった（為替で買えなかった）
    r.missed.clear()
    if currency != island.id:
        r._note_missed(island, f, entity, "clothing", terms, 0, 1000, currency)
        assert (island.id, f.id) not in r.missed


def test_the_world_keeps_its_books_with_trade_finance(game, traded):
    """貿易金融を入れても、島をまたぐお金と運ぶ途中の荷は毎ターン合う（30 ターン回した世界）。"""
    from hakoniwa_core.modules.trade import check

    assert check(traded) == []
    needs = [
        traders.state_of(f).get(traders.IMPORT_NEED)
        for island in traded.islands.values()
        for f in traders_of(island, game.config)
    ]
    assert any(needs)


def test_later_turns_share_the_trading_capacity_between_goods(game, traded, monkeypatch):
    """2 ターン目からの見込みも、扱える重さを財の間で分ける（運べない分の外貨を寝かせない）。"""
    world = copy.deepcopy(traded)
    island, f, _ = _importer(game, world)
    cap = game.config.get("trade.trader_capacity") * 1000
    for good, item in sorted(traders.goods_of(f).items()):
        if item.get("dir") == traders.IMPORT and trade_stage.unit_weight(game.defs, good) > 0:
            item["m"] = 10**9  # どの財も扱える重さを超えて狙う
    r = _round(game, world)
    shared = []  # 2 ターン目からの分の割り振り（足りない分を埋める注文がない呼び出し）
    share = traders.share_by_rank

    def spy(flows, fills, units, budget, ranks):
        got = share(flows, fills, units, budget, ranks)
        if not any(fills):
            shared.append((got, units))
        return got

    monkeypatch.setattr(traders, "share_by_rank", spy)
    plan = r._import_plan(island, f, {}, ships_now=False)
    keep = game.config.get("fx.keep_turns")
    assert plan and shared
    got, units = shared[-1]
    assert sum(q * u // 1000 for q, u in zip(got, units, strict=True)) <= cap
    # 見込みの 2 ターン目からの量は、割り振った量のまま（割り振りが 0 の財は、1 ターン目の分だけで
    # 見込みに載ることがある。2026-11-18 の MK-47・MK-48 の道筋で出た）
    later = sorted((total - first) // max(1, keep - 1) for _, first, total, _, _ in plan)
    assert [q for q in later if q > 0] == sorted(q for q in got if q > 0)


# --- FX-102: このターンの払いの外貨（W-352） ------------------------------------------------------


def test_the_import_need_this_turn_is_the_first_turn_valued_at_the_bid(game, traded):
    """_import_needs の 3 つ目は、1 つ目と同じ並びの、このターンに払う分（1 ターン分の量 × 指値）。
    通貨ごとの和は 2 つ目（1 ターン分の額）と同じ。"""
    world = copy.deepcopy(traded)
    island, f, _ = _importer(game, world)
    _want_more(f, 1_000)
    r, plan = _plan(game, world, island, f)
    full, step, now = r._import_needs(island, f, {})
    expected: dict[int, list[int]] = {}
    for currency, first, _, limit, _ in plan:
        expected.setdefault(currency, []).append(money_of(limit, first))
    assert now == expected
    assert {c: len(v) for c, v in now.items()} == {c: len(v) for c, v in full.items()}
    assert {c: sum(v) for c, v in now.items()} == step


@pytest.mark.parametrize("switched_on", [False, True])
def test_traders_get_this_turns_payment_only_when_switched_on(
    game, traded, monkeypatch, switched_on
):
    """fx.import_due_bid が入のときだけ、為替の段は商社の注文に、needs と同じ並びのこのターンに
    払う分を渡す（政府と銀行には渡さない）。切なら今までどおり渡さない。"""
    monkeypatch.setitem(game.config.raw["fx"], "import_due_bid", switched_on)
    world = copy.deepcopy(traded)
    _importer(game, world)  # 輸入の見込みのある商社がなければ飛ばす
    calls = []
    original = trade_stage._Round._fx_orders

    def spy(island, book, entity, payer, currency, needs, *rest, **more):
        calls.append((entity, needs, rest[-1]))
        return original(island, book, entity, payer, currency, needs, *rest, **more)

    monkeypatch.setattr(trade_stage._Round, "_fx_orders", staticmethod(spy))
    _round(game, world)._fx()
    given = [(entity, needs, now) for entity, needs, now in calls if now is not None]
    if switched_on:
        assert given
        assert all(len(now) == len(needs) for _, needs, now in given)
        assert all(entity != ledger.GOV and not ledger.is_bank(entity) for entity, _, _ in given)
    else:
        assert not given


@pytest.mark.parametrize("bonds", [0, 1_000])
def test_a_treasury_traders_payments_are_not_mixed_into_the_governments_orders(
    game, traded, monkeypatch, bonds
):
    """国庫直轄の商社はお金の主体が政府で、政府の needs は商社の輸入ではなく、国の契約と外国の
    国債の分になる。商社のこのターンに払う分（FX-102）を政府の注文に渡すと 2 つの並びが合わず、
    同じ通貨で次のターンからの契約の払いと国債の 2 つを買うターンに、為替の段が落ちて更新が
    止まった（公開の世界のターン 355。2026-12-26）。落ちないとき（国債なし）も、政府の要る額では
    なく商社の輸入の額を買っていた。"""
    monkeypatch.setitem(game.config.raw["fx"], "import_due_bid", True)
    world = copy.deepcopy(traded)
    island, f, currency = _importer(game, world)
    f.owner, f.accounting = OWNER_STATE, ACCOUNTING_TREASURY
    assert entity_of(game.config, f) == ledger.GOV
    # 商社がこの通貨で輸入する財は 1 つだけにする（政府の needs の 2 つより短い並び）
    goods = traders.goods_of(f)
    kept = _want_more(f, 1_000)[0]
    for good in [g for g, item in goods.items() if item.get("dir") == traders.IMPORT]:
        if good != kept:
            del goods[good]
    # 中央銀行の持ち高では次のターンからの払いに足りない額の契約と、同じ通貨の外国の国債
    held = fxmoney.holding(island, ledger.CB, currency)
    payload = {
        "partner": currency,
        "side": "buy",
        "good": "coal",
        "quantity": 1,
        "price": held + 1_000_000,
        "currency": currency,
        "turns": 5,
    }
    assert contracts.propose(world, island, payload, world.turn) is None
    contract = contracts.contracts(world)[-1]
    assert contracts.accept(world, world.islands[currency], contract, world.turn) is None
    island.policy.foreign_bonds[ledger.GOV] = {str(currency): bonds}
    given = []
    original = trade_stage._Round._fx_orders

    def spy(isl, book, entity, payer, cur, needs, *rest, **more):
        original(isl, book, entity, payer, cur, needs, *rest, **more)
        if (isl.id, entity, cur) == (island.id, ledger.GOV, currency):
            bought = sum(order.quantity for order, who, _ in book.buys if who == ledger.GOV)
            given.append((needs, rest[4], rest[-1], bought))

    monkeypatch.setattr(trade_stage._Round, "_fx_orders", staticmethod(spy))
    _round(game, world)._fx()
    ((needs, due, now, bought),) = given
    assert len(needs) == (2 if bonds else 1)  # 次のターンからの契約の払いと、外国の国債
    assert now is None
    assert bought <= due + sum(amount for amount, _ in needs)  # 政府の要る額より多くは買わない

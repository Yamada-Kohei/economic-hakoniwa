"""W-308: 商社の建て増し（扱える重さで取り逃した輸入が続き、儲けが費用に引き合えば、支店・倉庫と人を
足して規模を 1 つ上げる。扱える重さと人数が規模の分だけ増える）。

取り逃した儲けは、建て増し 1 つで扱える分までで、増える人手の賃金を引いて数える。融資の審査では、
会計の段が残した直近の営業利益の平均を足して見る。開いたばかりの商社がある島は待つ（#9857）。"""

from __future__ import annotations

import copy

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stock
from hakoniwa_core.economy import OWNERS, banks, books, facility_entity, household
from hakoniwa_core.modules import failures
from hakoniwa_core.modules.construction import _merge_expansion
from hakoniwa_core.modules.firms import EntryExit
from hakoniwa_core.state import OWNER_PRIVATE, OWNER_STATE
from hakoniwa_core.trade import is_trader, traders, traders_of
from hakoniwa_core.trade import setup as trade_setup
from hakoniwa_core.units import QUANTITY_SCALE
from tests.core.test_trade import _context, game, run, traded  # noqa: F401


def _trader(world, game):  # noqa: F811
    island = world.islands[1]
    working = traders_of(island, game.config, world.turn)
    assert working
    return island, working[0]


def _rich_owners(island):
    """資産を持つ層に建て増しの代金を出せる預金を作る（試験のためのお金）。"""
    bank = ledger.bank_of(island, household(OWNERS))
    ledger.create(island, household(OWNERS), ledger.DEPOSIT, bank, 10**15, "test_top_up")


def _roomy_banks(monkeypatch):
    """銀行の貸せる額（自己資本と大口融資の規制）に、工事の融資が収まるようにする。"""
    for name in ("capital_room", "exposure_room"):
        monkeypatch.setattr(banks, name, lambda *args: 10**15)


def _expand(island, ctx, planned, supplied=lambda f: True):
    """参入と撤退の段と同じ呼び方（融資の審査は工場の建て増しと同じ）。工事の資材は手に入るとする。"""
    stage = EntryExit()
    return trade_setup.expand(
        island,
        ctx,
        planned,
        lambda f, amount, earnings: stage._trader_loans(island, ctx, f, amount, earnings),
        supplied,
    )


def _missed_every_turn(game, f, profit, margin=0):  # noqa: F811
    """扱える重さでの取り逃し（毎ターン profit）と、営業利益（毎ターン margin）の記録を作る。"""
    turns = game.config.get("trade.entry_turns")
    traders.state_of(f)["missed_cap"] = [[profit, profit] for _ in range(turns)]
    f.economy[traders.MARGINS] = [margin] * turns


def test_a_bigger_trader_handles_and_hires_in_proportion_to_its_size(game, traded):  # noqa: F811
    world = copy.deepcopy(traded[0])
    _, f = _trader(world, game)
    one = traders.capacity(game.config, f)
    assert one == game.config.get("trade.trader_capacity") * QUANTITY_SCALE
    traders.state_of(f)["volume"] = [one]  # 扱える重さいっぱいに扱った
    staff = traders.workers_wanted(game.config, game.defs, f)
    f.ext[fac.SIZE] = 2
    assert traders.capacity(game.config, f) == 2 * one
    traders.state_of(f)["volume"] = [2 * one]
    assert traders.workers_wanted(game.config, game.defs, f) == 2 * staff
    traders.state_of(f)["volume"] = [one]  # 規模 2 で 1 社分しか扱わなければ、人も 1 社分
    assert traders.workers_wanted(game.config, game.defs, f) == staff


def test_a_trader_expands_when_capacity_cuts_pay_and_the_switch_is_on(game, traded, monkeypatch):  # noqa: F811
    world = copy.deepcopy(traded[0])
    island, f = _trader(world, game)
    ctx = _context(game, world)
    _rich_owners(island)
    _missed_every_turn(game, f, 10**12)  # 引き合う輸入を扱える重さで取り逃し続けた
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", False)
    assert _expand(island, ctx, False) is None
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", True)
    assert _expand(island, ctx, True) is None  # 計画経済の島では建て増さない（第 1 版）
    site = _expand(island, ctx, False)
    assert site is not None and fac.expansion_of(site) == f.id
    assert site.ext.get("private_entry") and ledger.money(island, facility_entity(site.id)) > 0
    assert _expand(island, ctx, False) is None  # 工事中の商社は重ねて建て増さない
    assert fac.pending_expansions(island, f) == 1


def test_the_works_are_paid_by_the_owner_and_construction_loans(game, traded, monkeypatch):  # noqa: F811
    """2 版: 工事の代金は、工場の建て増しと同じく持ち主の出資と建設資金の融資で賄う。工事が済むと
    融資は商社へ移り、返し始めるターンが決まる。"""
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", True)
    world = copy.deepcopy(traded[0])
    island, f = _trader(world, game)
    ctx = _context(game, world)
    _roomy_banks(monkeypatch)
    _rich_owners(island)
    _missed_every_turn(game, f, 10**12)
    site = _expand(island, ctx, False)
    entity = facility_entity(site.id)
    [loan] = banks.loans_by_borrower(island, entity)
    amount = ledger.money(island, entity)  # 出資 ＋ 融資
    assert loan.purpose == banks.CONSTRUCTION
    share = banks.outstanding(island, loan) / amount
    assert abs(share - (1 - game.config.get("firms.equity_share"))) < 0.001
    assert loan.repay_from > ctx.turn + 10**8  # 工事の間は元金を返さない
    _merge_expansion(island, site, ctx)
    assert fac.size_of(f) == 2 and not banks.loans_by_borrower(island, entity)
    [moved] = [
        x
        for x in banks.loans_by_borrower(island, facility_entity(f.id))
        if x.purpose == banks.CONSTRUCTION
    ]
    assert moved is loan
    assert loan.repay_from == ctx.turn + 1 + game.config.get("loans.grace_turns")


def test_losses_that_eat_the_missed_profit_stop_the_loan(game, traded, monkeypatch):  # noqa: F811
    """融資の審査は、取り逃した儲けと直近の営業利益の平均の和で返せるかを見る。営業利益の記録が
    trade.entry_turns ターンそろうまでは建て増さない。"""
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", True)
    world = copy.deepcopy(traded[0])
    island, f = _trader(world, game)
    ctx = _context(game, world)
    _roomy_banks(monkeypatch)
    _rich_owners(island)
    _missed_every_turn(game, f, 10**9, margin=-(10**9))
    assert _expand(island, ctx, False) is None
    f.economy[traders.MARGINS] = [0] * (game.config.get("trade.entry_turns") - 1)
    assert _expand(island, ctx, False) is None
    f.economy[traders.MARGINS].append(0)
    assert _expand(island, ctx, False) is not None


def test_the_books_leave_the_margin_that_the_bank_looks_at(game, traded, monkeypatch):  # noqa: F811
    """建て増しの審査で見る稼ぎは、月を回して会計の段が書いた、商社の決算の営業利益（荷は買った値で
    数え、利子を引く前）。切なら書かず、差し押さえと持ち主・体制の替わりで消える。"""
    world = copy.deepcopy(traded[0])
    for island in world.islands.values():
        for f in island.facilities:
            f.economy.pop(traders.MARGINS, None)  # ここまでの月に書いた分
    turns = game.config.get("trade.entry_turns")
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", False)
    run(game, world, 1)
    assert not any(
        traders.MARGINS in f.economy for i in world.islands.values() for f in i.facilities
    )
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", True)
    seen = {}

    def note(w):
        for island in w.islands.values():
            books_of = {b.facility: b.items for b in island.books}
            for f in traders_of(island, game.config):
                seen.setdefault((island.id, f.id), []).append(
                    books.operating_margin(books_of[f.id])
                )

    run(game, world, turns + 1, note)
    checked = 0
    for island in world.islands.values():
        for f in island.facilities:
            kept = f.economy.get(traders.MARGINS)
            private = f.owner == OWNER_PRIVATE and not traders.is_planned(island)
            assert (kept is not None) == (is_trader(game.config, f) and private)
            if kept is None or len(seen[(island.id, f.id)]) <= turns:
                continue
            assert kept == seen[(island.id, f.id)][-turns:]
            assert traders.margin_average(game.config, f) == sum(kept) // turns
            checked += any(kept)
    assert checked
    island, f = _trader(world, game)
    kept = f.economy[traders.MARGINS]
    # 国営と計画経済の下での稼ぎは残さない（民営化や体制の変更の後の審査に混ぜない）
    for owner, plan in ((OWNER_STATE, {}), (OWNER_PRIVATE, {"prices": {"coal": 1}})):
        f.owner, island.ext["plan"] = owner, plan
        f.economy[traders.MARGINS] = list(kept)
        traders.keep_margin(island, game.config, f, 100)
        assert traders.MARGINS not in f.economy
    island.ext.pop("plan")
    traders.keep_margin(island, game.config, f, 100)
    assert f.economy[traders.MARGINS] == [100]
    failures.bankrupt(island, _context(game, world), f)
    assert traders.MARGINS not in f.economy


def test_the_missed_profit_counts_what_one_more_size_can_carry(game, traded):  # noqa: F811
    """建て増し 1 つで増えるのは 1 社分の力なので、それより多く取り逃していても 1 社分までに縮める。
    儲けからは増える人手の賃金を引き、残らなければ取り逃しに数えない。"""
    world = copy.deepcopy(traded[0])
    island, f = _trader(world, game)
    room = traders.capacity(game.config)
    f.economy["wage"] = 1000
    wages = game.defs.facilities[f.kind]["workers"] * 1000

    def count(load, profit, cost):
        return traders.one_more_size(island, game.defs, game.config, f, load, profit, cost)

    big = wages * 10
    assert count(room, big, 2 * big) == (big - wages, 2 * big)
    assert count(room // 2, big, 2 * big) == (big - wages // 2, 2 * big)  # 人は扱う重さの分だけ
    # 3 社分を取り逃しても、数えるのは 1 社分まで
    assert count(3 * room, 3 * big, 6 * big) == (big - wages, 2 * big)
    assert count(room, wages, big) == (0, 0)  # 賃金に消える
    assert count(0, 0, 0) == (0, 0)


def test_the_trader_waits_for_a_newly_opened_one(game, traded, monkeypatch):  # noqa: F811
    """2 社目が開いたら、荷を分けて運ぶのを trade.entry_turns ターン見てから建て増す（同じ取り逃しで
    参入と建て増しを重ねない）。建て増しを始めたら、取り逃した分は数え直す。"""
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", True)
    monkeypatch.setitem(game.config.raw["trade"], "trader_max_size", 4)
    world = copy.deepcopy(traded[0])
    island, f = _trader(world, game)
    ctx = _context(game, world)
    _roomy_banks(monkeypatch)
    _rich_owners(island)
    turns = game.config.get("trade.entry_turns")
    spot = trade_setup._office_spot(island, game.defs, game.config)
    new = trade_setup.open_trader(island, game.defs, game.config, spot, f.owner)
    assert new in traders_of(island, game.config, world.turn)
    _missed_every_turn(game, f, 10**12)
    assert _expand(island, ctx, False) is None
    traders.state_of(new)["volume"] = [0] * (turns - 1)
    assert _expand(island, ctx, False) is None
    traders.state_of(new)["volume"] = [0] * turns
    assert fac.expansion_of(_expand(island, ctx, False)) == f.id
    assert traders.missed_capacity(f) == []
    assert _expand(island, ctx, False) is None  # 規模の上限にまだ届かなくても、続けては始めない


def test_a_trader_does_not_expand_on_money_cuts_or_past_the_size_limit(game, traded, monkeypatch):  # noqa: F811
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", True)
    world = copy.deepcopy(traded[0])
    island, f = _trader(world, game)
    ctx = _context(game, world)
    _rich_owners(island)
    turns = game.config.get("trade.entry_turns")
    # 取り逃しが半分のターンに届かない（お金で買えなかった分は missed_cap に入らない）
    traders.state_of(f)["missed_cap"] = [[0, 0]] * (turns - turns // 2 + 1) + [[10**12, 1]] * (
        turns // 2 - 1
    )
    for other in traders_of(island, game.config, world.turn):
        if other is not f:
            traders.state_of(other)["missed_cap"] = []
    assert _expand(island, ctx, False) is None
    _missed_every_turn(game, f, 10**12)
    f.ext[fac.SIZE] = game.config.get("trade.trader_max_size")  # もう上限の規模
    assert _expand(island, ctx, False) is None


def test_capacity_cuts_are_kept_apart_from_money_cuts(game, traded):  # noqa: F811
    """扱える重さで取り逃した分（建て増しの根拠）は、お金で買えなかった分を含む取り逃しの一部。"""
    world = copy.deepcopy(traded[0])
    island = world.islands[1]
    for f in traders_of(island, game.config, world.turn):
        for item in traders.goods_of(f).values():
            if item.get("dir") == traders.IMPORT:
                item["m"] = item["m"] * 50 + 200 * QUANTITY_SCALE  # 扱える重さに収まらない量
    run(game, world, 1)
    for f in traders_of(island, game.config, world.turn):
        state = traders.state_of(f)
        assert len(state["missed_cap"]) == len(state["missed"])
        (cap_profit, cap_cost), (profit, cost) = state["missed_cap"][-1], state["missed"][-1]
        assert 0 <= cap_profit <= profit and 0 <= cap_cost <= cost


def _started_site(game, world, monkeypatch):  # noqa: F811
    """建て増しを始めた商社と工事。工事のお金はみな持ち主へ返して、払えるお金がない形にする。"""
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", True)
    _roomy_banks(monkeypatch)
    island, f = _trader(world, game)
    ctx = _context(game, world)
    _rich_owners(island)
    _missed_every_turn(game, f, 10**12)
    site = _expand(island, ctx, False)
    entity = facility_entity(site.id)
    ledger.pay(island, entity, household(OWNERS), ledger.money(island, entity), "dividend")
    return island, f, site


def test_the_trader_pays_what_its_works_cannot(game, traded, monkeypatch):  # noqa: F811
    """4 版: 工事のお金が次のターンの払い（利子・手元の資材で進める分の賃金・次に進める分の資材）に
    足りなければ、元の商社の余りから足りない分だけを移す。商社は自分の次の支払いと返済を残す。"""
    world = copy.deepcopy(traded[0])
    island, f, site = _started_site(game, world, monkeypatch)
    ctx = _context(game, world)
    trader, works = facility_entity(f.id), facility_entity(site.id)
    due = trade_setup._next_month(island, ctx, site)
    wages = fac.construction_labor(game.defs, site) * island.economy.average_wage
    assert due > banks.debt_service(island, works, ctx.turn) > 0  # 資材がまだないので賃金は無い
    ledger.create(
        island, trader, ledger.DEPOSIT, ledger.bank_of(island, trader), 10**12, "test_top_up"
    )
    before = ledger.money(island, trader)
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", False)
    assert trade_setup.cover_sites(island, ctx) == 0  # 切なら動かない
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", True)
    assert trade_setup.cover_sites(island, ctx) == due == ledger.money(island, works)
    assert ledger.money(island, trader) == before - due
    assert trade_setup.cover_sites(island, ctx) == 0  # 足りていれば移さない
    for good, qty in fac.step_materials(game.defs, site).items():
        stock.add(site.stock, good, qty, ctx.turn, game.defs.goods)
    assert trade_setup._next_month(island, ctx, site) >= due + wages  # 次は賃金と次の分の資材
    # 自分の次の支払いに要る分しか持たない商社と、返済の遅れている商社は出さない
    ledger.pay(island, trader, household(OWNERS), ledger.money(island, trader), "dividend")
    assert trade_setup.cover_sites(island, ctx) == 0
    ledger.create(
        island, trader, ledger.DEPOSIT, ledger.bank_of(island, trader), 10**12, "test_top_up"
    )
    [loan] = banks.loans_by_borrower(island, works)
    loan.borrower, loan.arrears = trader, 1
    assert trade_setup.cover_sites(island, ctx) == 0


def test_works_of_a_rich_trader_are_not_seized(game, traded, monkeypatch):  # noqa: F811
    """工事のお金が尽きても、元の商社がお金を持っていれば、利子の払いが遅れて工事だけが差し押さえに
    なることはない。補わなければ、loans.arrears_limit ターン遅れて倒産する。"""
    real = trade_setup.cover_sites

    def seized(cover):
        world = copy.deepcopy(traded[0])
        island, f, site = _started_site(game, world, monkeypatch)
        trader, at = facility_entity(f.id), fac.position(site)

        def cover_sites(there, ctx):
            if there.id == island.id:  # 配当や仕入れに使っても、商社はいつもお金を持っている
                ledger.pay(there, household(OWNERS), trader, 10**9, "firm_support")
            return real(there, ctx) if cover else 0

        monkeypatch.setattr(trade_setup, "cover_sites", cover_sites)
        trade_setup.cover_sites(island, _context(game, world))
        found = []

        def look(w):
            log = w.islands[1].log
            found.extend(e for e in log if e.kind == "facility_bankrupt")

        run(game, world, game.config.get("loans.arrears_limit") + 2, look)
        return len([e for e in found if (e.args["x"], e.args["y"]) == at])

    assert seized(cover=True) == 0
    assert seized(cover=False) == 1


def test_works_that_do_not_move_are_given_up(game, traded, monkeypatch):  # noqa: F811
    """資材や人手がなくて firms.abandon_turns ターン進まない建て増しの工事は、工場の工事と同じく
    やめる（FM-23）。元の商社は動き続け、取り逃した分を数え直してから次の建て増しを考える。"""
    world = copy.deepcopy(traded[0])
    island, f, site = _started_site(game, world, monkeypatch)
    ctx = _context(game, world)
    works = facility_entity(site.id)
    limit = game.config.get("firms.abandon_turns")
    _missed_every_turn(game, f, 10**12)  # 工事の間も取り逃しは続いた
    site.ext["stalled_turns"] = limit - 1
    EntryExit()._exits(island, ctx)
    assert site in island.facilities
    site.ext["stalled_turns"] = limit
    EntryExit()._exits(island, ctx)
    assert site not in island.facilities and f in island.facilities
    assert banks.loans_by_borrower(island, works) == []
    [entry] = [e for e in island.log if e.kind == "private_site_abandoned"]
    assert entry.args["facility"] == f.kind
    assert traders.missed_capacity(f) == []
    assert _expand(island, ctx, False) is None  # やめたターンに、同じ工事をまた始めない
    _missed_every_turn(game, f, 10**12)
    assert _expand(island, ctx, False) is not None


def test_works_wait_until_the_materials_can_be_bought(game, traded, monkeypatch):  # noqa: F811
    """工事の資材を島で誰も作らず、売りにも出ていない間は、建て増しを始めない（工場と同じ）。"""
    monkeypatch.setitem(game.config.raw["trade"], "trader_expand", True)
    world = copy.deepcopy(traded[0])
    island, f = _trader(world, game)
    ctx = _context(game, world)
    _roomy_banks(monkeypatch)
    _rich_owners(island)
    _missed_every_turn(game, f, 10**12)
    materials = set(game.defs.facilities[f.kind]["construction"]["materials"])
    made: set[str] = set()
    monkeypatch.setattr(EntryExit, "_supplied", staticmethod(lambda *args: made))
    stage = EntryExit()
    for on_sale in (materials - {min(materials)}, materials):
        island.economy.finance["supply"] = {g: [0, 5] for g in on_sale}
        site = _expand(island, ctx, False, lambda x: stage._works_supplied(island, ctx, x))
        assert (site is not None) == (on_sale == materials)

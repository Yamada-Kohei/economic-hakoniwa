"""契約と物の援助の荷の船（タブ 19 の SH-01〜SH-07 と SH-24。trade.contract_carriage が入のときだ
け）。

契約の荷は、船を手配する国（arranger。ふつうは買い手、物の援助は送る国）の自分の船、圏の市場の荷を
積み終わって空いているほかの国の船（運賃の安い順）、外国の船の順に載せます。貿易の段（_Round）から、
次の順で呼びます。

1. add_freight_dues（為替の段）: 自分の船に載らない残りの運賃の見込みを、代金と一緒に用意する
2. load_own（契約の段。圏の市場の前）: 自分の船に載る分を届ける。載らない残りのうち、代金と運賃の
   見込みを払いきれる分の荷・お金・港の枠・はしけの枠を取り分ける。取り分けないと、国庫直轄の商社が
   運賃の外貨を圏の買い物に使い、番号の後ろの契約が荷や港の枠を先に使ってしまう
3. finish（圏の市場の後）: 番号の若い契約から 1 つずつ、取り分けた分を戻し、空いた船と外国の船に、
   代金と運賃を払いきれる分だけ載せる。使わなかった分は、後ろの契約がすぐ使える。届かなかった量と
   わけは、ここで 1 回だけ記録する

運賃の見込み（expected）は、契約に毎ターン残す freight_log（[[運賃, 量], …]。契約の通貨。直近
trade.contract_carriage.freight_turns ターン）から出します。残すのは払えた額でなく、「自分の船に載ら
ない残りを、お金の限りを考えずに、その時に空いている船へ安い順に全部割り当てた時の運賃」です。払えた
額だけを残すと、払えない月に 0 が入って見込みが下がり、次の月も足りなくなって抜け出せません。
運賃と為替は毎ターン動くので、値段が 1 ターンに動ける幅（market.band）の余裕も足します。

買い手の港が混んで、着いた荷が沖で待っている間は、ほかの国の船を借りず、船も欲しがりません
（_jammed）。

足りない船（_count_short_ships）は、船を手配する国の海運業に数えます（SH-05）。その国が船を頼めない
間は、船が出払っていて貸せなかった国のうち、船を頼める 1 国に数え、その国の海運業が船を足します
（SH-24。_proxy）。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from hakoniwa_core import ledger, lots, stock
from hakoniwa_core.diplomacy import war
from hakoniwa_core.economy import entity_of, funds
from hakoniwa_core.military import naval
from hakoniwa_core.modules.trade.common import FOREIGN, ForeignCarrier, gov_payer
from hakoniwa_core.state import IslandState
from hakoniwa_core.trade import (
    blocs,
    contracts,
    lighters,
    one_way_turns,
    policy,
    ports_of,
    ships,
    unit_weight,
    weight,
)
from hakoniwa_core.trade import cells as route_cells
from hakoniwa_core.trade import fx as fxrates
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.trade.contracts import CARRIED, FREIGHT_LOG, SHIP_CALL
from hakoniwa_core.units import BASIS, QUANTITY_SCALE, money_of, part, qty_for, to_basis

if TYPE_CHECKING:
    from hakoniwa_core.modules.trade import _Round


@dataclass
class _Ship:
    """契約の荷を載せる船の候補。"""

    carrier: IslandState | ForeignCarrier
    room: int  # 載せられる量（1000 分の 1 単位）
    freight: Callable[[int], int]  # 量 → 運賃（契約の通貨）
    rate: int | None = None  # この国の船を使う時に、契約の通貨に置くレート（もうあれば None）
    hired: bool = True  # 運賃を払って借りる船か（手配する国の自分の船なら偽）


_Loads = list[tuple[_Ship, int, int]]  # [(船, 量, 運賃)]


@dataclass
class _Job:
    """このターンに届ける契約 1 つ。"""

    c: dict[str, Any]
    seller: IslandState
    buyer: IslandState
    arranger: IslandState  # 船を手配して運賃を払う国（SH-02）
    want: int  # このターンに届ける量
    lot: int
    blocked: bool = False  # 封鎖に止められた
    blockade_by: int | None = None  # 入札の契約を止めた封鎖の持ち主
    own_room: int = 0  # 1 回目に見た、手配する国の自分の船に載せられる量
    own: int = 0  # 1 回目に自分の船で出した量
    loads: list[list[int]] = field(default_factory=list)  # 画面に出す内訳（CARRIED）
    # 船を待つ間に取り分けた物（SH-04）
    goods: int = 0
    load: int = 0  # 積む港の枠（重さ）
    landing: int = 0  # はしけで揚げる枠（重さ）
    money: list[tuple[IslandState, int]] = field(default_factory=list)  # (国, 契約の通貨の額)

    @property
    def by_seller(self) -> bool:
        return self.arranger is self.seller

    @property
    def sold(self) -> bool:
        """売り手が払う運賃を、売る荷の費用（国の倉庫の仕入れ）に数えるか。売り上げのない物の援助の
        運賃は、送る国の消費（SH-02）。"""
        return self.by_seller and not self.c.get("aid")


def _most(top: int, lot: int, fits: Callable[[int], bool]) -> int:
    """top までの lot の倍のうち、fits を満たす一番多い量（fits は、量が増えると満たしにくく
    なる）。"""
    top = lots.floor(top, lot)
    if top <= 0 or fits(top):
        return max(0, top)
    low, high = 0, top // lot  # low は満たし、high は満たさない
    while high - low > 1:
        middle = (low + high) // 2
        if fits(middle * lot):
            low = middle
        else:
            high = middle
    return low * lot


def _share(amount: int, qty: int, whole: int) -> int:
    """whole を運ぶ運賃が amount の時の、qty を運ぶ運賃（切り上げ。少なく見て運べないより、多く用意
    して戻すほうがよい）。"""
    return -(-amount * qty // whole)


class ContractCarriage:
    """貿易の段の 1 回（round_）の中で、契約の荷を船に載せる。"""

    def __init__(self, round_: _Round) -> None:
        self.round = round_
        self.jobs: list[_Job] = []
        # (島, 財) → 船を待つ契約のために取り分けた、国の倉庫の荷
        self.held_goods: dict[tuple[int, str], int] = {}
        # 島 → 燃料がなくて空いている自分の船のうち、「燃料があれば運べた」と数えた分（船の重さ）
        self.unfueled: dict[int, int] = {}
        # 島 → 着いたのに港で下ろしきれず、沖で待っている荷の重さ（初めて見る時に 1 度だけ数える）
        self.offshore: dict[int, int] | None = None
        # 島 → 船を頼めないか・自分の造船所に頼んで船を増やせるか（SH-24。注文は市場の段で済んでい
        # て、この段の間は変わらない）
        self.cannot_order: dict[int, bool] = {}
        self.can_add: dict[int, bool] = {}

    # --- 船を手配する国と、候補の船 --------------------------------------------------------

    def arranger(self, c: dict[str, Any], seller: IslandState, buyer: IslandState) -> IslandState:
        """船を手配して運賃を払う国（SH-02）。"""
        by = contracts.carriage_of(c, self.round.config)
        return seller if by == contracts.BY_SELLER else buyer

    def _jammed(self, buyer: IslandState) -> bool:
        """買い手の港で、1 ターンに積み下ろしできる重さより多い荷が、下ろしきれずに沖で待っている
        か。待つ荷を運んだ船は、下ろし終わるまで次の荷に使えない。このターンの荷下ろし
        （_Round._unload）の後に見る。はしけの島は、待つ荷が増える前に積むのを止める
        （_Round._landing_room）ので見ない。"""
        r = self.round
        if not ports_of(buyer, r.config):
            return False
        if self.offshore is None:
            self.offshore = {}
            for s in r.state["shipments"]:
                if s["arrive"] <= r.turn:
                    self.offshore[s["to"]] = self.offshore.get(s["to"], 0) + s["load"]
        room = ships.island_capacity(buyer, r.config) * QUANTITY_SCALE
        return self.offshore.get(buyer.id, 0) > room

    def _lenders(
        self, seller: IslandState, buyer: IslandState, arranger: IslandState, good: str
    ) -> list[IslandState]:
        """船を貸せる国: 契約の相手の国と、どちらかと同じ圏の国のうち、船を貸す命令の国。どちらかと
        戦っている国と、その財を禁輸している国と、船が沈められうる国（SH-07）は除く（圏の荷の船と同
        じ。_Round._carriage）。買い手の港が混んでいる間は、どの国も貸さない（貸した船が沖で待ち続け
        る）。"""
        r = self.round
        if self._jammed(buyer):
            return []
        ends = (buyer.id, seller.id)
        ids = set(ends)
        for bloc in blocs.blocs(r.world):
            if any(end in bloc["members"] for end in ends):
                ids.update(bloc["members"])
        ids.discard(arranger.id)
        out = []
        for i in sorted(ids):
            if i not in r.islands or not r.world.islands[i].policy.lend_ships:
                continue
            if any(i != end and war.fighting(r.world, i, end, r.turn) for end in ends):
                continue
            if any(policy.blocked(r.world, i, end, good) for end in ends):
                continue
            if r._exposed(r.world.islands[i], buyer, seller):
                continue
            out.append(r.world.islands[i])
        return out

    def _rate_of(self, island: IslandState, currency: int) -> int:
        """島から見た通貨 currency のレート。その通貨を使ったことのない国は、発行した国から見たレー
        トの逆数、両方が使っている別の通貨を通したレート、賃金の比の順に出す（今のままだと、レートの
        ない通貨を 1 対 1 と見て、運賃を間違えて比べてしまう）。"""
        if fxrates.has_rate(island, currency):
            return fxrates.rate(island, currency)
        issuer = self.round.world.islands[currency]
        if fxrates.has_rate(issuer, island.id):
            return fxrates.inverse(fxrates.rate(issuer, island.id))
        through = fxrates.cross(self.round.world, island, currency)
        return max(1, through) if through else fxrates.initial_rate(island, issuer)

    def _lent(self, job: _Job, carrier: IslandState) -> _Ship:
        """ほかの国の船（空いている分だけ）。"""
        r, good, currency = self.round, job.c["good"], job.c["currency"]
        known = fxrates.has_rate(carrier, currency)
        rate = self._rate_of(carrier, currency)

        def freight(qty: int) -> int:
            own = r._freight(carrier, job.buyer, job.seller, weight(r.defs, good, qty))
            return own if carrier.id == currency else own * BASIS // max(1, rate)

        room = lots.floor(r._room_on(carrier, job.buyer, job.seller, good), job.lot)
        return _Ship(carrier, room, freight, None if known else rate)

    def _foreign(self, job: _Job) -> _Ship:
        """外国の船（FX-88。お金さえ払えばいつでも借りられる）。"""
        r, good, currency = self.round, job.c["good"], job.c["currency"]

        def freight(qty: int) -> int:
            own = r._foreign_carrier_freight(
                job.buyer, job.seller, weight(r.defs, good, qty), job.arranger
            )
            if job.arranger.id == currency:
                return own
            return fxrates.to_foreign(job.arranger, currency, own)

        return _Ship(FOREIGN, 10**15, freight)

    def _hired(self, job: _Job, qty: int) -> list[_Ship]:
        """自分の船の次に当てる船（SH-01）: 空いているほかの国の船を、量 qty を運ぶ運賃の安い順（同
        じなら積む港に近い順、島の番号の順）に並べ、外国の船を最後に置く。外国の船より高い船は使わな
        い。"""
        r = self.round
        if qty <= 0 or not r._dock(job.buyer):
            return []
        foreign = self._foreign(job) if r._foreign_on() else None
        ceiling = foreign.freight(qty) if foreign is not None else None
        rows = []
        for carrier in self._lenders(job.seller, job.buyer, job.arranger, job.c["good"]):
            ship = self._lent(job, carrier)
            if ship.room <= 0:
                continue
            freight = ship.freight(qty)
            if ceiling is None or freight <= ceiling:
                rows.append(((freight, route_cells(carrier, job.seller), carrier.id), ship))
        rows.sort(key=lambda row: row[0])
        return [ship for _, ship in rows] + ([foreign] if foreign is not None else [])

    def _own(self, job: _Job) -> _Ship:
        """手配する国の自分の船。運賃は、代金とほかの船の運賃を払った後に、自国の海運業へ自国の通貨で
        払えるだけ払う（今までどおり。お金が島の中を回るだけで、外貨はいらない）ので、0 と置く。"""
        r = self.round
        room = 0
        if r._dock(job.buyer):  # 売り手の船でも、買い手に荷を下ろす所がなければ運べない
            room = r._room_on(job.arranger, job.buyer, job.seller, job.c["good"])
        return _Ship(job.arranger, lots.floor(room, job.lot), lambda qty: 0, hired=False)

    @staticmethod
    def _assign(
        ships_: list[_Ship], top: int, lot: int, fits: Callable[[int, int], bool] | None = None
    ) -> tuple[_Loads, bool]:
        """量 top までを ships_ の順に割り当てる。fits（量の合計, 運賃の合計）が真になる一番多い量ま
        で（お金の限り。渡さなければ限りを考えない）。0 に丸まる運賃は 1 と見る（お金の全くない国
        が、0.001 トンの荷を毎ターン借りた船で運ばない）。返すのは割り当てと、お金で止まったか。

        船は運賃の安い順なので、払った後に残るお金は、荷が増えるにつれて（運賃込みの代金のほうが高
        い船の間は）増えてから減る。売り手の国庫に足りない取り置きがあると、1 隻目の荷の代金だけで
        は穴が埋まらず、2 隻目まで載せれば払えることがあるので、払いきれる最後の船まで載せる。"""
        rows: list[tuple[_Ship, int]] = []
        total = 0
        for ship in ships_:
            want = lots.floor(min(top - total, ship.room), lot)
            if want > 0:
                rows.append((ship, want))
                total += want
        whole = [(ship, qty, ship.freight(qty)) for ship, qty in rows]
        if fits is None:
            return whole, False
        before = [(0, 0)]  # n 隻目までに載せた荷と、その運賃
        for ship, qty, cost in whole:
            load, paid = before[-1]
            before.append((load + qty, paid + (max(1, cost) if ship.hired else 0)))
        last = max(n for n, (load, paid) in enumerate(before) if n == 0 or fits(load, paid))
        loads = whole[:last]
        if last == len(whole):
            return loads, False
        ship, want = rows[last]
        load, paid = before[last]

        def enough(qty: int) -> bool:
            return fits(load + qty, paid + (max(1, ship.freight(qty)) if ship.hired else 0))

        got = _most(want, lot, enough)
        if got > 0:
            loads.append((ship, got, ship.freight(got)))
        return loads, True

    # --- 運賃の見込み（SH-03） --------------------------------------------------------------

    def expected(self, job: _Job, qty: int) -> int:
        """量 qty を、自分の船のほかの船で運ぶ運賃の見込み（契約の通貨）: いつもの運賃（_usual）に、
        値段が 1 ターンに動ける幅（market.band）の余裕を足す。運賃と為替は毎ターン動くので、前のター
        ンと同じ額だけを用意すると、上がり続ける間、毎月少しずつ荷が残る。余ったお金は、次のターンに
        使う。"""
        if qty <= 0:
            return 0
        usual = self._usual(job, qty)
        return usual + part(usual, to_basis(self.round.config.get("market.band")))

    def _usual(self, job: _Job, qty: int) -> int:
        """量 qty を運ぶいつもの運賃: 直近の平均と前のターンの高いほう。記録がなければ外国の船の運
        賃、外国の船が来ない設定なら候補の一番高い船の運賃。"""
        log = job.c.get(FREIGHT_LOG) or []
        whole = sum(q for _, q in log)
        if whole > 0:
            amount, units = log[-1]
            average = _share(sum(a for a, _ in log), qty, whole)
            return max(average, _share(amount, qty, units)) if units > 0 else average
        if self.round._foreign_on():
            return max(1, self._foreign(job).freight(qty))
        lenders = self._lenders(job.seller, job.buyer, job.arranger, job.c["good"])
        return max((self._lent(job, o).freight(qty) for o in lenders), default=1)

    def _keep_freight(self, job: _Job, hired: list[_Ship]) -> None:
        """自分の船に載らない残りを、お金の限りを考えずに全部割り当てた時の運賃を、契約に残す。"""
        log = job.c.get(FREIGHT_LOG)
        need = max(0, job.want - job.own_room)
        loads, _ = self._assign(hired, need, job.lot)
        qty = sum(q for _, q, _ in loads)
        if qty <= 0 and (need > 0 or not log):
            return  # 当てる船が 1 隻もなかったか、いつも自分の船で足りる契約。記録は変えない
        turns = self.round.config.get("trade.contract_carriage.freight_turns")
        kept = [*(log or []), [sum(cost for _, _, cost in loads), qty]][-turns:]
        if any(q > 0 for _, q in kept):
            job.c[FREIGHT_LOG] = kept
        else:
            job.c.pop(FREIGHT_LOG, None)

    def add_freight_dues(
        self, active: list[dict[str, Any]], dues: dict[int, dict[int, int]]
    ) -> dict[tuple[int, int], int]:
        """為替の段で用意する外貨 dues（島 → 通貨 → 額。契約の代金）に、自分の船に載らない残りの運
        賃の見込みを足す。売り手が手配する契約は、受け取る代金から同じターンに運賃を払えるので、代金
        で足りない分だけ。自分の船の空きは、番号の若い契約から仮に割り当てる。(島, 通貨) → 運賃（為
        替の市場の厚みに足す額。足さないと、買う額だけ増えて薄い市場で値が動きすぎる）を返す。"""
        r = self.round
        used: dict[int, tuple[int, int]] = {}  # 島 → 仮に割り当てた自分の船（_room_on の used）
        freights: dict[tuple[int, int], int] = {}
        for c in active:
            if c["seller"] not in r.islands or c["buyer"] not in r.islands:
                continue
            seller, buyer = r.world.islands[c["seller"]], r.world.islands[c["buyer"]]
            good, currency = c["good"], c["currency"]
            if unit_weight(r.defs, good) <= 0 or not r._dock(buyer):
                continue
            if policy.blocked(r.world, seller.id, buyer.id, good):
                continue
            if naval.blocked(r.world, r.defs, r.config, r.turn, buyer.id, seller.id, good):
                continue
            arranger = self.arranger(c, seller, buyer)
            mine = used.get(arranger.id, (0, 0))
            own = min(c["qty"], r._room_on(arranger, buyer, seller, good, mine))
            if own > 0:
                held = r._held_by(buyer, seller, weight(r.defs, good, own))
                trip = 2 * one_way_turns(r.config, buyer, seller)
                used[arranger.id] = (mine[0] + held, mine[1] + held * trip)
            rest = c["qty"] - own
            if rest <= 0 or arranger.id == currency:  # 自国の通貨で払うなら、外貨はいらない
                continue
            job = _Job(c, seller, buyer, arranger, c["qty"], 1)
            freight = self.expected(job, rest)
            due = freight
            if job.by_seller:
                due = max(0, freight - money_of(c["price"], c["qty"]))
            if due > 0:
                row = dues.setdefault(arranger.id, {})
                row[currency] = row.get(currency, 0) + due
            key = (arranger.id, currency)
            freights[key] = freights.get(key, 0) + freight
        return freights

    # --- 使える物とお金（取り分けた分を除く） ------------------------------------------------

    def _goods_left(self, seller: IslandState, good: str) -> int:
        have = stock.total(seller.warehouse, good)
        return max(0, have - self.held_goods.get((seller.id, good), 0))

    def _port_left(self, job: _Job) -> int:
        r, good = self.round, job.c["good"]
        return min(r._port_room(job.seller, good), r._landing_room(job.buyer, good))

    def _purse(self, island: IslandState, currency: int, coming: int = 0) -> int:
        """政府が契約の荷に払えるお金（契約の通貨）。coming は、払う前に受け取る代金（売り手が運ぶ
        契約）。"""
        if island.id == currency:
            return funds.available(island, gov_payer(), extra=coming)
        return self.round._fx_left(island, ledger.GOV, currency) + coming

    def _port_fee(self, job: _Job, qty: int) -> int:
        """売り手が、運賃と同じお金（自国の通貨の国庫）から先に払う、積む港の使用料。契約の通貨が外貨
        の契約と、お金の動かない国庫直轄の港の分は 0。"""
        r, seller = self.round, job.seller
        if seller.id != job.c["currency"]:
            return 0
        ports = ports_of(seller, r.config)
        if not ports:
            return 0
        fee = ships.fee_for(seller, r.config, weight(r.defs, job.c["good"], qty))
        shares = ships.split_by_capacity(r.config, ports, fee)
        return sum(share for port, share in shares if entity_of(r.config, port) != ledger.GOV)

    def _reserve(self, job: _Job, qty: int, money: list[tuple[IslandState, int]]) -> None:
        """船を待つ荷 qty と、その代金と運賃を取り分ける（SH-04）。"""
        r, good, currency = self.round, job.c["good"], job.c["currency"]
        if qty <= 0:
            return
        key = (job.seller.id, good)
        job.goods = qty
        self.held_goods[key] = self.held_goods.get(key, 0) + qty
        job.load = weight(r.defs, good, qty)
        r.islands[job.seller.id].port_used += job.load
        if lighters(job.buyer, r.config):
            job.landing = job.load
            r.islands[job.buyer.id].landing += job.landing
        for island, amount in money:
            if amount <= 0:
                continue
            if island.id == currency:
                funds.commit(island, gov_payer(), amount)
            else:
                held = (island.id, currency)
                r.held_fx[held] = r.held_fx.get(held, 0) + amount
            job.money.append((island, amount))

    def _release(self, job: _Job) -> None:
        """取り分けた分を戻す。"""
        r, currency = self.round, job.c["currency"]
        if job.goods > 0:
            self.held_goods[(job.seller.id, job.c["good"])] -= job.goods
            r.islands[job.seller.id].port_used -= job.load
            r.islands[job.buyer.id].landing -= job.landing
        for island, amount in job.money:
            if island.id == currency:
                funds.release(island, gov_payer(), amount)
            else:
                r.held_fx[(island.id, currency)] -= amount
        job.goods = job.load = job.landing = 0
        job.money = []

    # --- 1 回目: 圏の市場の前 ---------------------------------------------------------------

    def load_own(self, c: dict[str, Any], seller: IslandState, buyer: IslandState) -> None:
        """自分の船に載る分を今までどおり届け、残りの分の荷とお金を取り分けて、船を待たせる。"""
        r, good, currency = self.round, c["good"], c["currency"]
        if unit_weight(r.defs, good) <= 0:  # 船のいらない財（輸送船は自分で航海して届く）
            r._fulfil(c, seller, buyer)
            return
        want, lot = r._due_now(c)
        job = _Job(c, seller, buyer, self.arranger(c, seller, buyer), want, lot)
        self.jobs.append(job)
        job.blocked, job.blockade_by = r._blockade(c, seller, buyer)
        if job.blocked:
            return
        own = self._own(job)
        job.own_room = own.room
        price = c["price"]
        top = min(want, own.room, self._goods_left(seller, good), self._port_left(job))
        if price > 0:
            top = min(top, qty_for(self._purse(buyer, currency), price))
        job.own = lots.floor(max(0, top), lot)
        self._deliver(job, [(own, job.own, 0)])
        self._wait(job)

    def _wait(self, job: _Job) -> None:
        """自分の船に載らない残りのうち、代金と運賃の見込みを払いきれる分を取り分ける。代金だけで見て
        取り分けると、運賃を払えずに毎月流れる契約が、荷とお金と港の枠を毎月ふさぐ。"""
        r, price, currency = self.round, job.c["price"], job.c["currency"]
        rest = job.want - job.own
        if rest <= 0 or not r._dock(job.buyer):
            return
        top = min(rest, self._goods_left(job.seller, job.c["good"]), self._port_left(job))
        if not r._foreign_on():  # 外国の船が来ない設定では、今空いている船に載る分まで
            top = min(top, sum(ship.room for ship in self._hired(job, rest)))
        if top <= 0:
            return
        have = self._purse(job.buyer, currency)
        if job.by_seller:
            # 買い手の代金の限りは先に掛ける。売り手の国庫に足りない取り置きがあると、量が多いほど
            # 代金で穴が埋まって払いやすくなるので、買い手の限りと一緒に探すと 0 まで下がる
            if price > 0:
                top = min(top, qty_for(have, price))

            def costs(qty: int) -> int:
                return self.expected(job, qty) + self._port_fee(job, qty)

            def fits(qty: int) -> bool:
                return costs(qty) <= self._purse(job.seller, currency, money_of(price, qty))

            qty = _most(top, job.lot, fits)
            due = money_of(price, qty)
            money = [(job.buyer, due), (job.seller, max(0, costs(qty) - due))]
        else:

            def fits(qty: int) -> bool:
                return money_of(price, qty) + self.expected(job, qty) <= have

            qty = _most(top, job.lot, fits)
            money = [(job.buyer, money_of(price, qty) + self.expected(job, qty))]
        self._reserve(job, qty, money)

    # --- 2 回目: 圏の市場の後 ---------------------------------------------------------------

    def finish(self) -> None:
        """番号の若い契約から、取り分けた分を戻し、空いた船と外国の船に載せて、不足を記録する。"""
        for job in self.jobs:
            kept = job.goods
            self._release(job)
            self._complete(job, kept)
        self.jobs = []

    def _complete(self, job: _Job, kept: int) -> None:
        """kept は、積む港とはしけの枠を取り分けてあった量。圏の荷の重さは荷ごとに 0.001 トンまで
        切り上がり、枠の残りがその分だけ減ることがあるので、取り分けた量までは枠があると見る。"""
        r, c = self.round, job.c
        rest = job.want - job.own
        limits = {"goods": job.own + lots.floor(self._goods_left(job.seller, c["good"]), job.lot)}
        payers = {"ships": job.arranger}  # わけ → お金か船の足りなかった国
        if job.blocked:
            limits["blockade"] = 0
        else:
            hired = self._hired(job, rest)
            self._keep_freight(job, hired)
            if rest > 0:
                dock = r._dock(job.buyer)
                line = [self._own(job), *hired] if dock else []
                self._money_limits(job, line, rest, limits, payers)
                # 荷を下ろす港がない（はしけで揚げきれない分も）のは、だれの船でも買い手のわけ
                landing = max(kept, r._landing_room(job.buyer, c["good"])) if dock else 0
                limits["dock"] = job.own + lots.floor(landing, job.lot)
                if dock and (not hired or hired[-1].carrier is not FOREIGN):
                    limits["ships"] = job.own + sum(ship.room for ship in line)
                port = max(kept, r._port_room(job.seller, c["good"]))
                limits["port"] = job.own + lots.floor(port, job.lot)
                top = min(rest, min(limits.values()) - job.own)
                loads, _ = self._assign(line, top, job.lot, self._payable(job))
                self._deliver(job, loads)
                self._count_short_ships(job, loads, limits)
        done = sum(qty for _, qty, _ in job.loads)
        c["short"] = job.want - done
        if done < job.want:
            why = min(limits, key=lambda k: limits[k])
            if done < limits[why]:  # 見込んだ量の運賃を払いきれなかった（端の丸めと、国庫の穴）
                if why not in ("money", "fx") or payers[why] is not job.arranger:
                    why = "freight"
                limits[why], payers[why] = done, job.arranger
            r._note_short(c, job.seller, job.buyer, job.want - done, why, payers.get(why))
            if c.get("tender"):
                r.tenders.record_short(c, job.want, limits, job.blockade_by, job.by_seller)
        if job.loads:
            c[CARRIED] = {"turn": r.turn, "loads": job.loads}
        else:
            c.pop(CARRIED, None)
        call = c.get(SHIP_CALL)
        if call is not None and r.turn - call["turn"] >= r.config.get("trade.cost_turns"):
            c.pop(SHIP_CALL)  # しばらく数えていない: 次に足りなくなったら、選び直す

    def _payable(self, job: _Job) -> Callable[[int, int], bool]:
        """荷の量と運賃の合計を、代金を払う買い手と、運賃を払う手配する国が払いきれるか。"""
        price, currency = job.c["price"], job.c["currency"]
        have = self._purse(job.buyer, currency)
        if not job.by_seller:
            return lambda qty, freight: money_of(price, qty) + freight <= have
        freight_fits = self._seller_pays(job)
        return lambda qty, freight: money_of(price, qty) <= have and freight_fits(qty, freight)

    def _seller_pays(self, job: _Job) -> Callable[[int, int], bool]:
        """売り手が、手持ちと受け取る代金で、運賃と積む港の使用料を払いきれるか。"""
        price, currency = job.c["price"], job.c["currency"]
        return lambda qty, freight: (
            freight + self._port_fee(job, qty)
            <= self._purse(job.seller, currency, money_of(price, qty))
        )

    def _money_limits(
        self,
        job: _Job,
        line: list[_Ship],
        rest: int,
        limits: dict[str, int],
        payers: dict[str, IslandState],
    ) -> None:
        """お金で止まる量を、わけ（代金 money・運賃 freight・外貨を買えなかった fx）を付けて limits
        に入れる。わけは、外貨が足りなくても国庫の自国通貨なら足りる時は fx、代金だけで削れる量のほ
        うが運賃を足して削れる量より多い（か同じ）時は money、ほかは freight。"""
        price, currency = job.c["price"], job.c["currency"]
        need = sum(cost for _, _, cost in self._assign(line, rest, job.lot)[0])
        due = money_of(price, rest)

        def note(why: str, qty: int, payer: IslandState) -> None:
            if qty < limits.get(why, 10**15):
                limits[why], payers[why] = qty, payer

        def in_own_money(island: IslandState, have: int, amount: int) -> bool:
            """外貨は足りないが、国庫の自国通貨なら足りるか（足りないのは、外貨を買えなかったため）。"""
            if island.id == currency:
                return False
            own = funds.available(island, gov_payer())
            return have + fxrates.to_foreign(island, currency, own) >= amount

        have = self._purse(job.buyer, currency)
        paid = rest if price <= 0 else lots.floor(min(rest, qty_for(have, price)), job.lot)
        if job.by_seller:
            if paid < rest:
                why = "fx" if in_own_money(job.buyer, have, due) else "money"
                note(why, job.own + paid, job.buyer)
            loads, cut = self._assign(line, rest, job.lot, self._seller_pays(job))
            if cut:
                mine = self._purse(job.seller, currency, due)
                why = "fx" if in_own_money(job.seller, mine, need) else "freight"
                note(why, job.own + sum(q for _, q, _ in loads), job.seller)
            return
        loads, cut = self._assign(line, rest, job.lot, self._payable(job))
        if cut:
            got = sum(q for _, q, _ in loads)
            if in_own_money(job.buyer, have, due + need):
                why = "fx"
            else:
                why = "money" if rest - paid >= paid - got else "freight"
            note(why, job.own + got, job.buyer)

    def _deliver(self, job: _Job, loads: _Loads) -> None:
        """荷を国の倉庫から出し、代金を払い、船ごとに出す。借りた船の運賃を先に払い、自分の船には残りの
        お金で払えるだけ払う。"""
        r, c = self.round, job.c
        good, currency = c["good"], c["currency"]
        loads = [(ship, qty, freight) for ship, qty, freight in loads if qty > 0]
        if not loads:
            return
        cargo = [
            (ship, qty, freight, stock.take_batches(job.seller.warehouse, good, qty))
            for ship, qty, freight in loads
        ]
        r._settle_contract(c, job.seller, job.buyer, sum(qty for _, qty, _ in loads))
        cargo.sort(key=lambda row: row[0].carrier is job.arranger)
        for ship, qty, freight, batches in cargo:
            carrier = ship.carrier
            if isinstance(carrier, IslandState) and ship.rate is not None:
                fxrates.rates(carrier).setdefault(str(currency), ship.rate)
            paid = r._ship(
                job.seller,
                job.buyer,
                good,
                batches,
                None,
                ledger.GOV,
                "contract",
                c["id"],
                delivery=contracts.delivery_of(c),
                currency=currency,
                carrier=carrier,
                arranger=job.arranger,
                sold=job.sold,
            )
            if not ship.hired:  # 自分の船には、残りのお金で払えた分だけ
                freight = fxrates.to_foreign(job.arranger, currency, paid)
            job.loads.append([carrier.id, qty, freight])

    def _count_short_ships(self, job: _Job, loads: _Loads, limits: dict[str, int]) -> None:
        """「船が足りない」を数える（SH-05）: 外国の船に回した分と、船がなくて運べなかった分だけを
        数える。ほかの国の空いた船で運べた分や、お金・荷・港が足りずに残った分は、船を買っても直らな
        い。燃料があれば自分の空いた船で運べた分も同じ（足りないのは燃料）。港のない島も、船では直ら
        ないので数えない。買い手の港が混んでいる間の荷も数えない（船を足しても、沖で待つ船が増えるだ
        け）。

        数えるのは手配する国の海運業。その国が船を頼めない間は、代わりに船を足す国（_proxy。SH-24）
        に数え、手配する国には「足りない」の印だけを残す（印だけなら、頼むのは 1 隻まで）。海運業の
        ない国には、再参入の合図（W-308）に使う荷の重さも残す。"""
        r, arranger, good = self.round, job.arranger, job.c["good"]
        missing = sum(qty for ship, qty, _ in loads if ship.carrier is FOREIGN)
        if "ships" in limits and min(limits, key=lambda k: limits[k]) == "ships":
            missing += job.want - limits["ships"]
        if missing <= 0 or r._port(arranger) is None or self._jammed(job.buyer):
            return
        counted = self.unfueled.get(arranger.id, 0)
        idle = r._room_on(arranger, job.buyer, job.seller, good, (counted, 0), fueled=True)
        idle = lots.floor(min(idle, missing), job.lot)
        if idle > 0:
            held = r._held_by(job.buyer, job.seller, weight(r.defs, good, idle))
            self.unfueled[arranger.id] = counted + held
            missing -= idle
        if missing <= 0:
            return
        r.islands[arranger.id].ship_short = True
        proxy = self._proxy(job, missing) if self._cannot_order(arranger) else None
        if proxy is not None:
            r.islands[proxy.id].ship_short = True
            load = r._short_load(job.buyer, job.seller, good, missing, proxy)
            job.c[SHIP_CALL] = {"by": proxy.id, "turn": r.turn, "load": load}
        if proxy is None or r._shipping(arranger) is None:
            r._short_load(job.buyer, job.seller, good, missing, arranger)

    # --- 船を頼めない国の代わりに、船を足す国（SH-24） ------------------------------------------

    def _cannot_order(self, island: IslandState) -> bool:
        found = self.cannot_order.get(island.id)
        if found is None:
            r = self.round
            found = ship_orders.cannot_order(island, r.config, r.turn)
            self.cannot_order[island.id] = found
        return found

    def _can_add(self, island: IslandState) -> bool:
        found = self.can_add.get(island.id)
        if found is None:
            r = self.round
            found = r._port(island) is not None and ship_orders.can_add_ships(
                island, r.defs, r.config, r.turn
            )
            self.can_add[island.id] = found
        return found

    def _proxy(self, job: _Job, missing: int) -> IslandState | None:
        """手配する国が船を頼めない間、足りない船 missing を数える 1 国（SH-24。なければ None）: 船
        が出払っていて貸せなかった国のうち、自分の造船所に船を頼めて、運賃が外国の船より高くない国。
        空いた船が燃料切れで残っている国は、足りないのが燃料なので除く。何か国もが同じ荷を見て一斉に
        頼まないよう、契約ごとに 1 国だけ。前に数えた国が合う間は替えない（毎月替えると、どの国の記
        録も半分に届かず、だれも頼まない）。替える時は、すぐ船を増やせそうな国を先に、運賃の安い順
        （同じなら積む港に近い順、島の番号の順）。"""
        r, good = self.round, job.c["good"]
        ceiling = self._foreign(job).freight(missing) if r._foreign_on() else None
        rows = []
        for o in self._lenders(job.seller, job.buyer, job.arranger, good):
            if not self._can_add(o) or ships.idle(r.config, r._shipping(o)):
                continue
            freight = self._lent(job, o).freight(missing)
            if ceiling is None or freight <= ceiling:
                rows.append((freight, route_cells(o, job.seller), o.id))
        if not rows:
            return None
        last = (job.c.get(SHIP_CALL) or {}).get("by")
        if any(row[2] == last for row in rows):
            return r.world.islands[last]

        def rank(row: tuple[int, int, int]) -> tuple[bool, tuple[int, int, int]]:
            o = r.world.islands[row[2]]
            return not ship_orders.ready_to_add(o, r.defs, r.config, r.turn), row

        return r.world.islands[min(rows, key=rank)[2]]

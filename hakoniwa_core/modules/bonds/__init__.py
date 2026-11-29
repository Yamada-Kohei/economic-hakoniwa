"""国債の段（フェーズ2-2）: 利払いと償還（払えなければ債務不履行）、入札と売れ残りの引き受け、
国債の売買の市場。

1. 区分ごとの利回り（economy.finance["yields"]）を、前のターンからの政策金利の動きだけ動かす。
2. 命令 set_bond_payment で支払いを止めていれば、すべての銘柄を不履行にする。
3. 満期の銘柄のうち中央銀行の持ち分は、同じ期間の新しい国債に乗り換える（現実の中央銀行と同じ。
   独立していても乗り換える。持ち分を返すお金で世の中のお金が減り、借り換えの入札が一度に大きく
   ならないように）。
4. 今のターンの利払いと償還に国庫が足りなければ、足りない分を入札で発行する（借り換え）。借り換えで
   売れ残った分は、独立した中央銀行も、売れ残りを引き受けない政策の国も、中央銀行が買い支える
   （バランス調整。借り換えの売れ残りだけで不履行にしない）。bonds.rollover_crisis が入なら、買い
   支えるのは売れ残りを引き受ける政策の、独立していない中央銀行だけ。ほかの国は売れ残りを次のターンの
   削れる支出でしのぎ、それでも払えない分だけ不履行にする（_roll_over・_short_pay。設計 BK-52）。
   bonds.rollover_pricing が入なら、利回りは 1 年の総資金需要のうち余力で埋まらない割合で上乗せし、
   銀行は見込みの損が自己資本の余りを超える分を買わない（rollover_need・holding_cap。設計 BK-53）。
   bonds.default_exchange が入なら、直近 bonds.default_exclusion_turns ターンに不履行の無いときの
   足りない分の不履行は、切り捨ての代わりに市中の国債をまとめて額面を減らした国債のラダーに
   組み替える（_restructure。設計 BK-54）。bonds.restructure_cap も入なら、組み替えの切り下げを
   銀行ごとに、切り下げ後の自己資本が最低線（規制の比率 × 融資。瞬間の融資で固定）を下回らない
   分までに抑え、止めた分は期間の延長・利率の引き下げで受けて記録に残す。切る前から自己資本が
   0 以下の銀行は上限で止めず全部切る（G3a。設計 BK-55）。bonds.coupon_austerity も入なら、
   利払いに国庫が足りないときも、元本の不足のときと同じく削れる支出の取り置きを先に使って払い、
   残りの不足だけを払わない（G3c。設計 BK-55）。
5. 銘柄ごとに利子を払い、満期の銘柄は額面を返して消す。不履行は命令 set_bond_payment で選んだとき
   だけ: 中央銀行以外の額面を bonds.haircut だけ切り下げ（持ち手の損）、残りを同じ期間で出し直す。
   切り下げた額が 0 なら新しい罰は付けない。不履行の記録は
   利回りに δ を上乗せし（bonds.default_premium。bonds.default_decay_turns ターンかけて 0 に減る）、
   区分の利回りも同じだけ跳ね上がる。不履行から bonds.default_exclusion_turns ターンは、銀行が国債
   を買わない（入札で売れず、新しい発行の売れ残りは政策どおり中央銀行が引き受けるか支出を減らす。
   売買の市場でも買わない）。損をした銀行は banking.default_crunch_turns ターン新しい融資を止める
   （economy/banks.py の lending_stopped。計画経済の島を除く）。
6. 命令で決めた中央銀行の直接引き受けと追加の発行。
7. 国債の売買の市場（区分ごとの板寄せ）。
8. 「このターンの国債以外の政府の支出（次のターンの見込み）× (1 + bonds.buffer_turns) ＋ 次のターン
   の利払い − 国庫の残高」がプラスなら、その額を入札で発行する。期間は政策の割合
   （policy.bond_terms）で分ける。

入札: 買い手は市中銀行です。各銀行は準備預金のうち「最低限 + 預金 × banking.liquidity_share」と
中央銀行・銀行間から借りている額を超えた分を、banking.auction_steps の段に分けて注文します。段の指値
は、その段まで買ったときに銀行が求める利回り（市場の利回り（式 bond_yield）+ 国債への偏りの上乗せ。
bank_yield）で、発行額が売れるいちばん低い利回りで全員が買います（その利回りが銘柄の利率。回5、
カード「市場の分だけ」）。新しい発行の売れ残りは、政策
（policy.bond_unsold）が「引き受ける」で中央銀行が独立していなければ中央銀行が同じ利回りで引き受け、
そうでなければ発行しません（足りない支出は支払いの順番で削られる）。借り換えの売れ残りは、いつも
中央銀行が同じ利回りで買い支えます。

国債の売買の市場: 残りの期間で分けた区分ごとに、利回りを値段にした板寄せで売り買いします（値幅は前の
ターンの利回り ± bonds.trade_band）。市中銀行は国債の額面を目安（偏りの上乗せで求める利回りが区分の
今の利回りと等しくなる持ち高。target_holding）に近づけるように注文し（売りは自分の求める利回り ＋
banking.sell_premium まで受け入れ、買いは自分の求める利回り以上）、
準備預金が最低限に足りない銀行は足りない分を指値なしで売ります。独立していない中央銀行は、政策
（policy.cb_bond_trade）の額を指値なしで買う・売ります。約定した区分の利回りは約定した利回りになりま
す。銘柄の代金は、約定した利回りで割り引いた値段です（hakoniwa_core/economy/debt.py の price）。

決算の段より前に置くのは、受け取った利子と、売った・償還された国債の損益を、同じターンの損益に
入れるためです。国債の持ち手ごとの「時価の評価の元になる額」の出入り（買った代金・売った代金・償還）は
island.scratch["bond_flows"] に残します（決算の段の評価に使う）。取得原価と実現損益の記録は
hakoniwa_core/economy/debt.py の bought・released・traded です。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.diplomacy import credit
from hakoniwa_core.economy import BONDS, Payer, banks, books, debt, funds
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.stats import inflation
from hakoniwa_core.market import auction
from hakoniwa_core.market.auction import Order
from hakoniwa_core.modules.banking import is_planned
from hakoniwa_core.registry import OrderFailed, OrderHandler, Registry, WorldStage
from hakoniwa_core.state import Bond, IslandState, LogEntry, WorldState
from hakoniwa_core.trade import abroad, currency_label
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import BASIS, part, to_basis

UNDERWRITE = "underwrite"
CUT = "cut"


def term_premium(defs: Defs, turns: int) -> float:
    """期間 turns（ターン）の上乗せ: finance.yaml の bond_term の premium を期間で直線でつなぐ。"""
    points = sorted((v["turns"], v["premium"]) for v in defs.bond_terms().values())
    if not points:
        return 0.0
    if turns <= points[0][0]:
        return points[0][1] * max(0, turns) / points[0][0]
    for (a, pa), (b, pb) in zip(points, points[1:], strict=False):
        if turns <= b:
            return pa + (pb - pa) * (turns - a) / (b - a)
    return points[-1][1]


def default_premium(island: IslandState, ctx: StageContext) -> float:
    """債務不履行の上乗せ δ（不履行の直後に bonds.default_premium で、だんだん 0 に減る）。
    条約の違反の信用の傷（diplomacy/credit.py）も、同じ上乗せに足す。"""
    credit_premium = credit.premium(island, ctx.turn, ctx.config)
    turn = island.economy.finance.get("default_turn")
    if turn is None:
        return credit_premium
    settings = ctx.config.get("bonds")
    left = 1 - (ctx.turn - turn) / settings["default_decay_turns"]
    return settings["default_premium"] * max(0.0, left) + credit_premium


def bond_yield(island: IslandState, turns: int, ctx: StageContext) -> int:
    """市場の利回り（1万分の1）: r_P + λ_T + σ max(0, I/R − 閾値) + κ max(0, π − π*) + δ − β。

    λ_T は期間 turns の上乗せ、I/R は返す力の比（中央銀行以外に払う利子 ÷ 国の収入。年。
    hakoniwa_core/economy/debt.py の burden。中央銀行の持ち分は市場の外。回5）、σ と閾値は
    bonds.burden_sigma と bonds.burden_threshold、δ は過去の債務不履行の上乗せ、β は中央銀行が
    独立していれば bonds.independence_discount。0 から上限（yield_cap）の間に収める。銀行ごとに
    求める利回りは、これに国債への偏りの上乗せを足す（bank_yield）。
    """
    settings = ctx.config.get("bonds")
    rate = island.policy.policy_rate / BASIS + term_premium(ctx.defs, turns)
    rate += settings["burden_sigma"] * max(0.0, _burden(island, ctx) - settings["burden_threshold"])
    target = ctx.config.get("central_bank.inflation_target")
    rate += settings["kappa"] * max(0.0, inflation(island.economy) - target)
    rate += default_premium(island, ctx)
    if settings.get("rollover_pricing"):
        # 埋まらない分が haircut だけ切られる見込みの損 h·u を、残りの (1 − h·u) で埋め合わせる
        loss = settings["haircut"] * uncovered(island, ctx)
        rate += loss / (1 - loss)
    if island.policy.cb_independent:
        rate -= settings["independence_discount"]
    return max(0, min(yield_cap(ctx.config), to_basis(rate)))


def _burden(island: IslandState, ctx: StageContext) -> float:
    """返す力の比（ターンの初めに一度だけ数える。利回りの式は1ターンに何十回も呼ばれ、銘柄も多いので）。"""
    cached = island.scratch.get("bond_burden")
    if cached is None or cached[0] != ctx.turn:
        cached = (ctx.turn, debt.burden(island))
        island.scratch["bond_burden"] = cached
    return cached[1]


NO_CAP = 10 * BASIS  # 総資金需要で測るときの利回りの上限（1000%。実質は上限なし。会議 #4021）
LAST_SHORTFALL = "last_shortfall"  # economy.finance: 最後に不履行（切り捨て・利払いの不足・
# 組み替えのどれも）が起きたターン（G2。組み替えを 1 回の不履行の続きに 1 回だけにする目印）


def yield_cap(config: GameConfig) -> int:
    """利回りの上限（1万分の1）。bonds.rollover_pricing と bonds.rollover_crisis がどちらも入なら
    上限を外す（買い手が消えることで止まる。B）、それ以外は bonds.max_yield。bonds.uncapped_yield が
    入なら、それだけで上限を外す（W-315）。"""
    if config.get("bonds.uncapped_yield"):
        return NO_CAP
    if config.get("bonds.rollover_pricing") and config.get("bonds.rollover_crisis"):
        return NO_CAP
    return to_basis(config.get("bonds.max_yield"))


YEAR_TURNS = TURNS_PER_YEAR  # 総資金需要と買い手の余力を 1 年で見る


def rollover_need(island: IslandState, ctx: StageContext) -> dict[str, int]:
    """1 年の総資金需要と買い手の余力（国債の会議 #3981 の C3。ターンに一度だけ数える）。

    gfn: 次の 12 ターンに満期の市中の元本 ＋ 市中への利払い × 12 ＋ 基礎的収支の赤字（前のターンの
    国債以外の支出 × 12 − 年の収入。正のときだけ）。
    capacity: 返される市中の元本（同じ買い手が買い直す、ふつうの借り換え）＋ 銀行の入札に回せる
    お金（そのターンの空きの準備）× 12。削れる支出（fiscal.rescue_after の組より後ろの項目の前の
    ターンの額。cuttable）は余力に数えない（国債の会議 #3981 の F-0a、#4548。市場はまだ決めて
    いない緊縮を返す力に数えない。数えると、前もって削っても u が下がらなかった）。削れる支出は、
    危機のときに A が実際に使う道として残る。
    debt: 借りの総額（中央銀行の分を含む）。revenue: 年の収入。"""
    cached = island.scratch.get("bond_need")
    if cached is not None and cached[0] == ctx.turn:
        return cached[1]
    maturing = 0
    for bond in island.bonds:
        if bond.maturity < ctx.turn + YEAR_TURNS:
            maturing += sum(v for h, v in debt.holders(island, bond).items() if h != ledger.CB)
    spending = {k: v for k, v in island.economy.spending.items() if k != BONDS}
    revenue = debt.annual_revenue(island.economy)
    deficit = max(0, sum(spending.values()) * YEAR_TURNS - revenue)
    must = set(funds.must_items(ctx.config.get("fiscal")))
    cuttable = sum(v for k, v in spending.items() if k not in must)
    budget = sum(auction_budget(island, ctx, b) for b in banks.active_banks(island))
    interest = debt.market_interest(island) * YEAR_TURNS
    need = {
        "gfn": maturing + interest + deficit,
        "capacity": maturing + budget * YEAR_TURNS,
        "maturing": maturing,
        "interest": interest,
        "deficit": deficit,
        "budget": budget,
        "cuttable": cuttable,
    }
    island.scratch["bond_need"] = (ctx.turn, need)
    return need


def uncovered(island: IslandState, ctx: StageContext) -> float:
    """総資金需要のうち、買い手の余力と緊縮で埋まらない割合 u（0〜1）。買い手は、埋まらない分が
    不履行で切られる（bonds.haircut）と見込む。中央銀行が借り換えを買い支える国（rollover_crisis が
    偽）では 0: 埋まらない分は切られず、危うさは引き受けのお金の増えと物価に出る（κ の上乗せ）。
    2026-11-24 の比べ（x870-rollover-c2）で、A を切のまま C3・B だけ入れると、B で銀行が買わない分を
    中央銀行が上限なしの利回りで買い続け、買い支えが桁違いに膨らんだ。"""
    if not rollover_crisis(island, ctx):
        return 0.0
    need = rollover_need(island, ctx)
    if need["gfn"] <= 0:
        return 0.0
    return min(1.0, max(0, need["gfn"] - need["capacity"]) / need["gfn"])


def holding_cap(island: IslandState, ctx: StageContext, bank: str) -> int | None:
    """銀行が持つこの国の国債の上限（国債の会議 #3981 の B）: 不履行で切られると見込む損
    （持ち高 × bonds.haircut × u）が、自己資本の余り（自己資本 − 規制の比率 × 融資）を超えない額。
    bonds.rollover_pricing が切か u が 0 なら上限なし（None）。u が 1 でも特別に扱わない（上限に
    届かない分の借り換えは、借り換えの危機の不足分だけの不履行に落ちる。会議 #4033）。"""
    if not ctx.config.get("bonds.rollover_pricing"):
        return None
    u = uncovered(island, ctx)
    if u <= 0:
        return None
    worth = banks.net_worth(island, ctx.config, bank, ctx.turn)
    spare = max(0, worth - int(banks.regulatory(ctx.config) * banks.loans_of(island, bank)))
    return int(spare / (ctx.config.get("bonds.haircut") * u))


def purchase_limit(island: IslandState, ctx: StageContext, bank: str) -> int | None:
    """銀行がこの国の国債を新しく買ってよい持ち高の上限（W-315。会議 2026-11-29）: 総資産の
    bonds.holding_share と、自己資本の余り（自己資本 − 規制の比率 × 融資）÷ bonds.holding_stress の
    小さい方。どちらも 0（切）なら None。今の持ち高が超えていても売らせない（満期まで持てる）。
    計画経済の国営銀行は国に貸すのが仕事なので掛けない。"""
    share = ctx.config.get("bonds.holding_share")
    stress = ctx.config.get("bonds.holding_stress")
    if (share <= 0 and stress <= 0) or is_planned(ctx.defs, island):
        return None
    limits = []
    if share > 0:
        limits.append(int(share * max(0, bond_assets(island, bank))))
    if stress > 0:
        worth = banks.net_worth(island, ctx.config, bank, ctx.turn)
        line = int(banks.regulatory(ctx.config) * banks.loans_of(island, bank))
        limits.append(int(max(0, worth - line) / stress))
    return min(limits)


def capped_cut(capital_before: int, line_at: Any, holdings: int, intended: int) -> int:
    """切り下げの上限（国債の会議 G3a、#5034・#5039。設計 BK-55）: 切り下げた後の自己資本が
    最低線を下回らない最大の切り下げ額。line_at は「切り下げ額 → その額まで切った後の最低線」。
    今のコードでは最低線の分母は融資だけ（capital_ratio）なので、切り下げの瞬間に線は動かず
    line_at は一定だが、式は線が動く一般形で解く（線が切り下げ額に対して増えもしない前提で、
    切り下げ後の自己資本は単調に下がるので二分で解ける）。持ち高と本来の切り下げ額も上限に
    する。線は瞬間の融資で固定する（決定 #5039 の 1。保守側）。"""
    top = max(0, min(intended, holdings))
    lo, hi = 0, top
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if capital_before - mid >= line_at(mid):
            lo = mid
        else:
            hi = mid - 1
    return lo


def rollover_crisis(island: IslandState, ctx: StageContext) -> bool:
    """借り換えの売れ残りを中央銀行が買い支えない国か（bonds.rollover_crisis が入で、売れ残りの
    政策が「引き受ける」で独立していない中央銀行の国を除く。その国は新しい発行と同じく引き受ける）。"""
    if not ctx.config.get("bonds.rollover_crisis"):
        return False
    policy = island.policy
    return policy.cb_independent or policy.bond_unsold != UNDERWRITE


def bond_assets(island: IslandState, bank: str) -> int:
    """銀行の資産（準備預金・融資・国債の額面・銀行間の貸し）。国債への偏りの分母。"""
    held = sum(debt.holdings_of(island, bank).values())
    return (
        max(0, banks.reserves_of(island, bank))
        + banks.loans_of(island, bank)
        + held
        + banks.interbank_lent(island, bank)
    )


def concentration(ctx: StageContext, island: IslandState) -> tuple[float, float]:
    """国債への偏りの上乗せの (上乗せのない割合, 係数)。計画経済の国営銀行は預金を国に貸すのが
    仕事なので上乗せしない（ソ連の貯蓄銀行の預金は国の借り入れに回った）。"""
    settings = ctx.config.get("banking.bond_concentration")
    if is_planned(ctx.defs, island):
        return 1.0, 0.0
    return settings["free"], settings["premium"]


def bank_yield(base: int, share: float, free: float, premium: float, top: int) -> int:
    """国債を資産の share だけ持つ銀行が求める利回り（市場の利回り base ＋ 偏りの上乗せ）。"""
    return min(top, base + to_basis(premium * max(0.0, share - free)))


def target_holding(assets: int, market: int, base: int, free: float, premium: float) -> int:
    """区分の今の利回り market で銀行が持ちたい国債の額面（偏りで求める利回りが market と等しく
    なる割合 × 資産。0 から資産まで）。"""
    if premium <= 0:
        return assets
    share = free + max(0, market - base) / BASIS / premium
    return int(assets * max(0.0, min(1.0, share)))


def holding_at(assets: int, market: int, base: int, floor: int, free: float, premium: float) -> int:
    """区分の利回りが market のとき銀行が持ちたい国債の額面（W-193）。市場の求める利回り base 以上
    では target_holding と同じ。base より下では、準備預金の利回り floor との差が縮まるほど国債を
    持たずに準備で持つ（base で偏りの許す割合 free、floor で 0。間は直線）。中央銀行が国債を買って
    利回りを下げたとき、銀行が売る量の曲線（中央銀行の買いの2回目の板寄せだけで使う）。"""
    if market >= base or premium <= 0:
        return target_holding(assets, market, base, free, premium)
    if market <= floor or base <= floor:
        return 0
    return int(assets * free * (market - floor) / (base - floor))


def auction_budget(island: IslandState, ctx: StageContext, bank: str) -> int:
    """銀行が国債の入札に回すお金: 準備預金のうち、最低限 ＋ 預金 × banking.liquidity_share と、
    中央銀行と銀行間から借りている額と、政府の預金を超えた分（決算の支払いと預金の出入りの分を
    手元に残す）。政府の預金は国がいつでも引き出すので、全額を準備のまま持つ（回5。国債に替えると、
    預けた分だけ入札の買いが増えて利回りが下がり、引き出されたときに売る相手のない島で詰まる）。

    中央銀行と銀行間からの借り入れは翌ターンの銀行の段で返すので、国債の段では借りている額が 0
    になっている。前のターンに借りた額（このターンに返した額）も残し、満期で戻ったお金で国債を
    買い直してはまた中央銀行から借りる、を繰り返さないようにする。"""
    config = ctx.config
    keep = part(banks.deposits_of(island, bank), to_basis(config.get("banking.liquidity_share")))
    keep += banks.cb_borrowed(island, bank) + banks.interbank_borrowed(island, bank)
    keep += banks.overnight_repaid(island, bank)
    keep += banks.government_deposit(island, bank)
    return max(0, banks.excess_reserves(island, config, bank) - keep)


def init_yields(island: IslandState, ctx: StageContext) -> list[int]:
    """区分ごとの利回りの初めの値（区分を代表する期間の、求める利回り）。"""
    terms = ctx.config.get("bonds.bucket_terms")
    return [ctx.formula("bond_yield")(island, t, ctx) for t in terms]


def flows(island: IslandState) -> dict[str, int]:
    return island.scratch.setdefault("bond_flows", {})


def _add_flow(island: IslandState, holder: str, amount: int) -> None:
    if island.scratch.get(debt.VALUED):
        # 決算の段で時価を評価した後（破綻の段の救済のための発行など）の出入りは、帳簿の値に
        # 直接足す（次のターンの評価損益に、買った額面が益として入らないように）
        book = island.economy.finance.setdefault("bond_book", {})
        book[holder] = book.get(holder, 0) + amount
        return
    table = flows(island)
    table[holder] = table.get(holder, 0) + amount


class Bonds(WorldStage):
    """国債の段。フェーズ3-3 から世界の段で、島ごとの処理（run_island）を島の番号の順に行い、外国の
    持ち手と買い手（hakoniwa_core/trade/abroad.py）をその島の通貨で加える。外国の持ち手の注文は段の
    初めに全部の島の分を決め、ある島の処理がほかの島の処理の読む値を変えないので、島の順番によらない。

    破綻の段（島ごとの段）が救済のために呼ぶ top_up・raise_funds では、外国の買い手は加わらない。
    """

    name = "bonds"

    def __init__(self) -> None:
        self.world: WorldState | None = None
        self.bids: dict[str, abroad.Bid] = {}  # 外国の持ち手の名前 → この島への注文

    def collect(self, island: IslandState, ctx: StageContext) -> Any:
        return None

    def resolve(self, requests: dict[int, Any], ctx: StageContext) -> dict[int, Any]:
        assert ctx.before is not None
        world = ctx.before
        foreign = abroad.orders(world, ctx)
        self.world = world
        try:
            for island_id in world.island_ids():
                self.bids = {bid.name: bid for bid in foreign.get(island_id, [])}
                self.run_island(world.islands[island_id], ctx)
        finally:
            self.world, self.bids = None, {}
        abroad.revalue(world, ctx.config, ctx.turn)
        _log_foreign(world, foreign)
        return {}

    def apply(self, island: IslandState, result: Any, ctx: StageContext) -> None:
        return None

    def _world(self) -> WorldState:
        assert self.world is not None, "外国の持ち手の処理は国債の段の中だけ"
        return self.world

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        if not island.has_economy:
            return
        finance = island.economy.finance
        debt.start_costs(island, ctx.turn - 1, ctx.config.get("bonds.bucket_terms"))
        self._shift_yields(island, ctx)
        if debt.reopen_turn(island, ctx.config) == ctx.turn:
            island.log.append(LogEntry("bonds_market_reopened", {}))
        if finance.pop("default_order", False) and island.bonds:
            self._default(
                island, ctx, sorted(island.bonds, key=lambda b: b.id), "bond_default_ordered"
            )
        payer = Payer(ledger.GOV, BONDS)
        self._roll_central_bank(island, ctx)
        if rollover_crisis(island, ctx):
            self._roll_over(island, ctx, payer)
        else:
            short = debt.due(island, ctx.turn) - funds.available(island, payer)
            if short > 0:
                self.raise_funds(island, ctx, short, "bonds_refinanced")
            self._make_up(island, ctx, debt.due(island, ctx.turn) - funds.available(island, payer))
        self._pay(island, ctx, payer)
        self._ordered(island, ctx)
        self._secondary(island, ctx)
        self.top_up(island, ctx)
        # 国庫に残す額を超えた分は、市中銀行に政府の預金として預ける（政府の黒字で準備預金が国庫へ
        # 吸い上げられたままにならないように。回5）。まだ支出のない月（建国の月）は、残す額が
        # 分からないので預けない
        if any(v for k, v in funds.spent(island).items() if k != BONDS):
            # 預け先は、自己資本比率が規制の値以上の銀行だけ（預金の額の割合で分ける）
            weights = {
                b: banks.deposits_of(island, b)
                for b in banks.healthy_banks(island, ctx.config, ctx.turn)
            }
            funds.deposit_surplus(island, self.treasury_need(island, ctx), weights)
        finance["last_policy_rate"] = island.policy.policy_rate
        self.record_stats(island)

    def top_up(
        self, island: IslandState, ctx: StageContext, spent: dict[str, int] | None = None
    ) -> None:
        """国庫が「このターンの国債以外の政府の支出（次のターンの見込み）×（1 + bonds.buffer_turns）
        ＋ 次のターンの利払い」に足りなければ、足りない分を入札で発行する。spent は支出の項目ごとの
        額（既定はこのターンに使った額）。

        破綻の段も、銀行の救済と預金保護で国庫から出した後に呼ぶ（次のターンの教育費などが、救済の
        ために払えなくならないように）。そのときの spent は救済の前の額にする（1度きりの救済を、次の
        ターンにも出す支出に数えない）。
        """
        need = self.treasury_need(island, ctx, spent) - ledger.money(island, ledger.GOV)
        if need > 0:
            self.raise_funds(island, ctx, need)

    @staticmethod
    def treasury_need(
        island: IslandState, ctx: StageContext, spent: dict[str, int] | None = None
    ) -> int:
        """国庫に残す額: このターンの国債以外の政府の支出（次のターンの見込み）×（1 +
        bonds.buffer_turns）＋ 次のターンの利払い。spent は支出の項目ごとの額（既定はこのターンに
        使った額）。計画経済の価格の補助の未払いも足す。"""
        if spent is None:
            spent = funds.spent(island)
        spending = sum(v for k, v in spent.items() if k != BONDS)
        buffer = ctx.config.get("bonds.buffer_turns")
        # 計画経済の価格の補助で払いきれなかった国の未払い（PL-60。次のターンに先に払う）
        owed = planning.owed_total(island)
        return spending * (1 + buffer) + debt.due(island, ctx.turn + 1, redemptions=False) + owed

    # --- 利回り -----------------------------------------------------------------------

    @staticmethod
    def _shift_yields(island: IslandState, ctx: StageContext) -> None:
        """区分の利回りを、前のターンからの政策金利の動きだけ動かす（記録がなければ求める利回り）。"""
        finance = island.economy.finance
        yields = finance.get("yields")
        if not yields:
            finance["yields"] = init_yields(island, ctx)
            finance["last_policy_rate"] = island.policy.policy_rate
            return
        change = island.policy.policy_rate - finance.get(
            "last_policy_rate", island.policy.policy_rate
        )
        top = yield_cap(ctx.config)
        finance["yields"] = [max(0, min(top, y + change)) for y in yields]

    @staticmethod
    def _set_yield(island: IslandState, ctx: StageContext, turns: int, rate: int) -> None:
        edges = ctx.config.get("bonds.buckets")
        yields = island.economy.finance.setdefault("yields", init_yields(island, ctx))
        yields[debt.bucket_of(turns, edges)] = rate

    # --- 支払いと不履行 ---------------------------------------------------------------

    def _roll_central_bank(self, island: IslandState, ctx: StageContext) -> None:
        """今のターンに満期の銘柄のうち中央銀行の持ち分を、同じ期間の新しい国債（求める利回り）に
        乗り換える。国庫に入った額は、同じターンの償還で中央銀行に返る。"""
        rolled: dict[int, int] = {}  # 期間（ターン）→ 乗り換えた額面
        for bond in sorted(island.bonds, key=lambda b: b.id):
            if ctx.turn < bond.maturity:
                continue
            face = debt.holders(island, bond).get(ledger.CB, 0)
            if face <= 0:
                continue
            rate = ctx.formula("bond_yield")(island, bond.term, ctx)
            debt.underwrite(island, face, bond.term, rate, ctx.turn)
            _add_flow(island, ledger.CB, face)
            rolled[bond.term] = rolled.get(bond.term, 0) + face
        for turns, amount in sorted(rolled.items()):
            term = _term_name(ctx.defs, turns)
            args: dict[str, Any] = {"amount": amount}
            if term is not None:
                args["term"] = term
            island.log.append(LogEntry("bonds_rolled" if term else "bonds_rolled_any", args))

    def _make_up(self, island: IslandState, ctx: StageContext, short: int) -> None:
        """借り換えの後もまだ払う額に足りなければ（外国の持ち手が入札を外れたときなど）、足りない分を
        中央銀行が自動の発行のいちばん短い期間で直接買い支える（不履行は命令で選んだときだけ）。"""
        if short <= 0:
            return
        terms = ctx.defs.bond_terms()
        names = island.policy.bond_terms or ctx.config.get("bonds.auto_terms")
        term = min(names, key=lambda t: terms[t]["turns"])
        turns = terms[term]["turns"]
        rate = ctx.formula("bond_yield")(island, turns, ctx)
        if debt.underwrite(island, short, turns, rate, ctx.turn) is None:
            return
        _add_flow(island, ledger.CB, short)
        stats = island.scratch.setdefault("bond_stats", {})
        stats["underwritten"] = stats.get("underwritten", 0) + short
        island.log.append(LogEntry("bonds_backstop", {"amount": short, "term": term}))

    def _roll_over(self, island: IslandState, ctx: StageContext, payer: Payer) -> None:
        """借り換えの危機（bonds.rollover_crisis。中央銀行が買い支えない国）: 満期の元本と利払いを、
        次のターンの支出に要るお金を残して払えるだけ入札で借り換える。売れ残りは、まず次のターンの
        削れる支出（fiscal.rescue_after の組より後ろの項目の、このターンに使った額）に充てて緊縮で
        しのぎ、それでも払えない分だけ、満期の銘柄の中央銀行以外の持ち手に払わない（不履行）。

        削れる支出に充てた分は、次のターンの予算の段で支払いの順番の後ろの項目から削られる
        （fiscal.payment_order）。1つの事件として記録に残す（ログ bond_rollover_austerity と
        bond_rollover_default）。"""
        # 中央銀行への利子は同じターンの納付で国庫に戻るので、借り換えと緊縮の額に入れない
        due = debt.due(island, ctx.turn) - _cb_interest(island, ctx.turn)
        if due <= 0:
            return
        spent = funds.spent(island)
        interest = debt.due(island, ctx.turn + 1, redemptions=False)
        interest -= _cb_interest(island, ctx.turn + 1)
        planned = sum(v for k, v in spent.items() if k != BONDS) + interest
        must = funds.must_items(ctx.config.get("fiscal"))
        kept = sum(spent.get(k, 0) for k in must if k != BONDS) + interest
        cash = funds.available(island, payer)
        need = due - min(due, max(0, cash - planned))
        raised = self.raise_funds(island, ctx, need, "bonds_refinanced") if need > 0 else 0
        cash = funds.available(island, payer)
        # 足りないのは借り換えの売れ残りの分だけ。国庫が初めから次のターンの支出に届かない分（基礎的
        # 収支の赤字）は、満期の元本の不履行にせず、ふだんの新しい発行（top_up）でまかなう。
        # 2026-11-24 の比べ（c3）で、入札が全部売れたのに国庫が支出に届かない分を緊縮と不履行に
        # 回し、借り換えの危うさのない島（u = 0）でも不履行が起きていた
        short = max(0, need - raised)
        if short <= 0:
            return
        room = max(0, min(cash, planned) - kept)  # 削れる支出のうち、いま国庫にある分
        cut = min(short, room)
        principal = sum(debt.outstanding(island, b) for b in island.bonds if ctx.turn >= b.maturity)
        if short > cut and self._restructures(island, ctx):
            # G2: 組み替えで市中の満期がなくなるので、売れ残りを緊縮や切り捨てで埋める要はない。
            # 不履行の額は組み替えの切り下げ（bonds.restructure_cut）として 1 回だけ数える
            # （_write_off は通らず、bonds.rollover_default には入れない）
            stats = island.scratch.setdefault("bond_stats", {})
            stats["rollover_short"] = stats.get("rollover_short", 0) + short
            self._restructure(island, ctx, set(), 0, principal, raised)
            return
        unpaid = self._write_off(island, ctx, short - cut)
        stats = island.scratch.setdefault("bond_stats", {})
        stats["rollover_short"] = stats.get("rollover_short", 0) + short
        stats["austerity"] = stats.get("austerity", 0) + cut
        stats["rollover_default"] = stats.get("rollover_default", 0) + unpaid
        island.log.append(
            LogEntry(
                "bond_rollover_default" if unpaid else "bond_rollover_austerity",
                {
                    "principal": principal + unpaid,
                    "raised": raised,
                    "room": room,
                    "cut": cut,
                    "central_bank": 0,
                    "default": unpaid,
                },
            )
        )

    def _write_off(self, island: IslandState, ctx: StageContext, amount: int) -> int:
        """払えない amount を、満期の銘柄の中央銀行以外の持ち手の額面から額面の割合で切り捨てる
        （古い銘柄から。端数は名前の順に1ずつ）。切り捨てた額を返し、損があれば不履行の罰を付ける。"""
        if amount <= 0:
            return 0
        owed = [
            (bond, holder, face)
            for bond in sorted(island.bonds, key=lambda b: b.id)
            if ctx.turn >= bond.maturity
            for holder, face in sorted(debt.holders(island, bond).items())
            if holder != ledger.CB and face > 0
        ]
        whole = sum(face for _, _, face in owed)
        amount = min(amount, whole)
        if amount <= 0:
            return 0
        cuts = [face * amount // whole for _, _, face in owed]
        rest = amount - sum(cuts)
        for i, (_, _, face) in enumerate(owed):
            if rest <= 0:
                break
            if cuts[i] < face:
                cuts[i] += 1
                rest -= 1
        hit: set[str] = set()
        for (bond, holder, _), cut in zip(owed, cuts, strict=True):
            if cut > 0:
                self._cut(island, bond, holder, cut, hit)
        self._penalize(island, ctx, amount, hit, shortfall=True)
        return amount

    @staticmethod
    def _restructures(island: IslandState, ctx: StageContext) -> bool:
        """足りない分の不履行を、切り捨ての代わりに債務の組み替えにするか（bonds.default_exchange
        が入で、直近 bonds.default_exclusion_turns ターンに不履行（切り捨て・利払いの不足・
        組み替えのどれも）が無いときだけ。組み替えは 1 回の不履行の続きに 1 回だけ: 市場が開いた
        ターン（前の不履行から締め出しのターン数ちょうど後）でも、直近の不履行として数えて
        組み替えず切り捨てる。不履行の無いターンが締め出しのターン数だけ続いた後の不履行は、
        新しい続きとして組み替えてよい）。"""
        if not ctx.config.get("bonds.default_exchange"):
            return False
        last = island.economy.finance.get(LAST_SHORTFALL)
        if last is None:
            return True
        return ctx.turn - last > ctx.config.get("bonds.default_exclusion_turns")

    def _restructure_cap(self, island: IslandState, ctx: StageContext) -> dict[str, Any]:
        """G3a の上限の材料（国債の会議 #5039・#5041。設計 BK-55）: 銀行ごとに、切り下げる前の
        自己資本・最低線（規制の比率 × 融資、瞬間の融資で固定）・その差・この島の国債の持ち高・
        本来の切り下げ額・線で解いた許せる切り下げ額と、預金の額と融資を止めているかを数える。
        あわせて、一律の率で下げる場合の物差し h_max（銀行ごとの「余り ÷ 持ち高」の最小値。
        銀行の持ち手が無ければ設定の切り下げ率＝上限なし）を返す。

        止めた分の受け方は、銀行の組で分ける: 線より上に資本のある銀行は期間の延長（ラダーに
        乗せる）、線以下だが自己資本が残っている銀行は利率の引き下げ（止めた分だけ利率を
        bonds.haircut の割合で下げたラダーに替える）。切る前から自己資本が 0 以下の銀行
        （h_max = 0 の組）は上限で止めない（#5223）: 止めても資本が無いことは変わらず、止めると
        その分の損が帳簿から消えて持ち手の総損の比べが甘くなるので、G2 どおり全部切る。組は
        記録に分けて残し、全部切った額は restructure_stopped_nocap に数える。"""
        haircut = to_basis(ctx.config.get("bonds.haircut"))
        ratio = banks.regulatory(ctx.config)
        intended: dict[str, int] = {}
        holdings: dict[str, int] = {}
        for bond in sorted(island.bonds, key=lambda b: b.id):
            for holder, face in sorted(debt.holders(island, bond).items()):
                if holder == ledger.CB or face <= 0 or not ledger.is_bank(holder):
                    continue
                holdings[holder] = holdings.get(holder, 0) + face
                intended[holder] = intended.get(holder, 0) + part(face, haircut)
        records: list[dict[str, Any]] = []
        allowance: dict[str, int] = {}
        h_max: float | None = None
        for bank in sorted(holdings):
            capital = banks.net_worth(island, ctx.config, bank, ctx.turn)
            line = int(ratio * banks.loans_of(island, bank))
            held_face = holdings[bank]
            want = intended[bank]
            allowance[bank] = (
                want
                if capital <= 0
                else capped_cut(capital, lambda _x, line=line: line, held_face, want)
            )
            own_hmax = max(0, capital - line) / held_face if held_face > 0 else 0.0
            h_max = own_hmax if h_max is None else min(h_max, own_hmax)
            group = "nocap" if capital <= 0 else ("rate" if capital <= line else "line")
            records.append(
                {
                    "bank": bank,
                    "capital_before": capital,
                    "min_line": line,
                    "gap": capital - line,
                    "holdings": held_face,
                    "h_max": own_hmax,
                    "intended": want,
                    "actual": 0,
                    "stopped": 0,
                    "group": group,
                    "deposits": banks.deposits_of(island, bank),
                    "lending_stopped": banks.lending_stopped(island, bank, ctx.turn),
                }
            )
        return {
            "allowance": allowance,
            "actual": {},
            "records": records,
            "h_max": float(ctx.config.get("bonds.haircut")) if h_max is None else h_max,
        }

    def _restructure(
        self,
        island: IslandState,
        ctx: StageContext,
        hit: set[str],
        lost: int,
        principal: int,
        raised: int,
    ) -> int:
        """債務の組み替え（国債の会議 #3981 の G2、#4605・#4615。2012 年のギリシャの組み替え）:
        中央銀行以外の持ち手（外国の持ち手も）の国債を、満期の銘柄も含めて一度に額面を
        bonds.haircut だけ切り下げ、残りを満期のラダー（bonds.default_exclusion_turns + 12 から
        いちばん長い期間まで 12 ターンごと。36 なら 48・60・…・120 の 7 本。締め出しが最長に
        届いてラダーが空になるときは最長の 1 本だけ）に同じ額ずつ替える
        （満期を散らす。端数は最後の銘柄へ）。ラダーが空のとき最長の 1 本に逃がすのは #5228 の
        仕様による端処理で、組み替え自体を省く形（skip）にはしない。
        利率はその期間の市場の利回りから不履行の上乗せ δ を除いた値（新しい数を置かない）。
        中央銀行の持ち分は替えない（満期に今のとおり乗り換える）。
        このターンに出した銘柄（組み替えのターンの入札で売れた物も）も替える（替えないと、その
        銘柄が 12 ターン後に満期になって払えない不履行がまた起きる）。替えた銘柄のこのターンの
        利子は払わない（新しい銘柄の利払いは次のターンから）。

        替えた後は市中の満期がラダーの最初の満期まで来ないので、締め出しの間に満期のたびにまた
        不履行になるくり返しが起きない。不履行の罰は 1 回だけ付ける（締め出しを始めていなければ
        始める）。lost はこのターンにすでに払わなかった額（同じ罰に入れる）。切り下げた額を返す。

        bonds.restructure_cap が入なら G3a（設計 BK-55）: 銀行ごとの切り下げを、切り下げ後の
        自己資本が最低線を下回らない分までに抑える（_restructure_cap）。止めた分は、銀行の組に
        応じて期間の延長（ふつうのラダー）・利率の引き下げ（利率を下げたラダー）で受け、
        組み替えごとに記録に残す。切る前から自己資本が 0 以下の銀行は上限で止めず全部切る
        （#5223）。銀行以外の持ち手は今までどおり切る。"""
        haircut = to_basis(ctx.config.get("bonds.haircut"))
        terms = ctx.defs.bond_terms()
        cap = (
            self._restructure_cap(island, ctx) if ctx.config.get("bonds.restructure_cap") else None
        )
        swaps: list[tuple[Bond, str, int]] = []  # 替える銘柄・持ち手・切り下げた後の額面
        cut_total = 0
        for bond in sorted(island.bonds, key=lambda b: b.id):
            for holder, face in sorted(debt.holders(island, bond).items()):
                if holder == ledger.CB or face <= 0:
                    continue
                cut = part(face, haircut)
                if cap is not None and holder in cap["allowance"]:
                    cut = min(cut, cap["allowance"][holder])
                    cap["allowance"][holder] -= cut
                    cap["actual"][holder] = cap["actual"].get(holder, 0) + cut
                if cut > 0:
                    self._cut(island, bond, holder, cut, hit)
                cut_total += cut
                if face - cut > 0:
                    swaps.append((bond, holder, face - cut))
        swapped = sum(rest for _, _, rest in swaps)
        # 不履行の上乗せ δ だけ除く（条約の違反の信用の傷は残す）
        delta = to_basis(
            default_premium(island, ctx) - credit.premium(island, ctx.turn, ctx.config)
        )
        longest = max(v["turns"] for v in terms.values())
        ladder = list(
            range(
                ctx.config.get("bonds.default_exclusion_turns") + TURNS_PER_YEAR,
                longest + 1,
                TURNS_PER_YEAR,
            )
        )
        if not ladder:
            # 締め出しが最長の期間に届くとラダーが空になり、替える先が 0 本で割り算で落ちる。
            # 最低 1 本（最長の銘柄）にする
            ladder = [longest]
        rates = [max(0, ctx.formula("bond_yield")(island, turns, ctx) - delta) for turns in ladder]
        new: list[Bond] = [
            debt.issue_bond(island, 0, turns, rate, ctx.turn)
            for turns, rate in zip(ladder, rates, strict=True)
        ]
        # G3a: 利率の引き下げで受ける分（線以下だが自己資本の残っている銀行の、止めた分）は、
        # 利率を bonds.haircut の割合だけ下げた同じラダーに替える
        received: dict[str, int] = {"extended": 0, "rate_cut": 0, "left": 0}
        low_left: dict[str, int] = {}
        if cap is not None:
            for record in cap["records"]:
                record["actual"] = cap["actual"].get(record["bank"], 0)
                record["stopped"] = record["intended"] - record["actual"]
                if record["group"] == "rate" and record["stopped"] > 0:
                    low_left[record["bank"]] = record["stopped"]
        low: list[Bond] = []
        if low_left:
            low = [
                debt.issue_bond(island, 0, turns, rate - part(rate, haircut), ctx.turn)
                for turns, rate in zip(ladder, rates, strict=True)
            ]

        def distribute(bond: Bond, holder: str, amount: int, targets: list[Bond], held: int) -> int:
            """持ち手の額面 amount を、ラダー targets に同じ額ずつ替える（端数は最後の銘柄へ）。
            取得原価の移しに使う held（替える前の持ち高）の残りを返す。"""
            share = amount // len(targets)
            for i, target in enumerate(targets):
                face = share if i < len(targets) - 1 else amount - share * (len(targets) - 1)
                if face <= 0:
                    continue
                if (
                    abroad.parse_holder(holder) is None
                ):  # 外国の持ち手の帳簿は島ごとの合計で替わらない
                    debt.exchanged(island, holder, bond.id, target.id, face, held)
                    held -= face
                ledger.cancel(
                    island, holder, ledger.bond_item(bond.id), ledger.GOV, face, "bond_restructured"
                )
                ledger.create(
                    island,
                    holder,
                    ledger.bond_item(target.id),
                    ledger.GOV,
                    face,
                    "bond_restructured",
                )
                target.face += face
            return held

        for bond, holder, rest in swaps:
            held = debt.holders(island, bond)[holder]
            low_part = min(rest, low_left.get(holder, 0))
            if low_part > 0:
                low_left[holder] -= low_part
                held = distribute(bond, holder, low_part, low, held)
            if rest - low_part > 0:
                held = distribute(bond, holder, rest - low_part, new, held)
        island.bonds = [b for b in island.bonds if debt.outstanding(island, b) > 0]
        args: dict[str, Any] = {
            "principal": principal,
            "raised": raised,
            "amount": cut_total + swapped,
            "cut": cut_total,
            "rate_low": new[0].rate * 100 / BASIS,
            "rate_high": new[-1].rate * 100 / BASIS,
        }
        stats = island.scratch.setdefault("bond_stats", {})
        stats["restructured"] = stats.get("restructured", 0) + swapped
        stats["restructure_cut"] = stats.get("restructure_cut", 0) + cut_total
        if cap is not None:
            # 止めた分の受け方の集計（銀行の組ごと: line → 期間の延長、rate → 利率の引き下げ。
            # 自己資本 0 以下の組（nocap）は上限で止めず全部切るので止めた分は 0 で、全部切った
            # 額を restructure_stopped_nocap に分けて数える。#5223）
            for record in cap["records"]:
                key = {"line": "extended", "rate": "rate_cut", "nocap": "left"}[record["group"]]
                received[key] += record["stopped"]
            stats["restructure_stopped"] = stats.get("restructure_stopped", 0) + sum(
                received.values()
            )
            stats["restructure_extended"] = (
                stats.get("restructure_extended", 0) + received["extended"]
            )
            stats["restructure_rate_cut"] = (
                stats.get("restructure_rate_cut", 0) + received["rate_cut"]
            )
            stats["restructure_left"] = stats.get("restructure_left", 0) + received["left"]
            stats["restructure_stopped_nocap"] = stats.get("restructure_stopped_nocap", 0) + sum(
                r["actual"] for r in cap["records"] if r["group"] == "nocap"
            )
            stats["restructure_hmax"] = cap["h_max"]
            stats.setdefault("restructure_banks", []).extend(cap["records"])
            all_rates = [b.rate for b in new + low]
            args.update(
                {
                    "stopped": sum(received.values()),
                    "extended": received["extended"],
                    "rate_cut": received["rate_cut"],
                    "left": received["left"],
                    "h_max": cap["h_max"] * 100,
                    "rate_low": min(all_rates) * 100 / BASIS,
                    "rate_high": max(all_rates) * 100 / BASIS,
                }
            )
        island.log.append(LogEntry("bond_restructured", args))
        self._penalize(island, ctx, lost + cut_total, hit, shortfall=True)
        return cut_total

    def _cut(self, island: IslandState, bond: Bond, holder: str, cut: int, hit: set[str]) -> None:
        """持ち手 holder の銘柄 bond の額面を cut だけ切り捨てる（持ち手の損）。"""
        item = ledger.bond_item(bond.id)
        if abroad.parse_holder(holder) is not None:
            abroad.write_down(self._world(), island, holder, cut)
        else:
            debt.released(island, holder, bond.id, cut, debt.holders(island, bond)[holder], 0)
        ledger.cancel(island, holder, item, ledger.GOV, cut, "bond_default")
        if cut > 0 and ledger.is_bank(holder):
            hit.add(holder)

    def _short_pay(
        self,
        island: IslandState,
        ctx: StageContext,
        payer: Payer,
        bond: Bond,
        interest: dict[str, int],
        mature: bool,
        short: dict[str, int],
        hit: set[str],
    ) -> bool:
        """借り換えの危機で、銘柄の利払いと償還に国庫が足りないとき、足りない分だけ払わない（interest
        を書き換える）。払わない順は、中央銀行への利子（同じターンの納付で国庫に戻るので差し引く）、
        市中の持ち手への利子（持ち手の損）、市中の持ち手の元本（切り捨て）、中央銀行の元本（同じ期間で
        出し直す）。返すのは、このターンに償還するか。"""
        gap = sum(interest.values()) + (debt.outstanding(island, bond) if mature else 0)
        gap -= funds.available(island, payer)
        cb = max(0, min(gap, interest.get(ledger.CB, 0)))
        if cb:
            interest[ledger.CB] -= cb
        short["netted"] += cb
        gap -= cb
        for holder in sorted(interest):
            if gap <= 0:
                break
            skip = min(gap, interest[holder])
            interest[holder] -= skip
            gap -= skip
            short["lost"] += skip
            if skip > 0 and ledger.is_bank(holder):
                hit.add(holder)
        if not mature or gap <= 0:
            return mature
        for holder, face in sorted(debt.holders(island, bond).items()):
            if gap <= 0:
                break
            if holder == ledger.CB:
                continue
            cut = min(gap, face)
            self._cut(island, bond, holder, cut, hit)
            gap -= cut
            short["lost"] += cut
        if gap <= 0:
            return True
        bond.issued = ctx.turn  # 残りは中央銀行の持ち分だけ。同じ期間で出し直す
        bond.face = debt.outstanding(island, bond)
        return False

    def _release_cuttable(
        self, island: IslandState, ctx: StageContext, payer: Payer, gap: int
    ) -> int:
        """G3c（国債の会議 #5030・#5039。設計 BK-55）: 利払いに国庫が足りないときも、元本の
        不足のとき（_roll_over の緊縮）と同じ順序で、削れる支出の取り置きを先に使う。支払いの
        順番の後ろの項目（fiscal.rescue_after の組より後ろ＝先に払う項目でないもの、国債の
        項目自身は除く）の取り置きの残りを、後ろの項目から gap まで崩して国庫の自由なお金に
        戻す。崩した額は緊縮（bond_stats の austerity）として数え、内訳に coupon_austerity
        でも残す。崩した額を返す。"""
        if gap <= 0:
            return 0
        state = funds.fiscal_state(island)
        reserved, used = state["reserved"], state["used"]
        must = set(funds.must_items(ctx.config.get("fiscal")))
        freed = 0
        for item in reversed(funds.items(ctx.config.get("fiscal.payment_order"))):
            if gap <= 0:
                break
            if item in must or item == BONDS:
                continue
            room = max(0, reserved.get(item, 0) - used.get(item, 0))
            take = min(gap, room)
            if take <= 0:
                continue
            reserved[item] = reserved.get(item, 0) - take
            gap -= take
            freed += take
        if freed:
            stats = island.scratch.setdefault("bond_stats", {})
            stats["austerity"] = stats.get("austerity", 0) + freed
            stats["coupon_austerity"] = stats.get("coupon_austerity", 0) + freed
        return freed

    def _pay(self, island: IslandState, ctx: StageContext, payer: Payer) -> None:
        unpaid: list[Bond] = []
        redeemed: dict[int, int] = {}  # 期間（ターン）→ 償還した額面
        crisis = rollover_crisis(island, ctx)
        short = {"lost": 0, "netted": 0}
        hit: set[str] = set()
        for bond in sorted(island.bonds, key=lambda b: b.id):
            interest = debt.interest_due(island, bond, ctx.turn)
            mature = ctx.turn >= bond.maturity
            due = sum(interest.values()) + (debt.outstanding(island, bond) if mature else 0)
            if crisis and due > funds.available(island, payer) and self._restructures(island, ctx):
                # G2: 足りない最初の銘柄で、市中の国債をまとめて組み替えてから払い直す
                self._restructure(island, ctx, hit, 0, 0, 0)
                interest = debt.interest_due(island, bond, ctx.turn)
                due = sum(interest.values()) + (debt.outstanding(island, bond) if mature else 0)
            if (
                crisis
                and due > funds.available(island, payer)
                and ctx.config.get("bonds.coupon_austerity")
            ):
                # G3c: 払わない前に、削れる支出の取り置きを先に使う（残りの不足だけ払わない）
                self._release_cuttable(island, ctx, payer, due - funds.available(island, payer))
            if crisis and due > funds.available(island, payer):
                mature = self._short_pay(island, ctx, payer, bond, interest, mature, short, hit)
            elif due > funds.available(island, payer):
                unpaid.append(bond)
                continue
            for holder, amount in sorted(interest.items()):
                if abroad.parse_holder(holder) is not None:  # 外国の持ち手（フェーズ3-3）
                    abroad.pay_interest(self._world(), island, payer, holder, amount)
                    continue
                funds.pay(island, payer, holder, amount, "bond_interest")
                _book_interest(island, holder, amount)
            if not mature:
                continue
            item = ledger.bond_item(bond.id)
            for holder, face in sorted(debt.holders(island, bond).items()):
                redeemed[bond.term] = redeemed.get(bond.term, 0) + face
                if abroad.parse_holder(holder) is not None:
                    abroad.redeem(self._world(), island, payer, holder, bond.id, face)
                    continue
                funds.pay(island, payer, holder, face, "bond_redemption")
                debt.released(island, holder, bond.id, face, face, face)
                ledger.cancel(island, holder, item, ledger.GOV, face, "bond_redemption")
                _add_flow(island, holder, -face)
        for turns, amount in sorted(redeemed.items()):
            term = _term_name(ctx.defs, turns)
            args: dict[str, Any] = {"amount": amount}
            if term is not None:
                args["term"] = term
            island.log.append(LogEntry("bonds_redeemed" if term else "bonds_redeemed_any", args))
        if short["lost"]:
            island.log.append(LogEntry("bond_coupon_default", {"amount": short["lost"]}))
            self._penalize(island, ctx, short["lost"], hit, shortfall=True)
        if short["netted"]:
            stats = island.scratch.setdefault("bond_stats", {})
            stats["cb_netted"] = stats.get("cb_netted", 0) + short["netted"]
        if unpaid:
            self._default(island, ctx, unpaid, "bond_default")
        island.bonds = [b for b in island.bonds if debt.outstanding(island, b) > 0]

    def _default(
        self, island: IslandState, ctx: StageContext, bonds: Sequence[Bond], kind: str
    ) -> None:
        """銘柄を不履行にする: 中央銀行以外の額面を切り下げ（外国の持ち手も同じ）、残りを同じ期間で
        出し直す。

        罰として、銀行はしばらく国債を買わなくなり（market_closed）、損をした銀行は新しい融資を
        止める（economy["crunch_until"]）。どちらもログで知らせる。
        """
        haircut = to_basis(ctx.config.get("bonds.haircut"))
        lost = 0
        hit: set[str] = set()  # 損をした銀行
        for bond in bonds:
            for holder, face in sorted(debt.holders(island, bond).items()):
                if holder == ledger.CB:
                    continue
                cut = part(face, haircut)
                self._cut(island, bond, holder, cut, hit)
                lost += cut
            bond.issued = ctx.turn
            bond.face = debt.outstanding(island, bond)
        island.log.append(LogEntry(kind, {"amount": lost, "count": len(bonds)}))
        self._penalize(island, ctx, lost, hit)

    def _penalize(
        self,
        island: IslandState,
        ctx: StageContext,
        lost: int,
        hit: set[str],
        shortfall: bool = False,
    ) -> None:
        """不履行の罰: 利回りの上乗せ、銀行が国債を買わない期間、損をした銀行の貸し渋り。

        shortfall は、借り換えの危機と利払いの不足で、足りない分だけ払わなかった不履行。市場が
        閉じている間のその不履行は、閉じる期間を延ばさず上乗せも足さない（国債の会議 #3981 の G1。
        締め出しは最初の不履行から数える。延ばすと、満期のたびに売れずにまた不履行になり、市場が
        開かなかった）。損をした銀行の貸し渋りは付ける。"""
        if lost == 0:
            return  # 市中・外国の債権者に損がなければ、新しい不履行の罰は付けない
        # 不履行のたびに最後の不履行のターンを残す（組み替えを 1 回の続きに 1 回だけにする目印。
        # 市場が閉じている間の不足分だけの不履行でも、締め出しを延ばさなくても記録は残す）
        island.economy.finance[LAST_SHORTFALL] = ctx.turn
        config = ctx.config
        finance = island.economy.finance
        if shortfall and debt.market_closed(island, config, ctx.turn):
            self._crunch(island, ctx, hit)
            return
        # 上乗せ δ は重ねない: 前の不履行の δ の残りから、新しい不履行の δ に戻す分だけ上げる
        # （default_premium と同じ形）。2026-11-24 の比べで、A の不足分だけの不履行が毎ターン
        # 続くと、区分の利回りに 15% ずつ積み上がり、上限を外した島で 765% に張り付いた
        before = default_premium(island, ctx) - credit.premium(island, ctx.turn, config)
        finance["default_turn"] = ctx.turn
        top = yield_cap(config)
        jump = to_basis(max(0.0, config.get("bonds.default_premium") - before))
        finance["yields"] = [min(top, y + jump) for y in finance.get("yields") or []]
        crunch = self._crunch(island, ctx, hit)
        if is_planned(ctx.defs, island):
            hit = set()
        args: dict[str, Any] = {  # 文面のターンは、まだ罰の続く最後のターン
            "turn": ctx.turn + config.get("bonds.default_exclusion_turns") - 1,
            "premium": round(config.get("bonds.default_premium") * 100, 2),
            "decay": config.get("bonds.default_decay_turns"),
        }
        if hit:
            args.update({"banks": len(hit), "crunch": crunch - 1})
        island.log.append(LogEntry("bond_default_penalty" + ("" if hit else "_no_banks"), args))

    @staticmethod
    def _crunch(island: IslandState, ctx: StageContext, hit: set[str]) -> int:
        """損をした銀行の貸し渋り（新しい融資を止める）。止める最後の次のターンを返す。"""
        crunch = ctx.turn + ctx.config.get("banking.default_crunch_turns")
        if is_planned(ctx.defs, island):
            return crunch  # 計画経済の国営銀行は政府の決めたとおりに貸す
        for bank in sorted(hit):
            f = banks.facility_of(island, bank)
            if f is not None:
                f.economy["crunch_until"] = max(crunch, f.economy.get("crunch_until", 0))
        return crunch

    # --- 発行 -------------------------------------------------------------------------

    def raise_funds(
        self, island: IslandState, ctx: StageContext, amount: int, kind: str = "bonds_issued"
    ) -> int:
        """amount を、自動の発行の期間の割合で分けて入札で発行する（端数は最後の期間に足す）。
        集まった額を返す。kind はログの種類（借り換えは bonds_refinanced）。

        市中銀行に政府の預金があれば、発行する前に先に引き出す（回5）。"""
        recalled = funds.recall(island, amount)
        amount -= recalled
        if amount <= 0:
            return recalled
        shares = sorted(island.policy.bond_terms.items()) or [
            (name, to_basis(share)) for name, share in ctx.config.get("bonds.auto_terms").items()
        ]
        total = sum(share for _, share in shares) or 1
        left = amount
        raised = 0
        for i, (name, share) in enumerate(shares):
            face = left if i == len(shares) - 1 else amount * share // total
            left -= face
            raised += self.issue(island, ctx, face, name, kind)
        return recalled + raised

    def issue(self, island: IslandState, ctx: StageContext, face: int, term: str, kind: str) -> int:
        """期間 term の国債 face を入札で出す。売れた額（中央銀行の引き受けを含む）を返す。"""
        if face <= 0:
            return 0
        turns = ctx.defs.bond_terms()[term]["turns"]
        wanted = ctx.formula("bond_yield")(island, turns, ctx)
        closed = debt.market_closed(island, ctx.config, ctx.turn)
        if (
            closed
        ):  # 債務不履行の後: 銀行は入札に来ない（利回りは不履行の上乗せの入った市場の利回り）
            filled, rate = {}, wanted
        else:
            filled, rate = self._auction(island, ctx, face, wanted, self._foreign_bids())
        sold = sum(filled.values())
        policy = island.policy
        underwrite = 0
        by_policy = policy.bond_unsold == UNDERWRITE and not policy.cb_independent
        refinancing = kind == "bonds_refinanced" and not rollover_crisis(island, ctx)
        if sold < face and (by_policy or refinancing):
            # 借り換えの売れ残りは、政策によらず中央銀行が買い支える（借り換えだけで不履行にしない）
            underwrite = face - sold
        unsold_kind = "bonds_unsold_closed" if closed else "bonds_unsold"
        unsold_args = {"turn": (debt.reopen_turn(island, ctx.config) or 0) - 1} if closed else {}
        if sold + underwrite <= 0:
            island.log.append(LogEntry(unsold_kind, {"amount": face, "term": term, **unsold_args}))
            return 0
        bond = debt.issue_bond(island, sold + underwrite, turns, rate, ctx.turn)
        item = ledger.bond_item(bond.id)
        abroad_bought = 0
        for bank, amount in sorted(filled.items()):
            if bank in self.bids:  # 外国の買い手（フェーズ3-3）
                abroad.buy_new(self._world(), island, bank, bond.id, amount)
                self.bids[bank].budget -= amount
                self.bids[bank].done += amount
                abroad_bought += amount
                continue
            ledger.create(island, bank, item, ledger.GOV, amount, "bond_issue")
            ledger.pay(island, bank, ledger.GOV, amount, "bond_issue")
            debt.bought(island, bank, bond.id, amount)
            _add_flow(island, bank, amount)
        if underwrite:
            ledger.create(island, ledger.CB, item, ledger.GOV, underwrite, "bond_issue")
            ledger.pay(island, ledger.CB, ledger.GOV, underwrite, "bond_issue")
            debt.bought(island, ledger.CB, bond.id, underwrite)
            _add_flow(island, ledger.CB, underwrite)
            stats = island.scratch.setdefault("bond_stats", {})
            stats["underwritten"] = stats.get("underwritten", 0) + underwrite
        if sold:
            self._set_yield(island, ctx, turns, rate)
        island.log.append(
            LogEntry(
                f"{kind}_closed" if closed else kind,
                {
                    "amount": sold + underwrite,
                    "term": term,
                    "rate": rate * 100 / BASIS,
                    "banks": sold,
                    "central_bank": underwrite,
                },
            )
        )
        if underwrite and not by_policy:
            island.log.append(LogEntry("bonds_backstop", {"amount": underwrite, "term": term}))
        if abroad_bought:
            island.log.append(
                LogEntry("bonds_bought_abroad", {"amount": abroad_bought, "term": term})
            )
            stats = island.scratch.setdefault("bond_stats", {})
            stats["abroad"] = stats.get("abroad", 0) + abroad_bought
        if sold + underwrite < face:
            island.log.append(
                LogEntry(
                    unsold_kind, {"amount": face - sold - underwrite, "term": term, **unsold_args}
                )
            )
        return sold + underwrite

    def _foreign_bids(self) -> list[tuple[int, str, int]]:
        """入札に加わる外国の買い手の (上乗せ, 名前, 額)。政府と中央銀行は指値なし（上乗せ -1。一番
        低い段）、市中銀行は値下がりの率を上乗せした利回り（発行した島の bond_yield ＋ 上乗せ）。"""
        return [
            (-1 if bid.premium is None else bid.premium, name, bid.budget)
            for name, bid in sorted(self.bids.items())
            if bid.budget > 0
        ]

    @staticmethod
    def _auction(
        island: IslandState,
        ctx: StageContext,
        face: int,
        wanted: int,
        foreign: Sequence[tuple[int, str, int]] = (),
    ) -> tuple[dict[str, int], int]:
        """入札: 買い手ごとの落札額と、落札の利回り（売れなければ一番高い段の利回り）。

        foreign は外国の買い手の (求める利回りの上乗せ, 名前, 額)。上乗せが負なら指値なしで、一番
        低い段（wanted）に入れる（フェーズ3-3）。"""
        config = ctx.config
        steps = config.get("banking.auction_steps")
        top = yield_cap(config)
        free, premium = concentration(ctx, island)
        bids: dict[int, dict[str, int]] = {}
        for bank in banks.active_banks(island):
            budget = auction_budget(island, ctx, bank)
            assets = bond_assets(island, bank)
            if budget <= 0 or assets <= 0:
                continue
            held = sum(debt.holdings_of(island, bank).values())
            cap = holding_cap(island, ctx, bank)
            if cap is not None:  # 見込みの損が自己資本の余りを超える分は買わない（B）
                budget = min(budget, max(0, cap - held))
            limit = purchase_limit(island, ctx, bank)
            if limit is not None:  # 持ちすぎになる分は新しく買わない（W-315）
                budget = min(budget, max(0, limit - held))
            amount = budget // steps
            for step in range(1, steps + 1):
                if amount <= 0:
                    break
                # 段の終わりまで買ったときの偏りで求める利回り
                level = bank_yield(wanted, (held + amount * step) / assets, free, premium, top)
                by_bank = bids.setdefault(level, {})
                by_bank[bank] = by_bank.get(bank, 0) + amount
        for premium, name, amount in foreign:
            level = wanted if premium < 0 else min(top, wanted + premium)
            if amount > 0:
                by_name = bids.setdefault(level, {})
                by_name[name] = by_name.get(name, 0) + amount
        filled: dict[str, int] = {}
        left = face
        rate = max(bids) if bids else wanted
        for level in sorted(bids):
            if left <= 0:
                break
            group = bids[level]
            total = sum(group.values())
            rate = level
            if total <= left:
                for bank, amount in group.items():
                    filled[bank] = filled.get(bank, 0) + amount
                left -= total
                continue
            # 同じ利回りの注文は量に比例して分け、割り切れない分は銀行の名前の順に1ずつ足す
            shares = {bank: amount * left // total for bank, amount in sorted(group.items())}
            rest = left - sum(shares.values())
            for bank in sorted(group):
                if rest <= 0:
                    break
                if shares[bank] < group[bank]:
                    shares[bank] += 1
                    rest -= 1
            for bank, amount in shares.items():
                filled[bank] = filled.get(bank, 0) + amount
            left = 0
        return {b: a for b, a in filled.items() if a > 0}, rate

    def _ordered(self, island: IslandState, ctx: StageContext) -> None:
        """命令で決めた追加の発行と、中央銀行の直接引き受け（このターンだけ）。"""
        finance = island.economy.finance
        extra = finance.pop("extra_issue", None)
        if extra:
            self.issue(island, ctx, extra["amount"], extra["term"], "bonds_issued")
        direct = finance.pop("underwrite_order", None)
        if direct and not island.policy.cb_independent:
            term = direct["term"]
            turns = ctx.defs.bond_terms()[term]["turns"]
            rate = ctx.formula("bond_yield")(island, turns, ctx)
            bond = debt.underwrite(island, direct["amount"], turns, rate, ctx.turn)
            if bond is not None:
                _add_flow(island, ledger.CB, direct["amount"])
                stats = island.scratch.setdefault("bond_stats", {})
                stats["underwritten"] = stats.get("underwritten", 0) + direct["amount"]
                island.log.append(
                    LogEntry(
                        "bonds_underwritten",
                        {"amount": direct["amount"], "term": term, "rate": rate * 100 / BASIS},
                    )
                )

    # --- 国債の売買の市場 -------------------------------------------------------------

    def _secondary(self, island: IslandState, ctx: StageContext) -> None:
        config = ctx.config
        edges = config.get("bonds.buckets")
        terms = config.get("bonds.bucket_terms")
        count = len(edges) + 1
        yields = island.economy.finance["yields"]
        by_id = {b.id: b for b in island.bonds}
        # 区分ごとの (注文, 出した者, 売りか)。売りは板寄せの買い（受け入れる一番高い利回り）
        sellers: list[list[tuple[Order, str]]] = [[] for _ in range(count)]
        buyers: list[list[tuple[Order, str]]] = [[] for _ in range(count)]
        holdings = {
            holder: self._by_bucket(island, holder, ctx.turn, edges, by_id)
            for holder in [*banks.active_banks(island), ledger.CB]
        }
        wanted = [ctx.formula("bond_yield")(island, t, ctx) for t in terms]
        premium = to_basis(config.get("banking.sell_premium"))
        top = yield_cap(config)
        free, slope = concentration(ctx, island)
        closed = debt.market_closed(island, config, ctx.turn)  # 不履行の後は、銀行は買わない
        shortfall = [0] * count  # 準備預金が足りずに指値なしで売りに出た額面（区分ごと）
        for bank in banks.active_banks(island):
            held = holdings[bank]
            total = sum(held)
            short = -banks.excess_reserves(island, config, bank)
            assets = bond_assets(island, bank)
            share = total / assets if assets > 0 else 0.0
            # 区分ごとに、自分の偏りで求める利回りと、今の利回りで持ちたい額面
            asks = [bank_yield(wanted[k], share, free, slope, top) for k in range(count)]
            target = (
                sum(target_holding(assets, yields[k], wanted[k], free, slope) for k in range(count))
                // count
            )
            cap = holding_cap(island, ctx, bank)
            if cap is not None:
                target = min(target, cap)
            if short > 0 and total > 0:  # 準備預金が足りない: 指値なしで売る
                for k in range(count):
                    qty = min(held[k], -(-short * held[k] // total))
                    if qty > 0:
                        # 独立した中央銀行の買いオペが、外国の持ち手の売りより先にこれを買う
                        sellers[k].append((Order(qty, priority=1), bank))
                        shortfall[k] += qty
            elif total > target * 11 // 10 and total > 0:
                over = total - target
                for k in range(count):
                    qty = min(held[k], over * held[k] // total)
                    if qty > 0:
                        sellers[k].append((Order(qty, min(top, asks[k] + premium)), bank))
            elif total < target * 9 // 10 and not closed:
                room = auction_budget(island, ctx, bank)
                limit = purchase_limit(island, ctx, bank)
                if limit is not None:  # 買い増しは歯止めの持ち高まで（W-315）
                    room = min(room, max(0, limit - total))
                qty = min(target - total, room) // count
                if qty > 0:
                    for k in range(count):
                        buyers[k].append((Order(qty, asks[k]), bank))
        trade = island.policy.cb_bond_trade
        if trade and not island.policy.cb_independent:
            held = holdings[ledger.CB]
            total = sum(held)
            if trade > 0:
                # 値幅の中で買い、届かない分はふつうの板寄せの後に、売ってもよい銀行の売りとだけ
                # 合わせて値幅を越えて買う（_cb_buy。W-193）
                for k in range(count):
                    buyers[k].append((Order(trade // count), ledger.CB))
            elif total > 0:
                for k in range(count):
                    qty = min(held[k], -trade * held[k] // total)
                    if qty > 0:
                        sellers[k].append((Order(qty), ledger.CB))
        if island.policy.cb_independent:
            omo = island.economy.finance.get("cb_open_market", 0)
            self._open_market(holdings[ledger.CB], omo, shortfall, sellers, buyers, wanted, yields)
        self._foreign_orders(island, ctx, sellers, buyers, wanted, closed, by_id)
        band = to_basis(config.get("bonds.trade_band"))
        top = yield_cap(config)
        cb_done = 0  # 中央銀行が売り買いした額面
        cb_bought = [0] * count  # 区分ごとに中央銀行が買った額面
        cb_moved = {"bought": 0, "sold": 0}
        for k in range(count):
            if not sellers[k] or not buyers[k]:
                continue
            ref = yields[k]
            bounds = (max(0, ref - band), min(top, ref + band))
            # 板寄せの値段は利回り: 国債を売る者は「この利回りまでなら売る」買い注文、
            # 買う者は「この利回り以上なら買う」売り注文
            result = auction.clear(
                [o for o, _ in sellers[k]], [o for o, _ in buyers[k]], ref, bounds=bounds
            )
            if result.volume <= 0:
                continue
            yields[k] = result.price
            for s, b, qty in auction.match(result.bought, result.sold):
                seller, buyer = sellers[k][s][1], buyers[k][b][1]
                done = self._deliver(island, ctx, seller, buyer, qty, k, result.price, by_id)
                if ledger.CB in (seller, buyer):
                    cb_done += done
                    if buyer == ledger.CB:
                        cb_bought[k] += done
                    cb_moved["bought" if buyer == ledger.CB else "sold"] += done
            stats = island.scratch.setdefault("bond_stats", {})
            stats["traded"] = stats.get("traded", 0) + result.volume
        if trade > 0 and not island.policy.cb_independent:
            left = [max(0, trade // count - cb_bought[k]) for k in range(count)]
            cb_done += self._cb_buy(island, ctx, left, yields, wanted, by_id)
        if trade and not island.policy.cb_independent:
            self._log_cb_trade(island, trade, cb_done)
        if island.policy.cb_independent:
            finance = island.economy.finance
            left = finance.get("cb_open_market", 0) + cb_moved["bought"] - cb_moved["sold"]
            if left > 0:
                finance["cb_open_market"] = left
            else:
                finance.pop("cb_open_market", None)
            stats = island.scratch.setdefault("bond_stats", {})
            for side, amount in cb_moved.items():
                if amount > 0:
                    stats[f"cb_{side}"] = amount
                    island.log.append(LogEntry(f"cb_open_market_{side}", {"amount": amount}))

    def _cb_buy(
        self,
        island: IslandState,
        ctx: StageContext,
        left: list[int],
        yields: list[int],
        wanted: list[int],
        by_id: dict[int, Bond],
    ) -> int:
        """独立していない中央銀行の国債の買い（政策 cb_bond_trade ＞ 0。W-193）のうち、ふつうの
        板寄せ（値幅の中）で買いきれなかった区分ごとの額面 left を買う。買った額面を返す。

        区分ごとに、ふつうの板寄せが済んだ後の利回りから、準備預金の利回り（政策金利 −
        central_bank.reserve_spread）までを banking.cb_sell_steps 段に分け、各銀行が「その利回りまで
        下がれば、持ちたい額（holding_at）を超えた分を売る」指値の売りを出し、中央銀行の指値なしの
        買い（買いきれなかった分）と板寄せする。利回りは売りが足りるところまで下がり、
        国債の売買の値幅（bonds.trade_band）を越えてよい（日本銀行の指値オペのように、値段を上げて
        でも買う）。準備預金の利回りより下には下げない（それより低い利回りで国債を持つ銀行はない）。
        売りが足りなければ買えた額だけ（ログに届かなかったと出す）。準備預金が足りない銀行と外国の
        持ち手の指値なしの売りは、ふつうの板寄せで済んでいて、ここには入れない（指値なしどうしだと
        利回りが一度に下端まで動くので）。"""
        config = ctx.config
        edges = config.get("bonds.buckets")
        count = len(edges) + 1
        steps = config.get("banking.cb_sell_steps")
        floor = max(
            0, island.policy.policy_rate - to_basis(config.get("central_bank.reserve_spread"))
        )
        free, slope = concentration(ctx, island)
        done = 0
        for k in range(count):
            ref = yields[k]
            if ref <= floor or left[k] <= 0:
                continue
            sells: list[tuple[Order, str]] = []
            for bank in banks.active_banks(island):
                if banks.excess_reserves(island, config, bank) < 0:
                    continue  # 準備の足りない銀行は、ふつうの板寄せで指値なしで売った
                held = self._by_bucket(island, bank, ctx.turn, edges, by_id)[k]
                if held <= 0:
                    continue
                assets = bond_assets(island, bank)
                offered = 0
                for j in range(1, steps + 1):
                    level = ref - (ref - floor) * j // steps
                    keep = holding_at(assets, level, wanted[k], floor, free, slope) // count
                    qty = max(0, held - keep) - offered
                    if qty > 0:
                        sells.append((Order(qty, level), bank))
                        offered += qty
            if not sells:
                continue
            buy = Order(left[k])
            result = auction.clear([o for o, _ in sells], [buy], ref, bounds=(floor, ref))
            if result.volume <= 0:
                continue
            yields[k] = result.price
            for s, _, qty in auction.match(result.bought, result.sold):
                done += self._deliver(
                    island, ctx, sells[s][1], ledger.CB, qty, k, result.price, by_id
                )
        return done

    @staticmethod
    def _open_market(
        held: list[int],
        omo: int,
        shortfall: list[int],
        sellers: list[list[tuple[Order, str]]],
        buyers: list[list[tuple[Order, str]]],
        wanted: list[int],
        yields: list[int],
    ) -> None:
        """独立した中央銀行の売り買い（買いオペと売りオペ。回5 のカード「両方」）。

        準備預金の足りない銀行が売りに出した国債は、指値なしで同じ額だけ買う（銀行が1つの島や、
        どの銀行も足りない月でも、準備を市場の値段で足せる。独立して禁じられるのは国が出す国債を
        直接買うことだけで、市場での売り買いはふつうの仕事。ユーロ圏や日本の中央銀行と同じ）。
        足りない銀行がなければ、買いオペで買って残っている額 omo（finance["cb_open_market"]）まで
        を、今の利回りか市場が求める利回りの高いほうまでで売りに出す（利回りをそれより押し上げて
        までは売らない。独立する前に引き受けた国債は売らず、満期の乗り換えで持ち続ける）。買うのは
        持ち高が目標より少なく、手元に余りのある銀行だけなので、銀行の準備を最低限より下げずに国債
        を市場へ戻していく。買い手がいなければ持ち続ける（満期は中央銀行の持ち分と同じく乗り換える。
        国の黒字が準備を吸い上げ続ける島では、中央銀行が国債を持って準備を出し続ける形になる）。"""
        if any(shortfall):
            for k, qty in enumerate(shortfall):
                if qty > 0:
                    # 指値は今の利回り（それ以上なら買う）。指値なしどうしだと値幅の端で約定し、
                    # 中央銀行が買うだけで利回りが毎ターン値幅の分だけ動いてしまう
                    buyers[k].append((Order(qty, yields[k]), ledger.CB))
            return
        total = sum(held)
        offer = min(omo, total)
        for k, face in enumerate(held):
            qty = offer * face // total if total > 0 else 0
            if qty > 0:
                sellers[k].append((Order(qty, max(wanted[k], yields[k])), ledger.CB))

    @staticmethod
    def _log_cb_trade(island: IslandState, trade: int, done: int) -> None:
        """中央銀行の国債の売り買い（政策 cb_bond_trade）の結果をログと統計に残す。

        相手は売り買いしたい銀行だけなので、決めた額に届かないことがある（届かなかったわけも出す）。
        """
        stats = island.scratch.setdefault("bond_stats", {})
        stats["cb_bought" if trade > 0 else "cb_sold"] = done
        kind = "cb_bonds_bought" if trade > 0 else "cb_bonds_sold"
        if done < abs(trade):
            kind += "_short"
        island.log.append(LogEntry(kind, {"amount": done, "target": abs(trade)}))

    @staticmethod
    def _by_bucket(
        island: IslandState, holder: str, turn: int, edges: Sequence[int], by_id: dict[int, Bond]
    ) -> list[int]:
        out = [0] * (len(edges) + 1)
        for number, face in debt.holdings_of(island, holder).items():
            bond = by_id.get(number)
            if bond is not None and face > 0:
                out[debt.bucket_of(debt.remaining(bond, turn), edges)] += face
        return out

    def _foreign_orders(
        self,
        island: IslandState,
        ctx: StageContext,
        sellers: list[list[tuple[Order, str]]],
        buyers: list[list[tuple[Order, str]]],
        wanted: list[int],
        closed: bool,
        by_id: dict[int, Bond],
    ) -> None:
        """外国の持ち手の売り買い（フェーズ3-3）。政府と中央銀行の売りは、持っている区分の割合で
        指値なし。買いは区分に等しく分けて、政府と中央銀行は指値なし、市中銀行は求める利回り
        （bond_yield ＋ 値下がりの率）を指値にする。債務不履行の後（closed）は買わない。"""
        edges = ctx.config.get("bonds.buckets")
        count = len(edges) + 1
        top = yield_cap(ctx.config)
        for name, bid in sorted(self.bids.items()):
            if bid.sell > 0:
                held = self._by_bucket(island, name, ctx.turn, edges, by_id)
                total = sum(held)
                for k in range(count):
                    qty = min(held[k], bid.sell * held[k] // total) if total else 0
                    if qty > 0:
                        sellers[k].append((Order(qty), name))
            elif bid.budget > 0 and not closed:
                qty = bid.budget // count
                for k in range(count):
                    if qty <= 0:
                        break
                    limit = None if bid.premium is None else min(top, wanted[k] + bid.premium)
                    buyers[k].append((Order(qty, limit), name))

    def _deliver(
        self,
        island: IslandState,
        ctx: StageContext,
        seller: str,
        buyer: str,
        qty: int,
        bucket: int,
        rate: int,
        by_id: dict[int, Bond],
    ) -> int:
        """売り手が区分 bucket の銘柄を満期の近い順に額面 qty だけ渡し、買い手が時価で払う。渡した
        額面を返す（外国の買い手は、持っている外貨で払える分まで）。"""
        edges = ctx.config.get("bonds.buckets")
        left = qty
        held = sorted(
            (
                (by_id[n].maturity, n, face)
                for n, face in debt.holdings_of(island, seller).items()
                if n in by_id
                and debt.bucket_of(debt.remaining(by_id[n], ctx.turn), edges) == bucket
            )
        )
        paying = self.bids.get(buyer)
        for _, number, face in held:
            if left <= 0:
                break
            price = debt.price(by_id[number], ctx.turn, rate)
            take = min(face, left)
            if paying is not None:
                take = min(take, int(paying.budget / price) if price > 0 else take)
                if take <= 0:
                    break
            left -= take
            amount = int(take * price)
            self._move(island, number, seller, buyer, take, amount)
            if paying is not None:
                paying.budget -= amount
                paying.done += take
            if seller in self.bids:
                self.bids[seller].done += take
        return qty - left

    def _move(
        self, island: IslandState, number: int, seller: str, buyer: str, face: int, amount: int
    ) -> None:
        """銘柄 number の額面 face を売り手から買い手へ移し、代金 amount を払う。外国の持ち手が
        いれば、代金はその島の外貨の持ち高から・へ動く（hakoniwa_core/trade/abroad.py）。"""
        item = ledger.bond_item(number)
        abroad_seller = abroad.parse_holder(seller) is not None
        abroad_buyer = abroad.parse_holder(buyer) is not None
        if not abroad_seller:
            held = ledger.balance(island, ledger.account(seller, item, ledger.GOV))
            debt.released(island, seller, number, face, held, amount)
            _add_flow(island, seller, -amount)
        if not abroad_buyer:
            debt.bought(island, buyer, number, amount)
            _add_flow(island, buyer, amount)
        ledger.transfer(island, item, ledger.GOV, seller, buyer, face, "bond_trade")
        if abroad_seller or abroad_buyer:
            abroad.trade_payment(self._world(), island, seller, buyer, face, amount)
        else:
            ledger.pay(island, buyer, seller, amount, "bond_trade")

    # --- 記録 -------------------------------------------------------------------------

    @staticmethod
    def record_stats(island: IslandState) -> None:
        """利回りと、このターンの引き受け・売買・中央銀行の保有の統計。破綻の段が救済のために
        銀行を処理したら、もう一度取る（救済のための発行が、そのターンの統計から抜けていた）。"""
        stats = island.stats
        for k, rate in enumerate(island.economy.finance.get("yields") or []):
            stats[f"yield.{k}"] = rate * 100 / BASIS
        extra = island.scratch.get("bond_stats", {})
        stats["bonds.underwritten"] = extra.get("underwritten", 0)
        stats["bonds.traded"] = extra.get("traded", 0)
        stats["bonds.cb_bought"] = extra.get("cb_bought", 0)
        stats["bonds.cb_sold"] = extra.get("cb_sold", 0)
        stats["bonds.central_bank"] = sum(debt.holdings_of(island, ledger.CB).values())
        stats["bonds.bought_abroad"] = extra.get("abroad", 0)
        need = island.scratch.get("bond_need")
        if need is not None:
            stats["bonds.gfn"] = need[1]["gfn"]
            stats["bonds.capacity"] = need[1]["capacity"]
        revenue = debt.annual_revenue(island.economy)
        stats["bonds.debt_revenue"] = debt.total_debt(island) / revenue if revenue > 0 else 0.0
        stats["bonds.rollover_short"] = extra.get("rollover_short", 0)
        stats["bonds.austerity"] = extra.get("austerity", 0)
        stats["bonds.rollover_default"] = extra.get("rollover_default", 0)
        stats["bonds.restructured"] = extra.get("restructured", 0)  # 組み替えで替えた額（G2）
        stats["bonds.restructure_cut"] = extra.get("restructure_cut", 0)  # 組み替えで切り下げた額
        # G3a（設計 BK-55）: 上限で止めた額と受け方の内訳、自己資本 0 以下の組の全部切った額、h_max
        stats["bonds.restructure_stopped"] = extra.get("restructure_stopped", 0)
        stats["bonds.restructure_extended"] = extra.get("restructure_extended", 0)
        stats["bonds.restructure_rate_cut"] = extra.get("restructure_rate_cut", 0)
        stats["bonds.restructure_left"] = extra.get("restructure_left", 0)
        stats["bonds.restructure_stopped_nocap"] = extra.get("restructure_stopped_nocap", 0)
        stats["bonds.restructure_hmax"] = extra.get("restructure_hmax", 0.0)
        # G3c（設計 BK-55）: 利払いの不足で先に使った削れる支出の取り置き
        stats["bonds.coupon_austerity"] = extra.get("coupon_austerity", 0)


def _log_foreign(world: WorldState, foreign: dict[int, list[abroad.Bid]]) -> None:
    """政府と中央銀行の外国の国債の売り買い（命令 set_foreign_bonds）の結果を、持ち手の島のログに
    出す（決めた額に届かなかったら、そのことも）。"""
    for issuer_id in sorted(foreign):
        for bid in foreign[issuer_id]:
            if not bid.target or ledger.is_bank(bid.entity):
                continue
            holder = world.islands[bid.holder]
            kind = "foreign_bonds_sold" if bid.sell else "foreign_bonds_bought"
            if bid.done < bid.target:
                kind += "_short"
            args = {
                "holder": f"bond_holder_{bid.entity}",
                "issuer": world.islands[issuer_id].name,
                "currency": currency_label(world, issuer_id),
                "amount": bid.done,
                "target": bid.target,
            }
            holder.log.append(LogEntry(kind, args))


def _cb_interest(island: IslandState, turn: int) -> int:
    """ターン turn に中央銀行に払う利子（今の持ち手のまま）。"""
    return sum(debt.interest_due(island, b, turn).get(ledger.CB, 0) for b in island.bonds)


def _term_name(defs: Defs, turns: int) -> str | None:
    """期間 turns（ターン）の bond_term の名前（定義になければ None）。"""
    for name, spec in sorted(defs.bond_terms().items()):
        if spec["turns"] == turns:
            return name
    return None


def _book_interest(island: IslandState, holder: str, amount: int) -> None:
    """受け取った国債の利子を、中央銀行か銀行の損益に入れる。"""
    if holder == ledger.CB:
        books.add_sector(island, books.CENTRAL_BANK, "interest", amount)
    elif ledger.is_bank(holder):
        books.add(island, banks.bank_number(holder), books.INTEREST, amount)


# --- 命令 -------------------------------------------------------------------------


def whole_terms(island: IslandState) -> None:
    """期間の割合に小数が入っている島（夜の点検 2026-10-17 の前の set_bond_policy の命令）の割合を
    整数に直す（小数のままだと、発行額から国庫・工事・配給まで小数が広がって止まる）。"""
    terms = island.policy.bond_terms
    if any(type(share) is not int for share in terms.values()):
        island.policy.bond_terms = {name: round(share) for name, share in sorted(terms.items())}


def check_bond_policy(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    terms = defs.bond_terms()
    shares = payload.get("terms")
    if shares is not None and (not shares or any(t not in terms for t in shares)):
        raise OrderFailed("reason_invalid_payload")
    # NaN・無限大と、足すと無限大になる大きさも断る（JSON の API は NaN と Infinity も通す。割合に
    # できず、ターンの処理が止まる）
    total = sum(shares.values()) if shares is not None else 1
    if not (math.isfinite(total) and total > 0):
        raise OrderFailed("reason_invalid_payload")
    for key in ("issue_term", "underwrite_term"):
        if payload.get(key) is not None and payload[key] not in terms:
            raise OrderFailed("reason_invalid_payload")
    if payload.get("underwrite") and island.policy.cb_independent:
        raise OrderFailed("reason_cb_independent")
    if payload.get("unsold") == UNDERWRITE and island.policy.cb_independent:
        raise OrderFailed("reason_cb_independent")


def set_bond_policy(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """自動の発行の期間の割合、売れ残りの扱い、追加の発行、中央銀行の直接引き受け（額は今のターンだけ）。

    ログには、命令で変えた項目だけを出す（期間の割合と売れ残りの扱いは、前の値も）。
    """
    policy = island.policy
    finance = island.economy.finance
    terms = ctx.defs.bond_terms()
    default_term = min(
        policy.bond_terms or ctx.config.get("bonds.auto_terms"), key=lambda t: terms[t]["turns"]
    )

    def shares() -> list[list[Any]]:
        now = policy.bond_terms or {
            name: to_basis(share) for name, share in ctx.config.get("bonds.auto_terms").items()
        }
        return [
            [name, share * 100 // BASIS]
            for name, share in sorted(now.items(), key=lambda kv: terms[kv[0]]["turns"])
        ]

    if payload.get("terms"):
        before = shares()
        total = sum(payload["terms"].values())
        # 割合は整数にする（33.3 のような小数が入ると、発行額から国庫・工事・配給まで小数が広がって
        # 数ターン後に止まった。X870 の夜の点検 2026-10-17）
        rounded = {name: round(share / total * BASIS) for name, share in payload["terms"].items()}
        policy.bond_terms = {name: share for name, share in sorted(rounded.items()) if share > 0}
        island.log.append(LogEntry("bond_terms_set", {"terms_before": before, "terms": shares()}))
    if payload.get("unsold") in (UNDERWRITE, CUT):
        before = policy.bond_unsold
        policy.bond_unsold = payload["unsold"]
        finance.pop("unsold_before", None)  # 命令で決めたら、独立をやめたときに戻さない
        island.log.append(
            LogEntry(
                "bond_unsold_set",
                {
                    "unsold_before": f"bond_unsold_{before}",
                    "unsold": f"bond_unsold_{policy.bond_unsold}",
                },
            )
        )
    for key, kind, slot in (
        ("issue", "bond_issue_ordered", "extra_issue"),
        ("underwrite", "bond_underwrite_ordered", "underwrite_order"),
    ):
        if payload.get(key):
            term = payload.get(f"{key}_term") or default_term
            finance[slot] = {"amount": int(payload[key]), "term": term}
            island.log.append(LogEntry(kind, {"term": term, "amount": int(payload[key])}))


def check_bond_payment(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    if payload["stop"] and not island.bonds:
        raise OrderFailed("reason_no_bonds")


def set_bond_payment(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """国債の利払いと償還を止める（このターンの国債の段で、すべての銘柄を不履行にする）・取り消す。"""
    finance = island.economy.finance
    if payload["stop"]:
        finance["default_order"] = True
        island.log.append(LogEntry("bond_payment_stopped", {}))
    else:
        finance.pop("default_order", None)
        island.log.append(LogEntry("bond_payment_resumed", {}))


def register(registry: Registry) -> None:
    registry.add_stage(Bonds())
    registry.add_formula("bond_yield", bond_yield)
    registry.add_order(
        OrderHandler("set_bond_policy", execute=set_bond_policy, check=check_bond_policy)
    )
    registry.add_order(
        OrderHandler("set_bond_payment", execute=set_bond_payment, check=check_bond_payment)
    )

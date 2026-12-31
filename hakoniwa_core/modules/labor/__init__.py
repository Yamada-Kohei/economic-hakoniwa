"""賃金の段（payroll）: 施設ごとの賃金を払い、所得税を差し引き、失業手当を払い、賃金を見直す。

賃金は雇用の段で雇った人数分を払います（稼働率にかかわらず）。ただし電気・送電網・原料が足りずに
動けなかった分の働き手には、休業手当として賃金の labor.furlough_pay だけ払います（回7 後半。
furlough_share）。払うのは施設の会計の形で決まり
（economy/__init__.py の payer_of）、工事とインフラの作業員と公務員は国庫が払います。所得税は
賃金から差し引いて政府に払います。失業手当は「失業者1人に平均賃金の決めた割合」を国庫から払います。

技術者（フェーズ2-3）は技術者の層に払います。技術者の席の人には施設の技術者の賃金を、一般の席に
就いた人には一般の賃金を払います。失業した技術者にも失業手当を払います。

失業手当の後に、家計の支え合い（回7）として、働いている家計（一般の層と技術者の層）が、仕事も手当も
足りない家族（失業している家計の層）の食べ物の足りない分を、稼ぎの一部から送ります（_support）。

最後に、施設ごとに次のターンの賃金を見直します（式 wage_update。技術者の賃金は
engineer_wage_update）。

払い手のお金が足りずに払えないまま働いた人（雇用の段の economy["unpaid"]。バランス調整の回3）の
分は、払わずに未払い賃金（economy/arrears.py）として残します。施設の帳簿の賃金には、払えなかった分も
入れます。
"""

from __future__ import annotations

from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stops
from hakoniwa_core.dates import TURNS_PER_YEAR as YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.economy import (
    ENGINEERS,
    GENERAL,
    UNEMPLOYMENT,
    Payer,
    arrears,
    books,
    dismissal,
    engineer_pay,
    freight,
    funds,
    household,
    is_contractor,
    is_public_service,
    is_self_supporting,
    is_transport,
    payer_of,
    producer_services,
    services,
)
from hakoniwa_core.economy import plan as planning
from hakoniwa_core.economy.households import (
    SUPPORT,
    add_income,
    consumption,
    jobless_layer,
    set_jobless,
)
from hakoniwa_core.economy.households import (
    food_cost as households_food_cost,
)
from hakoniwa_core.economy.prices import (
    margin_after_wear,
    production_subsidy_rate,
    variable_profit,
)
from hakoniwa_core.economy.stats import inflation
from hakoniwa_core.modules import infrastructure
from hakoniwa_core.modules.employment import (
    engineer_wage_to_fill,
    engineers_move,
    is_plant,
    unemployment_rate,
    wage_to_fill,
)
from hakoniwa_core.modules.infrastructure import contracts
from hakoniwa_core.modules.population import jobless_persons, tile_jobless
from hakoniwa_core.registry import IslandStage, OrderFailed, OrderHandler, Registry
from hakoniwa_core.state import Facility, IslandState, LogEntry
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.turn.context import StageContext
from hakoniwa_core.units import (
    BASIS,
    part,
    round_money,
    scale_price,
    to_basis,
    to_milli,
)

# f.economy: 賃金に乗せた生産性（施設の月ごとの、それまでで一番高い値。W-186 回2）
PRODUCTIVITY_YEAR = "productivity_year"


def planned_wages(island: IslandState, ctx: StageContext) -> bool:
    """国が賃金を決める島か（計画経済。economy/plan.py の is_planned）。

    国の施設の賃金は、人手の足りなさや物価では動かさず、国が年に1回（施設の月）、施設の生産性が
    伸びた割合だけ上げる。現実の計画経済では、国が賃金表と年の計画の賃金の総額を決め、伸びを
    生産性の伸びの内に抑えた。市場と同じ式で上げると、賃金 → 原価 → 公定価格の改定 → 賃金の
    追いかけっこになり、物価が年 30% ほど上がり続けた（W-12。2026-11-01 の価格の決まり方の見直し）。
    人手の足りない施設の席は埋まらないまま残る（物不足が、値上がりでなく空いた席と行列に出る）。"""
    return planning.is_planned(island, ctx.defs)


def wage_month(f: Facility, turn: int) -> bool:
    """施設の生産性の伸びを賃金に乗せる月か（施設の番号で12か月にばらす。一斉に上げて同じ月に
    値段が跳ねないように）。"""
    return (turn - f.id) % YEAR == 0


def productivity_growth(f: Facility, turn: int) -> float:
    """施設の月なら、賃金に乗せた生産性（前の施設の月までで一番高い値）からの伸び（下がった年と
    記録のない年は 0。賃金は下げないので、下がってから戻った分は二度乗せない）。"""
    last = f.economy.get(PRODUCTIVITY_YEAR, 0)
    if not wage_month(f, turn) or last <= 0:
        return 0.0
    return max(0.0, fac.productivity_of(f) / last - 1)


def follows_average(island: IslandState, f: Facility, ctx: StageContext) -> bool:
    """賃金を島の相場に合わせる施設か: サービス事業所（設計書 17 PS-15。合わせ方は match_average）。

    受けた注文の分だけ雇うので人手の足りなさでは上がらず、相場から離れて下がり続けて、賃金から
    決まる料金も下がった（土木業者の contracts.wage_floor と同じわけ）。国が賃金を決める島は、
    対象にしない。"""
    return producer_services.is_office(ctx.config, f.kind) and not planned_wages(island, ctx)


def match_average(new: int, wage: int, average: int, short: bool, max_raise: float) -> int:
    """今の賃金が wage、ふつうの決まりの次の賃金が new の施設の賃金を、相場 average に合わせる。

    低ければ、1ターンに max_raise（ほかの施設の上げ幅の上限）までの速さで相場へ上げる。賃金は
    下げないので、技術者の多い施設が閉じて相場が数か月だけ跳ねたときに、高いまま残らないように。
    高ければ、人手の足りない月（short）のほかは上げずに、相場が追いつくのを待つ。下限だけにすると、
    施設の生産性の伸びで上がった分が残って、相場から上へ離れ続ける。相場がなければ（0）ふつうの
    決まりのまま。"""
    if average <= 0:
        return new
    if not short:
        new = min(new, max(wage, average))
    return max(new, min(average, scale_price(wage, 1 + max_raise)))


def wage_update(island: IslandState, f: Facility, ctx: StageContext) -> int:
    """次のターンの賃金: W × (1 + a × max(0, π) / 12 + k_w × g)。

    物価が上がった分の a（labor.indexation）を追いかけるが、物価が下がっても、それだけでは賃金を
    下げない（賃金は下がりにくい）。a が 1 より小さいので、一度の値上がりが賃金と物価の上がり続けに
    ならない。

    g は人手の足りなさ。雇いたい人数に届かなければ「足りない人数 ÷ 雇いたい人数」（k_w は
    labor.wage_speed）、全員を雇えたら「(u* − u) ÷ u*」を 0 以下に切った値（u は通勤圏の失業率、
    u* はふつうの失業率。k_w は labor.slack_speed）。
    1ターンの変化は labor.max_raise と labor.max_cut まで、最低賃金より下がらない。
    施設の月（年に1回）には、施設の生産性が1年で伸びた割合だけ上げる（productivity_growth。上げ幅の
    上限の外。W-186 回2。長い目で見ると賃金は生産性の伸びについていく）。
    独立採算の施設は、今の値段で変動費の利益が 0 になる賃金より上げない（商業・サービス業は、
    サービスの値段 × 1人の量まで。バランス調整）。

    計画経済の島（planned_wages）では、物価と人手の足りなさの分（a と g）を 0 にし、施設の月の
    生産性の伸びだけで上げる（国が賃金を決める）。
    """
    settings = ctx.config.get("labor")
    wage = f.economy["wage"]
    wanted = f.economy.get("wanted", 0)
    if wanted > f.workers:
        gap = (wanted - f.workers) / wanted
    else:
        natural = settings["natural_unemployment"]
        gap = min(0.0, (natural - unemployment_rate(island, ctx, f)) / natural)
    speed = settings["wage_speed"] if gap > 0 else settings["slack_speed"]
    change = settings["indexation"] * max(0.0, inflation(island.economy)) / YEAR + speed * gap
    change = max(-settings["max_cut"], min(settings["max_raise"], change))
    if planned_wages(island, ctx):
        change = 0.0
    new = scale_price(wage, (1 + change) * (1 + productivity_growth(f, ctx.turn)))
    if follows_average(island, f, ctx):
        average = island.economy.average_wage
        new = match_average(new, wage, average, wanted > f.workers, settings["max_raise"])
    new = affordable_wage(island, f, ctx, new)
    if is_contractor(ctx.config, f):
        # 土木業者の賃金は島の平均賃金より下げない（公共工事の労務単価。IN-30。受けた注文の分だけ
        # 雇うので人手の足りなさでは上がらず、平均の 6 割ほどのまま工事の代金との差が持ち主に回って
        # いた）
        new = max(new, contracts.wage_floor(island, ctx.config, f))
    return max(new, island.policy.minimum_wage, 1)


def affordable_wage(island: IslandState, f: Facility, ctx: StageContext, new: int) -> int:
    """賃金を new に上げたいときに、独立採算の施設が払える所まで（今の賃金より下げない）: 今の値段で
    変動費の利益が 0 になる賃金まで。商業・サービス業は、サービスの値段 × 1人の量まで。ほかの施設は
    new のまま。"""
    defs, config = ctx.defs, ctx.config
    wage = f.economy["wage"]
    if new <= wage or not is_self_supporting(f):
        return new
    prices = island.economy.prices
    if services.is_services(config, f):
        cap = int(prices.get(services.good_of(config), 0) * services.settings(config)["per_worker"])
        return min(new, max(wage, cap))
    if is_contractor(config, f):
        # 土木業者は、1 人が届ける工事の代金（予定価格まで）を超えて賃金を上げない（LB-06）
        top = contracts.ceiling(island, config) * contracts.per_worker(config) // 1000
        return min(new, max(wage, top))
    if is_transport(config, f):
        return new
    workers = fac.workers_of(defs, f) - fac.engineers_of(defs, f)  # 技術者の賃金は利益の側で引く
    if workers <= 0 or not fac.recipe_of(defs, fac.steady(f))["outputs"]:
        return new
    rate = freight.facility_rates(island, defs, config).get(f.id, 0)
    seen = ship_orders.prices_for(defs, config, f, prices)  # 注文のある造船所（FX-117）
    cap = variable_profit(defs, config, f, seen, 0, rate) // workers
    return min(new, max(wage, cap))


def engineer_unemployment(island: IslandState) -> float:
    """技術者の失業率（雇用の段で席に就けなかった技術者の割合）。"""
    pool = island.economy.workers.get(fac.ENGINEER, 0)
    if pool <= 0:
        return 0.0
    return island.scratch.get("engineers_left", 0) / pool


def engineer_wage_update(island: IslandState, f: Facility, ctx: StageContext) -> int:
    """次のターンの技術者の賃金: 一般の賃金（式 wage_update）と同じ式で、人手の足りなさは技術者の
    席の埋まらなかった割合、失業率は島の技術者の失業率で見る。技術者は一般の席にも就けるので、
    施設の一般の賃金より下げない。"""
    settings = ctx.config.get("labor")
    wage = fac.engineer_wage_of(ctx.config, f, f.economy["wage"])
    seats = f.economy.get("engineers_wanted", 0)
    hired = f.economy.get("engineers", 0)
    if seats > hired:
        gap = (seats - hired) / seats
    else:
        natural = settings["natural_unemployment"]
        gap = min(0.0, (natural - engineer_unemployment(island)) / natural)
    speed = settings["wage_speed"] if gap > 0 else settings["slack_speed"]
    change = settings["indexation"] * max(0.0, inflation(island.economy)) / YEAR + speed * gap
    planned = planned_wages(island, ctx)
    capped = settings["engineer_pay_cap"] and not planned
    falls = capped and settings["engineer_pay_falls"] and hired > 0
    general = f.economy["wage"]
    usual = fac.engineer_wage_of(ctx.config, None, general)
    # LB-52 イ。席が埋まり、島に余りがある月だけ、従来の式の下げ幅を広げる（物価の分を足して上げに
    # なる月は、ふつうの上げの月と同じに扱う）。
    surplus = falls and gap < 0 and change < 0 and wage > usual
    cut = settings["max_raise"] if surplus else settings["max_cut"]
    change = max(-cut, min(settings["max_raise"], change))
    if planned:
        change = 0.0
    growth = productivity_growth(f, ctx.turn)  # 施設の月の生産性の分は一般の賃金と同じ
    if surplus:
        # イの下限は島の目安でなく施設の倍率。物価の分を含め、生産性は乗せない。
        new = max(usual, scale_price(wage, 1 + change))
    else:
        new = max(scale_price(wage, (1 + change) * (1 + growth)), general)
    office = follows_average(island, f, ctx)
    if office and not surplus:
        # 席の足りない月も、相場より上げない。技術者は席のある限り勤め先を替えないので、上げても
        # 集まらず、足りない間は上がり続ける。相場より高い分は、料金にも載らない（設計書 17 PS-06）
        average = producer_services.elsewhere_pay(island)
        new = match_average(new, wage, average, False, settings["max_raise"])
        new = max(new, general)
    if not capped:
        return new

    target = engineer_pay.reference(island, ctx.config)
    if not hired:
        # 誰にも払っていない募集額はすぐに置き直す。事業所は PS-15 の相場まで。
        if office:
            offer = producer_services.going_pay(island) or usual
            target = min(target, offer)
        return max(general, target)

    new = min(new, max(wage, target))
    if falls and wage > target:
        # LB-52 ア。入れ替わる人の分だけ平均が下がる。イと重なる月は低い方。
        turnover = wage - (wage - target) * settings["attrition"]
        new = min(new, max(target, round_money(turnover)))
        new = min(new, max(target, conceded_engineer_wage(island, f, ctx, wage)))
    if new > wage and not office:
        new = affordable_engineer_wage(island, f, ctx, new)
    return max(new, general)


def conceded_engineer_wage(island: IslandState, f: Facility, ctx: StageContext, wage: int) -> int:
    """採算の割れた独立採算の施設が、技術者と話し合って下げる賃金（LB-54）: 今の値段で全力で動けば
    採算（変動費と設備の傷み）が合う所まで。1 か月に下げるのは
    labor.engineer_pay_concession の割合まで（0 なら下げない）。採算の合う施設・国庫直轄・産出の
    ない施設・サービス事業所は wage のまま。

    現実: 米国の航空会社の操縦士の賃金は、業績のよい時に相場より高くなり、経営が傾くと話し合いで
    下がった（デルタ航空は 2004 年に一度に 32.5%）。"""
    defs, config = ctx.defs, ctx.config
    most = config.get("labor").get("engineer_pay_concession", 0)
    engineers = fac.engineers_of(defs, f)
    if most <= 0 or engineers <= 0 or not is_self_supporting(f):
        return wage
    if producer_services.is_office(config, f.kind):
        return wage
    if not fac.recipe_of(defs, fac.steady(f))["outputs"]:
        return wage
    rate = freight.facility_rates(island, defs, config).get(f.id, 0)
    prices = ship_orders.prices_for(defs, config, f, island.economy.prices)
    subsidy = production_subsidy_rate(island, defs, config, f, ctx.turn)
    margin = margin_after_wear(defs, config, f, prices, f.economy["wage"], rate, subsidy)
    if margin >= 0:
        return wage
    return max(wage + margin // engineers, scale_price(wage, 1 - most))


def affordable_engineer_wage(island: IslandState, f: Facility, ctx: StageContext, new: int) -> int:
    """技術者の賃金を new に上げたいときに、独立採算の施設が払える所まで（今の賃金より下げない）:
    今の値段で変動費の利益が 0 になる賃金まで。ほかの施設は new のまま。"""
    defs, config = ctx.defs, ctx.config
    wage = fac.engineer_wage_of(config, f, f.economy["wage"])
    engineers = fac.engineers_of(defs, f)
    if new <= wage or engineers <= 0 or not is_self_supporting(f):
        return new
    if not fac.recipe_of(defs, fac.steady(f))["outputs"]:
        return new
    rate = freight.facility_rates(island, defs, config).get(f.id, 0)
    prices = ship_orders.prices_for(defs, config, f, island.economy.prices)
    profit = variable_profit(defs, config, f, prices, f.economy["wage"], rate)
    return min(new, wage + max(0, profit) // engineers)


def furlough_share(defs: Defs, config: Any, f: Facility) -> int:
    """このターンの賃金のうち払う割合（1万分の1。回7 後半）。

    電気・送電網・原料が足りずに動けなかった分の働き手には休業手当（labor.furlough_pay。労働基準法
    の休業手当は平均賃金の 6 割）だけ払い、ほかは満額。働き手は辞めずに残るので、物が戻ればすぐ
    動ける。
    原料が高い・買うお金がない（input_price・funds）のは施設の都合なので満額。操業目標を自分で
    下げた分や、工事中の施設も満額（雇う人数を目標に合わせているので）。
    ただし電力が高い・買うお金がない（input_price・funds の電力）は、電力不足と同じ休業手当のまま
    （PR #303 で「電力不足」の誤表示を分けたときに、賃金の扱いは変えないことにした。満額にすると、
    電気代も払えない施設の差し押さえが早まり、測りで企業の連鎖の差し押さえが増えた）。"""
    if not f.built or not stops.furloughed(config, f.status):
        return BASIS
    able = fac.labor_ratio(defs, f)
    if able <= 0:
        return BASIS
    busy = min(fac.FULL, f.operating_rate * fac.FULL // able)
    idle = fac.FULL - busy
    pay = to_basis(config.get("labor.furlough_pay"))
    return BASIS - (BASIS - pay) * idle // fac.FULL


def has_own_wage(defs: Defs, f: Facility) -> bool:
    """賃金を自分で見直す施設か（工事中の施設と公務員の施設は島の平均賃金で雇う）。"""
    return f.built and not is_public_service(defs, f) and "wage" in f.economy


def food_cost(island: IslandState, ctx: StageContext, persons: int) -> int:
    """persons 人の1ターンの食べ物を、前のターンの値段でいちばん安く買う額（消費税と家計の運賃を
    含む。economy/households.py の food_cost）。値段のない島では 0。"""
    return households_food_cost(island, ctx.defs, ctx.config, persons)


# 建設の段で賃金を払った、仕上がった工事の作業員の（賃金の額, 人数）。賃金の段が平均賃金に数える
# （LB-51）
CREWS = "finished_crews"


def pay_crew(island: IslandState, ctx: StageContext, site: Facility) -> None:
    """仕上がる工事 site の、じかに雇った作業員の賃金を払う（LB-51。labor.pay_finishing_crew が入の
    とき）。建設の段が、建ち上がる（建て増しは元の施設へ移る）直前に呼ぶ。作業員は仕上がると仕事を
    終えるので、後から来る賃金の段には、払う相手の人数が残っていない。"""
    if not island.has_economy or not ctx.config.get("labor.pay_finishing_crew"):
        return
    if site.workers <= 0 or "wage" not in site.economy:
        return
    # 賃金の段と同じく、失業している家計の人数を先に数え直す（何度数えても同じ）
    set_jobless(island, jobless_persons(ctx.defs, island))
    paid, workers, _, _ = Payroll.pay(island, ctx, site)
    before = island.scratch.get(CREWS, (0, 0))
    island.scratch[CREWS] = (before[0] + paid, before[1] + workers)


class Payroll(IslandStage):
    name = "payroll"

    def run_island(self, island: IslandState, ctx: StageContext) -> None:
        if not island.has_economy:
            return
        defs, config = ctx.defs, ctx.config
        # 雇用の段の結果で、失業している家計の人数を数え直す（仕事を失った人は預金を持って移る）
        set_jobless(island, jobless_persons(defs, island))
        # 土木業者に届けた工事の代金を、業者の賃金より先に払う（IN-32）
        contracts.settle(island, config)
        worker = household(GENERAL)
        # 一般の賃金（島の平均賃金）。建設の段で払った、仕上がった工事の作業員の分（LB-51）も数える
        paid, workers = island.scratch.pop(CREWS, (0, 0))
        skilled_paid = skilled_workers = 0  # 技術者の席の賃金
        elsewhere_paid = elsewhere_workers = 0  # そのうち、サービス事業所のほかの施設の分
        for f in sorted(island.facilities, key=lambda f: f.id):
            if f.workers <= 0 or "wage" not in f.economy:
                continue
            got = self.pay(island, ctx, f)
            paid += got[0]
            workers += got[1]
            skilled_paid += got[2]
            skilled_workers += got[3]
            if not producer_services.is_office(config, f.kind):
                elsewhere_paid += got[2]
                elsewhere_workers += got[3]
        if skilled_workers:
            island.scratch["engineer_wage"] = skilled_paid // skilled_workers
        if elsewhere_workers:
            island.scratch[producer_services.ENGINEER_WAGE_ELSEWHERE] = (
                elsewhere_paid // elsewhere_workers
            )
        # 解雇した人に解雇手当を払う（LB-43。雇用の段の economy["dismissed"]）
        for f in sorted(island.facilities, key=lambda f: f.id):
            general = f.economy.pop("dismissed", 0)
            skilled = f.economy.pop("dismissed_engineers", 0)
            if general or skilled:
                dismissal.pay(island, defs, config, f, general, skilled)
        hired, wage = infrastructure.payroll(island)  # インフラの作業員
        if hired > 0:
            amount = hired * wage
            funds.pay(island, infrastructure.PAYER, worker, amount, "wage", committed=True)
            self._withhold(island, amount)
            books.add_sector(island, books.CONSTRUCTION, "wages", amount)
            paid += amount
            workers += hired
        self._benefits(island, ctx)
        self._support(island, ctx)
        paid_wage = {  # このターンに払った一般と技術者の賃金
            f.id: (f.economy.get("wage", 0), f.economy.get("engineer_wage", 0))
            for f in island.facilities
        }
        capped = config.get("labor.engineer_pay_cap") and not planned_wages(island, ctx)
        if capped:
            engineer_pay.refresh(island, config)
        for f in island.facilities:
            if has_own_wage(defs, f):
                f.economy["wage"] = ctx.formula("wage_update")(island, f, ctx)
                if (
                    not capped
                    and follows_average(island, f, ctx)
                    and not f.economy.get("engineers")
                ):
                    # 技術者のいない事業所（建ったばかりか、席が空いた）は、建てる前の見積もりと同じ
                    # 賃金で募集する（PS-15。ほかの施設は、初めて雇う月に一般の賃金の決まった倍で
                    # 始まる）
                    office = producer_services.at_going_pay(island, config, f)
                    pay = fac.engineer_wage_of(config, office, f.economy["wage"])
                    f.economy["engineer_wage"] = max(pay, f.economy["wage"])
                elif fac.is_paused(f):
                    # 国が休止にした施設は、技術者の席が無いので、人手の足りなさでは動かさない。
                    # 一般の賃金より下げないのは、ほかの施設と同じ（FM-102）。目安（LB-52）が
                    # あれば、雇用が 0 の施設と同じに置き直す（前の賃金を残すと、再開した月に、
                    # 辞めさせる前の高い賃金で雇い直す）
                    if "engineer_wage" in f.economy:
                        pay = f.economy["engineer_wage"]
                        if capped:
                            pay = engineer_pay.reference(island, config)
                        f.economy["engineer_wage"] = max(pay, f.economy["wage"])
                elif "engineer_wage" in f.economy or (
                    capped
                    and fac.engineers_of(defs, f)
                    # 完成は雇用の後。初めての募集は従来の倍率（事業所は PS-15）。
                    and (f.ext.get(fac.FINISHED) != ctx.turn or follows_average(island, f, ctx))
                ):
                    f.economy["engineer_wage"] = ctx.formula("engineer_wage_update")(island, f, ctx)
                if wage_month(f, ctx.turn):
                    now = fac.productivity_of(f)
                    f.economy[PRODUCTIVITY_YEAR] = max(now, f.economy.get(PRODUCTIVITY_YEAR, 0))
        self._fill_plants(island, ctx, paid_wage)
        if workers:
            island.economy.average_wage = paid // workers
        if capped or (config.get("firms.entry_engineer_pay") and not planned_wages(island, ctx)):
            engineer_pay.refresh(island, config)
        keep = config.get("records.history_turns")
        history = [*island.economy.wage_history, island.economy.average_wage]
        island.economy.wage_history = history[-keep:]

    @classmethod
    def pay(cls, island: IslandState, ctx: StageContext, f: Facility) -> tuple[int, int, int, int]:
        """施設 f の働き手に、このターンの賃金を払う。（一般の賃金の額, 一般の人数, 技術者の席の
        賃金の額, 技術者の人数）を返す（島の平均賃金と、技術者の平均の賃金を出すのに使う）。"""
        defs, config = ctx.defs, ctx.config
        worker = household(GENERAL)
        payer = payer_of(defs, config, f)
        wage = f.economy["wage"]
        skilled = f.economy.get("engineers", 0)
        spared = f.economy.get("engineers_general", 0)
        # 労働の動員で割り当てた人（フェーズ3-4）は、動員の賃金で払う
        drafted = f.economy.get("mobilized", 0)
        drafted_pay = drafted * f.economy.get("mobilized_wage", 0)
        amount = wage * (f.workers - skilled - spared - drafted) + drafted_pay
        # 電気や原料が足りずに動けなかった分の働き手は休ませ、その分の賃金は休業手当
        # （labor.furlough_pay）だけ払う（回7 後半）
        cut = BASIS - furlough_share(defs, config, f)
        if cut > 0:  # 休んだ人数（休業手当で払った人）
            rest = BASIS - to_basis(config.get("labor.furlough_pay"))
            idle = (f.workers - drafted) * cut // max(1, rest)
            stats = island.stats
            stats["labor.furloughed"] = stats.get("labor.furloughed", 0) + idle
        # 払えないまま働いた人の分（雇用の段の economy["unpaid"]）は未払い賃金にする（回3）
        owed = min(amount, wage * f.economy.get("unpaid", 0))
        left = max(0, wage * f.economy.get("unpaid", 0) - owed)
        due = amount - owed  # 雇用の段で取り置いた分
        saved = part(due, cut)
        owed -= part(owed, cut)
        funds.pay(island, payer, worker, due - saved, "wage", committed=True)
        funds.release(island, payer, saved)
        cls._withhold(island, due - saved)
        arrears.add_wages(island, payer.entity, worker, owed)
        amount = due - saved + owed
        paid, workers = wage * (f.workers - skilled - drafted) + drafted_pay, f.workers - skilled
        skilled_paid = skilled_workers = 0
        if skilled or spared:  # 技術者の層に払う
            premium = fac.engineer_wage_of(config, f, wage) * skilled
            # 払えない席（遅配）に就いた余った技術者の分も未払い賃金にする（回4。一般の人の
            # 分だけを遅配にし、技術者には取り置いていない賃金を払って預金がマイナスになった）
            spared_owed = min(wage * spared, left)
            pay = premium + wage * spared - spared_owed
            saved = part(pay, cut)
            pay -= saved
            spared_owed -= part(spared_owed, cut)
            funds.release(island, payer, saved)
            funds.pay(island, payer, household(ENGINEERS), pay, "wage", committed=True)
            cls._withhold(island, pay, ENGINEERS)
            arrears.add_wages(island, payer.entity, household(ENGINEERS), spared_owed)
            pay += spared_owed
            amount += pay
            skilled_paid, skilled_workers = premium, skilled
        if not f.built:
            books.add_sector(island, books.CONSTRUCTION, "wages", amount)
            f.economy["capital"] = f.economy.get("capital", 0) + amount
        else:
            if is_public_service(defs, f):
                books.add_sector(island, books.GOVERNMENT, "wages", amount)
            elif is_contractor(config, f) and not is_self_supporting(f):
                # 国庫直轄の土木業者の賃金は、直営の作業員と同じ工事の部門の賃金（IN-36）
                books.add_sector(island, books.CONSTRUCTION, "wages", amount)
            books.add(island, f.id, books.WAGES, amount)
        return paid, workers, skilled_paid, skilled_workers

    @staticmethod
    def _fill_plants(
        island: IslandState, ctx: StageContext, paid: dict[int, tuple[int, int]]
    ) -> None:
        """要る人数を雇えなかった発電所の次のターンの賃金を、足りない人数が通勤圏のほかの働き口から
        移ってくる所まで 1 度に上げる（MK-57、power.staffing.max_raise）。
        power.staffing.engineers が入なら、技術者の席が空いた発電所の技術者の賃金も、島のほかの
        施設の技術者が移ってくる所まで上げる（4 版）。

        paid は施設の番号ごとの、このターンに払った賃金（一般, 技術者）。上げ幅は払った賃金の
        max_raise の割合まで、独立採算なら払える所まで（affordable_wage と
        affordable_engineer_wage）。ほかの施設の次のターンの賃金が決まった後に、人手の足りない発電所の
        分をみな求めてから書くので、施設の並び順では変わらない。計画経済の島の賃金は国が決めるので
        上げない。"""
        staffing = ctx.config.get("power.staffing")
        if not staffing["enabled"] or staffing["max_raise"] <= 0 or planned_wages(island, ctx):
            return
        up = 1 + staffing["max_raise"]
        skilled_too = engineers_move(ctx.config)
        raised = []
        for f in island.facilities:
            if not is_plant(ctx.defs, f) or f.workers <= 0 or not has_own_wage(ctx.defs, f):
                continue
            if fac.is_paused(f):  # 休止にした発電所は、見回りの人だけでよい（FM-102）
                continue
            wage, skilled = paid[f.id]
            need = min(scale_price(wage, up), wage_to_fill(island, ctx, f))
            if need > f.economy["wage"]:
                need = affordable_wage(island, f, ctx, need)
            engineers = 0
            if skilled_too:
                engineers = min(scale_price(skilled, up), engineer_wage_to_fill(island, ctx, f))
            raised.append((f, need, engineers))
        for f, wage, skilled in raised:
            f.economy["wage"] = max(f.economy["wage"], wage)
            if "engineer_wage" in f.economy:  # 技術者の賃金は施設の一般の賃金より下げない
                skilled = affordable_engineer_wage(island, f, ctx, skilled)
                f.economy["engineer_wage"] = max(
                    f.economy["engineer_wage"], f.economy["wage"], skilled
                )

    @staticmethod
    def _withhold(island: IslandState, amount: int, layer: str = GENERAL) -> None:
        """所得税を差し引いて政府に払い、残りを層 layer の可処分所得にする。"""
        tax = part(amount, island.policy.income_tax)
        ledger.pay(island, household(layer), ledger.GOV, tax, "tax_income")
        add_income(island, layer, amount - tax)

    @staticmethod
    def _benefits(island: IslandState, ctx: StageContext) -> None:
        """失業手当: 失業者（自給の農業をしている村の人を除く）1人に平均賃金の決めた割合。
        失業している家計の層（回3）に払う。"""
        rate = island.policy.unemployment_benefit
        if rate <= 0:
            return
        defs = ctx.defs
        share = fac.labor_share(defs, island)
        unemployed = sum(
            tile_jobless(defs, island, t, share) for t in island.tiles if t.population > 0
        )
        payer = Payer(ledger.GOV, UNEMPLOYMENT)
        benefit = part(island.economy.average_wage, rate)
        idle = island.scratch.get("engineers_left", 0)  # 席に就けなかった技術者
        for layer, count in ((jobless_layer(island), unemployed), (ENGINEERS, idle)):
            if layer not in island.economy.households:
                continue
            amount = min(count * benefit, funds.available(island, payer))
            if amount > 0:
                funds.pay(island, payer, household(layer), amount, "unemployment_benefit")
                add_income(island, layer, amount)

    @staticmethod
    def _support(island: IslandState, ctx: StageContext) -> None:
        """家計の支え合い（回7。家族・親せき・村の助け合い）。

        失業している家計の層が、このターンに使える見込みの額（式 consumption）で食べ物を買いきれない
        とき、足りない額（層の人数分の食べ物を、前のターンの値段でいちばん安く買う額。消費税と運賃を
        含む）を、一般の層と技術者の層が、このターンの可処分所得の household.support.share を
        上限に、所得の割合で分けて送る。送った額は送った側の所得から引き、受けた側の所得に足し、受けた側は
        その額を市場の段で食べ物に先に使う（island.scratch の SUPPORT）。働く家計の買い物はその分
        減る。手当が厚い国ほど送らなくて済む（現実の途上国では、親せきへの仕送りが世帯の所得の数%〜
        1割ほど）。household.food_from_savings（LB-53）が入なら、受ける層の預金でも足りない分だけを
        送る。資本家階級は別の家族として送らないが、株はあっても預金が尽きて飢えている
        （前のターンに食べきれなかったか、飢えの蓄えが残る）ときは受け取る（LB-35・LB-42）。
        受け取る層が2つなら、送る額は足りない額の割合で分ける。
        """
        from hakoniwa_core.economy import OWNERS
        from hakoniwa_core.modules.population import FED, HUNGER, still_hungry

        households = island.economy.households
        config = ctx.config
        recipients = [jobless_layer(island)]
        owners = households.get(OWNERS)
        if owners is not None and owners["persons"] > 0:
            threshold = to_milli(config.get("household.hungry.threshold"))
            hungry = owners.get(FED, fac.FULL) < threshold or still_hungry(
                owners.get(HUNGER, 0), config.get("population.hunger")
            )
            if hungry:
                recipients.append(OWNERS)
        shorts: dict[str, int] = {}
        for layer in recipients:
            state = households.get(layer)
            if state is None or state["persons"] <= 0:
                continue
            cost = food_cost(island, ctx, state["persons"])
            if cost <= 0:
                continue
            savings = ledger.money(island, household(layer))
            planned = min(consumption(island, layer, config, inflation(island.economy)), savings)
            if config.get("household.food_from_savings"):  # 自分の預金を先に使う（LB-53）
                # 市場の段は、前の値段より値幅の分だけ高い指値で食べ物を頼むので、預金はその値段で
                # 買える分だけ数える（ちょうど 1 か月分の月に、買いきれずに飢えない）
                width = to_basis(config.get("market.band"))
                planned = max(planned, min(cost, savings * BASIS // (BASIS + width)))
            if cost - planned > 0:
                shorts[layer] = cost - planned
        if not shorts:
            return
        income = island.scratch.get("income", {})
        share = to_basis(config.get("household.support.share"))
        room = {}
        for donor in (GENERAL, ENGINEERS):
            if donor not in households or donor in shorts:
                continue
            cap = part(max(0, income.get(donor, 0)), share)
            cap = min(cap, ledger.money(island, household(donor)))
            if cap > 0:
                room[donor] = cap
        total = sum(room.values())
        if total <= 0:
            return
        short = sum(shorts.values())
        sent = min(short, total)
        received: dict[str, int] = {}
        for donor, cap in sorted(room.items()):
            amount = min(cap, sent * cap // total)
            for layer, need in sorted(shorts.items()):
                piece = amount * need // short
                if piece > 0:
                    ledger.pay(island, household(donor), household(layer), piece, "family_support")
                    add_income(island, donor, -piece)
                    received[layer] = received.get(layer, 0) + piece
        if received:
            for layer, given in received.items():
                add_income(island, layer, given)
            island.scratch[SUPPORT] = received
            island.stats["households.support"] = sum(received.values())


# --- 命令 -------------------------------------------------------------------------


def check_labor_policy(island: IslandState, payload: dict[str, Any], defs: Defs) -> None:
    if not payload:
        raise OrderFailed("reason_invalid_payload")


def set_labor_policy(island: IslandState, payload: dict[str, Any], ctx: StageContext) -> None:
    """最低賃金（0 で決めない）・失業手当（平均賃金に対する % ）・解雇の決まり（LB-43。弱い・
    ふつう・強い。次のターンの雇用の段から効く）を決める。"""
    policy = island.policy
    if "dismissal" in payload:
        policy.dismissal = payload["dismissal"]
        terms = dismissal.terms(island, ctx.defs, ctx.config)
        args = {
            "dismissal": f"dismissal_{policy.dismissal}",
            "rate": round(terms["rate"] * 100, 1),
            "months": terms["months"],
        }
        island.log.append(LogEntry("dismissal_policy_set", args))
    if "minimum_wage" not in payload and "unemployment_benefit" not in payload:
        return
    if "minimum_wage" in payload:
        policy.minimum_wage = payload["minimum_wage"]
    if "unemployment_benefit" in payload:
        policy.unemployment_benefit = to_basis(payload["unemployment_benefit"] / 100)
    island.log.append(
        LogEntry(
            "labor_policy_set",
            {
                "minimum_wage": policy.minimum_wage,
                "unemployment_benefit": policy.unemployment_benefit / 100,
            },
        )
    )


def register(registry: Registry) -> None:
    registry.add_stage(Payroll())
    registry.add_formula("wage_update", wage_update)
    registry.add_formula("engineer_wage_update", engineer_wage_update)
    registry.add_order(
        OrderHandler("set_labor_policy", execute=set_labor_policy, check=check_labor_policy)
    )

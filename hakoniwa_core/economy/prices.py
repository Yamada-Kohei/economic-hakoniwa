"""値段の計算: 初めの値段（定義のレシピから「原価＋1割」で解く）と、施設の変動費。

原価は、投入財、賃金、設備の利子と減価償却（建設費 ×（年の利率 ÷ 12 ＋ 1 ÷ 減価償却のターン数））
の合計です。建設費は、工事の資材と、工事の人手（1ターンあたりの人数 × ターン数）の賃金です。
作り方が複数あれば安い方を使い、game.yaml の market.initial_prices.reference で施設を決めた財
（電力は火力発電所）はその施設の原価で決めます。追加パックで財を足しても同じ計算で値段が付きます。
人手だけで出すサービス（game.yaml の services。バランス調整）は「賃金 ÷ 働く人1人の量」に
上乗せします。
建国のときに置く施設の産業（昔からの産業）は、建国の経験の係数（economy/experience.py の
founding_factor）の生産性で作るとみて、1単位あたりの原価をその係数で割ります（W-186 の直し 回1）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from hakoniwa_core import facilities as fac
from hakoniwa_core import stock
from hakoniwa_core.config import GameConfig
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.defs import Defs
from hakoniwa_core.defs.kinds import is_recycled, is_variant
from hakoniwa_core.economy import equipment, experience, is_bank, is_self_supporting, power_fuel
from hakoniwa_core.economy.freight import fee as freight_fee
from hakoniwa_core.economy.stats import price_level
from hakoniwa_core.exploration import base_resources
from hakoniwa_core.market import auction
from hakoniwa_core.state import OWNER_PRIVATE, Facility, IslandState
from hakoniwa_core.units import (
    BASIS,
    MAX_PRICE,
    QUANTITY_SCALE,
    money_of,
    part,
    round_money,
    scale_price,
    to_basis,
)

Prices = Mapping[str, int]
# market の切り替え: 燃料と肥料に払える値段を、燃料と肥料が足りているとみた作り方で見る（FM-82）
SUPPLIED_LIMIT = "supplied_input_limit"
# market の切り替え: 畑の肥料に払える値段を、肥料なしで作るより得になる値段までにする（MK-62）
GAIN_LIMIT = "fertilizer_gain_limit"


def construction_cost(defs: Defs, kind: str, prices: Prices, wage: float) -> float:
    """施設 kind の建設費（資材の代金と、工事の人手の賃金）。"""
    construction = defs.facilities[kind]["construction"]
    materials = sum(
        prices.get(g, 0) * q / QUANTITY_SCALE for g, q in construction.get("materials", {}).items()
    )
    return materials + construction.get("labor", 0) * construction["turns"] * wage


def site_cost(defs: Defs, config: GameConfig, kind: str, prices: Prices, wage: float) -> float:
    """空き地に建てる工場の造成で増える建設費（FM-61）: 造成の資材の代金と、工期を延ばした分の
    人手（施設の人手 × 造成のターン数）と造成の作業員（工期の全部）の賃金。"""
    site = config.get("firms.site_work")
    construction = defs.facilities[kind]["construction"]
    materials = sum(prices.get(g, 0) * q / QUANTITY_SCALE for g, q in site["materials"].items())
    turns = construction["turns"] + site["turns"]
    labor = construction.get("labor", 0) * site["turns"] + site["labor"] * turns
    return materials + labor * wage


def hookup_cost(hookup: Mapping[str, Any], prices: Prices, wage: float) -> float:
    """民営の工場の引き込みの送電線で増える建設費（FM-84）: 送電線の資材（hookup["materials"]、
    1000 分の 1）の代金と、人手（hookup["labor"]、人・ターン）の賃金。"""
    materials = sum(
        prices.get(g, 0) * q / QUANTITY_SCALE for g, q in hookup.get("materials", {}).items()
    )
    return materials + hookup.get("labor", 0) * wage


def capital_cost(defs: Defs, config: GameConfig, kind: str, prices: Prices, wage: float) -> float:
    """1ターンの設備の費用: 建設費の利子と、設備の傷み（回6。economy/equipment.py。設備を持たない
    施設は建設費を firms.depreciation_turns ターンで割った分）。"""
    rate = config.get("market.initial_prices.capital_rate")
    cost = construction_cost(defs, kind, prices, wage)
    worn = equipment.yearly_wear(defs, config, kind, prices) / TURNS_PER_YEAR
    if worn <= 0:
        worn = cost / config.get("firms.depreciation_turns")
    return cost * rate / TURNS_PER_YEAR + worn


def _recipe_cost(
    defs: Defs,
    config: GameConfig,
    kind: str,
    recipe: Mapping[str, Any],
    prices: Prices,
    wage: float,
    engineer_wage: int | None = None,
) -> float:
    """全力で1ターン動いたときの原価。"""
    inputs = sum(prices.get(g, 0) * q / QUANTITY_SCALE for g, q in recipe["inputs"].items())
    labor = fac.labor_cost(
        defs, config, kind, wage, labor=recipe.get("labor", 1.0), engineer_wage=engineer_wage
    )
    capital = capital_cost(defs, config, kind, prices, wage)
    return inputs + labor + capital


def unit_cost(
    defs: Defs,
    config: GameConfig,
    kind: str,
    recipe: Mapping[str, Any],
    prices: Prices,
    wage: float,
    engineer_wage: int | None = None,
) -> float:
    """施設 kind が作り方 recipe で作る物の、1単位あたりの原価（作る物が複数なら量で割り振る）。"""
    total = sum(recipe["outputs"].values())
    if total <= 0:
        return 0.0
    return (
        _recipe_cost(defs, config, kind, recipe, prices, wage, engineer_wage)
        * QUANTITY_SCALE
        / total
    )


_INITIAL: dict[
    tuple[int, int, tuple[str, ...] | None], tuple[Defs, GameConfig, dict[str, int]]
] = {}


def initial_prices(
    defs: Defs, config: GameConfig, resources: Iterable[str] | None = None
) -> dict[str, int]:
    """財ごとの初めの値段（財 1 単位あたり）。定義と設定（と地下資源）ごとに1度だけ解く。

    resources（島の地下資源）を渡すと、その島で使える作り方（要る地下資源があり、原料をみな島で
    作れる作り方）だけで解く。石材のない島の建材は木材から作る原価で決まる（安い作り方の値段の
    ままだと、木材から作る工場が原料を買えない）。島で作れない財は、どの島でも同じ値段。
    """
    chosen = None if resources is None else tuple(sorted(set(resources)))
    key = (id(defs), id(config), chosen)
    cached = _INITIAL.get(key)
    if cached is None or cached[0] is not defs or cached[1] is not config:
        if chosen is None:
            prices = _solve_prices(defs, config)
        else:
            prices = _solve_prices(defs, config, set(chosen), initial_prices(defs, config))
        cached = (defs, config, prices)
        _INITIAL[key] = cached
    return dict(cached[2])


def cost_prices(
    defs: Defs,
    config: GameConfig,
    resources: Iterable[str],
    wage: float,
    fixed: Prices,
) -> dict[str, int]:
    """初めの値段と同じ解き方（原価＋1割）を、賃金 wage と島の地下資源 resources で解き直した値段
    （計画経済の公定価格の自動の見直し。フェーズ3-4）。島で作れない財は fixed の値段のまま。"""
    return _solve_prices(defs, config, set(resources), fixed, wage)


def _usable(recipe: Mapping[str, Any], resources: set[str], made: set[str]) -> bool:
    resource = recipe.get("requires_resource")
    return (resource is None or resource in resources) and set(recipe["inputs"]) <= made


def _solve_prices(
    defs: Defs,
    config: GameConfig,
    resources: set[str] | None = None,
    fixed: Prices | None = None,
    wage: float | None = None,
) -> dict[str, int]:
    """resources を渡すと、その島で使える作り方だけで解く。作る施設のない財は fixed の値段。
    wage を省くと初めの賃金（labor.initial_wage）。"""
    settings = config.get("market.initial_prices")
    if wage is None:
        wage = config.get("labor.initial_wage")
    markup = 1 + settings["markup"]
    reference = settings.get("reference") or {}
    # 鉄くずの回収と電炉（FM-88）でつながる財も、島の作れる物に数えない（その作り方は値段の基準に
    # しないので、数えると鉄鉱石のない島の鋼鉄を使う物の値段が、切のときと変わる）
    made = None if resources is None else fac.producible_goods(defs, resources, recycled=False)
    producers: dict[str, list[tuple[str, str, Mapping[str, Any]]]] = {}
    for kind, fdef in defs.facilities.items():
        for rname, recipe in fdef["recipes"].items():
            if is_variant(rname, recipe):  # 電子機器・農場の段階の作り方は、値段の基準にしない
                continue
            if is_recycled(recipe):  # 鉄くず・銅くずで作る作り方も基準にしない（FM-88）
                continue
            if resources is not None and made is not None and not _usable(recipe, resources, made):
                continue
            for good in recipe["outputs"]:
                if good in reference and reference[good] != kind:
                    continue
                producers.setdefault(good, []).append((kind, rname, recipe))
    fixed = fixed or {}
    # 建国で置く施設の作り方は、昔からの産業の経験の係数の生産性で作る（産出が係数倍なので、1単位の
    # 原価は係数で割る）
    founded = experience.founding_recipes(defs)
    skill = experience.founding_factor(config)
    prices: dict[str, float] = {g: float(fixed.get(g, settings["default"])) for g in defs.goods}
    for _ in range(settings.get("iterations", 500)):
        changed = 0.0
        for good in sorted(producers):
            best = None
            for kind, rname, recipe in producers[good]:
                unit = unit_cost(defs, config, kind, recipe, prices, wage)
                if (kind, rname) in founded:
                    unit /= skill
                best = unit if best is None else min(best, unit)
            assert best is not None
            new = best * markup
            changed = max(changed, abs(new - prices[good]) / max(new, 1.0))
            prices[good] = new
        if changed < 1e-12:
            break
    # 人手だけで出す物（サービス。game.yaml の services）は、賃金 ÷ 1人の量に上乗せ
    services = config.raw.get("services")
    if services and services["good"] in prices:
        prices[services["good"]] = wage / services["per_worker"] * markup
    return {g: max(1, round_money(p + 0.5)) for g, p in prices.items()}


def variable_profit(
    defs: Defs,
    config: GameConfig,
    f: Facility,
    prices: Prices,
    wage: int,
    freight: int,
    subsidy: int = 0,
    fuel_prices: Prices | None = None,
) -> int:
    """全力で1ターン動いたときの変動費の利益（売上 − 投入財 − 賃金 − 電気代 − 運賃）。
    賃金は一般の賃金 wage と、施設の技術者の賃金（facilities.labor_cost）。

    freight は施設の運賃の率（1万分の1。economy/freight.py の財ごとの率も受ける）。電力は送電網で
    送るので運賃がかからない。産出は生産性（インフラ・教育・汚染の係数）を掛けた量で見る。
    subsidy は売上に付く生産補助の率（1万分の1）。投入財の買いと操業判断では補助も売上に足す。

    商業・サービス業（game.yaml の services）はレシピを持たないので、雇う人数の目安の分だけ
    人を雇ったときの売上 − 賃金で見る（銀行の審査と持ち主の出資の判断に使う）。
    """
    services = config.raw.get("services")
    if services and f.kind == services["facility"]:
        per_seat = prices.get(services["good"], 0) * services["per_worker"] - wage
        return round_money(f.economy.get("seats", 0) * per_seat)
    power = config.get("power.good")
    f = fac.steady(f)  # 畑を作り替えている途中なら、今の作物で見る（回3）
    recipe = fac.recipe_of(defs, f)
    if fuel_prices is None:
        fuel_prices = power_fuel.input_prices(defs, config, f, prices)
    value = 0
    for good, qty in fac.outputs_of(defs, f).items():
        amount = money_of(prices.get(good, 0), qty)
        value += amount if good == power else amount - freight_fee(amount, freight, good)
        value += part(amount, subsidy)
    for good, qty in recipe["inputs"].items():
        amount = money_of(fuel_prices.get(good, prices.get(good, 0)), qty)
        value -= amount if good == power else amount + freight_fee(amount, freight, good)
    return value - fac.labor_cost(defs, config, f.kind, wage, f)


def input_limit(
    defs: Defs,
    config: GameConfig,
    f: Facility,
    good: str,
    prices: Prices,
    wage: int,
    freight: int,
    ahead: float = 0.0,
    subsidy: int = 0,
) -> int:
    """投入財 good に払える一番高い値段: 変動費の利益が0になる値段（0以上）。

    買い手の指値の上限に使う（品切れが続いても、作っても損になる値段までは買い上がらない）。
    産出物もほかの投入財も今の値段で見る（2026-11-01 の価格の決まり方の直し 第2弾。前は産出物が
    今より値幅の分高く売れると見ていたので、原料の買い手が自分の製品の値上がりを先取りして買い
    上がり、つながった財が一緒に上がった）。電力は運賃がかからないので、電力のときは freight を
    見ない。

    subsidy は施設の売上に付く生産補助の率（1万分の1）。産出の売上にこの率の補助を加えて見る。

    ahead は、産出物が今の値段のその割合だけ高く売れると見る分（電力の買いだけ。生産の段で1度だけ
    買い上がりなしで買うので、今までどおり market.band を渡す。仮: 電力を料金表で買う形の代わり）。

    機械化した畑の燃料と肥料ありの畑の肥料は、market.supplied_input_limit が入なら、手元の割合に
    よらず、燃料と肥料が足りているとみた作り方（facilities.supplied。機械の畑はみな機械で、肥料ありの
    畑はみな肥料ありで動く）で見る（FM-82）。買う量（市場の _input_needs の fuelled=False）と同じ
    物差し。切なら今の作り方で見るので、燃料を切らして手作業に戻った畑には燃料が要らず、払える値段が
    0 になる。独立採算の農場は燃料の値段が下がっても買い直さず、手作業のままだった（公開世界の掲示板
    t/25 #133。肥料を切らした畑の肥料も同じ）。

    肥料ありの畑の肥料は、market.fertilizer_gain_limit が入なら、肥料なしで作っても出る利益を引いて
    見る（MK-62。肥料ありでもなしでも利益が同じになる値段。鉄くず charge_limit と同じ形）。肥料が
    切れても肥料なしの収量になるだけ（FM-53）なので、農場全体の利益をつぎ込む値段までは払わない。
    肥料なしで作ると損なら、肥料ありの利益が 0 になる値段のまま。
    """
    full = good in (fac.FUEL, fac.FERTILIZER) and config.get("market").get(SUPPLIED_LIMIT, False)

    def view(g: Facility) -> Facility:
        seen = fac.steady(g)  # 畑を作り替えている途中なら、今の作物で見る（回3）
        return fac.supplied(seen) if full else seen

    steady = view(f)
    recipe = fac.recipe_of(defs, steady)
    if recipe["inputs"].get(good, 0) <= 0 and fac.FIELDS in f.economy:
        # 前の作物の畑にだけ要る原料（肥料に化学品を使う綿の畑を、肥料のいらない穀物に替えている
        # 途中など）は、その畑の作り方で払える値段で買う（畑がみなその作り方とみた写しで見る）。
        # 原料あたりの採算は畑の割合によらない（産出・原料・その畑の働き手の賃金が、みな割合に
        # 比べて決まる）。
        # 新しい作物で見ると上限が 0 になり、前の畑が「原料が割高」で止まった（Codex の試し遊び、
        # ターン 250〜300）。今の畑を混ぜた作り方で見ても、蒔いて育っている畑の分の賃金まで前の畑に
        # 負わせるので、作り替えの半ばから上限が 0 になる
        recipes = defs.facilities[f.kind]["recipes"]
        old = [
            (share, name)
            for name, share in f.economy[fac.FIELDS].items()
            if share > 0 and recipes[name].get("inputs", {}).get(good, 0) > 0
        ]
        if old:
            steady = view(replace(f, recipe=max(old)[1]))
            recipe = fac.recipe_of(defs, steady)
    qty = recipe["inputs"].get(good, 0)
    if qty <= 0:
        return 0
    amount = money_of(prices.get(good, 0), qty)
    if good != config.get("power.good"):
        amount += freight_fee(amount, freight, good)
    seen = dict(prices)
    if ahead:
        for g in recipe["outputs"]:
            seen[g] = scale_price(prices.get(g, 0), 1 + ahead)
    room = (
        variable_profit(defs, config, steady, seen, wage, freight, subsidy, fuel_prices={}) + amount
    )
    if good == fac.FERTILIZER and config.get("market").get(GAIN_LIMIT, False):
        plain = fac.unfertilized(steady)
        if fac.recipe_of(defs, plain)["inputs"].get(good, 0) < qty:  # 肥料なしでも作れる畑
            profit = variable_profit(
                defs, config, plain, seen, wage, freight, subsidy, fuel_prices={}
            )
            room -= max(0, profit)
    return max(0, room * QUANTITY_SCALE // qty)


def charge_limit(
    defs: Defs,
    config: GameConfig,
    f: Facility,
    good: str,
    prices: Mapping[str, int],
    wage: int,
    freight: int,
    subsidy: int = 0,
) -> int:
    """原料に混ぜられる物 good（製鉄所の鉄くず。FM-88）に払える一番高い値段: 混ぜても混ぜなくても
    変動費の利益が同じになる値段（減る鉄鉱石・石炭・人手の費用まで。0 以上）。"""

    def profit(g: Facility) -> int:
        return variable_profit(
            defs, config, g, dict(prices), wage, freight, subsidy, fuel_prices={}
        )

    whole = fac.with_charge(f, fac.FULL)
    qty = fac.recipe_of(defs, whole)["inputs"].get(good, 0)
    if qty <= 0:
        return 0
    amount = money_of(prices.get(good, 0), qty)
    amount += freight_fee(amount, freight, good)
    saved = profit(whole) + amount - profit(fac.with_charge(f, 0))
    return max(0, saved * QUANTITY_SCALE // qty)


def production_subsidy_rate(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility, turn: int
) -> int:
    """会計の生産補助と同じ対象・期限で、施設の売上に付く率（1万分の1）を合計する。"""
    if not is_self_supporting(f) or is_bank(config, f):
        return 0
    outputs = fac.recipe_of(defs, f)["outputs"]
    return sum(
        s["rate"]
        for s in island.policy.subsidies
        if s["kind"] == "production"
        and s.get("until", 0) >= turn
        and (s.get("good") in outputs or (s.get("x"), s.get("y")) == (f.x, f.y))
    )


def subsidized_floor(
    island: IslandState,
    defs: Defs,
    config: GameConfig,
    f: Facility,
    good: str,
    prices: Prices,
    wage: int,
    freight: int,
    turn: int,
    fuel_prices: Prices | None = None,
) -> int:
    """生産補助を受け取った後に、1単位の変動費を取り戻せる売り値。"""
    floor = unit_floor(defs, config, f, good, prices, wage, freight, fuel_prices)
    subsidy = production_subsidy_rate(island, defs, config, f, turn)
    return round_money(floor * BASIS / (BASIS + subsidy))


def unit_floor(
    defs: Defs,
    config: GameConfig,
    f: Facility,
    good: str,
    prices: Prices,
    wage: int,
    freight: int,
    fuel_prices: Prices | None = None,
) -> int:
    """独立採算の売り手が出せる一番安い希望価格: 1単位あたりの変動費（投入財の運賃を含む）と、
    全力で動いたときの1単位あたりの設備の傷み（回6）。

    希望価格は運賃を払った後に手元に残る額なので、売るときの運賃はここでは足さない（板寄せに
    出すときに足す。hakoniwa_core/modules/market の seller_limit）。作る物が複数なら、変動費を
    初めの値段（地下資源によらない世界の値段）で割り振る（今の値段で割り振ると、余った物の値段が
    下がるほどその物の取り分が減って値段が 0 に向かい、もう一方の値段は上がり続けた。フェーズ3-2
    の製油所の燃料と化学品）。
    """
    power = config.get("power.good")
    f = fac.steady(f)  # 畑を作り替えている途中なら、今の作物で見る（回3）
    recipe = fac.recipe_of(defs, f)
    outputs = fac.outputs_of(defs, f)
    if good not in outputs or outputs[good] <= 0:
        return 0
    cost = fac.labor_cost(defs, config, f.kind, wage, f)
    if fuel_prices is None:
        fuel_prices = power_fuel.input_prices(defs, config, f, prices)
    for g, qty in recipe["inputs"].items():
        amount = money_of(fuel_prices.get(g, prices.get(g, 0)), qty)
        cost += amount if g == power else amount + freight_fee(amount, freight, g)
    # 設備が1か月に傷む値打ち（回6）。使わなくても傷むが、売り値で取り戻さなければ直せない（国の
    # 水力発電所が賃金だけの値段で売り、電気料金が初めの 0.3 倍まで下がって火力発電所が閉じた）
    worn = fac.scaled(f, equipment.yearly_wear(defs, config, f.kind, prices))
    cost += round_money(worn / TURNS_PER_YEAR)
    if len(outputs) > 1:
        reference = initial_prices(defs, config)
        worth = {g: max(1, reference.get(g, 0)) * q for g, q in outputs.items()}
        share = cost * worth[good] / sum(worth.values())
    else:
        share = cost
    return round_money(share * QUANTITY_SCALE / outputs[good])


# economy.ext: 財 → {"stall": 売りに出ていて買われなかったターン数, "low": その間の一番安い指値,
# "ref": 慣れた値段}
USUAL = "usual"


def usual_price(island: IslandState, good: str, turns: int, reprice: int = 0) -> int:
    """家計が見る「いつもの値段」: 直近 turns ターンの値段の平均（記録がなければ今の値段）。

    家計が買った量の記録のある財（消費財）は、家計が買ったターンの値段だけで平均し、その間に1度も
    買っていなければ今の値段にする。売り買いのなかったターンの値段（気配や、作る費用に向けて上げた
    値段）は誰も払っていないので、いつもの値段に数えない（数えると、作り始めた財の指値が何ターンも
    売りの値段に届かず、売れないまま作る施設が閉じた。試し遊び4回目）。

    reprice（household.reprice_turns）が 1 以上なら、値上がりに慣れた値段（adapt_usual）を下限に
    する（回7 後半。W-77）。"""
    economy = island.economy
    fixed = island.ext.get("plan", {}).get("prices", {}).get(good)
    if fixed:  # 計画経済の公定価格（フェーズ3-4。economy/plan.py）がいつもの値段
        return fixed
    history = economy.price_history.get(good, [])[-turns:]
    if not history:
        return economy.prices.get(good, 1)
    bought = economy.bought_history.get(good)
    if bought is not None:
        paid = [p for p, q in zip(reversed(history), reversed(bought), strict=False) if q > 0]
        usual = max(1, round_money(sum(paid) / len(paid))) if paid else economy.prices.get(good, 1)
        if reprice > 0:
            usual = max(usual, economy.ext.get(USUAL, {}).get(good, {}).get("ref", 0))
        return usual
    return max(1, round_money(sum(history) / len(history)))


def adapt_usual(island: IslandState, config: GameConfig, asks: dict[str, int]) -> None:
    """値上がりに慣れる（市場の段の終わり。回7 後半。W-77）。

    前は、いつもの値段が買った月の古い値段のままなので、費用が上がって値上がりした自動車や燃料を
    1年近く買わず、売り手も買い手もいるのに取引が止まった。売りに出ていたのに家計が1つも買わなかった
    ターンが household.reprice_turns 続いたら、いつもの値段をその間の売りの一番安い指値（asks。
    店に並んだ値段）との半ばまで上げる（慣れた値段 ref。人は値上がりに少しずつ慣れる）。売りの
    なかったターンは数えない。家計が買えば数え直し、買った値段の平均が慣れた値段に届いたら
    慣れた値段は要らなくなる。"""
    turns = config.get("household.reprice_turns")
    if turns <= 0:
        return
    economy = island.economy
    table = economy.ext.setdefault(USUAL, {})
    for good in sorted(asks):
        ask = asks[good]
        bought = economy.bought_history.get(good, [])
        entry = table.get(good, {})
        if bought and bought[-1] > 0:
            entry["stall"] = 0
            plain = usual_price(island, good, config.get("household.usual_price_turns"))
            if plain >= entry.get("ref", 0):
                entry.pop("ref", None)
        elif ask > 0:
            entry["stall"] = entry.get("stall", 0) + 1
            entry["low"] = min(ask, entry.get("low", ask)) if entry["stall"] > 1 else ask
            if entry["stall"] >= turns:
                usual = usual_price(island, good, config.get("household.usual_price_turns"), 1)
                if entry["low"] > usual:
                    entry["ref"] = usual + (entry["low"] - usual + 1) // 2
                entry["stall"] = 0
        if entry.get("stall") or "ref" in entry:
            table[good] = entry
        else:
            table.pop(good, None)


# economy.ext: 財 → {"stall": 工事の買いが約定しなかったターン数, "low": その間の一番安い売りの指値,
# "ref": 積算し直した値段}（工事・インフラ・設備の直しの資材。2026-11-01）
SITE_USUAL = "site_usual"


def _plain_limit(island: IslandState, config: GameConfig, good: str, width: int) -> int:
    """積算し直した値段を見ない、工事の資材のふだんの指値（material_limit）。"""
    settings = config.get("household")
    usual = usual_price(island, good, settings["usual_price_turns"], settings["reprice_turns"])
    _, high = auction.band(island.economy.prices.get(good, 1), width)
    return min(high, scale_price(usual, max(settings["consumer_goods_tiers"])))


def material_limit(island: IslandState, config: GameConfig, good: str, width: int) -> int:
    """工事とインフラの資材の買いの指値: 値幅の上端と、いつもの値段の一番上の段
    （household.consumer_goods_tiers）の安い方（フェーズ3-2。値幅の上端で買い続けると、品薄の
    島で機械と鋼鉄の値段が初めの数十〜数百倍まで上がった。高ければ工事が待つ）。積算し直した
    値段（adapt_materials）があれば、それより低くはしない。"""
    limit = _plain_limit(island, config, good, width)
    if good in island.ext.get("plan", {}).get("prices", {}):  # 公定価格の財は積算し直さない
        return limit
    ref = island.economy.ext.get(SITE_USUAL, {}).get(good, {}).get("ref", 0)
    return max(limit, ref)


def works_slide(config: GameConfig) -> int:
    """国庫が払う工事の資材の積算の値段が、1 か月に相場へ付いていける割合（1 万分の 1。MK-65、
    market.works_price_slide）。0 は付いていかない（前の動き）。古い設定では 0。"""
    return max(0, to_basis(config.get("market").get("works_price_slide", 0)))


def _slid(price: int, slide: int) -> int:
    return price * (BASIS + slide) // BASIS


def works_price_cap(island: IslandState, config: GameConfig, good: str) -> int:
    """国庫が払う工事の資材の指値を、売りの指値に合わせて上げてよい上限（MK-65）: 積算し直した値段
    （adapt_materials の ref）の market.works_price_slide 増し。まだ積算し直していない財と、ふだんの
    指値が積算し直した値段に届いた財（どちらも、いつもの値段で待つ）と、公定価格の財は 0
    （上げない）。"""
    slide = works_slide(config)
    if slide <= 0 or good in island.ext.get("plan", {}).get("prices", {}):
        return 0
    ref = island.economy.ext.get(SITE_USUAL, {}).get(good, {}).get("ref", 0)
    if ref <= _plain_limit(island, config, good, to_basis(config.get("market.band"))):
        return 0
    return _slid(ref, slide)


def site_material_cost(
    island: IslandState, defs: Defs, config: GameConfig, f: Facility, *, remaining: bool = False
) -> int:
    """着工の見積りと、現在の買い値による未調達資材の代金。運賃と賃金は含めない。"""
    width = to_basis(config.get("market.band"))
    total = fac.total_progress(defs, f)
    cost = 0
    for good, qty in fac.materials_of(defs, f).items():
        if remaining:
            qty = max(0, qty - qty * f.progress // total - stock.total(f.stock, good))
        cost += money_of(material_limit(island, config, good, width), qty)
    return cost


def adapt_materials(
    island: IslandState,
    config: GameConfig,
    width: int,
    asks: dict[str, int],
    bought: dict[str, int],
    paid: Mapping[str, int] | None = None,
) -> None:
    """工事の資材の積算のし直し（市場の段の終わり。2026-11-01 の価格の決まり方の直し 第2弾）。

    asks は、このターンに工事・インフラ・設備の直し・公営住宅・建て直しが買いを出した財の、売り手
    （海外の商人を含む）の一番安い指値（売りがなければ 0）。bought はそのうち約定した量。
    売りが出ていたのに工事の買いが1つも約定しないターンが household.reprice_turns 続いたら、
    積算し直した値段 ref を、その間の一番安い売りの指値にする（公共工事の入札が不調なら、今の
    相場で積算し直す）。売りのないターンは数えない。工事が買えたら数え直し、ref は今の一番安い
    売りの指値より高くはしない（売り手が下げたら下げる）。ふだんの指値が ref に届いたら外す。

    前は工事の指値が「値幅の上端」と「12 ターン平均の 1.05 倍」の安い方に止まり、作り手の費用が
    上がって売りの指値がそれより高くなると、売り手も買い手もいるのに機械の取引が何十ターンも
    止まった（W-180）。積算し直すと、作り手の費用の上がった分は工事の値段に乗る（費用までで、
    売り手の指値より高くは買わない）。

    海外の商人の売りも数える（2026-11-10）。前は商人の値段（初めの値段の何倍か）を島の相場に数え
    なかったので、島に作り手がなく商人しか売らない財は、商人の値段が上がると（2026-11-08 に島で
    作る費用から決める形にして、石材のない島で建材が約 1.5 倍）、売りがあるのに工事が1年近く買えず、
    公開世界の半分の国で公共事業が止まった。現実の役所も、国内に作り手がなければ輸入品の値段で
    積算し直す。商人より安い島の売り手がいれば、一番安い方になる。

    paid は、国庫が払う工事が指値を ref より上げて買えた財の約定価格（MK-65、works_price_cap の
    上限まで）。次のターンの ref はその値段にする（毎月の相場で単価を直す）。待っている間に控える
    一番安い指値も、1 か月に market.works_price_slide までは相場に付いていかせる。前は、売り手が毎月
    少しずつ値上げすると、待ち始めの月の安い指値で積算し直すので、次の月にまた届かなかった（W-403）。
    """
    turns = config.get("household.reprice_turns")
    if turns <= 0:
        return
    slide = works_slide(config)
    economy = island.economy
    table = economy.ext.setdefault(SITE_USUAL, {})
    for good in sorted(asks):
        ask = asks[good]
        entry = table.get(good, {})
        if bought.get(good, 0) > 0:
            entry["stall"] = 0
            ref = max(entry.pop("ref", 0), (paid or {}).get(good, 0))
            if ask > 0:
                ref = min(ref, ask)
            table[good] = entry  # ref を外したときの、ふだんの指値と比べる
            if material_limit(island, config, good, width) < ref:
                entry["ref"] = ref
        elif ask > 0:
            entry["stall"] = entry.get("stall", 0) + 1
            low = _slid(entry.get("low", ask), slide)
            entry["low"] = min(ask, low) if entry["stall"] > 1 else ask
            if entry["stall"] >= turns:
                table[good] = entry
                if entry["low"] > material_limit(island, config, good, width):
                    entry["ref"] = entry["low"]
                entry["stall"] = 0
        if entry.get("stall") or "ref" in entry:
            table[good] = entry
        else:
            table.pop(good, None)


def price_at(base: int, level: float) -> int:
    """初めの値段 base に、物価などの倍率 level を掛けた値段（1 単位 MAX_PRICE まで。OV-31）。"""
    return min(MAX_PRICE, scale_price(base, level))


def add_missing_prices(island: IslandState, defs: Defs, config: GameConfig) -> list[str]:
    """定義にあって島の値段のない財（前のフェーズから続く島の、新しい品目）に値段を置き、置いた財を
    返す。値段は島の初めの値段に、今の物価の高さ（stats.price_level）を掛けたもの（フェーズ3-2。
    値段がないと 1 と見て、値幅が 1 のまま動かず、作っても売っても値段が 1 のままだった）。"""
    prices = island.economy.prices
    missing = sorted(set(defs.goods) - set(prices))
    if not missing:
        return []
    base = initial_prices(defs, config, base_resources(island))
    level = price_level(island.economy, config)
    for good in missing:
        price = price_at(base.get(good, 1), level)
        prices[good] = price
        island.economy.price_history[good] = [price]
    return missing


def plan_own_materials(island: IslandState, defs: Defs, config: GameConfig, f: Facility) -> None:
    """着工する工事 f の資材のうち、建てる施設の作り方が産む物（fac.own_materials。森の伐採場の
    木材）が島で手に入らないとき、工事の人手でその場で作ると決める（W-289。開拓地の最初の小屋は、
    その場で切った木で建てる）。

    手に入らないとは、島の市場に売り（輸入を含む）が出ておらず、国営の工事なら国の倉庫にもないこと。
    売りがあれば今までどおり買う（市場があるときに作るか買うかを値段で選ぶのは、値段と生産性の根拠が
    そろってから。掲示板 #1115）。作る人手は、作り方の働き手 ÷ 産出 × 量を、建てるマスの生産性
    （林業場の産出と同じ島の係数）で割った人・ターンで、工期のターン数で割って 1 ターンの工事の
    人手に足す（fac.site_labor）。森のマスに木の量はなく林業場も森を減らさないので、切っても森は減らない。"""
    if f.built or f.ext.get("repair") or fac.GRADE_TO in f.ext or not fac.located(f):
        return
    own = fac.own_materials(defs, f.kind, f.recipe)
    if not own:
        return
    from hakoniwa_core.economy import productivity  # productivity は facilities を読むので、ここで

    x, y = fac.position(f)
    recipe = defs.facilities[f.kind]["recipes"][f.recipe]
    rate = productivity.productivity(island, defs, config, recipe, x, y)
    offered = {m.good for m in island.markets if m.supply > 0}
    state = f.owner != OWNER_PRIVATE
    made: dict[str, int] = {}
    labor = 0
    for good, qty in sorted(own.items()):
        qty = fac.scaled(f, qty)  # 規模の分（小さく建てる施設はその大きさの分。FM-85）
        if good in offered or (state and stock.total(island.warehouse, good) >= qty):
            continue  # 買える（売りがあるか、国の倉庫にある）
        need = fac.own_material_labor(defs, f.kind, f.recipe, good, qty, rate)
        if need <= 0:
            continue
        made[good] = qty
        labor += need
    if not made:
        return
    turns = max(1, fac.total_progress(defs, f) // fac.FULL)
    f.ext[fac.OWN_MATERIALS] = {"materials": made, "labor": -(-labor // turns)}


def expected_price(
    island: IslandState,
    good: str,
    ahead: int,
    defs: Defs,
    config: GameConfig,
    shift: float = 0.0,
    turn: int | None = None,
    skip: Facility | None = None,
) -> int:
    """ahead ターン先の見込みの値段 p*（掲示板 #1238。作付けの見直しと、買い置きの見込み W-285 の 3b
    で共通の部品）。

    直近 firms.price_turns ターンの平均の値段から始め、島の市場の流れがこのまま続いたとき、市場の
    値段の見直し（modules/market の price_update と offered_beyond_stock と同じ決まり。
    market.price_speed・market.band・在庫の目安 market.inventory_turns）で値段がどう動くかを
    ahead ターン先まで追う。流れは finance の直近の記録から出す:

    - 買いたい量 D: 直近の買いたい量のうち、売れ残りの出たターン（品切れでないターン）の平均。どの
      ターンも売り切れたなら、いちばん多いターン（品切れで買えずに減った買いを、需要の減りと読まない）。
      島の施設がこの財を原料に使う量（売れ行きの見込みで動く稼働率の分。_input_need）より少なければ
      そちら（掲示板 #1349 の 2: 原料が足りずに操業を絞った工場の注文の減りを、需要の減りと
      読まない）。
    - 1ターンに新しく市場に来る量 P: 売りに出た量の増え ＋ 売れた量の平均（売りに出た量 = 持ち越した
      在庫 ＋ 新しく来た量）。
    - 今の持ち越しの在庫: 前のターンの、売りに出た量 − 売れた量。

    shift は、呼び手が自分の動きで変える 1ターンに来る量（1000 分の 1。作付けを替えて新しく
    売りに出す量は正、やめる量は負。掲示板 #1294: 大きい作り手は自分の動きが値段に響くのを見る）。

    turn を渡すと、ほかの施設が作り方を替えている途中の分（蒔いてまだ取れていない畑・替えると
    決めた作り方。_pending_supply）を、収穫の始まるターンから来る量に足す（掲示板 #1349 の 1:
    先物の値段は作付けの面積を見る。skip は見直している施設自身で、その分は shift で見る）。

    在庫が尽きて買いたい量に届かないターンは値段が上がり、在庫が目安を超えて余るターンは下がる。
    どちらでもなければ動かさない（市場の決まりと同じ。market.ask_follows_stock が入なら、これも
    市場と同じく、在庫が減るターンは上がり、増えるターンは下がる。MK-71）。流れが釣り合っていれば
    p* は平均の値段のまま。現実: 先物の値段は、作物が取れるころの在庫の見込み（在庫率）を映し、
    農家はそれを見て作付けを決める（今の値段の平均だけを見ると、在庫が減り続けていても値段が止まっている間は
    気づけない。test_gate の種 2 で、穀物の在庫が尽きる 6 ターン前に島で一番大きい穀物の畑が
    嗜好作物に替えた）。
    """
    turns = config.get("firms.price_turns")
    economy = island.economy
    history = economy.price_history.get(good, [])[-turns:]
    price = max(1, sum(history) // len(history)) if history else economy.prices.get(good, 1)
    if ahead <= 0:
        return price
    finance = economy.finance
    demand = finance.get("demand", {}).get(good, [])
    supply = finance.get("supply", {}).get(good, [])
    n = min(len(demand), len(supply))
    if n <= 0:
        return price
    demand, supply = demand[-n:], supply[-n:]
    sold = finance.get("sold", {}).get(good, [])[-n:]
    if len(sold) < n:  # 売れた量の記録の前の島: 買いたい量と売りに出た量の少ない方
        sold = [min(d, s) for d, s in zip(demand, supply, strict=True)]
    # 売れ残りの出たターン（買いたい人がみな買えた）だけで平均する
    met = [d for d, s, q in zip(demand, supply, sold, strict=True) if s > q]
    wanted = sum(met) / len(met) if met else float(max(demand))
    wanted = max(wanted, _input_need(island, defs, config, good))
    if wanted <= 0:
        return price
    arrivals = [supply[i + 1] - supply[i] + sold[i] for i in range(n - 1)]
    inflow = max(0.0, sum(arrivals) / len(arrivals)) if arrivals else float(sold[-1])
    inflow = max(0.0, inflow + shift)
    carried = max(0, supply[-1] - sold[-1])
    keep = wanted * stock.target_turns(config.get("market.inventory_turns"), defs.goods, good)
    k = config.get("market.price_speed")
    width = config.get("market.band")
    by_stock = ask_follows_stock(defs, config, good)  # MK-71
    held = float(carried)
    pending = [0.0] * ahead
    if turn is not None:
        pending = _pending_supply(island, defs, good, turn, ahead, skip)
    for step in range(ahead):
        fresh = max(0.0, inflow + pending[step])
        offered = held + fresh
        if offered <= 0:
            continue  # 売りに出なければ値段は動かない（price_update）
        if offered <= wanted:
            short = (wanted - offered) / wanted  # 全部売れて、買えなかった割合だけ上げる
            change = k * short / (1 + short)
            if by_stock and keep > 0:  # 持ち越した在庫を使い切った分も足す（stock_change_ask）
                gone = offered * (1 + short)
                change = k * (gone - fresh) / max(gone, fresh)
            held = 0.0
        else:
            unsold = offered - wanted
            held = unsold
            if unsold <= keep and not by_stock:
                continue
            if unsold <= keep:
                change = k * (wanted - fresh) / max(wanted, fresh)
            else:
                beyond = offered - keep
                change = k * (wanted - beyond) / max(beyond, wanted)
        price = scale_price(price, 1 + max(-width, min(width, change)))
    return max(1, price)


def ask_follows_stock(defs: Defs, config: GameConfig, good: str) -> bool:
    """売れ残りがふだん持つ在庫の内でも、その月に売れた量と作った量の差で値札を動かす財か（MK-71・
    W-477、market.ask_follows_stock。古い設定では切）。

    原料（tier 1。穀物・魚・木材・石・鉱石・石炭・原油など）と食べ物（肉・加工食品も）だけ。現実の
    作り手の値段は、原料と食べ物はよく動き、ほかの工場の物はあまり動かない。工場は、値段より先に、
    作る量と工場の数で品不足に応じる（参入と建て増しは、売り切れて売り逃した量を合図にする。
    FM-14・FM-49）。"""
    if not config.get("market").get("ask_follows_stock", False):
        return False
    spec = defs.goods.get(good, {})
    return spec.get("tier") == 1 or "food" in spec


def _input_need(island: IslandState, defs: Defs, config: GameConfig, good: str) -> float:
    """島の施設が good を原料に 1ターンに使う量（1000 分の 1）。原料が足りずに操業目標を絞った
    施設も、自分の作る物の売れ行きの見込み（economy["expected"]）に合わせた稼働率で使う量に数える
    （工場は、原料さえあれば売れる分を作りたい）。売れ行きが落ちて見込みが下がった施設は、その分
    少なく数える（掲示板 #1349 の確かめ）。作る物のない施設（学校など）は操業目標の分。設備の傷みで
    動けない分は数えない。"""
    power = config.get("power.good")
    total = 0.0
    for f in island.facilities:
        if not f.built or not fac.located(f) or fac.is_paused(f):  # 休止の間は買わない（FM-102）
            continue
        qty = fac.recipe_of(defs, f, fuelled=False)["inputs"].get(good, 0)
        if qty <= 0:
            continue
        outputs = {g: q for g, q in fac.outputs_of(defs, f).items() if g != power and q > 0}
        expected = f.economy.get("expected", {})
        if outputs:
            rate = max(min(fac.FULL, expected.get(g, 0) * fac.FULL / q) for g, q in outputs.items())
        else:
            rate = f.economy.get("target", fac.FULL)
        total += qty * min(rate, fac.equipment_cap(f)) / fac.FULL
    return total


def _pending_supply(
    island: IslandState, defs: Defs, good: str, turn: int, ahead: int, skip: Facility | None
) -> list[float]:
    """ほかの施設が作り方を替えている途中で、これから good の 1ターンに来る量が今より変わる分
    （1..ahead ターン先。1000 分の 1）。畑の作り替え（facilities.step_fields）の進み方をなぞる:
    蒔いて育っている畑（economy["sown"]）は収穫の始まるターンから足し、まだ前の作物の畑は1ターンに
    前の作物の収穫の分ずつ蒔き直して（その分の前の作物は翌ターンから来なくなる）、育つ期間の後に
    新しい作物が取れる。替えると決めてまだ替えていない施設（ext["recipe_next"]）は、次のターンから
    同じように替わると見る。量は全力の産出に操業目標の割合を掛ける。"""
    out = [0.0] * ahead
    recipes_of = defs.facilities

    def add(offset: int, f: Facility, recipe: str, share: float, sign: float) -> None:
        if offset < 1 or offset > ahead:
            return
        qty = recipes_of[f.kind]["recipes"][recipe]["outputs"].get(good, 0)
        if qty <= 0:
            return
        running = min(fac.FULL, f.economy.get("target", fac.FULL)) / fac.FULL
        amount = fac.scaled(f, qty * fac.productivity_of(f) / fac.FULL) * share / fac.FULL
        for i in range(offset - 1, ahead):
            out[i] += sign * amount * running

    for f in island.facilities:
        if f is skip or not f.built:
            continue
        nxt = f.ext.get(fac.RECIPE_NEXT)
        fields = f.economy.get(fac.FIELDS)
        if nxt is None and fields is None:
            continue
        new = nxt if nxt is not None else f.recipe
        if new not in recipes_of[f.kind]["recipes"]:
            continue
        crop = fac.crop_of(defs, f.kind, new)
        for name, share, harvest in f.economy.get(fac.SOWN, []):
            if nxt is None or fac.crop_of(defs, f.kind, name) == crop:
                add(max(1, int(harvest) - turn), f, name, share, 1.0)
        grow = fac.grow_turns(defs, f.kind, new)
        for name, share in sorted((fields or {f.recipe: fac.FULL}).items()):
            if share <= 0 or fac.crop_of(defs, f.kind, name) == crop:
                continue
            per = -(-fac.FULL // max(1, fac.grow_turns(defs, f.kind, name)))
            left, k = share, 1
            while left > 0 and k <= ahead:
                amount = min(left, per)
                add(k, f, name, amount, -1.0)
                add(k + grow, f, new, amount, 1.0)
                left -= amount
                k += 1
    return out

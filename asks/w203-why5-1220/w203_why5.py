"""W-203 の会議 #9275（5 回目）の記録だけの回し（w203-why5-1220）。

w203-why4-1220 の 37 本の見立て（2026-12-20 朝）を会議 #9275 にかけ、窓口から次の 5 つを 1 回の記録だけの回しに
まとめてほしいと頼まれた（会議の結論。細かい所は掲示板の結論が正）。
  1. 国営の店: 建てる・建てない判断とわけ、閉店・民営化などで減った数とわけ
  2. 島ごと・月ごとの為替の指数、海外の商人の財ごとの値段と量、発電所の燃料の買い先
  3. 生まれる率の式に入る値: 学んだ人の割合、層ごとの所得と人数、土地・家の足りなさ
  4. 亡くなる率の式に入る値: 食事の質、上下水道、町の混み具合と、飢えで亡くなった数
  5. 企業ごとに、お金が初めて尽きた月と、返済が初めて遅れた月（全期間）

w203_why.py（w203-why4-1220 の台本の写し。変えていない。.why-island.json・.why-fac.json・.why-shops.json を書く）を
そのまま回して、次の 6 つのファイルを足す。どれも読むだけで、ゲームの中身は変えない（README の確かめ。記録あり・なしで
digest が同じ）。包む関数は、元の関数を同じ引数で呼んで同じ値を返し、呼ばれたことと値を書き留めるだけ。

<name>.why5-plan.json（1. 国営の店。市場経済と混合経済の島だけ）
  plan: 標準の計画（hakoniwa_core/autoplan.py）が島ごと・ターンごとに建てる物を選んだ道すじ。列は PLAN_COLUMNS。
    t は計画したターン（その命令が動くターン）。path は _plan_rest のどこで決まったか:
      pending（並んだ命令が残っていて計画しなかった。plan_turn の初めで返った）・review（公定価格の改定）・
      policy:<命令>（雇用・予算・税・料金・工業団地と商業地・上下水道・農場の段階の命令を 1 つ出して返った）・
      sites_full（工事が上限より多く、何も建てない）・materials_only（工事が上限に届いたか国の工事が公共事業費を
      待っていて、工事の資材を作る施設だけ見た）・candidates（ふだんの候補を見た）。
    chosen は出した最初の命令（build ならその施設、ほかは命令の名前、何も出さなければ null）。
    consumer は候補が家計の買う物の段（_consumer_order）まで進んだか、wanted は小売りが足りない（前のターンの
    市場で売りが買いの 0.9 倍に届かない。小売りの 1 人あたりの目安は 0）と見て店の作り方を探したか
    （_producers(retail) が呼ばれたか）。shop_yield・store_yield は商店・百貨店が候補に挙がった回数、shop_in・
    shop_out は商店が「止まっている工場を建て増さない」ふるい（_restrained）に入った・出た回数（入って出なければ
    ふるいで落ちた。わけは detail の restrain）。underused・materials・site は商店を見たときの _underused
    （同じ物を作る施設に稼働率 0.7 未満か動き始める前の物がある＝建てない）・_materials_ok（資材がある）・
    _site_for（建てる場所があった）の結果（見なければ null）。retail_* は計画のときに見た前のターンの小売りの市場
    （売り・買い・値段・約定）。detail は {"underused": [国営の建った店, そのうち稼働率 0.7 未満, 動き始める前,
    原料待ち, 民営の建った店, 稼働率 0.7 未満, 動き始める前, 原料待ち], "restrain": {持ち主の頭文字:status: 数}}
    （_underused が真のときと、商店がふるいに入ったときだけ。Claude が同じ見方で数え直した物）。
  state_shops: 国営の店（持ち主 state の商店と百貨店）の島ごと・ターンごとの数（ターンの終わり）と出入り。
    列は SHOP_COLUMNS。new は新しく見えた国営の店、gone は消えた国営の店、privatized・nationalized は持ち主が
    国営 → 民営・民営 → 国営に替わった店、closing・seized は閉鎖・差し押さえに入った国営の店、started は
    そのターンの建てる命令で工事が始まった店（ターンログの construction_started。命令で建てるのは国営だけ）。
  events: 国営の店の持ち主の替わり・閉鎖・差し押さえ・消えた 1 軒ずつ。列は EVENT_COLUMNS。

<name>.why5-fx.json と <name>.why5-fuel.json（2. 為替と商人（.why5-fx.json）と燃料（.why5-fuel.json）。お金の経済の
  島すべて。大きさを 20 MB 未満にするため 2 つに分けた）
  fx: 島ごと・ターンごと（ターンの終わり）の為替。列は FX_COLUMNS。idx は商人の連鎖実効為替指数
    （merchant_fx_index と同じ作り。w203_probe._shadow_update_fx で、島の状態を変えずに入と切の両方で同じように
    数える。× 1 万、初めて為替が付いた月が 1 万、上がるほど自国通貨安）、raw はその月の相手国とのレートの
    幾何平均（× 1 万）、idx_real は入の側の本物の merchant.fx_rate（切は null）、anchor_cpi は入の側の基準物価、
    cpi は小売りの物価指数（retail.cpi）、fx_holdings は島の持つ外貨の自国通貨での値打ち（統計 fx.holdings）、
    fx_reserves は政府と中央銀行の外国の資産（統計 fx.reserves）。そのターンの idx が、次のターンの商人の値段に
    使われる。
  merchant: 海外の商人（緊急の食料商人を含む。食料商人の財は穀物で、ふつうの商人の財と重ならない）の財ごとの
    注文と約定。列は MERCHANT_COLUMNS。ask_* は商人の売り注文（量・値段・計画経済の島の公定価格との差）、bid_* は
    商人の買い注文（量・指値）、sold_* は商人が島に売れた量と代金、bought_* は商人が島から買えた量と代金。
    量は 1000 分の 1 単位。何も無い行は書かない。
  fuel: 発電所（作り方が電力を出す施設）が燃料（その作り方の投入財）を買った約定を、売り手の別ごとに足した物。
    列は FUEL_COLUMNS。seller は merchant（海外の商人）・trader（商社＝輸入）・shipping・<持ち主の頭文字>:<施設>
    （国内の施設。s: 国営、p: 民営）・そのほかの主体の名前（gov は政府＝国の倉庫）、buyer は買った発電所の持ち主。
  plants: 火力と水力の発電所の、島ごと・ターンごと・種類と持ち主ごとの数。列は PLANT_COLUMNS。built は建った数、
    building は工事中の数、op_sum は建った物の稼働率の和（1000 で全力）、wait_fuel は燃料待ち（燃料の財の品切れ・
    割高・買うお金が無いで止まった）、money_short はお金が無い（funds・wages）、other_stop はそのほかのわけで
    全力で動かなかった数。

<name>.why5-pop.json と <name>.why5-layers.json（3・4. 生まれる率と亡くなる率。お金の経済の島すべて。大きさを
  20 MB 未満にするため 2 つに分けた）
  .why5-pop.json の rows: 島ごと・ターンごとの人口の段の入力と結果。列は POP_COLUMNS。education は学んだ人の割合（式 birth_rate の
    E）、births・deaths・starved は統計の生まれた・亡くなった（飢えのほか）・飢えで亡くなった人数、overcrowded は
    住む所の上限を超えて住む人、left・arrived・abroad は移り住みの統計。tiles・people は人の住むマスの数と人数
    （段の初めの人数）、crowded は住む所の上限を超えたマスの人数、capacity は人の住むマスの住む所の上限の和（家の
    ないマスは 0）、room はその空き（上限 − 人数。0 未満は 0）の和（生まれた人がマスの空きに入りきらないと、ほかの
    空いた町へ移るか詰めて住む）。m_* はマスの人数で重みを付けた平均:
    m_crowd は過密の度合い（crowding。上限の倍で 1）、m_birth_factor は過密で生まれる割合に掛かる
    max(0, 1 − 0.3 × crowd)（土地と家が足りない）、m_quality は食事の質、m_clean は上下水道の整備度（0〜1）、
    m_density は町の混み具合（マスの人数 ÷ 8000、1 まで）、m_food_term・m_water_term は亡くなる率の食事の項と
    上下水道の項、m_death_rate は式 death_rate の値（飢えのほか、過密を除く）、m_over_deaths は過密で足す
    0.01 × crowd。年の率なので 12 で割ると月の率。マスの値は段の中で式を呼んだ所で書き留めた物。
  .why5-layers.json の rows: 層ごとの生まれる率の入力。列は LAYER_COLUMNS。persons は段の初めの人数、exposed はその
    うち市場で食料を買って食べている人（自給の農業をしている一般の層の人を除く。飢えで亡くなりうる人で、飢えで生まれる
    割合が減るのもこの人たちだけ）、income は層の実質の所得の倍率
    （layer_income。式の y）、birth_rate は式 birth_rate の値（年の率）、hunger_before・hunger は段の前と後の飢えの
    蓄え、fertile は飢えで生まれる割合に掛かる max(0, 1 − 蓄え ÷ reserve_min)、quality・food は食事の質と
    食べられた割合（0〜1）、starved はその層の飢えで亡くなった人数。

<name>.why5-firms.json（5. 企業。市場経済と混合経済の島の民営の企業）
  firms: 企業 1 つずつ（全期間）。列は FIRM_COLUMNS。first_t・last_t は施設のある企業として初めて・最後に見た
    ターン。pool0_t はお金を企業でまとめて持つ預金（firm:<番号>）が初めて 0 以下になったターン（動いている施設が
    ある間）、pool0_turns はそのターン数、pool0_streak_max は続いた一番長いターン数。cash0_t は企業の預金と施設の
    預金の和が初めて 0 以下、short_t は施設が初めて「原料を買うお金が足りない（funds）」「賃金を払うお金が足りない
    （wages）」で止まったターン（short_status はその status）。arrears1_t・arrears2_t は施設の借入の返済の遅れが
    初めて 1 回・2 回になったターン、loan_t は初めて借入があったターン、closing_t・seized_t は施設が初めて閉鎖・
    差し押さえに入ったターン、seized_n は差し押さえに入った施設の数（差し押さえた施設はその場で企業を抜けるので、
    前のターンに属していた企業に付ける。last_t は施設の残っていた最後のターン）、red_t・red_max は連結の現金収支のマイナスが
    続いたターン数（companies の red_turns）が初めて 1 以上になったターンと一番長い値。snap_* はそれぞれのターンの
    写し（列は SNAP_COLUMNS: そのターン・企業の預金・施設の預金の和・借入の和・動いている施設の数と、初めて
    見たときからの帳簿の和: 売上・仕入れ・そのうち海外の商人から・電気・賃金・利子・利益）。

使い方（作業ツリーの直下で）: w203_why.py と同じ引数（--turns だけ短くする）。
    python w203_why5.py --price-speed 0.1985 --dig-key long-plan-s19 --arm on --scenario plan --seed 19 \\
        --turns 900 --name NAME --island-monthly
--no-why5-record（確かめ用。受付の回しでは使わない）を付けると、この 6 つを書かない（w203_why.py と同じ）。
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

# 受付は台本を runpy.run_path で回すので、隣の w203_why.py などを読めるように足す
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import w203_dig as dig  # noqa: E402
import w203_jitter2 as jitter2  # noqa: E402
import w203_probe as probe  # noqa: E402
import w203_why as why4  # noqa: E402

from hakoniwa_core import autoplan, ledger, simulate, stops  # noqa: E402
from hakoniwa_core import facilities as fac  # noqa: E402
from hakoniwa_core.economy import companies, facility_entity, retail  # noqa: E402
from hakoniwa_core.modules import population as pop_module  # noqa: E402
from hakoniwa_core.modules.market import MERCHANT  # noqa: E402
from hakoniwa_core.trade import KEY as TRADE_KEY  # noqa: E402
from hakoniwa_core.trade import merchant  # noqa: E402

STATE, PRIVATE, PLANNED = "state", "private", "planned"
SHOP = why4.SHOP
PLAN_COLUMNS = [
    "t",
    "island",
    "path",
    "chosen",
    "consumer",
    "wanted",
    "shop_yield",
    "store_yield",
    "shop_in",
    "shop_out",
    "underused",
    "materials",
    "site",
    "retail_supply",
    "retail_demand",
    "retail_price",
    "retail_volume",
    "detail",
]
SHOP_COLUMNS = [
    "t",
    "island",
    "run",
    "build",
    "closing_now",
    "seized_now",
    "new",
    "gone",
    "privatized",
    "nationalized",
    "closing",
    "seized",
    "started",
]
EVENT_COLUMNS = ["t", "island", "facility", "kind", "event", "from", "to", "state"]
FX_COLUMNS = ["t", "island", "regime", "idx", "raw", "idx_real", "anchor_cpi", "cpi", "fx_holdings", "fx_reserves"]
MERCHANT_COLUMNS = [
    "t",
    "island",
    "good",
    "ask_qty",
    "ask_price",
    "ask_gap",
    "bid_qty",
    "bid_limit",
    "sold_qty",
    "sold_amt",
    "bought_qty",
    "bought_amt",
]
FUEL_COLUMNS = ["t", "island", "good", "seller", "buyer", "qty", "amount"]
PLANT_COLUMNS = [
    "t",
    "island",
    "kind",
    "owner",
    "built",
    "building",
    "op_sum",
    "wait_fuel",
    "money_short",
    "other_stop",
]
POP_COLUMNS = [
    "t",
    "island",
    "regime",
    "education",
    "births",
    "deaths",
    "starved",
    "overcrowded",
    "left",
    "arrived",
    "abroad",
    "tiles",
    "people",
    "crowded",
    "capacity",
    "room",
    "m_crowd",
    "m_birth_factor",
    "m_quality",
    "m_clean",
    "m_density",
    "m_food_term",
    "m_water_term",
    "m_death_rate",
    "m_over_deaths",
]
LAYER_COLUMNS = [
    "t",
    "island",
    "layer",
    "persons",
    "exposed",
    "income",
    "birth_rate",
    "hunger_before",
    "hunger",
    "fertile",
    "quality",
    "food",
    "starved",
]
SNAP_COLUMNS = [
    "t",
    "pool",
    "fac_money",
    "debt",
    "run",
    "sales",
    "purchases",
    "merchant",
    "electricity",
    "wages",
    "interest",
    "profit",
]
SNAPS = ("pool0", "cash0", "short", "arrears1")
FIRM_COLUMNS = [
    "island",
    "firm",
    "regime",
    "founded",
    "first_t",
    "last_t",
    "members_max",
    "kinds",
    "pool0_t",
    "pool0_turns",
    "pool0_streak_max",
    "cash0_t",
    "short_t",
    "short_status",
    "arrears1_t",
    "arrears2_t",
    "loan_t",
    "closing_t",
    "seized_t",
    "seized_n",
    "red_t",
    "red_max",
    *[f"snap_{k}" for k in SNAPS],
]
CUM_ITEMS = ("sales", "purchases", "merchant", "electricity", "wages", "interest", "profit")
MONEY_SHORT = (stops.FUNDS, stops.WAGES)
SHORT_HEADS = (stops.INPUT, stops.INPUT_PRICE, stops.FUNDS)  # 原料（燃料）を待つ理由


def _r(v: Any, digits: int = 6) -> Any:
    return round(v, digits) if isinstance(v, float) else v


def _noting(items: Any, note: Any):
    """items をそのまま流しながら、1 つずつ note に見せる（数えるだけで、並びも量も変えない）。"""
    for item in items:
        note(item)
        yield item


class Why5:
    """5 つの記録をまとめて持つ。install で包みを付け、record をターンの計算の後に呼ぶ。"""

    def __init__(self) -> None:
        self.plan_rows: list[list[Any]] = []
        self.plan_seen: set[tuple[int, int]] = set()
        self.shop_rows: list[list[Any]] = []
        self.events: list[list[Any]] = []
        self.fx_rows: list[list[Any]] = []
        self.merchant_rows: list[list[Any]] = []
        self.fuel_rows: list[list[Any]] = []
        self.plant_rows: list[list[Any]] = []
        self.pop_rows: list[list[Any]] = []
        self.layer_rows: list[list[Any]] = []
        self.firms: dict[tuple[int, int], dict[str, Any]] = {}
        self.cur: dict[str, Any] | None = None  # 標準の計画の 1 島の道すじ（_plan_rest の中だけ）
        self.pop: dict[str, Any] | None = None  # 人口の段の 1 島の書き留め（run_island の中だけ）
        self.posted: dict[int, dict[str, list[Any]]] = {}  # 島 → 財 → 商人の注文（市場の段）
        self.shadow: dict[int, dict[str, Any]] = {}  # 商人の連鎖実効為替指数の写し（w203_probe と同じ作り）
        self.shop_seen: dict[int, dict[int, tuple[str, str]]] = {}
        self.fac_prev: dict[int, dict[int, tuple[Any, str]]] = {}  # 島 → 施設 → (前のターンの企業, 様子)
        self.meta: dict[str, Any] = {}
        self.module_patches: list[tuple[Any, str, Any]] = []
        self.game: Any = None

    # --- 包みを付ける ---------------------------------------------------------------

    def patch_modules(self) -> None:
        """モジュールの関数を包む（main の終わりに戻す）。"""
        for name in (
            "_plan_rest",
            "_candidates",
            "_material_producers",
            "_restrained",
            "_underused",
            "_materials_ok",
            "_site_for",
            "_producers",
            "_consumer_order",
            "_price_review_orders",
        ):
            self.module_patches.append((autoplan, name, getattr(autoplan, name)))
        self.module_patches.append((pop_module, "crowding", pop_module.crowding))
        self.module_patches.append((pop_module, "_exposed", pop_module._exposed))
        orig = {name: fn for mod, name, fn in self.module_patches if mod is autoplan}
        orig_crowding = pop_module.crowding
        orig_exposed = pop_module._exposed
        rec = self

        def plan_rest(island, defs, config, turn):
            if rec.game is None or not island.has_economy or island.regime.get("economy", "") == PLANNED:
                return orig["_plan_rest"](island, defs, config, turn)
            c: dict[str, Any] = {
                "review": False, "cand": False, "mat": False, "consumer": False, "wanted": False,
                "shop_yield": 0, "store_yield": 0, "shop_in": 0, "shop_out": 0,
                "underused": None, "materials": None, "site": None, "under": None, "restrain": None,
            }
            m = next((x for x in island.markets if x.good == rec.meta["retail_good"]), None)
            rec.cur = c
            try:
                orders = orig["_plan_rest"](island, defs, config, turn)
            finally:
                rec.cur = None
            if c["review"]:
                path = "review"
            elif c["cand"]:
                path = "candidates"
            elif c["mat"]:
                path = "materials_only"
            elif orders:
                path = "policy:" + str(orders[0][0])
            else:
                path = "sites_full"
            chosen = None
            if orders:
                kind, payload = orders[0]
                chosen = payload.get("facility") if kind == "build" and isinstance(payload, dict) else kind
            detail = None
            if c["under"] is not None or c["restrain"] is not None:
                detail = {k: c[k] for k in ("under", "restrain") if c[k] is not None}
                if "under" in detail:
                    detail["underused"] = detail.pop("under")
            rec.plan_rows.append(
                [
                    turn, island.id, path, chosen, c["consumer"], c["wanted"], c["shop_yield"], c["store_yield"],
                    c["shop_in"], c["shop_out"], c["underused"], c["materials"], c["site"],
                    m.supply if m else None, m.demand if m else None, m.price if m else None, m.volume if m else None,
                    detail,
                ]
            )
            rec.plan_seen.add((turn, island.id))
            return orders

        def candidates(island, defs, config, turn):
            gen = orig["_candidates"](island, defs, config, turn)
            c = rec.cur
            if c is None:
                return gen
            c["cand"] = True

            def note(item):
                if item[0] == SHOP:
                    c["shop_yield"] += 1
                elif item[0] in rec.meta["shop_kinds"]:
                    c["store_yield"] += 1

            return _noting(gen, note)

        def material_producers(island, defs, config):
            c = rec.cur
            if c is not None and not c["cand"]:
                c["mat"] = True
            return orig["_material_producers"](island, defs, config)

        def restrained(island, defs, config, candidates):
            c = rec.cur
            if c is None:
                return orig["_restrained"](island, defs, config, candidates)

            def note_in(item):
                if item[0] == SHOP:
                    c["shop_in"] += 1
                    if c["restrain"] is None:
                        c["restrain"] = rec.retail_stops(island)

            def note_out(item):
                if item[0] == SHOP:
                    c["shop_out"] += 1

            return _noting(orig["_restrained"](island, defs, config, _noting(candidates, note_in)), note_out)

        def underused(island, defs, config, kind, recipe):
            v = orig["_underused"](island, defs, config, kind, recipe)
            c = rec.cur
            if c is not None and kind == SHOP and c["underused"] is None:
                c["underused"] = bool(v)
                if v:
                    c["under"] = rec.retail_use(island, config)
            return v

        def materials_ok(island, defs, config, kind):
            v = orig["_materials_ok"](island, defs, config, kind)
            c = rec.cur
            if c is not None and kind == SHOP and c["materials"] is None:
                c["materials"] = bool(v)
            return v

        def site_for(island, defs, config, kind, recipe):
            v = orig["_site_for"](island, defs, config, kind, recipe)
            c = rec.cur
            if c is not None and kind == SHOP and c["site"] is None:
                c["site"] = v is not None
            return v

        def producers(defs, config, island, good):
            c = rec.cur
            if c is not None and good == rec.meta["retail_good"]:
                c["wanted"] = True
            return orig["_producers"](defs, config, island, good)

        def consumer_order(defs, config):
            c = rec.cur
            if c is not None:
                c["consumer"] = True
            return orig["_consumer_order"](defs, config)

        def price_review_orders(island, defs, config, turn):
            v = orig["_price_review_orders"](island, defs, config, turn)
            c = rec.cur
            if c is not None and v:
                c["review"] = True
            return v

        def crowding(population, capacity):
            v = orig_crowding(population, capacity)
            p = rec.pop
            if p is not None:
                p["crowd_now"] = v
                p["cap_now"] = capacity
            return v

        def exposed(defs, island, placed):
            v = orig_exposed(defs, island, placed)
            p = rec.pop
            if p is not None:
                p["exposed"] = {n: sum(m.values()) for n, m in v.items()}
            return v

        autoplan._plan_rest = plan_rest
        autoplan._candidates = candidates
        autoplan._material_producers = material_producers
        autoplan._restrained = restrained
        autoplan._underused = underused
        autoplan._materials_ok = materials_ok
        autoplan._site_for = site_for
        autoplan._producers = producers
        autoplan._consumer_order = consumer_order
        autoplan._price_review_orders = price_review_orders
        pop_module.crowding = crowding
        pop_module._exposed = exposed

    def restore_modules(self) -> None:
        for mod, name, fn in reversed(self.module_patches):
            setattr(mod, name, fn)
        self.module_patches.clear()

    def install(self, game: Any) -> None:
        """読み込んだゲームの段と式を包む（このゲームの物だけ。戻さなくてよい）。"""
        self.game = game
        defs, config = game.defs, game.config
        shop_kinds = probe._retail_facility_kinds(defs, config)
        power = str(config.get("power.good"))
        power_kinds: set[str] = set()
        fuel_goods: set[str] = set()
        for kind, spec in defs.facilities.items():
            for recipe in (spec.get("recipes") or {}).values():
                if power in (recipe.get("outputs") or {}):
                    power_kinds.add(kind)
                    fuel_goods |= set(recipe.get("inputs") or {})
        fuel_goods.discard(power)
        self.meta = {
            "retail_good": str(config.get("retail.good")),
            "shop_kinds": shop_kinds,
            "power": power,
            "power_kinds": power_kinds,
            "fuel_goods": fuel_goods,
            "trader_kind": str(config.get("trade.trader_facility")),
            "shipping_kind": str(config.get("trade.shipping_facility")),
            "births": dict(config.get("population.births")),
            "deaths": dict(config.get("population.deaths")),
            "overcrowding": dict(config.get("population.overcrowding")),
            "reserve_min": float(config.get("population.hunger")["reserve_min"]),
        }
        rec = self

        # 市場の段: 海外の商人の注文（_trade_orders が本に入れた物）を読む
        market_stage = game.registry.stages["market"]
        orig_trade_orders = market_stage._trade_orders

        def trade_orders(island, ctx, books_by_good, rates, hh_rate):
            orig_trade_orders(island, ctx, books_by_good, rates, hh_rate)
            posted: dict[str, list[Any]] = {}
            for good, book in books_by_good.items():
                for order, party in book.sells:
                    if party.kind == MERCHANT:
                        p = posted.setdefault(good, [0, None, None, 0, None])
                        p[0] += order.quantity
                        p[1] = order.limit
                        gap = getattr(party, "gap", 0) or 0
                        p[2] = gap or p[2]
                for order, party in book.buys:
                    if party.kind == MERCHANT:
                        p = posted.setdefault(good, [0, None, None, 0, None])
                        p[3] += order.quantity
                        p[4] = order.limit
            rec.posted[island.id] = posted

        market_stage._trade_orders = trade_orders

        # 人口の段: 段の初めに層ごとの式の入力を読み、マスごとの式の入力を書き留め、段の後に結果を読む
        pop_stage = game.registry.stages["population"]
        orig_run_island = pop_stage.run_island
        orig_death = game.engine.formulas["death_rate"]
        birth_of = game.engine.formulas["birth_rate"]

        def run_island(island, ctx):
            if not island.has_economy:
                return orig_run_island(island, ctx)
            pre: dict[str, list[Any]] = {}
            for name, h in island.economy.households.items():
                y = pop_module.layer_income(island, ctx.config, name)
                pre[name] = [h["persons"], y, birth_of(island, y, ctx), float(h.get(pop_module.HUNGER, 0.0))]
            education = max(0.0, min(1.0, island.economy.education / fac.FULL))
            acc = dict.fromkeys(
                ("tiles", "people", "crowded", "cap", "room", "crowd_sum", "bf", "q", "w", "k", "ft", "wt", "d", "ob"),
                0.0,
            )
            acc["crowd_now"] = 0.0
            acc["cap_now"] = 0
            rec.pop = acc
            try:
                orig_run_island(island, ctx)
            finally:
                rec.pop = None
            rec.pop_after(island, ctx.turn, education, pre, acc)

        def death_rate(water, quality, people, ctx):
            v = orig_death(water, quality, people, ctx)
            acc = rec.pop
            if acc is not None:
                spec = rec.meta["deaths"]
                over = rec.meta["overcrowding"]
                crowd = acc["crowd_now"]  # 同じマスで直前に呼ばれた crowding の値と住む所の上限
                cap = acc["cap_now"]
                acc["crowd_now"] = 0.0
                acc["cap_now"] = 0
                clean = max(0.0, min(1.0, water / fac.FULL))
                fed = max(0.0, min(1.0, quality))
                density = max(0.0, min(1.0, people / spec["crowd"]))
                w = people
                acc["tiles"] += 1
                acc["people"] += w
                if crowd > 0:
                    acc["crowded"] += w
                acc["cap"] += cap
                acc["room"] += max(0, cap - people)
                acc["crowd_sum"] += w * crowd
                acc["bf"] += w * max(0.0, 1 - over["births"] * crowd)
                acc["q"] += w * fed
                acc["w"] += w * clean
                acc["k"] += w * density
                acc["ft"] += w * spec["food"] * (1 - fed)
                acc["wt"] += w * spec["water"] * (1 - clean) * density
                acc["d"] += w * v
                acc["ob"] += w * over["deaths"] * crowd
            return v

        pop_stage.run_island = run_island
        game.engine.formulas["death_rate"] = death_rate

    # --- 標準の計画の中で数える物 ---------------------------------------------------

    def retail_use(self, island: Any, config: Any) -> list[int]:
        """小売りを作る建った施設の数と、_underused が見る形の数（国営 4 つ・民営 4 つ）。"""
        power = config.get("power.good")
        out = [0] * 8
        for f in island.facilities:
            if not f.built or f.kind not in self.meta["shop_kinds"]:
                continue
            base = 0 if f.owner == STATE else 4
            out[base] += 1
            if autoplan._waits_for_input(config, f, power):
                out[base + 3] += 1
            elif f.status == stops.STARTING:
                out[base + 2] += 1
            elif f.operating_rate < fac.FULL * autoplan.UNDERUSED:
                out[base + 1] += 1
        return out

    def retail_stops(self, island: Any) -> dict[str, int]:
        """小売りを作る建った施設の、全力で動かなかったわけ（status）ごとの数（持ち主の頭文字つき）。"""
        c: Counter = Counter()
        for f in island.facilities:
            if f.built and f.kind in self.meta["shop_kinds"] and f.status:
                c[f"{f.owner[:1]}:{f.status}"] += 1
        return dict(sorted(c.items()))

    # --- 人口の段の後 ---------------------------------------------------------------

    def pop_after(self, island: Any, t: int, education: float, pre: dict[str, list[Any]], acc: dict[str, Any]) -> None:
        s = island.stats
        people = acc["people"]

        def mean(key: str) -> Any:
            return round(acc[key] / people, 6) if people else None

        self.pop_rows.append(
            [
                t, island.id, island.regime.get("economy", ""), round(education, 6),
                s.get("population.births", 0), s.get("population.deaths", 0), s.get("population.starved", 0),
                s.get("population.overcrowded", 0), s.get("migration.left", 0), s.get("migration.arrived", 0),
                s.get("migration.abroad", 0), int(acc["tiles"]), int(people), int(acc["crowded"]),
                int(acc["cap"]), int(acc["room"]), mean("crowd_sum"),
                mean("bf"), mean("q"), mean("w"), mean("k"), mean("ft"), mean("wt"), mean("d"), mean("ob"),
            ]
        )
        facts = island.scratch.get("layer_facts") or {}
        reserve = self.meta["reserve_min"]
        for name in sorted(pre):
            persons, y, rate, hunger_before = pre[name]
            f = facts.get(name) or {}
            exposed = (acc.get("exposed") or {}).get(name)
            hunger = float(f.get(pop_module.HUNGER, 0.0) or 0.0)
            food = f.get("food")
            self.layer_rows.append(
                [
                    t, island.id, name, persons, exposed, round(y, 5), round(rate, 6), round(hunger_before, 4),
                    round(hunger, 4), round(max(0.0, 1 - hunger / reserve), 5),
                    _r(f.get("quality"), 5), round(food / fac.FULL, 5) if isinstance(food, (int, float)) else None,
                    s.get(f"layer.{name}.starved", 0),
                ]
            )

    # --- ターンの後 -----------------------------------------------------------------

    def record(self, world: Any, t: int) -> None:
        config = self.game.config
        probe._shadow_update_fx(world, self.shadow)
        linked = merchant.fx_linked_on(config)
        for island in world.islands.values():
            if not island.has_economy:
                continue
            iid = island.id
            regime = island.regime.get("economy", "")
            fmap = {f.id: f for f in island.facilities}
            self._fx(island, iid, regime, t, linked)
            self._merchant_and_fuel(island, iid, t, fmap)
            if regime == PLANNED:
                continue
            if (t, iid) not in self.plan_seen:
                self.plan_rows.append([t, iid, "pending", *([None] * (len(PLAN_COLUMNS) - 3))])
            self._state_shops(island, iid, t)
            self._firms(island, iid, regime, t)
        self.plan_seen = {k for k in self.plan_seen if k[0] > t}
        self.posted.clear()

    def _fx(self, island: Any, iid: int, regime: str, t: int, linked: bool) -> None:
        st = self.shadow.get(iid)
        state = island.ext.get(TRADE_KEY, {})
        s = island.stats
        self.fx_rows.append(
            [
                t, iid, regime, st["idx"] if st else None, st["raw"] if st else None,
                merchant.fx_rate(island) if linked else None,
                _r(state.get(merchant.FX_ANCHOR_CPI)) if linked else None,
                round(retail.cpi(island), 6), _r(s.get("fx.holdings")), _r(s.get("fx.reserves")),
            ]
        )

    def _seller(self, name: str, fmap: dict[int, Any]) -> str:
        if name.startswith("fac:"):
            f = fmap.get(int(name[4:]))
            if f is None:
                return "fac:gone"
            if f.kind == self.meta["trader_kind"]:
                return "trader"
            if f.kind == self.meta["shipping_kind"]:
                return "shipping"
            return f"{f.owner[:1]}:{f.kind}"
        return name

    def _merchant_and_fuel(self, island: Any, iid: int, t: int, fmap: dict[int, Any]) -> None:
        traded: dict[str, list[int]] = {}
        fuel: Counter = Counter()
        fuel_amt: Counter = Counter()
        power_kinds, fuel_goods = self.meta["power_kinds"], self.meta["fuel_goods"]
        for tr in island.trades:
            if tr.seller == MERCHANT:
                x = traded.setdefault(tr.good, [0, 0, 0, 0])
                x[0] += tr.quantity
                x[1] += tr.amount
            elif tr.buyer == MERCHANT:
                x = traded.setdefault(tr.good, [0, 0, 0, 0])
                x[2] += tr.quantity
                x[3] += tr.amount
            if tr.good in fuel_goods and tr.buyer.startswith("fac:"):
                plant = fmap.get(int(tr.buyer[4:]))
                if plant is not None and plant.kind in power_kinds:
                    key = (tr.good, self._seller(tr.seller, fmap), plant.owner)
                    fuel[key] += tr.quantity
                    fuel_amt[key] += tr.amount
        posted = self.posted.get(iid, {})
        for good in sorted(set(posted) | set(traded)):
            p = posted.get(good, [0, None, None, 0, None])
            x = traded.get(good, [0, 0, 0, 0])
            if not (p[0] or p[3] or any(x)):
                continue
            self.merchant_rows.append([t, iid, good, p[0], p[1], p[2], p[3], p[4], *x])
        for key in sorted(fuel):
            good, seller, owner = key
            self.fuel_rows.append([t, iid, good, seller, owner, fuel[key], fuel_amt[key]])
        plants: dict[tuple[str, str], list[int]] = {}
        for f in island.facilities:
            if f.kind not in power_kinds:
                continue
            row = plants.setdefault((f.kind, f.owner), [0, 0, 0, 0, 0, 0])
            if not f.built:
                row[1] += 1
                continue
            row[0] += 1
            row[2] += f.operating_rate
            head, tail = stops.split(f.status)
            if head in SHORT_HEADS and tail in fuel_goods:
                row[3] += 1
            elif head in MONEY_SHORT:
                row[4] += 1
            elif head:
                row[5] += 1
        for (kind, owner), row in sorted(plants.items()):
            self.plant_rows.append([t, iid, kind, owner, *row])

    def _state_shops(self, island: Any, iid: int, t: int) -> None:
        seen = self.shop_seen.setdefault(iid, {})
        counts = {"run": 0, "build": 0, "closing": 0, "seized": 0}
        new = gone = privatized = nationalized = closing = seized = 0
        alive: set[int] = set()
        for f in island.facilities:
            if f.kind not in self.meta["shop_kinds"]:
                continue
            st = dig._state(f)
            alive.add(f.id)
            prev = seen.get(f.id)
            if f.owner == STATE:
                counts[st] += 1
            if prev is None:
                if f.owner == STATE:
                    new += 1
            else:
                p_owner, p_state = prev
                if p_owner != f.owner:
                    self.events.append([t, iid, f.id, f.kind, "owner", p_owner, f.owner, st])
                    if p_owner == STATE:
                        privatized += 1
                    elif f.owner == STATE:
                        nationalized += 1
                if f.owner == STATE and st != p_state and st in ("closing", "seized"):
                    self.events.append([t, iid, f.id, f.kind, st, p_state, st, st])
                    if st == "closing":
                        closing += 1
                    else:
                        seized += 1
            seen[f.id] = (f.owner, st)
        for fid in [x for x in seen if x not in alive]:
            p_owner, p_state = seen.pop(fid)
            if p_owner == STATE:
                gone += 1
                self.events.append([t, iid, fid, None, "gone", p_state, None, None])
        started = sum(
            1
            for e in island.log
            if e.kind == "construction_started" and (e.args or {}).get("facility") in self.meta["shop_kinds"]
        )
        self.shop_rows.append(
            [
                t, iid, counts["run"], counts["build"], counts["closing"], counts["seized"],
                new, gone, privatized, nationalized, closing, seized, started,
            ]
        )

    def _firms(self, island: Any, iid: int, regime: str, t: int) -> None:
        books = {b.facility: b for b in island.books}
        loans: dict[str, list[Any]] = {}
        for x in island.loans:
            loans.setdefault(x.borrower, []).append(x)
        from_merchant: Counter = Counter()
        for tr in island.trades:
            if tr.seller == MERCHANT and tr.buyer.startswith("fac:"):
                from_merchant[int(tr.buyer[4:])] += tr.amount
        prev = self.fac_prev.get(iid, {})
        now: dict[int, tuple[int | None, str]] = {}
        agg: dict[int, dict[str, Any]] = {}
        # 差し押さえた施設は、その場で企業を抜ける（companies.leave）。前のターンに属していた企業に付ける
        seized_of: Counter = Counter()
        for f in island.facilities:
            n = companies.private_firm_of(island, f)
            st = dig._state(f)
            p = prev.get(f.id)
            now[f.id] = (n, st)
            if st == "seized" and p is not None and p[1] != "seized" and p[0] is not None:
                seized_of[p[0]] += 1
            if n is None:
                continue
            a = agg.get(n)
            if a is None:
                a = agg[n] = {
                    "members": 0, "run": 0, "kinds": set(), "fac_money": 0, "arrears": 0, "loan": False,
                    "debt": 0, "short": None, "closing": 0, **dict.fromkeys(CUM_ITEMS, 0),
                }
            a["members"] += 1
            a["run"] += 1 if st == "run" else 0
            a["kinds"].add(f.kind)
            a["fac_money"] += ledger.money(island, facility_entity(f.id))
            ls = loans.get(facility_entity(f.id), [])
            if ls:
                a["loan"] = True
                a["arrears"] = max(a["arrears"], max(x.arrears for x in ls))
            b = books.get(f.id)
            if b is not None:
                a["debt"] += b.debt
                for item in ("sales", "purchases", "electricity", "wages", "interest", "profit"):
                    a[item] += b.items.get(item, 0)
            a["merchant"] += from_merchant.get(f.id, 0)
            if a["short"] is None and stops.split(f.status)[0] in MONEY_SHORT:
                a["short"] = f.status
            if st == "closing" and p is not None and p[1] != "closing":
                a["closing"] += 1
        self.fac_prev[iid] = now
        for n, a in agg.items():
            key = (iid, n)
            fr = self.firms.get(key)
            record = companies.record(island, n) or {}
            if fr is None:
                fr = self.firms[key] = {
                    "island": iid, "firm": n, "regime": regime, "founded": record.get(companies.FOUNDED),
                    "first_t": t, "last_t": t, "members_max": 0, "kinds": set(), "pool0_t": None, "pool0_turns": 0,
                    "pool0_streak": 0, "pool0_streak_max": 0, "cash0_t": None, "short_t": None, "short_status": None,
                    "arrears1_t": None, "arrears2_t": None, "loan_t": None, "closing_t": None, "seized_t": None,
                    "seized_n": 0, "red_t": None, "red_max": 0, "cum": dict.fromkeys(CUM_ITEMS, 0),
                    "snaps": dict.fromkeys(SNAPS),
                }
            fr["last_t"] = t
            fr["regime"] = regime
            fr["members_max"] = max(fr["members_max"], a["members"])
            fr["kinds"] |= a["kinds"]
            for item in CUM_ITEMS:
                fr["cum"][item] += a[item]
            pool = ledger.money(island, companies.entity(n))
            snap = [t, pool, a["fac_money"], a["debt"], a["run"], *[fr["cum"][i] for i in CUM_ITEMS]]
            dry = a["run"] > 0 and pool <= 0
            if dry:
                fr["pool0_turns"] += 1
                fr["pool0_streak"] += 1
                fr["pool0_streak_max"] = max(fr["pool0_streak_max"], fr["pool0_streak"])
                if fr["pool0_t"] is None:
                    fr["pool0_t"] = t
                    fr["snaps"]["pool0"] = snap
            else:
                fr["pool0_streak"] = 0
            if fr["cash0_t"] is None and a["run"] > 0 and pool + a["fac_money"] <= 0:
                fr["cash0_t"] = t
                fr["snaps"]["cash0"] = snap
            if fr["short_t"] is None and a["short"] is not None:
                fr["short_t"] = t
                fr["short_status"] = a["short"]
                fr["snaps"]["short"] = snap
            if a["arrears"] >= 1 and fr["arrears1_t"] is None:
                fr["arrears1_t"] = t
                fr["snaps"]["arrears1"] = snap
            if a["arrears"] >= 2 and fr["arrears2_t"] is None:
                fr["arrears2_t"] = t
            if a["loan"] and fr["loan_t"] is None:
                fr["loan_t"] = t
            if a["closing"] and fr["closing_t"] is None:
                fr["closing_t"] = t
            red = int(record.get(companies.RED, 0) or 0)
            fr["red_max"] = max(fr["red_max"], red)
            if red >= 1 and fr["red_t"] is None:
                fr["red_t"] = t
        for n, k in seized_of.items():
            fr = self.firms.get((iid, n))
            if fr is None:
                continue
            fr["seized_n"] += k
            if fr["seized_t"] is None:
                fr["seized_t"] = t

    # --- 書き出し -------------------------------------------------------------------

    def dump(self, name: str) -> dict[str, int]:
        m = self.meta
        with open(f"{name}.why5-plan.json", "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "about": "w203_why5.py の説明の 1（国営の店）",
                    "shop_kinds": sorted(m.get("shop_kinds", ())),
                    "plan_columns": PLAN_COLUMNS,
                    "plan": self.plan_rows,
                    "state_shop_columns": SHOP_COLUMNS,
                    "state_shops": self.shop_rows,
                    "event_columns": EVENT_COLUMNS,
                    "events": self.events,
                },
                fh,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        with open(f"{name}.why5-fx.json", "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "about": "w203_why5.py の説明の 2（為替・海外の商人）",
                    "fx_columns": FX_COLUMNS,
                    "fx": self.fx_rows,
                    "merchant_columns": MERCHANT_COLUMNS,
                    "merchant": self.merchant_rows,
                },
                fh,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        with open(f"{name}.why5-fuel.json", "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "about": "w203_why5.py の説明の 2（発電所の燃料）",
                    "fuel_goods": sorted(m.get("fuel_goods", ())),
                    "power_kinds": sorted(m.get("power_kinds", ())),
                    "fuel_columns": FUEL_COLUMNS,
                    "fuel": self.fuel_rows,
                    "plant_columns": PLANT_COLUMNS,
                    "plants": self.plant_rows,
                },
                fh,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        pop_head = {
            "births": m.get("births"),
            "deaths": m.get("deaths"),
            "overcrowding": m.get("overcrowding"),
            "reserve_min": m.get("reserve_min"),
        }
        with open(f"{name}.why5-pop.json", "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "about": "w203_why5.py の説明の 3・4（生まれる率と亡くなる率の式の入力。島ごと）",
                    **pop_head,
                    "columns": POP_COLUMNS,
                    "rows": self.pop_rows,
                },
                fh,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        with open(f"{name}.why5-layers.json", "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "about": "w203_why5.py の説明の 3（生まれる率の式の入力。層ごと）",
                    **pop_head,
                    "columns": LAYER_COLUMNS,
                    "rows": self.layer_rows,
                },
                fh,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        firms = []
        for (iid, n), fr in sorted(self.firms.items()):
            firms.append(
                [
                    iid, n, fr["regime"], fr["founded"], fr["first_t"], fr["last_t"], fr["members_max"],
                    sorted(fr["kinds"]), fr["pool0_t"], fr["pool0_turns"], fr["pool0_streak_max"], fr["cash0_t"],
                    fr["short_t"], fr["short_status"], fr["arrears1_t"], fr["arrears2_t"], fr["loan_t"],
                    fr["closing_t"], fr["seized_t"], fr["seized_n"], fr["red_t"], fr["red_max"],
                    *[fr["snaps"][k] for k in SNAPS],
                ]
            )
        with open(f"{name}.why5-firms.json", "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "about": "w203_why5.py の説明の 5（企業のお金が尽きた月と返済が遅れた月）",
                    "columns": FIRM_COLUMNS,
                    "snap_columns": SNAP_COLUMNS,
                    "firms": firms,
                },
                fh,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        return {
            "plan": len(self.plan_rows),
            "state_shops": len(self.shop_rows),
            "events": len(self.events),
            "fx": len(self.fx_rows),
            "merchant": len(self.merchant_rows),
            "fuel": len(self.fuel_rows),
            "plants": len(self.plant_rows),
            "pop": len(self.pop_rows),
            "layers": len(self.layer_rows),
            "firms": len(firms),
        }


def main(argv: list[str]) -> int:
    argv = list(argv)
    argv, no_why5 = jitter2._pop(argv, "--no-why5-record", False)
    name = argv[argv.index("--name") + 1]
    original = simulate.load_game
    rec = Why5()

    def load_game(path=None):
        game = original(path)
        if not no_why5:
            rec.install(game)
            run = game.engine.run_turn

            def run_turn(world):
                report = run(world)
                rec.record(world, world.turn)  # ターンの計算の後、simulate が帳簿を消す前に読む
                return report

            game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    if not no_why5:
        rec.patch_modules()
    code = None
    try:
        code = why4.main(argv)
    finally:
        simulate.load_game = original
        rec.restore_modules()
        if not no_why5:
            counts = rec.dump(name)
            print(f"w203_why5: why4 exit {code}, rows {counts}", flush=True)
    print(f"w203_why5: exit {code}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

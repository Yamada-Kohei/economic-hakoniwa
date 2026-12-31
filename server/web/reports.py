"""島の統計の画面（経済・市場・施設・財政・金融）と、その JSON API の中身の組み立て。

ルールの計算はせず、保存した統計（StatRecord）・市場の記録（MarketRecord）・約定（Trade）・施設の帳簿
（FacilityBook）・勘定と国債の銘柄と、定義データの表示名を使う。施設の帳簿・約定の相手・銀行ごとの
中身は島の持ち主にだけ出し、ほかの人には国全体の統計だけを出す。
"""

from __future__ import annotations

from collections import defaultdict
from types import SimpleNamespace
from typing import Any, cast

from django.db.models import Max, Q
from django.utils.translation import gettext, gettext_lazy, gettext_noop

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger, stops
from hakoniwa_core import politics as core_politics
from hakoniwa_core.dates import TURNS_PER_YEAR
from hakoniwa_core.economy import (
    ENGINEERS,
    GENERAL,
    JOBLESS,
    OWNERS,
    books,
    companies,
    debt,
    entity_of,
    family,
    funds,
    health,
    is_public_service,
    producer_services,
    services,
)
from hakoniwa_core.modules.failures import METHODS as RESOLUTION_METHODS
from hakoniwa_core.modules.market import BUYER_GROUPS
from hakoniwa_core.modules.population import (
    HAPPINESS_PARTS,
    SETTLE_PARTS,
    subsistence_good,
    subsistence_persons,
    tile_jobless,
)
from hakoniwa_core.naming import facility_name, place_of
from hakoniwa_core.state import OWNER_PRIVATE, IslandState, Tile
from hakoniwa_core.trade import abroad
from hakoniwa_core.units import from_milli, to_basis
from server.economy.models import Account, FacilityBook, MarketRecord, Trade
from server.game import get_game
from server.web import budget_guide, display, hydro, slowdown, subsidy_budget
from server.world import models as m
from server.world.repository import bond_from_row, facility_from_row, load_money

DEFAULT_TURNS = 120  # 範囲を決めないときに返すターン数（10年）
MAX_TURNS = 2400  # 1回に返せるターン数
MAX_NAMES = 60  # 1回に選べる名前の数（経済の画面のグラフの名前と、選んで見る1つが入る数）
MAX_SERIES = 80  # 1回に返せる系列の数（名前の頭で選んだ分を含む）

# --- 統計の表示名と単位 ---------------------------------------------------------------

LAYER_NAMES = {
    GENERAL: gettext_lazy("労働者階級"),
    OWNERS: gettext_lazy("資本家階級"),
    ENGINEERS: gettext_lazy("技術者"),
    JOBLESS: gettext_lazy("失業者"),
}
LAYER_FIELDS = {
    "persons": (gettext_lazy("の人数"), gettext_lazy("人")),
    "income": (gettext_lazy("の所得（1ターン）"), "money"),
    "income_per_person": (gettext_lazy("の1人あたりの所得"), "money"),
    "deposits": (gettext_lazy("の預金"), "money"),
    "happiness": (gettext_lazy("の幸福度"), ""),
    # 飢えの知らせ（Codex の試し遊び、ターン 250〜300）
    "food": (gettext_lazy("の食料充足率"), "%"),
    "hunger": (gettext_lazy("の栄養不足の累積月数"), gettext_lazy(" か月分")),
    "starved": (gettext_lazy("の餓死者数（1ターン）"), gettext_lazy("人")),
}
BANK_FIELDS = {
    "deposits": (gettext_lazy("預金"), "money"),
    "loans": (gettext_lazy("融資"), "money"),
    "net_worth": (gettext_lazy("自己資本"), "money"),
    "capital_ratio": (gettext_lazy("自己資本比率"), "%"),
}
# 予算の項目の外の支出（spent.<項目>）の表示名。予算の項目は messages.yaml の budget_<項目>
SPENT_NAMES = {
    "civil_servants": gettext_lazy("公務員の賃金"),
    "unemployment": gettext_lazy("失業手当"),
    "child_allowance": gettext_lazy("子育ての手当"),
    "state_facilities": gettext_lazy("国営施設の運転資金"),
    "price_subsidy": gettext_lazy("価格の補助（取引税で埋まらない分）"),
    "bonds": gettext_lazy("国債の利払いと償還"),
    "trade": gettext_lazy("貿易の支払い（どの項目にも取り置いていない国庫から）"),
    "contract_supply": gettext_lazy("契約で売る財の国の倉庫への買い足し"),
    "": gettext_lazy("項目のない支出"),
}
# 国庫の出入りのうち、借入と返済（財政の収支に数えない）
FINANCING = {"in": {"bond_issue"}, "out": {"bond_redemption"}}
# 国庫の出入りで、仕訳の種類の名前だけでは何のお金かわかりにくいもの（収入か支出か、種類）
FLOW_NAMES = {
    ("in", "sale"): gettext_lazy("物の売り渡しの代金（国の倉庫など）"),
    ("out", "sale"): gettext_lazy("物の買い入れの代金（資材・教材など）"),
    ("out", "wage"): gettext_lazy("賃金（公務員・作業員・教員など）"),
    ("out", "subsidy"): gettext_lazy(
        "補助金で国庫から出た現金（計画経済の価格の補助は独立採算の施設などの分）"
    ),
}

GDP_BREAKDOWN = (
    (
        "spending",
        gettext_lazy("支出の側"),
        "gdp.spending",
        (
            ("gdp.spend.households", gettext_lazy("家計の消費")),
            ("gdp.spend.housing", gettext_lazy("住宅投資")),
            ("gdp.spend.government", gettext_lazy("政府の消費")),
            ("gdp.spend.construction", gettext_lazy("建設・設備投資")),
            ("gdp.spend.inventory", gettext_lazy("施設の在庫の増減")),
            ("gdp.spend.warehouse", gettext_lazy("国の倉庫の出入り")),
            ("gdp.spend.exports", gettext_lazy("輸出")),
            ("gdp.spend.imports", gettext_lazy("輸入（控除）")),
        ),
    ),
    (
        "production",
        gettext_lazy("生産の側"),
        "gdp",
        (
            ("gdp.prod.agriculture", gettext_lazy("農林水産業")),
            ("gdp.prod.mining", gettext_lazy("鉱業")),
            ("gdp.prod.manufacturing", gettext_lazy("製造業")),
            ("gdp.prod.power", gettext_lazy("電力")),
            ("gdp.prod.construction", gettext_lazy("建設業")),
            ("gdp.prod.services", gettext_lazy("商業・サービス")),
            ("gdp.prod.transport_trade", gettext_lazy("運輸・商社")),
            ("gdp.prod.government", gettext_lazy("公的サービス")),
            ("gdp.prod.household_production", gettext_lazy("家計の生産")),
            ("gdp.prod.other", gettext_lazy("その他")),
        ),
    ),
)

# 名前で決まる統計（display.SUMMARY_STATS に足す分）。単位は display.stat_text と同じ
_EXTRA_STATS = [
    ("gdp.spending", gettext_lazy("GDP（支出の側）"), "money"),
    ("gdp.gap", gettext_lazy("GDP の生産の側と支出の側の差"), "%"),
    # 農場は display.SUMMARY_STATS の farm.grade。段階のある牧場・漁港・林業場（W-208）
    ("ranch.grade", gettext_lazy("牧場の段階の平均（0 手作業・1 機械化・2 近代化）"), ""),
    ("fishing_port.grade", gettext_lazy("漁港の段階の平均（0 手作業・1 機械化）"), ""),
    ("lumber_camp.grade", gettext_lazy("林業場の段階の平均（0 手作業・1 機械化・2 近代化）"), ""),
    *((name, label, "money") for _, _, _, parts in GDP_BREAKDOWN for name, label in parts),
    ("debt_ratio", gettext_lazy("国債の残高（GDP の1年分に対する割合）"), "%"),
    ("wage.min", gettext_lazy("最も低い賃金"), "money"),
    ("wage.max", gettext_lazy("最も高い賃金"), "money"),
    ("wage.real", gettext_lazy("実質賃金（建国時の物価で）"), "money"),
    ("money.deposits", gettext_lazy("預金の総額"), "money"),
    ("treasury.deposited", gettext_lazy("政府が銀行に預けているお金"), "money"),
    ("bonds.burden", gettext_lazy("国債の利払い（中央銀行の分を除く）の国の収入に対する割合"), "%"),
    ("equipment.wear", gettext_lazy("施設の設備の傷み（1ターンの値打ちの減り）"), "money"),
    ("equipment.condition", gettext_lazy("施設の設備の平均の残り"), "%"),
    ("equipment.repair", gettext_lazy("施設の設備の直しに使った額（1ターン）"), "money"),
    # 企業向けサービス（設計書 17）。単位は定義の財の unit・display_scale（1）と同じにそろえる
    # （切の世界には財がないので、ここに直に書く）
    (
        "upkeep.hours",
        gettext_lazy("施設が設備の保守に買った企業向けサービス（1ターン）"),
        gettext_lazy(" 人月"),
    ),
    ("upkeep.paid", gettext_lazy("施設が設備の保守に払った料金（1ターン）"), "money"),
    ("upkeep.spared", gettext_lazy("設備の保守で防いだ傷み（1ターンの値打ち）"), "money"),
    ("upkeep.share", gettext_lazy("設備の保守で防いだ傷みの割合"), "%"),
    (
        "producer_services.unused",
        gettext_lazy("売れ残った企業向けサービス（1ターン）"),
        gettext_lazy(" 人月"),
    ),
    (
        "warehouse.to_state",
        gettext_lazy("国の倉庫から国営の施設に渡した原料の額（1ターン）"),
        "money",
    ),
    ("money.central_bank", gettext_lazy("中央銀行のお金（準備預金と国庫）"), "money"),
    ("cb_lending", gettext_lazy("中央銀行の銀行への貸し出し"), "money"),
    ("bonds.underwritten", gettext_lazy("中央銀行の国債の直接の引き受け（1ターン）"), "money"),
    ("bonds.traded", gettext_lazy("国債の売買（1ターン）"), "money"),
    ("bonds.cb_bought", gettext_lazy("中央銀行が買った国債（1ターン）"), "money"),
    ("bonds.cb_sold", gettext_lazy("中央銀行が売った国債（1ターン）"), "money"),
    ("bonds.central_bank", gettext_lazy("中央銀行が持つ国債（刷ったお金）"), "money"),
    ("inequality", gettext_lazy("格差（資本家階級と労働者階級の1人あたりの所得の比）"), "ratio"),
    ("profit", gettext_lazy("事業所の損益合計（1ターン）"), "money"),
    ("freight.surcharge", gettext_lazy("運賃の割り増し（運送業の人手不足）"), "ratio"),
    ("loans.write_off", gettext_lazy("貸倒損失（1ターン）"), "money"),
    ("power.used", gettext_lazy("電力供給量"), "good:electricity"),
    # 電気が届いたか（UI-89）。発電が足りずに届かなかった割合は display.SUMMARY_STATS の
    # power.short_supply（電力の不足率）。どれも 0〜1 の割合
    (
        "power.shortage",
        gettext_lazy(
            "電気の要る量のうち、使わなかった割合（発電の不足・払えない分・料金を見て控えた分の合計）"
        ),
        "%",
    ),
    (
        "power.household_unaffordable",
        gettext_lazy("家計の電気の要る量のうち、料金を払えずに使えなかった割合"),
        "%",
    ),
    ("food.need", gettext_lazy("食料需要量"), "good:food"),
    ("food.supplied", gettext_lazy("食料供給量"), "good:food"),
    ("education.goal", gettext_lazy("就学率（稼働している学校の収容定員から）"), "percent"),
    ("education.schooled", gettext_lazy("新規労働力の修学率"), "percent"),
    ("education.seats", gettext_lazy("学校の収容定員"), gettext_lazy("人")),
    ("engineers.employed", gettext_lazy("技術者の就業者数"), gettext_lazy("人")),
    ("engineers.seated", gettext_lazy("技術職に就いた技術者数"), gettext_lazy("人")),
    ("engineers.wage", gettext_lazy("技術者の平均賃金"), "money"),
    ("engineers.trained", gettext_lazy("技術者の新規養成数（1ターン）"), gettext_lazy("人")),
    ("engineers.retired", gettext_lazy("技術者の退職者数（1ターン）"), gettext_lazy("人")),
    ("infra.queued", gettext_lazy("インフラの工事の列のマス"), gettext_lazy(" マス")),
    (
        "infra.auto_queued",
        gettext_lazy("役所が公共事業費の残りで並べたインフラの工事"),
        gettext_lazy(" マス"),
    ),
    ("works.workers", gettext_lazy("公共事業の従事者数（直営と土木業者）"), gettext_lazy("人")),
    ("works.direct", gettext_lazy("公共事業の直営の作業員"), gettext_lazy("人")),
    (
        "works.contracted",
        gettext_lazy("土木業者が届けた工事（直営の作業員の人数に直して）"),
        gettext_lazy("人"),
    ),
    (
        "works.contracted_sites",
        gettext_lazy("土木業者が施設の工事に届けた分（直営の作業員の人数に直して）"),
        gettext_lazy("人"),
    ),
    (
        "contractor.price",
        gettext_lazy("土木業者の工事の単価（届けた量で重みをつけた平均）"),
        "money",
    ),
    ("contractor.machines", gettext_lazy("土木業者の重機（台）"), gettext_lazy(" 台")),
    (
        "contractor.machines_working",
        gettext_lazy("土木業者の動いた重機（台）"),
        gettext_lazy(" 台"),
    ),
    ("firms.private_sites", gettext_lazy("民間の建設中の事業所数"), ""),
    ("firms.abandoned", gettext_lazy("民間の建設中止件数（1ターン）"), ""),
    ("fiscal.revenue", gettext_lazy("財政の収入（国債の発行を除く）"), "money"),
    ("fiscal.spending", gettext_lazy("財政の支出（国債の償還を除く）"), "money"),
    ("fiscal.balance", gettext_lazy("財政の収支"), "money"),
    # 貿易と為替（フェーズ3-1）
    ("trade.exports", gettext_lazy("輸出（1ターン）"), "money"),
    # 計画経済の国が海外の商人から買った分は、島の買い手が払った公定価格の額で数える（GDP の輸入）
    (
        "trade.imports",
        gettext_lazy("輸入（海外の商人を含む。公定価格のある国は公定価格の額で。1ターン）"),
        "money",
    ),
    ("trade.balance", gettext_lazy("貿易収支（輸出 − 輸入）"), "money"),
    (
        "trade.merchant",
        gettext_lazy("海外の商人から買った額（政府が払った公定価格との差を含む。1ターン）"),
        "money",
    ),
    (
        "trade.merchant_sold",
        gettext_lazy("海外の商人に売った額（政府が受け取った公定価格との差を含む。1ターン）"),
        "money",
    ),
    ("trade.unpaid", gettext_lazy("お金が足りず払えなかった運賃と港の使用料"), "money"),
    ("trade.charter_income", gettext_lazy("貸した船の運賃の収入（1ターン）"), "money"),
    ("trade.charter_paid", gettext_lazy("借りた船に払った運賃（1ターン）"), "money"),
    ("ships", gettext_lazy("輸送船"), gettext_lazy(" 隻")),
    ("ships.busy", gettext_lazy("航海に出ている輸送船"), gettext_lazy(" 隻")),
    ("freight.ship_rate", gettext_lazy("船の運賃（荷 1 トン・1 区画あたり）"), "money"),
    ("port.handled", gettext_lazy("港で積み下ろした荷（1ターン）"), gettext_lazy(" トン")),
    ("fx.holdings", gettext_lazy("外貨の持ち高（今のレートで自国通貨に直した額）"), "money"),
    ("money.nonresident", gettext_lazy("外国が持つ自国通貨（非居住者の預金）"), "money"),
    # 産業政策と国際金融（フェーズ3-3）
    ("trade.tariffs", gettext_lazy("関税の収入（1ターン）"), "money"),
    ("trade.tariff_unpaid", gettext_lazy("お金が足りず払えなかった関税"), "money"),
    ("trade.export_subsidies", gettext_lazy("輸出補助（1ターン）"), "money"),
    ("trade.subsidy_unpaid", gettext_lazy("予算が足りず払えなかった輸出補助"), "money"),
    (
        "subsidy.wanted",
        gettext_lazy("補助金の予算から払うはずだった補助金（輸出補助も含む。1ターン）"),
        "money",
    ),
    (
        "subsidy.unpaid",
        gettext_lazy("予算か国庫が足りず払えなかった補助金（輸出補助も含む。1ターン）"),
        "money",
    ),
    (
        "subsidy.capped",
        gettext_lazy("補助金の予算の1ターンの上限で払えなかった補助金（輸出補助も含む。1ターン）"),
        "money",
    ),
    ("aid.sent", gettext_lazy("資金援助の供与（1ターン）"), "money"),
    ("aid.received", gettext_lazy("資金援助の受入（1ターン）"), "money"),
    ("bop.current", gettext_lazy("経常収支（1ターン）"), "money"),
    ("bop.goods", gettext_lazy("経常収支・貿易収支"), "money"),
    ("bop.services", gettext_lazy("経常収支・サービス収支"), "money"),
    ("bop.income", gettext_lazy("経常収支・所得収支（外国の国債と融通の利子）"), "money"),
    (
        "bop.transfers",
        gettext_lazy("経常収支・移転（援助・仕送り・移る人の持ち出す預金）"),
        "money",
    ),
    ("bop.financial", gettext_lazy("金融収支（資産の増加 − 負債の増加）"), "money"),
    ("bop.assets.fx", gettext_lazy("金融収支・外貨の持ち高の増加"), "money"),
    ("bop.assets.bonds", gettext_lazy("金融収支・外国の国債の増加"), "money"),
    (
        "bop.liabilities.deposits",
        gettext_lazy("金融収支・外国が持つ自国通貨の増加（負債）"),
        "money",
    ),
    ("bop.assets.swaps", gettext_lazy("金融収支・中央銀行が融通で貸した外貨の増加"), "money"),
    (
        "bop.liabilities.bonds",
        gettext_lazy("金融収支・外国が持つ自国の国債の増加（負債）"),
        "money",
    ),
    (
        "bop.liabilities.swaps",
        gettext_lazy("金融収支・中央銀行が融通で借りた外貨の増加（負債）"),
        "money",
    ),
    ("bop.liabilities.merchant", gettext_lazy("金融収支・海外の商人に払った額（負債）"), "money"),
    ("bop.assets.merchant", gettext_lazy("金融収支・海外の商人から受け取った額（資産）"), "money"),
    (
        "fx.reserves",
        gettext_lazy("外貨準備（政府と中央銀行の外貨と外国の国債、融通で貸した外貨）"),
        "money",
    ),
    ("fx.swap.borrowed", gettext_lazy("中央銀行が融通で借りている額（自国通貨に直す）"), "money"),
    ("fx.swap.lent", gettext_lazy("中央銀行が融通で貸している額（自国通貨に直す）"), "money"),
    ("fx.swap.waived", gettext_lazy("融通の貸しで免除した利子の累計（自国通貨に直す）"), "money"),
    # 借りの再編で帳消しにした額の累計（FX-92）
    (
        "fx.swap.relieved_lent",
        gettext_lazy("融通の貸しを借りの再編で帳消しにした額の累計（自国通貨に直す）"),
        "money",
    ),
    (
        "fx.swap.relieved_owed",
        gettext_lazy("融通の借りが借りの再編で帳消しになった額の累計（自国通貨に直す）"),
        "money",
    ),
    # 留守の国の通貨の融通を、ほかの外貨で受け取った・払った利子と元本の累計（FX-104）
    (
        "fx.swap.repaid_other_lent",
        gettext_lazy("融通の貸しをほかの外貨で返してもらった額の累計（自国通貨に直す）"),
        "money",
    ),
    (
        "fx.swap.repaid_other_owed",
        gettext_lazy("融通の借りをほかの外貨で返した額の累計（自国通貨に直す）"),
        "money",
    ),
    ("foreign_bonds.gov", gettext_lazy("政府が持つ外国の国債（時価）"), "money"),
    ("foreign_bonds.cb", gettext_lazy("中央銀行が持つ外国の国債（時価）"), "money"),
    ("foreign_bonds.banks", gettext_lazy("市中銀行が持つ外国の国債（時価）"), "money"),
    ("bonds.foreign", gettext_lazy("外国が持つ自国の国債（額面）"), "money"),
    ("bonds.bought_abroad", gettext_lazy("入札で外国が買った国債（1ターン）"), "money"),
    ("fx.peg_broken", gettext_lazy("固定相場が外れた通貨の数（1ターン）"), ""),
    ("titles", gettext_lazy("持っている称号の数"), ""),
    # 国をまたぐ移民（バランス調整の回3）
    ("migration.left", gettext_lazy("出国者数（移住。1ターン）"), gettext_lazy("人")),
    (
        "migration.arrived",
        gettext_lazy("入国者数（移住。帰国者を含む。1ターン）"),
        gettext_lazy("人"),
    ),
    ("migration.returned", gettext_lazy("帰国者数（1ターン）"), gettext_lazy("人")),
    ("migration.escaped", gettext_lazy("不法出国者数（1ターン）"), gettext_lazy("人")),
    (
        "migration.trapped",
        gettext_lazy("出国制限下の出国希望者数（1年あたり）"),
        gettext_lazy("人"),
    ),
    ("migration.seized", gettext_lazy("出国者資産の接収額（1ターン）"), "money"),
    ("migration.remittance_in", gettext_lazy("個人送金の受取（1ターン）"), "money"),
    ("migration.remittance_out", gettext_lazy("個人送金の支払（1ターン）"), "money"),
    ("migration.abroad", gettext_lazy("在外自国民"), gettext_lazy("人")),
    ("migration.foreign_born", gettext_lazy("在留外国人"), gettext_lazy("人")),
    # 政治と計画経済（フェーズ3-4）
    ("politics.stability", gettext_lazy("政情（0〜100）"), ""),
    ("politics.target", gettext_lazy("政情の目標（いまの島の様子から）"), ""),
    ("politics.support", gettext_lazy("支持率"), "percent"),
    ("politics.seats", gettext_lazy("与党の議席"), "percent"),
    ("politics.halted", gettext_lazy("暴動による操業停止（1ターン）"), ""),
    ("politics.destroyed", gettext_lazy("暴動による損壊（1ターン）"), ""),
    ("labor.mobilized", gettext_lazy("労働動員の従事者数"), gettext_lazy("人")),
    (
        "labor.guaranteed",
        gettext_lazy("雇用の保障で国営の施設に配った人（1ターン）"),
        gettext_lazy("人"),
    ),
    ("plan.queue", gettext_lazy("行列（家計が配給で買えなかった割合。小売の値段の額で）"), "%"),
    ("plan.forced_saving", gettext_lazy("強制貯蓄（配給で買えずに残ったお金。1ターン）"), "money"),
    # 計画経済の二重の値段（PL-60）: 家計の買い物の 小売 − 卸 の差。価格の補助は帳簿の上の額
    # （国庫直轄の施設と国の倉庫の分も含む。国庫の中で付け替えるだけ）。国庫から出た現金は
    # fiscal.out.subsidy
    (
        "plan.turnover_tax",
        gettext_lazy("取引税（家計の買い物の小売と卸の差のうちプラスの分。1ターン）"),
        "money",
    ),
    (
        "plan.subsidy",
        gettext_lazy("価格の補助（小売が卸より安い財を家計に売った分。国庫直轄の分も。1ターン）"),
        "money",
    ),
    (
        "plan.subsidy_unpaid",
        gettext_lazy("国庫が足りず払えなかった価格の補助（国の未払い）"),
        "money",
    ),
    (
        "trade.merchant_gap",
        gettext_lazy("海外の商人に政府が払った、公定価格との差（1ターン）"),
        "money",
    ),
    (
        "trade.price_gap_subsidies",
        gettext_lazy("国営の商社に政府が払った、輸入の仕入れ値と公定価格の差（1ターン）"),
        "money",
    ),
    (
        "trade.loss_subsidies",
        gettext_lazy("国営の商社の赤字（運賃・賃金・利子など）を政府が埋めた額（1ターン）"),
        "money",
    ),
    (
        "trade.merchant_premium",
        gettext_lazy("海外の商人から政府が受け取った、公定価格との差（1ターン）"),
        "money",
    ),
    ("cars.households", gettext_lazy("家計が持つ自動車"), gettext_lazy(" 台")),
    # サービスの仕事と人口の増え方（バランス調整の回4）
    ("services.workers", gettext_lazy("商業・サービス業就業者数"), gettext_lazy("人")),
    ("services.sales", gettext_lazy("サービスの売上高（1ターン）"), "money"),
    ("services.sold", gettext_lazy("サービスの販売量（1ターン）"), "good:services"),
    ("services.unused", gettext_lazy("サービスの売れ残り（1ターン）"), "good:services"),
    ("population.births", gettext_lazy("出生数（1ターン）"), gettext_lazy("人")),
    ("population.deaths", gettext_lazy("死亡数（餓死を除く。1ターン）"), gettext_lazy("人")),
    ("population.starved", gettext_lazy("餓死者数（1ターン）"), gettext_lazy("人")),
    (
        "population.fled_to_villages",
        gettext_lazy("食料難で農村へ移った人数（1ターン）"),
        gettext_lazy("人"),
    ),
    (
        "population.went_home",
        gettext_lazy("貯金が尽きて農村へ帰った失業者とその家族の人数（1ターン）"),
        gettext_lazy("人"),
    ),
    (
        "population.returned_to_towns",
        gettext_lazy("農村へ移った後に都市へ戻った人数（1ターン）"),
        gettext_lazy("人"),
    ),
    # 企業・店と小売り・家計の支え合い（バランス調整の回7）
    ("firms.count", gettext_lazy("民営の企業の数"), ""),
    ("firms.groups", gettext_lazy("施設が2つ以上の民営の企業の数"), ""),
    ("firms.largest_share", gettext_lazy("一番大きい企業の施設の割合"), "percent"),
    ("firms.support", gettext_lazy("企業の中で施設に回したお金（1ターン）"), "money"),
    ("firms.cash", gettext_lazy("民営の企業の預金の合計"), "money"),
    ("firms.restructured", gettext_lazy("企業の立て直しで閉めた施設（1ターン）"), ""),
    # 株式市場（設計書 16 SM-23）
    ("stocks.open", gettext_lazy("証券取引所が動いた月か（1 なら動いた）"), ""),
    ("stocks.index", gettext_lazy("株価指数"), "index"),
    ("stocks.listed", gettext_lazy("上場企業の数"), ""),
    ("stocks.market_cap", gettext_lazy("株式の時価総額"), "money"),
    ("stocks.turnover", gettext_lazy("株の売買の額（1ターン）"), "money"),
    ("stocks.volume", gettext_lazy("受け渡した株数（1ターン）"), gettext_lazy(" 株")),
    ("stocks.raised", gettext_lazy("公募増資で集まった額（1ターン）"), "money"),
    ("stocks.fees", gettext_lazy("証券取引所の手数料の収入（1ターン）"), "money"),
    ("stocks.held.owners", gettext_lazy("資本家階級が持つ上場株（時価）"), "money"),
    ("stocks.held.engineers", gettext_lazy("技術者が持つ上場株（時価）"), "money"),
    ("stocks.held.general", gettext_lazy("労働者階級が持つ上場株（時価）"), "money"),
    ("stocks.held.jobless", gettext_lazy("失業者が持つ上場株（時価）"), "money"),
    ("stocks.held.firms", gettext_lazy("企業が持つ上場株（時価）"), "money"),
    ("stocks.held.banks", gettext_lazy("銀行が担保で取った上場株（時価）"), "money"),
    ("stocks.held.gov", gettext_lazy("政府が持つ上場株（時価）"), "money"),
    ("stocks.held.foreign", gettext_lazy("外国が持つ上場株（時価）"), "money"),
    ("loans.pledge_seized", gettext_lazy("銀行が担保で取った株の額（1ターン）"), "money"),
    # 株を担保にした借入の返済（W-238）: 配当の後に払った額と、層の食べ物の額を残して払わなかった額
    (
        "loans.pledge_paid_late",
        gettext_lazy("株を担保にした借入の返済のうち配当の後に払った額（1ターン）"),
        "money",
    ),
    (
        "loans.pledge_food_kept",
        gettext_lazy("株を担保にした借入の返済のうち食べ物の額を残して払わなかった額（1ターン）"),
        "money",
    ),
    # 回7 後半: 企業の中のお金の融通・休業・銀行の合併
    ("firms.pooled", gettext_lazy("企業の中でほかの施設の手元から回したお金（1ターン）"), "money"),
    (
        "labor.furloughed",
        gettext_lazy("電気や原料が足りず休業した人（1ターン）"),
        gettext_lazy("人"),
    ),
    # 解雇の決まり（LB-43）
    ("labor.held", gettext_lazy("解雇の決まりで抱えている余った人（1ターン）"), gettext_lazy("人")),
    ("labor.dismissed", gettext_lazy("解雇した人（1ターン）"), gettext_lazy("人")),
    ("labor.severance", gettext_lazy("解雇手当（1ターン）"), "money"),
    (
        "labor.term_ended",
        gettext_lazy("有期の契約を更新せずに辞めてもらった人（1ターン）"),
        gettext_lazy("人"),
    ),
    # 国の倉庫の穀物の備蓄を買い足した額（持ち主だけに見せる）
    ("warehouse.food_refill", gettext_lazy("穀物の備蓄の買い足しに払った額（1ターン）"), "money"),
    ("banks.merged", gettext_lazy("銀行の合併（1ターン）"), ""),
    ("households.support", gettext_lazy("家計の支え合いで送ったお金（1ターン）"), "money"),
    # 家計の画面（W-346・UI-120。持ち主だけに見せる）
    ("households.planned", gettext_lazy("家計の使う額の予定（1ターン）"), "money"),
    ("households.budget", gettext_lazy("家計の品物とサービスの予算（1ターン）"), "money"),
    ("households.power", gettext_lazy("家計が電気に払った額（1ターン）"), "money"),
    ("households.housing", gettext_lazy("家計が住宅の資材に払った額（1ターン）"), "money"),
    ("retail.need", gettext_lazy("家計の小売りの要る量（1ターン）"), "good:retail"),
    ("retail.sold", gettext_lazy("店の小売りの販売量（1ターン）"), "good:retail"),
    (
        "retail.direct",
        gettext_lazy("店で買いきれず直売・屋台で買った小売り（1ターン）"),
        "good:retail",
    ),
    ("retail.direct_sales", gettext_lazy("直売・屋台の小売りの売上（1ターン）"), "money"),
    (
        "population.overcrowded",
        gettext_lazy("過密居住者数（住宅の上限を超えて住む人）"),
        gettext_lazy("人"),
    ),
    ("export.freight", gettext_lazy("輸出・他国に貸した船の運賃"), "money"),
    ("import.freight", gettext_lazy("輸入・他国の船を借りた運賃"), "money"),
    ("import.cloth", gettext_lazy("輸入・布地"), "money"),
]
_STATS = {key: (label, unit) for key, label, unit in [*display.SUMMARY_STATS, *_EXTRA_STATS]}
# 名前の頭が財のもの（後ろに財の名前が続く）
_GOODS_STATS = {
    "price.": (gettext_noop("{good}の値段（1{unit}）"), "money"),
    "volume.": (gettext_noop("{good}の売買量"), "good"),
    "production.": (gettext_noop("{good}の生産量"), "good"),
    "use.": (gettext_noop("{good}の使った量（施設の原料）"), "good"),
    "stock.": (gettext_noop("{good}の国の倉庫の在庫"), "good"),
    "works.stock.": (gettext_noop("公共事業の資材の在庫（{good}）"), "good"),
    "warehouse.to_state.": (
        gettext_noop("国の倉庫から国営の施設に渡した{good}（1ターン）"),
        "good",
    ),
    # 市場の前に、輸出の契約の分として作り手から国の倉庫へ移した量（W-303 の取り置き。W-346）
    "trade.contract_reserved.": (
        gettext_noop("輸出の契約の分として作り手から国の倉庫へ移した{good}（1ターン）"),
        "good",
    ),
    # 家計が品目ごとに注文に取り置いた額と使った額（運賃と消費税を含む。W-346・UI-120。持ち主
    # だけ）。円グラフは頭の「家計が使った額・」をそろえて外し、品目の名前で出す
    "households.reserved.": (gettext_noop("家計が取り置いた額・{good}"), "money"),
    "households.spent.": (gettext_noop("家計が使った額・{good}"), "money"),
    # 品目ごとの輸出と輸入の額（W-72）。円グラフは頭の「輸出・」をそろえて外し、品目の名前で出す
    "export.": (gettext_noop("輸出・{good}"), "money"),
    "import.": (gettext_noop("輸入・{good}"), "money"),
}
# 計算で作る系列（統計の表にはなく、ほかの統計から作る）。層の1人あたりの所得は
# layer.<層>.income_per_person
DERIVED = ("fiscal.revenue", "fiscal.spending", "fiscal.balance")
PER_PERSON = ".income_per_person"


def stat_label(name: str) -> tuple[str, str]:
    """統計の名前の表示名と単位（単位は display.stat_text と同じ）。知らない名前はそのまま。"""
    if name in _STATS:
        return _STATS[name]
    defs = get_game().defs
    for prefix, (template, unit) in _GOODS_STATS.items():
        good = name.removeprefix(prefix)
        if name.startswith(prefix) and good in defs.goods:
            label = gettext(template).format(
                good=defs.name("goods", good, display.defs_lang(defs)),
                unit=defs.unit_name(good, display.defs_lang(defs)),
            )
            return label, f"good:{good}" if unit == "good" else unit
    head, _, rest = name.partition(".")
    labelled = _trade_or_market_label(name, head, rest)
    if labelled is not None:
        return labelled
    if head == "yield" and rest.isdigit():
        return gettext("国債の利回り（{bucket}）").format(bucket=bucket_name(int(rest))), "rate"
    if head == "fiscal" and rest.startswith(("in.", "out.")):
        side, _, kind = rest.partition(".")
        return gettext("{side}・{flow}").format(
            side=gettext("収入") if side == "in" else gettext("支出"),
            flow=flow_name(side, kind),
        ), "money"
    if head == "spent":
        return gettext("使った額・{name}").format(name=budget_name(rest)), "money"
    if head == HAPPINESS_PART and rest in HAPPINESS_PART_NAMES:  # 幸福度の内訳（W-172）
        return gettext("幸福度の内訳・{name}").format(name=HAPPINESS_PART_NAMES[rest][0]), ""
    if head == "budget_share":  # LB-45: 国庫の項目の予算が足りず、要る額に対して分けた割合
        return gettext("要る額に対して分けた割合・{name}").format(name=budget_name(rest)), "%"
    if head == "infra" and rest in defs.infrastructure:
        return gettext("{name}の平均の整備度").format(
            name=defs.name("infrastructure", rest, display.defs_lang(defs))
        ), "percent"
    if head == "loans":
        for suffix, template in (
            ("_write_off", gettext("貸し倒れ（{name}、1ターン）")),
            ("_new", gettext("新しく借りた額（{name}、1ターン）")),
        ):
            if rest.endswith(suffix):
                return template.format(name=_loan_name(rest.removesuffix(suffix))), "money"
        return gettext("融資の残高（{name}）").format(name=_loan_name(rest)), "money"
    if head == "layer":
        layer, _, field = rest.partition(".")
        if field in LAYER_FIELDS:
            suffix, unit = LAYER_FIELDS[field]
            return gettext("{layer}{suffix}").format(
                layer=LAYER_NAMES.get(layer, layer), suffix=suffix
            ), unit
    if head == "bank":
        number, _, field = rest.partition(".")
        if field in BANK_FIELDS:
            label, unit = BANK_FIELDS[field]
            return gettext("銀行（{number} 番）の{label}").format(number=number, label=label), unit
    if head == "fx":
        return _fx_label(rest) or (name, "")
    if head in ("experience", "experience_rank") and rest in defs.industries():
        industry = defs.name("industries", rest, display.defs_lang(defs))
        if head == "experience":
            return gettext("{industry}の経験（標準の施設が全力で動いたターン数）").format(
                industry=industry
            ), ""
        return gettext("{industry}の経験の世界の順位").format(industry=industry), gettext(" 位")
    return name, ""


def _loan_name(purpose: str) -> str:
    """融資の使い道（Loan.purpose）の、今の言語での表示名（messages.yaml の loan_<使い道>）。"""
    defs = get_game().defs
    return defs.name("messages", f"loan_{purpose}", display.defs_lang(defs))


# 貿易の相手ごとの統計の、島でない相手の表示名（#5455）。bloc は #5605 より前の記録にだけ
# 残る（新しい記録では圏の市場の分も実際の相手の国ごとに出る。12 ターンで消える）
PARTNER_LABELS = {
    "bloc": gettext_lazy("圏の市場（相手は混ざる）"),
    "merchant": gettext_lazy("海外の商人"),
    "foreign_carrier": gettext_lazy("外国の船"),  # FX-88
}
# 経路の表示名（#5605）
ROUTE_LABELS = {
    "bloc": gettext_lazy("圏の市場"),
    "contract": gettext_lazy("二国間契約"),
    "merchant": gettext_lazy("海外の商人"),
}
_TRADE_SIDES = {"exports": gettext_noop("輸出"), "imports": gettext_noop("輸入")}


def partner_name(partner: str) -> str:
    """貿易の相手（島の番号か、島でない相手の名前）の表示名。"""
    if partner in PARTNER_LABELS:
        return str(PARTNER_LABELS[partner])
    return display.island_name(int(partner)) if partner.isdigit() else partner


def _trade_or_market_label(name: str, head: str, rest: str) -> tuple[str, str] | None:
    """相手ごとの貿易の統計（partner.*・partner_route.*）、食べ物の市場の見張り
    （market.<財>.at_prev）、層ごとの電気（power.household.<層>）、自給の農家の売り
    （subsistence.*）の表示名と単位。どれでもなければ None。"""
    defs = get_game().defs
    lang = display.defs_lang(defs)
    parts = rest.split(".")
    if head in ("partner", "partner_route") and len(parts) >= 2 and parts[1] in _TRADE_SIDES:
        side = gettext(_TRADE_SIDES[parts[1]])
        partner = partner_name(parts[0])
        if len(parts) == 2:
            return gettext("{side}・{partner}").format(side=side, partner=partner), "money"
        tail = ".".join(parts[2:])
        if head == "partner_route":
            route = str(ROUTE_LABELS.get(tail, tail))
            return gettext("{side}・{partner}（{route}の経路）").format(
                side=side, partner=partner, route=route
            ), "money"
        item = gettext("運賃") if tail == "freight" else defs.name("goods", tail, lang)
        return gettext("{side}・{partner}・{item}").format(
            side=side, partner=partner, item=item
        ), "money"
    if head == "market" and len(parts) == 2 and parts[1] == "at_prev" and parts[0] in defs.goods:
        good = parts[0]
        return gettext("{good}の前のターンの値段で売り買いできた量").format(
            good=defs.name("goods", good, lang)
        ), f"good:{good}"
    if head == "power" and len(parts) == 2 and parts[0] == "household" and parts[1] in LAYER_NAMES:
        return gettext("{layer}の家計に届いた電気の割合").format(layer=LAYER_NAMES[parts[1]]), "%"
    if head == "subsistence" and rest in ("offered", "sold"):
        good = subsistence_good(defs)
        label = (
            gettext("自給の農家が売りに出した{good}（1ターン）")
            if rest == "offered"
            else gettext("自給の農家が売った{good}（1ターン）")
        )
        return label.format(good=defs.name("goods", good, lang)), f"good:{good}"
    return None


# 為替の統計（fx.<種類>.<通貨>）の表示名。通貨の番号は島の番号
FX_KINDS = {
    "volume": gettext_noop("為替の売買量（{currency}の額）"),
    "dealt": gettext_noop("中央銀行が買った外貨（{currency}の額。売りはマイナス）"),
    "intervened": gettext_noop(
        "介入と固定相場で中央銀行が買った外貨（{currency}の額。売りはマイナス）"
    ),
    "offered": gettext_noop(
        "為替の市場で売りに出ていた外貨（{currency}の額。中央銀行の注文を除く）"
    ),
    "wanted": gettext_noop(
        "為替の市場で買いに出ていた外貨（{currency}の額。中央銀行の注文を除く）"
    ),
}


def _fx_label(rest: str) -> tuple[str, str] | None:
    """為替の統計（fx. の後ろ）の表示名と単位。レート（fx.<通貨>）は「その通貨 1 が自国通貨で
    いくらか」で、単位は fx（小数第4位まで）。"""
    kind, _, key = rest.rpartition(".")
    if not key.isdigit() or kind not in ("", *FX_KINDS):
        return None
    currency = display.currency_name(int(key))
    if not kind:
        return gettext("為替レート（{currency} 1 が自国通貨でいくらか）").format(
            currency=currency
        ), "fx"
    # 額はその通貨で数える。グラフの縦軸に記号を付ける（money:<記号>。記号のない通貨は数だけ。W-70）
    symbol = display.currency_symbol(int(key))
    return gettext(FX_KINDS[kind]).format(currency=currency), f"money:{symbol}" if symbol else ""


def flow_name(side: str, kind: str) -> str:
    """国庫の出入り（side は in か out）の仕訳の種類の表示名。"""
    return FLOW_NAMES.get((side, kind)) or get_game().defs.name(
        "finance", kind, display.defs_lang(get_game().defs)
    )


def bucket_name(k: int) -> str:
    """国債の売買の区分 k（残りの期間。game.yaml の bonds.buckets）の表示名。"""
    years = [edge / TURNS_PER_YEAR for edge in get_game().config.get("bonds.buckets")]
    if k <= 0:
        return gettext("残り{years}年未満").format(years=f"{years[0]:g}")
    if k >= len(years):
        return gettext("残り{years}年以上").format(years=f"{years[-1]:g}")
    return gettext("残り{low}〜{high}年").format(low=f"{years[k - 1]:g}", high=f"{years[k]:g}")


def budget_name(item: str) -> str:
    """予算の項目（と予算の外の支出）の表示名。"""
    key = f"budget_{item}"
    text = display.message(key)
    return SPENT_NAMES.get(item, item) if text == key else text


def unit_of(unit: str) -> str:
    """API で返す単位: 財の単位（good:<財>）は、その単位の名前（前に空白を付ける）にする。"""
    if unit.startswith("good:"):
        name = get_game().defs.unit_name(
            unit.removeprefix("good:"), display.defs_lang(get_game().defs)
        )
        return f" {name}" if name else ""
    return unit


def stat_choices(island: m.Island, mine: bool) -> list[dict[str, str]]:
    """島の直近のターンの統計の名前（選んで系列を見る欄に出す）。表示名の順。

    表示名のない統計（測りや見張りのために残す中の記録。stat_label が名前をそのまま返す物）は
    並べない（内部名のまま選び肢に出ていた。ChatGPT の画面の試し、2026-12-08）。"""
    last = island.stats.aggregate(turn=Max("turn"))["turn"]
    if last is None:
        return []
    names = island.stats.filter(turn=last).values_list("name", flat=True)
    rows = [
        {"name": n, "label": label}
        for n in names
        # 項目のない支出（空の名前）は系列として出さない
        if visible(n, mine) and n != "spent." and (label := stat_label(n)[0]) != n
    ]
    rows += [{"name": n, "label": stat_label(n)[0]} for n in DERIVED]
    rows += [
        {"name": n, "label": stat_label(n)[0]}
        for n in (f"layer.{layer}{PER_PERSON}" for layer in LAYER_NAMES)
    ]
    return sorted(rows, key=lambda r: r["label"])


PRIVATE_PREFIXES = (
    "bank.",
    "happiness_part.",  # 幸福度の内訳（W-172。幸福度そのものは誰にでも）
    "warehouse.to_state.",
    "warehouse.food_refill",
    "trade.contract_reserved.",  # 契約の量は貿易の契約と同じく持ち主だけ（W-346）
    # 家計の画面の記録（W-346・UI-120）は、市場の約定の相手と同じく持ち主だけ。家計の支え合い
    # （households.support）は今までどおり誰にでも
    "households.planned",
    "households.budget",
    "households.power",
    "households.housing",
    "households.reserved.",
    "households.spent.",
    "households.limit_",
)  # 持ち主だけに見せる統計
PUBLIC_MILITARY_STATS = ("military.soldiers",)  # 国全体の兵の数は誰にでも（MI-55）


def visible(name: str, mine: bool) -> bool:
    """他国の島の人に見せる統計か（銀行ごとの中身と、軍の中身と、国の倉庫から国営の施設に渡した
    品目ごとの量（国の計画の中身。W-225）は持ち主だけ）。"""
    if mine:
        return True
    return not name.startswith(PRIVATE_PREFIXES) and (
        not name.startswith("military.") or name in PUBLIC_MILITARY_STATS
    )


# --- 統計の系列 -----------------------------------------------------------------------


def turn_range(island: m.Island, start: Any, end: Any) -> tuple[int, int]:
    """要求のターンの範囲（from・to の文字。どちらも省ける）を、島の統計のある範囲で決める。"""
    last = island.stats.aggregate(turn=Max("turn"))["turn"] or 0
    end_turn = _int(end, last)
    start_turn = _int(start, end_turn - DEFAULT_TURNS + 1)
    start_turn = max(start_turn, end_turn - MAX_TURNS + 1, 0)
    return start_turn, end_turn


def _int(value: Any, default: int) -> int:
    try:
        return int(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def series(island: m.Island, names: list[str], start: int, end: int, mine: bool) -> dict[str, Any]:
    """統計の系列。names は名前か、名前の頭に * を付けたもの（例: price.*）。

    返す形: turns（ターンの並び）、series（名前 → turns と同じ長さの値の並び。ない所は None）、
    labels と units（名前 → 表示名・単位）、limits（1回に選べる名前の数と返せる系列の数）、
    asked（頼んだ名前の数）、found（見つかった系列の数。返せなかった分も含む）、dropped（系列の
    数の上限で返せなかった系列の名前。名前の頭で選んだ分を含む）、not_read（選べる名前の数を
    超えて読まなかった名前）。
    他国の島では銀行ごとの統計を返さない。
    """
    asked = [n for n in names if n]
    names = asked[:MAX_NAMES]
    exact = {n for n in names if not n.endswith("*")}
    prefixes = [n[:-1] for n in names if n.endswith("*")]
    wanted = set(exact)
    if any(n in DERIVED for n in exact) or any(p.startswith("fiscal") for p in prefixes):
        prefixes += ["fiscal.in.", "fiscal.out."]  # 財政の収支は国庫の出入りから作る
    for n in exact:
        if n.endswith(PER_PERSON):  # 1人あたりの所得は、層の所得と人数から作る
            layer = n.removesuffix(PER_PERSON)
            wanted |= {f"{layer}.income", f"{layer}.persons"}
    query = Q(name__in=wanted)
    for p in prefixes:
        query |= Q(name__startswith=p)
    rows = island.stats.filter(query, turn__gte=start, turn__lte=end)
    if not mine:
        for head in PRIVATE_PREFIXES:
            rows = rows.exclude(name__startswith=head)
    table: dict[str, dict[int, float]] = defaultdict(dict)
    for turn, name, value in rows.values_list("turn", "name", "value"):
        table[name][turn] = value
    _derive(table)
    found = [n for n in names if not n.endswith("*") and n in table and visible(n, mine)]
    for p in [n[:-1] for n in names if n.endswith("*")]:
        found += sorted(n for n in table if n.startswith(p) and n not in found and visible(n, mine))
    # 上限で返せなかった分は、黙って切らずに名前を返す（Codex の試し遊び: 80 系列で後ろが落ち、
    # 値がないのか切られたのか分からなかった）。選べる数を超えた名前も同じ
    dropped = found[MAX_SERIES:]
    found = found[:MAX_SERIES]
    turns = sorted({t for n in found for t in table[n]})
    labels = {n: stat_label(n) for n in found}
    return {
        "island": island.id,
        "from": start,
        "to": end,
        "turns": turns,
        "series": {
            n: [display.stat_value(n, table[n].get(t), labels[n][1]) for t in turns] for n in found
        },
        "labels": {n: label for n, (label, _) in labels.items()},
        "units": {n: unit_of(unit) for n, (_, unit) in labels.items()},
        "limits": {"names": MAX_NAMES, "series": MAX_SERIES},
        "asked": len(asked),
        "found": len(found) + len(dropped),
        "dropped": dropped,
        "not_read": asked[MAX_NAMES:],
    }


def _derive(table: dict[str, dict[int, float]]) -> None:
    """計算で作る系列（財政の収入・支出・収支と、層の1人あたりの所得）を table に足す。"""
    for name in [n for n in table if n.startswith("layer.") and n.endswith(".income")]:
        persons = table.get(name.removesuffix(".income") + ".persons", {})
        table[name.removesuffix(".income") + PER_PERSON] = {
            t: v / persons[t] for t, v in table[name].items() if persons.get(t)
        }
    revenue: dict[int, float] = defaultdict(float)
    spending: dict[int, float] = defaultdict(float)
    for name, values in table.items():
        side, _, kind = name.removeprefix("fiscal.").partition(".")
        if not name.startswith("fiscal.") or side not in FINANCING or kind in FINANCING[side]:
            continue
        target = revenue if side == "in" else spending
        for turn, value in values.items():
            target[turn] += value
    turns = set(revenue) | set(spending)
    if turns:
        table["fiscal.revenue"] = {t: revenue.get(t, 0.0) for t in turns}
        table["fiscal.spending"] = {t: spending.get(t, 0.0) for t in turns}
        table["fiscal.balance"] = {t: revenue.get(t, 0.0) - spending.get(t, 0.0) for t in turns}


# 幸福度の内訳（W-172）: 統計 happiness_part.<項目> の項目 → 表示名と、直しに行く画面（URL の
# 名前）。並びは画面の表の順（足す項目、下げる項目、0〜上限に収めた分）
HAPPINESS_PART = "happiness_part"
HAPPINESS_PART_NAMES = {
    "base": (gettext_lazy("基礎の点"), None),
    "food": (gettext_lazy("今月の食料"), "island_market"),
    "food_quality": (gettext_lazy("食事の質"), "island_market"),
    "jobs": (gettext_lazy("働き口"), "island_facilities"),
    "power": (gettext_lazy("電力"), "island_facilities"),
    "clothing": (gettext_lazy("衣料"), "island_market"),
    "luxury": (gettext_lazy("ぜいたく品"), "island_market"),
    "consumer_goods": (gettext_lazy("消費財（前の版の重みから移す間だけ）"), "island_market"),
    "water": (gettext_lazy("上下水道"), None),
    "education": (gettext_lazy("教育"), None),
    "housing": (gettext_lazy("住まいの広さ"), None),
    "pollution": (gettext_lazy("汚染"), "island_facilities"),
    "real_wage": (gettext_lazy("実質賃金の低下（1年前より）"), "island_fiscal"),
    "inflation": (gettext_lazy("物価の上昇"), None),
    "hunger": (gettext_lazy("過去の飢えの残り"), "island_market"),
    "arrears": (gettext_lazy("賃金の遅配"), "island_fiscal"),
    "crowding": (gettext_lazy("過密"), None),
    "cap": (gettext_lazy("体制の上限で切った分"), "island_politics"),
    "floor": (gettext_lazy("下限の 0 まで補った分"), None),
    "rounding": (gettext_lazy("端数"), None),
}
assert set(HAPPINESS_PART_NAMES) == {*HAPPINESS_PARTS, *SETTLE_PARTS}
# 満点（足す項目）と、いちばん大きい減点（下げる項目）の重みの名前（population.happiness）
HAPPINESS_PART_LIMITS = {
    "real_wage": "real_wage_max",
    "inflation": "inflation_max",
    "hunger": "hunger_max",
    "arrears": "arrears",
    "crowding": "crowding_max",
}
HAPPINESS_MOVE = 0.05  # 内訳の「いちばん下げた項目」に挙げる、前から下がった点の下限


def _points(value: float, plain: bool = False) -> str:
    """内訳の点の文（0.05 未満は 0.0。plain でなければ符号を付ける）。"""
    if abs(value) < HAPPINESS_MOVE:
        return "0.0"
    return f"{value:.1f}" if plain else f"{value:+.1f}"


def _signed(value: float | None) -> str:
    if value is None:
        return "—"
    if abs(value) < HAPPINESS_MOVE:
        return "±0"
    return f"{value:+.1f}"


def happiness_cap(island: m.Island) -> int | None:
    """体制の幸福度の上限（全体主義 80）。上限のない体制は None。"""
    regime = SimpleNamespace(regime=island.regime or {})
    return core_politics.traits(cast(IslandState, regime), get_game().defs).get("happiness_cap")


def happiness_view(
    island: m.Island, turn: int | None, stats: dict[str, float], mine: bool
) -> dict[str, Any] | None:
    """幸福度の内訳（W-172。持ち主だけ）: 項目ごとの点と、前のターン・1年前からの動き。

    返す形: value（幸福度）、change・change_year（前のターン・1年前から。統計がなければ None）、
    worst・worst_year（いちばん下げた項目の名前と点。なければ None）、rows（項目ごとの key・name・
    value・change・change_year・limit（満点か、いちばん大きい減点。ないものは None）・page（直しに
    行く画面の URL の名前）と、画面に出す文）、capped（体制の上限で頭打ちで、項目を上げても
    幸福度が上がらない）。内訳の value を全部足すと幸福度になる。"""
    if not mine or turn is None or "happiness" not in stats:
        return None
    prefix = f"{HAPPINESS_PART}."
    now = {k.removeprefix(prefix): v for k, v in stats.items() if k.startswith(prefix)}
    if not now:
        return None
    before: dict[int, dict[str, float]] = {turn - 1: {}, turn - TURNS_PER_YEAR: {}}
    rows = island.stats.filter(
        Q(name__startswith=prefix) | Q(name="happiness"), turn__in=list(before)
    ).values_list("turn", "name", "value")
    for at, name, value in rows:
        before[at][name.removeprefix(prefix)] = value
    weights = get_game().config.get("population.happiness")

    def moved(at: int, key: str) -> float | None:
        old = before[at]
        if "happiness" not in old:
            return None
        if key == "happiness":
            return stats["happiness"] - old["happiness"]
        return now.get(key, 0.0) - old.get(key, 0.0)

    out_rows = []
    for key, (name, page) in HAPPINESS_PART_NAMES.items():
        if (
            key not in now
            and key not in before[turn - 1]
            and key not in before[turn - TURNS_PER_YEAR]
        ):
            continue
        limit = (
            weights.get(HAPPINESS_PART_LIMITS.get(key, key))
            if key in weights or key in HAPPINESS_PART_LIMITS
            else None
        )
        value = now.get(key, 0.0)
        change = moved(turn - 1, key)
        change_year = moved(turn - TURNS_PER_YEAR, key)
        out_rows.append(
            {
                "key": key,
                "name": name,
                "value": value,
                "change": change,
                "change_year": change_year,
                "limit": limit,
                "page": page,
                "text": _points(value, key == "base"),
                "change_text": _signed(change),
                "change_year_text": _signed(change_year),
                # 下げた項目（上限・下限・端数の行は項目の動きの結果なので、色を付けない）
                "down": key not in SETTLE_PARTS
                and change is not None
                and change <= -HAPPINESS_MOVE,
            }
        )

    def worst(field: str) -> dict[str, Any] | None:
        found = [
            r
            for r in out_rows
            if r["key"] not in SETTLE_PARTS and r[field] is not None and r[field] <= -HAPPINESS_MOVE
        ]
        if not found:
            return None
        row = min(found, key=lambda r: r[field])
        return {"key": row["key"], "name": row["name"], "change": row[field]}

    change = moved(turn - 1, "happiness")
    change_year = moved(turn - TURNS_PER_YEAR, "happiness")
    return {
        "value": stats["happiness"],
        "text": f"{stats['happiness']:.1f}",
        "change": change,
        "change_year": change_year,
        "change_text": _signed(change),
        "change_year_text": _signed(change_year),
        "worst": worst("change"),
        "worst_year": worst("change_year"),
        # 体制の上限で頭打ち（全体主義 80）: 項目を上げても幸福度は上がらない
        "capped": now.get("cap", 0.0) <= -HAPPINESS_MOVE,
        "cap_value": happiness_cap(island),
        "rows": out_rows,
    }


def economy_charts() -> list[dict[str, Any]]:
    """経済の画面のグラフ: 見出しと、描く統計の名前（末尾の * は、その頭の統計すべて）。pie は
    円グラフ（選んだ1つのターンの内訳）。"""
    defs, config = get_game().defs, get_game().config
    births = ["population.births", "population.deaths", "population.starved"]
    births += ["health.saved"] if health.enabled(config) else []  # 病院で助かった人（UI-145）
    births += ["child_allowance.births"] if family.enabled(config) else []
    return [
        {"title": gettext("GDP（1ターン）"), "names": ["gdp"]},
        {"title": gettext("物価上昇率（年率）"), "names": ["inflation"]},
        {"title": gettext("失業率"), "names": ["unemployment", "engineers.unemployment"]},
        {"title": gettext("政策金利と国債の利回り"), "names": ["policy_rate", "yield.*"]},
        {"title": gettext("財政の収支（1ターン）"), "names": list(DERIVED)},
        {
            "title": gettext("階級ごとの1人あたりの所得（1ターン）"),
            "names": [f"layer.{layer}{PER_PERSON}" for layer in LAYER_NAMES],
        },
        {"title": gettext("格差（1人あたりの所得の比）"), "names": ["inequality"]},
        {
            "title": gettext("教育水準"),
            "names": ["education.level", "education.schooled", "education.goal"],
        },
        {"title": gettext("技術者"), "names": ["engineers", "engineers.employed"]},
        {
            "title": gettext("インフラの平均の整備度（陸のマス）"),
            "names": [f"infra.{kind}" for kind in defs.infrastructure],
        },
        {
            "title": gettext("電力の不足率と、払えずに使えなかった割合"),
            "names": ["power.short_supply", "power.household_unaffordable"],
        },
        {
            "title": gettext("人口と就業者"),
            "names": ["population", "labor", "employed", "services.workers"],
        },
        {
            "title": gettext("人口の内訳（階級ごと）"),
            "names": [f"layer.{layer}.persons" for layer in LAYER_NAMES],
            "pie": True,
        },
        {
            "title": gettext("出生数と死亡数（1ターン）"),
            "names": births,
        },
        {
            "title": gettext("国際人口移動（1ターン）"),
            "names": ["migration.left", "migration.arrived", "migration.returned"],
        },
        {
            "title": gettext("在外自国民と在留外国人"),
            "names": ["migration.abroad", "migration.foreign_born"],
        },
    ]


# 経済の画面の上に並べる、直近のターンの値
ECONOMY_TILES = [
    "gdp",
    "inflation",
    "unemployment",
    "policy_rate",
    "fiscal.balance",
    "education.level",
    "engineers",
    "power.short_supply",
]


def default_names() -> list[str]:
    """名前を決めずに統計の系列の API を呼んだときに返す名前（経済の画面のグラフのもの）。"""
    names: list[str] = []
    for chart in economy_charts():
        names += [n for n in chart["names"] if n not in names]
    return names


def gdp_breakdown(stats: dict[str, float], currency: dict[str, Any]) -> dict[str, Any]:
    """経済の画面と国の要約に出す、今月の額と各側の合計に対する割合。"""
    sides = []
    for key, title, total_key, parts in GDP_BREAKDOWN:
        total = stats.get(total_key)
        rows = [
            _gdp_row(name, label, stats[name], total, currency)
            for name, label in parts
            if name in stats
        ]
        sides.append(
            {
                "key": key,
                "title": title,
                "names": ",".join(name for name, _ in parts),
                "rows": rows,
                "total": _gdp_row(total_key, gettext("合計"), total, total, currency)
                if rows and total is not None
                else None,
            }
        )
    return {"currency": currency, "sides": sides}


def _gdp_row(
    key: str, label: str, value: float, total: float | None, currency: dict[str, Any]
) -> dict[str, Any]:
    share = value / total if total else None
    amount = value * currency["factor"]
    return {
        "key": key,
        "label": label,
        "value": amount,
        "text": display.stat_text(key, amount, "money", currency["symbol"]),
        "share_value": share,
        "share": "—" if share is None else f"{share:.1%}",
    }


def stat_rows(
    stats: dict[str, float], names: list[str], currency: str = ""
) -> list[dict[str, str]]:
    """統計の表の行（直近のターンの値の文）。stats にない名前は出さない。"""
    out = []
    for name in names:
        if name not in stats:
            continue
        label, unit = stat_label(name)
        text = display.stat_text(name, stats[name], unit, currency)
        out.append({"key": name, "label": label, "text": text})
    return out


def stats_part(stats: dict[str, float], names: list[str]) -> dict[str, Any]:
    """統計のうち names にあるものと、その表示名と単位（API の形。画面の stat_rows と同じ統計）。"""
    shown = [n for n in names if n in stats]
    return {
        "stats": {n: display.stat_value(n, stats[n], stat_label(n)[1]) for n in shown},
        "labels": {n: stat_label(n)[0] for n in shown},
        "units": {n: unit_of(stat_label(n)[1]) for n in shown},
    }


def with_fiscal(stats: dict[str, float]) -> dict[str, float]:
    """直近のターンの統計に、財政の収入・支出・収支を足したもの。"""
    table = {name: {0: value} for name, value in stats.items()}
    _derive(table)
    # 誰もいない層の1人あたりの所得は、値のない系列になる
    return {name: values[0] for name, values in table.items() if 0 in values}


# --- 市場 -----------------------------------------------------------------------------

# 原料を買えずに止まった施設の状態（status の「種類:財」の種類。理由の表 stops の原料待ちの行）
SHORT_STATUSES = tuple(k for k, r in stops.REASONS.items() if r.input_short)


def market_turn(island: m.Island) -> int | None:
    return MarketRecord.objects.filter(island=island).aggregate(turn=Max("turn"))["turn"]


PRICE_KINDS = display.PRICE_KINDS
price_kind = display.price_kind


def last_trades(island: m.Island, goods: Any = None) -> dict[str, int]:
    """財ごとの、売買が成立した最後のターン（一度も成立していない財は入らない）。"""
    query = MarketRecord.objects.filter(island=island, volume__gt=0)
    if goods is not None:
        query = query.filter(good__in=list(goods))
    return {
        r["good"]: r["turn"] for r in query.values("good").annotate(turn=Max("turn")).order_by()
    }


def market_table(
    island: m.Island, stats: dict[str, float], currency: str, mine: bool = False
) -> list[dict]:
    """財ごとの直近のターンの値段・値段の種類（約定・気配・持ち越し・未観測）と最後に約定した
    ターン・前のターンからの変わり方・売買の量・買いたかった量と売りたかった量（注文）・生産量・
    国の倉庫の在庫。持ち主（mine）には、国の倉庫から国営の施設に渡した量（W-225）と、市場の前に
    輸出の契約の分として作り手から国の倉庫へ移した量 contract（W-346）も。"""
    defs = get_game().defs
    turn = market_turn(island)
    now, before = {}, {}
    if turn is not None:
        records = MarketRecord.objects.filter(island=island, turn__in=[turn, turn - 1])
        for r in records:
            (now if r.turn == turn else before)[r.good] = r
    traded = last_trades(island)
    standing = display.warehouse_standing(island) if mine else {}
    rows = []
    for good in display.goods_in_order(defs):
        record = now.get(good)
        made = stats.get(f"production.{good}", 0)
        stock = stats.get(f"stock.{good}", 0)
        to_state = stats.get(f"warehouse.to_state.{good}", 0) if mine else 0
        contract = stats.get(f"trade.contract_reserved.{good}", 0) if mine else 0
        if (
            record is None
            and not made
            and not stock
            and not to_state
            and not contract
            and good not in standing
        ):
            continue
        kind = price_kind(record, before.get(good))
        row: dict[str, Any] = {
            "good": good,
            "name": defs.name("goods", good, display.defs_lang(defs)),
            "unit": defs.unit_name(good, display.defs_lang(defs)),
            "production": display.shown(good, made),
            "stock": display.shown(good, stock),
            "price_kind": kind,
            "price_kind_name": PRICE_KINDS[kind],
            "observed_turn": traded.get(good),  # 最後に売買が成立したターン（ないものは None）
        }
        if mine:
            row["to_state"] = display.shown(good, to_state)
            row["contract"] = display.shown(good, contract)
            if good in standing:
                row["warehouse_standing"] = standing[good]
        if record is not None:
            row.update(
                price=display.price_text(good, record.price, currency),
                volume=display.amount(record.volume, good),
                demand=display.amount(record.demand, good),
                supply=display.amount(record.supply, good),
            )
            note = good_note(good)
            if note is None:
                row["unmet"] = display.amount(display.unmet(record), good)
                # 買えなかった量のうち、売りに出た量が足りなかった分と、品不足のターンか（UI-133）
                row["lacking"] = display.amount(display.lacking(record), good)
                row["short"] = display.in_short_supply(record)
            else:
                row["note"] = note
            previous = before.get(good)
            if previous is not None and previous.price:
                change = round((record.price / previous.price - 1) * 100, 1)
                row["change"] = f"{change:+.1f}%" if change else "0.0%"
        rows.append(row)
    return rows


def good_note(good: str) -> str | None:
    """品目のページと API に添える、財 good の一言。企業向けサービスは買えなくても施設は今までどおり
    動くので、足りない財に数えず（設計書 17 PS-11）、代わりにそのわけを書く。買えなかった分は、買い
    注文と売買量の差で分かる。ほかの財は None。"""
    if good != producer_services.good_of(get_game().config):
        return None
    return gettext(
        "設備を持つ施設が、傷みを減らす保守に買います。買えなくても施設は今までどおり"
        "動くので、足りない財には数えません。ためておけず、島の外へも出せません。"
    )


def market_series(
    island: m.Island, good: str, start: int, end: int, mine: bool, currency: str = ""
) -> dict[str, Any]:
    """財 good の値段と量の推移と、直近のターンの市場。持ち主には約定と、買えずに止まった施設も。

    量と値段は見せる単位（1000 分の 1 単位を直し、財の display_scale で量を掛け、値段を割った
    もの。W-30）。
    """
    defs = get_game().defs
    records = list(
        MarketRecord.objects.filter(
            island=island, good=good, turn__gte=start, turn__lte=end
        ).order_by("turn")
    )
    data: dict[str, Any] = {
        "island": island.id,
        "good": good,
        "name": defs.name("goods", good, display.defs_lang(defs)),
        "unit": defs.unit_name(good, display.defs_lang(defs)),
        "currency": currency,
        "mine": mine,
        "from": start,
        "to": end,
        "turns": [r.turn for r in records],
        "price": [display.price(good, r.price) for r in records],
        # 値段の種類（PRICE_KINDS。W-171）
        "price_kinds": [
            price_kind(r, records[i - 1] if i and records[i - 1].turn == r.turn - 1 else None)
            for i, r in enumerate(records)
        ],
        "volume": [_qty(good, r.volume) for r in records],
        "demand": [_qty(good, r.demand) for r in records],
        "supply": [_qty(good, r.supply) for r in records],
    }
    note = good_note(good)
    if note is not None:
        data["note"] = note
    latest = MarketRecord.objects.filter(island=island, good=good).order_by("-turn").first()
    if latest is not None:
        previous = MarketRecord.objects.filter(
            island=island, good=good, turn=latest.turn - 1
        ).first()
        kind = price_kind(latest, previous)
        data["latest"] = {
            "turn": latest.turn,
            "price": display.price(good, latest.price),
            "price_kind": kind,
            "price_kind_name": PRICE_KINDS[kind],
            "observed_turn": last_trades(island, [good]).get(good),
            "volume": _qty(good, latest.volume),
            "demand": _qty(good, latest.demand),
            "supply": _qty(good, latest.supply),
        }
        if note is None:  # 企業向けサービスは、買えなくても足りない財に数えない（good_note）
            data["latest"]["unmet"] = _qty(good, display.unmet(latest))
            data["latest"]["lacking"] = _qty(good, display.lacking(latest))
            data["latest"]["short"] = display.in_short_supply(latest)
    if mine:
        state = display.island_for_naming(island)
        turn = latest.turn if latest is not None else None
        data["trades"] = trades(island, state, good, turn) if turn is not None else []
        data["short"] = short_facilities(island, state, good)
        data["groups"] = market_groups(good, latest)
        data["groups_total"] = groups_total(good, latest)
        # 市場の前に、輸出の契約の分として作り手から国の倉庫へ移した量（W-303 の取り置き。市場の
        # 注文と約定には入らない。W-346）。上の買い手と売り手の別（groups）と同じ、この財の最後の
        # 市場の記録のターンの分。品目のページの「今の市場」と市場の一覧は、統計の最後のターンの
        # 分を market_table から出す（そのターンに作り手の余りが全部契約の分に移って市場に出な
        # かった財は、ここでは前の市場のターンの分になる。ネオンの見直し #9571 の 1）
        reserved = 0.0
        if turn is not None:
            reserved = (
                m.StatRecord.objects.filter(
                    island=island, turn=turn, name=f"trade.contract_reserved.{good}"
                )
                .values_list("value", flat=True)
                .first()
                or 0.0
            )
        data["contract_reserved"] = round(get_game().defs.shown_amount(good, reserved), 3)
        data["warehouse_standing"] = display.warehouse_standing(island).get(good)
    return data


# 市場の記録の買い手と売り手の別の名前（W-72・W-258。並びは hakoniwa_core.modules.market の
# BUYER_GROUPS）
GROUP_NAMES = {
    "state": gettext_lazy("国営の施設"),
    "private": gettext_lazy("民営の施設"),
    "trader": gettext_lazy("商社（輸出入）"),
    "merchant": gettext_lazy("海外の商人"),
    "household": gettext_lazy("家計"),
    "warehouse": gettext_lazy("国の倉庫"),
    # 輸出の二国間契約で売る分を、国が市場の売れ残りから買う注文（W-346。前は国の倉庫に入れていた）
    "contract": gettext_lazy("国の倉庫（輸出の契約の分）"),
    "government": gettext_lazy("政府の工事"),
}


def market_groups(good: str, record: MarketRecord | None) -> list[dict[str, Any]]:
    """直近のターンの市場の、買い手と売り手の別ごとの注文の量と約定した量（W-72・W-258）。誰が
    買えなかったか・誰が売れ残したかを見る。買い手と売り手のどちらにも出なかった別は除く。別を
    残す前の記録は空。施設の工事と修理の資材は、その施設の国営・民営に数える。

    買えなかった量は、「品物が足りなかった量」（指値が市場の値段に届いていたのに物が足りなかった
    分と、売りがなかったときの全部）short と「指値が届かなかった量」below に分ける（W-346）。
    unordered は、買いたかったのに売りが足りない（1 つもない）ので注文に出さなかった量（W-374）。
    どれも、それを残す前の記録（買い手の値の数が少ない）では None。"""
    if record is None:
        return []
    buyers, sellers = record.buyers or {}, record.sellers or {}
    rows = []
    for group in BUYER_GROUPS:
        buy, sell = buyers.get(group), sellers.get(group)
        if not buy and not sell:
            continue
        ordered, bought = (buy or (0, 0))[:2]
        offered, sold = sell or (0, 0)
        unfilled = max(0, ordered - bought)
        short_qty = below_qty = unordered = None
        if buy and len(buy) > 2:
            short = min(unfilled, max(0, buy[2]))
            short_qty, below_qty = _qty(good, short), _qty(good, unfilled - short)
        if buy and len(buy) > 3:
            unordered = _qty(good, buy[3])
        rows.append(
            {
                "group": group,
                "name": GROUP_NAMES[group],
                "buy": _qty(good, ordered),
                "bought": _qty(good, bought),
                "unfilled": _qty(good, unfilled),
                "short": short_qty,
                "below": below_qty,
                "unordered": unordered,
                "sell": _qty(good, offered),
                "sold": _qty(good, sold),
            }
        )
    return rows


def groups_total(good: str, record: MarketRecord | None) -> dict[str, float] | None:
    """買い手の別（market_groups）の合計と、市場の一覧の「買えなかった量」のつながり（W-374）。

    missing は、全部の別の買えなかった量 unfilled と注文に出さなかった量 unordered の合計。一覧の
    買えなかった量 unmet との差 apart は、一覧が数えない買い（国の倉庫の備蓄の買い足し・発電所の
    燃料の備え・指値が市場の値段に届かなかった海外の商人）の分。別が無い記録と、注文に出さなかった
    量を残す前の記録、足りない財に数えない財（good_note）は None。"""
    if record is None or not record.buyers or good_note(good) is not None:
        return None
    buys = list(record.buyers.values())
    if any(len(buy) < 4 for buy in buys):
        return None
    unfilled = sum(max(0, buy[0] - buy[1]) for buy in buys)
    unordered = sum(buy[3] for buy in buys)
    unmet = display.unmet(record)
    return {
        "unfilled": _qty(good, unfilled),
        "unordered": _qty(good, unordered),
        "missing": _qty(good, unfilled + unordered),
        "unmet": _qty(good, unmet),
        "apart": _qty(good, max(0, unfilled + unordered - unmet)),
    }


def _qty(good: str, milli: int) -> float:
    """1000 分の 1 単位の量を、見せる量に（丸めない。グラフと API 用）。"""
    return round(get_game().defs.shown_amount(good, from_milli(milli)), 3)


def trades(island: m.Island, state: IslandState, good: str, turn: int) -> list[dict]:
    """ターン turn の財 good の約定を、買い手と売り手の組ごとにまとめたもの（代金の多い順）。"""
    pairs: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for buyer, seller, qty, amount in Trade.objects.filter(
        island=island, turn=turn, good=good
    ).values_list("buyer", "seller", "quantity", "amount"):
        pair = pairs[(buyer, seller)]
        pair[0] += qty
        pair[1] += amount
    names = entity_names(island, state, {e for pair in pairs for e in pair})
    grain = get_game().config.get("food_reserve")["good"]
    rows = [
        {
            "buyer": buyer,
            "buyer_name": names[buyer],
            "seller": seller,
            "seller_name": names[seller],
            "quantity": _qty(good, qty),
            "amount": amount,
            "price": display.price(good, round(amount / from_milli(qty))) if qty else None,
            "note": trade_note(good, grain, buyer, seller),
        }
        for (buyer, seller), (qty, amount) in pairs.items()
    ]
    return sorted(rows, key=lambda r: (-r["amount"], r["buyer"], r["seller"]))


def trade_note(good: str, grain: str, buyer: str, seller: str) -> str:
    """約定の組の中身の説明。国の穀物の備蓄（economy/reserve.py）の財で政府（国の倉庫）が買い手か
    売り手の組は、備蓄の入れ替え・放出・買い足しの分を含む。買い手も売り手も政府の組は、同じ板で
    古い組を売って新しい組を買い直した備蓄の入れ替え（W-222）。"""
    if good != grain or ledger.GOV not in (buyer, seller):
        return ""
    if buyer == seller:
        return gettext(
            "備蓄の入れ替え（傷む前の古い穀物を売り、同じ市場で新しい穀物を買い直した分）"
        )
    if seller == ledger.GOV:
        return gettext("国の倉庫の売り（備蓄の入れ替え・放出と、契約で届いた分や命令の売りを含む）")
    return gettext("国の倉庫の買い（備蓄の買い足しと、命令や軍の買い入れを含む）")


# 約定の記録の主体の名前（施設・家計・銀行のほか）
ENTITY_NAMES = {
    "gov": gettext_lazy("政府"),
    "gov:trade": gettext_lazy("政府（国庫直轄の商社の分）"),  # 外貨だけ（FX-115）
    "works": gettext_lazy("公共事業"),
    "warehouse": gettext_lazy("国の倉庫"),
    "cb": gettext_lazy("中央銀行"),
    "merchant": gettext_lazy("海外の商人"),
}


def entity_names(island: m.Island, state: IslandState, entities: set[str]) -> dict[str, str]:
    """約定の記録の主体（fac:<番号>・hh:<層>・bank:<番号>・gov など）の表示名。"""
    game = get_game()
    numbers = {int(e.split(":")[1]) for e in entities if e.startswith(("fac:", "bank:"))}
    rows = {f.number: f for f in island.facilities.filter(number__in=numbers)}
    out = {}
    for e in entities:
        head, _, rest = e.partition(":")
        if head in ("fac", "bank") and rest.isdigit() and int(rest) in rows:
            f = facility_from_row(rows[int(rest)])
            out[e] = facility_name(game.defs, game.config, state, f)
        elif head == "hh":
            out[e] = gettext("家計（{layer}）").format(layer=LAYER_NAMES.get(rest, rest))
        else:
            out[e] = ENTITY_NAMES.get(e, e)
    return out


def short_facilities(
    island: m.Island, state: IslandState, good: str | None = None
) -> list[dict[str, Any]]:
    """原料が手に入らず（品切れ・割高・資金不足で買えず）止まった施設。good を決めればその財だけ。

    状態（status）は直近のターンの終わりのもの。
    """
    game = get_game()
    query = Q()
    for kind in SHORT_STATUSES:
        query |= Q(status=f"{kind}:{good}") if good else Q(status__startswith=f"{kind}:")
    out = []
    for row in island.facilities.filter(query).order_by("number"):
        f = facility_from_row(row)
        wanted = row.status.partition(":")[2]
        x, y = fac.position(f)  # 町の中の店は町のマス
        out.append(
            {
                "number": row.number,
                "name": facility_name(game.defs, game.config, state, f),
                "kind_name": display.facility_label(f),
                "x": x,
                "y": y,
                "good": wanted,
                "good_name": game.defs.name("goods", wanted, display.defs_lang(game.defs)),
                "status_text": display.status_text(f),
                "hint": display.run_on(
                    (display.recipe_hint(state, f), str(display.status_hint(f)))
                ),
                # 国営か民営か（国営は国の倉庫から自動で引き出せる分を使い切ったあと止まる。W-225）
                "owner": f.owner,
                "owner_name": display.message(f"owner_{f.owner}"),
            }
        )
    return out


# --- 施設 -----------------------------------------------------------------------------


def facility_rows(island: m.Island, currency: str) -> dict[str, Any]:
    """自国の施設（町を除く。民営と工事中を含む）の一覧: 状態・人手・直近のターンの損益・直近の
    数ターンの損益の合計・預金・借入。帳簿の turn は直近の決算のターン。
    並びは種別（定義の順）→生産方式（定義の順）→建てた順（番号）。"""
    game = get_game()
    defs, config = game.defs, game.config
    state = display.island_for_naming(island)
    housing = fac.housing_kind(config)
    last = FacilityBook.objects.filter(island=island).aggregate(turn=Max("turn"))["turn"]
    recent: dict[int, list[FacilityBook]] = defaultdict(list)
    if last is not None:
        for b in FacilityBook.objects.filter(
            island=island, turn__gt=last - display.BOOK_TURNS
        ).order_by("-turn"):
            recent[b.facility].append(b)
    keyed: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    total = 0
    shops: list[dict[str, Any]] = []
    facts = slowdown.Facts(island, state)  # 生産調整中のわけ（W-250）に使う数
    kind_order = {kind: i for i, kind in enumerate(defs.facilities)}  # 種別の並びは定義の順
    for row in island.facilities.exclude(kind=housing).order_by("number"):
        f = facility_from_row(row)
        fdef = defs.facilities.get(f.kind, {})
        books_of = recent.get(f.id, [])
        latest = books_of[0] if books_of and books_of[0].turn == last else None
        item: dict[str, Any] = {
            "number": f.id,
            "name": facility_name(defs, config, state, f) if fdef else f.kind,
            "kind_name": display.kind_label(defs, f.kind, f.recipe),
            "owner_name": display.message(f"owner_{f.owner}"),
            "accounting_name": display.message(f"accounting_{f.accounting}"),
            # 町の中の店は町のマス（施設のページと同じ。中の座標の (-23, -23) のような負の値は
            # 出さない。2026-12-06 ChatGPT の試し遊び No.17）
            "x": fac.position(f)[0],
            "y": fac.position(f)[1],
            "on_map": fac.located(f),
            "in_town": bool(f.ext.get(fac.SITE)),
            "size": fac.size_of(f),  # 規模（段6 A3）
            "expands": fac.expansion_of(f),  # 建て増しの工事なら、建て増す施設の番号
            "built": f.built,
            "status_text": display.status_text(f),
            "hint": display.run_on((display.recipe_hint(state, f), str(display.status_hint(f)))),
            "workers": f.workers,
            "workers_needed": display.crew_needed(defs, f) if fdef else 0,
            "operating_rate": round(f.operating_rate * 100 / fac.FULL) if f.built else None,
            "has_books": bool(books_of),
        }
        if f.built and not item["workers_needed"]:
            item["operating_rate"] = None  # 運送会社・海運会社: 運ぶ荷に合わせて雇い、全力がない
        label = display.size_label(f)
        if label:  # ふつうの大きさでない施設に、大きさの短い文（UI-125）
            item["size_label"] = label
        if (share := display.size_share(f)) is not None:
            item["share"] = share
        if not f.built and item["status_text"] != display.message("status_construction"):
            item["construction_note"] = item["status_text"]  # 「建設中」だけでなく、わけもある
        why = slowdown.explain(facts, f) if fdef else None
        if why is not None:  # 生産調整中・生産停止中のわけと、わけに合わせた打てる手（W-250）
            item["slowdown"] = why
            item["hint"] = why["hint"] or item["hint"]
        item.update(display.engineers_info(f, fdef) if fdef else {})
        if fdef and fac.grade_steps(defs, f.kind):  # 農場の段階（W-190）。工事なら上げる先の段階
            item["grade_name"] = display.message(fac.grade_name(defs, f.kind, fac.grade_of(f)))
            if fac.GRADE_TO in f.ext:
                item["grading"] = display.message(
                    fac.grade_name(defs, f.kind, int(f.ext[fac.GRADE_TO]))
                )
        if fdef and f.built:  # 設備の割合（回6。%）
            worn = display.equipment_info(game.defs, game.config, f)
            if worn:
                item["equipment"] = round(worn["equipment"] * 100)
        water = hydro.month(f) if f.built else None  # 水力発電所の今月の水（UI-127）
        if water is not None:
            item["water"] = water
        if f.built and fac.FIELDS in f.economy:  # 畑を作り替えている途中の内訳
            item["transition"] = display.crop_transition(f)["text"]
        if services.is_services(config, f):  # 店の場所ごとの人数（回4）
            shops = shop_rows(island, state, f)
        number = f.economy.get(companies.FIRM)
        if number is not None and companies.record(state, int(number)) is not None:
            item["firm"] = int(number)
            item["firm_name"] = companies.display_name(state, defs, int(number))
        if latest is not None:
            profit = latest.items.get(books.PROFIT, 0)
            if not (fdef and is_public_service(defs, f)):  # 合計は国の統計のもうけと同じ数え方
                total += profit
            item["profit"] = display.money_text(profit, currency)
            item["loss"] = profit < 0
            if entity_of(config, f) != ledger.GOV:  # 国庫直轄の施設は自分の預金を持たない
                item["deposit"] = display.money_text(latest.deposit, currency)
            if latest.debt:
                item["debt"] = display.money_text(latest.debt, currency)
        if books_of:
            profits = sum(b.items.get(books.PROFIT, 0) for b in books_of)
            item["profit_total"] = display.money_text(profits, currency)
        # 並びは種別→生産方式→建てた順（台帳 P2、倭国さん #34 の 7）
        recipes = defs.facilities.get(f.kind, {}).get("recipes", {})
        effective = f.recipe or ("default" if "default" in recipes else None)
        recipe_order = list(recipes).index(effective) if effective in recipes else len(recipes)
        key = (kind_order.get(f.kind, len(kind_order)), recipe_order, f.id)
        keyed.append((key, item))
    rows = [item for _, item in sorted(keyed, key=lambda kv: kv[0])]
    return {
        "turn": last,
        "book_turns": display.BOOK_TURNS,
        "rows": rows,
        "profit": display.money_text(total, currency),
        "shops": shops,
        "firms": firm_rows(island, state, currency),
    }


def firm_rows(
    island: m.Island, state: IslandState, currency: str, mine: bool = True
) -> list[dict[str, Any]]:
    """企業（回7）: 名前・民営か国営か・動いている施設の数と種類・働く人。自国（mine）なら、民営の
    企業の預金と直近のターンの連結の利益・法人税・配当、繰り越した赤字も。企業ごとの国有化・民営化の
    命令に使う番号（firm）と命令の種類（order）も持つ。他国にはお金の数字と命令を見せない。"""
    defs = get_game().defs
    if mine:
        load_money({island.id: state}, Account.objects.filter(island=island))
    rows = []
    for key, rec in sorted(state.economy.firms.items(), key=lambda kv: int(kv[0])):
        number = int(key)
        members = [f for f in companies.members(state, number) if f.built]
        kinds: dict[str, int] = {}
        for f in members:
            kinds[f.kind] = kinds.get(f.kind, 0) + 1
        private = rec[companies.OWNER] == OWNER_PRIVATE
        row: dict[str, Any] = {
            "firm": number,
            "name": companies.display_name(state, defs, number),
            "owner_name": display.message(f"owner_{rec[companies.OWNER]}"),
            "count": len(members),
            "kinds": gettext("・").join(
                f"{defs.name('facilities', k, display.defs_lang(defs))}{f' {n}' if n > 1 else ''}"
                for k, n in sorted(kinds.items())
            ),
            "workers": sum(f.workers for f in members),
            "founded": rec.get(companies.FOUNDED),
        }
        if not mine:
            rows.append(row)
            continue
        row["order"] = "nationalize_firm" if private else "privatize_firm"
        if private:
            row["cash"] = display.money_text(
                ledger.money(state, companies.entity(number)), currency
            )
            for item in ("profit", "tax", "dividend"):
                if item in rec:
                    row[item] = display.money_text(rec[item], currency)
            losses = sum(a for _, a in rec.get(companies.LOSSES, []))
            if losses:
                row["losses"] = display.money_text(losses, currency)
        rows.append(row)
    return rows


# 産業の分類（定義の industry）を持たない施設の、産業ごとの働く人の円グラフでの分け方
SECTOR_NAMES = {
    "government_office": gettext_lazy("公務"),
    "police": gettext_lazy("公務"),
    "school": gettext_lazy("教育"),
    "university": gettext_lazy("教育"),
    "hospital": gettext_lazy("医療"),
    "bank": gettext_lazy("金融"),
    "transport": gettext_lazy("運輸"),
    "port": gettext_lazy("運輸"),
    "shipping": gettext_lazy("運輸"),
    "trading": gettext_lazy("商社"),
    "services": gettext_lazy("商業・サービス業"),
    "shop": gettext_lazy("商業・サービス業"),
    "department_store": gettext_lazy("商業・サービス業"),
    "service_office": gettext_lazy("商業・サービス業"),
}


def industry_workers(island: m.Island) -> list[dict[str, Any]]:
    """産業ごとの、いま施設で働いている人（技術者を含む。町と工事中の施設を除く）。
    施設の画面の円グラフに使う（誰にでも。国全体の数だけ）。多い順。"""
    game = get_game()
    defs, config = game.defs, game.config
    housing = fac.housing_kind(config)
    totals: dict[str, int] = defaultdict(int)
    names: dict[str, str] = {}
    for row in island.facilities.exclude(kind=housing).filter(built=True):
        f = facility_from_row(row)
        fdef = defs.facilities.get(f.kind, {})
        workers = f.workers  # 技術者を含む
        if workers <= 0:
            continue
        industry = fdef.get("industry")
        if industry:
            key, name = industry, defs.name("industries", industry, display.defs_lang(defs))
        else:
            name = SECTOR_NAMES.get(f.kind) or defs.name(
                "facilities", f.kind, display.defs_lang(defs)
            )
            key = f"sector:{name}"
        totals[key] += workers
        names[key] = name
    rows = [{"key": k, "label": names[k], "value": v} for k, v in totals.items()]
    return sorted(rows, key=lambda r: -r["value"])


def town_rows(island: m.Island) -> list[dict[str, Any]]:
    """町（住宅地）ごとの働く人。

    住民・働ける人・仕事のある人・自給の農業で食べている人・失業している人と失業率
    （統計と同じ数え方。村で自給の農業をしている人は失業に数えない）、商業・サービス業の
    店で働く人（住んでいる町ごと）、買いに行く店の場所（中心）と、そこが中心なら店が
    割り振った人数と雇えた人数（人の多い順。誰にでも）。Codex の試し遊び（ターン 250〜300）
    で、町ごとの失業と通勤がマスを1つずつ読まないと分からなかった。"""
    game = get_game()
    defs, config = game.defs, game.config
    state = display.island_for_naming(island)
    for row in island.tiles.all():
        state.tiles[row.y * state.size + row.x] = Tile(
            row.x,
            row.y,
            terrain=row.terrain,
            population=row.population,
            zone=row.zone,
            infra=row.infra,
            pollution=row.pollution,
            ext=row.ext or {},
        )
    housing = fac.housing_kind(config)
    levels = {
        (f.x, f.y): f.ext.get("level") for f in state.facilities if f.kind == housing and f.built
    }
    staff = services.staff_by_tile(state, config)
    centers = services.centers(state, config)
    shop = services.facility_of(state, config)
    quotas = shop.economy.get(services.QUOTAS, {}) if shop is not None else {}
    out = []
    for tile in state.tiles:
        if tile is None or tile.population <= 0:
            continue
        pos = (tile.x, tile.y)
        labor = fac.labor_force(defs, state, tile)
        jobless = tile_jobless(defs, state, tile)
        center = centers.get(pos, pos)
        quota = quotas.get(f"{center[0]},{center[1]}")
        level = levels.get(pos)
        out.append(
            {
                "x": tile.x,
                "y": tile.y,
                "place": place_of(state, tile.x, tile.y, config),
                "level": defs.name("settlements", level, display.defs_lang(defs)) if level else "",
                "population": tile.population,
                "labor": labor,
                "employed": min(labor, tile.ext.get("employed", 0)),
                "subsistence": subsistence_persons(defs, state, tile),
                "jobless": jobless,
                "unemployment": jobless / labor if labor else 0.0,
                "unemployment_text": f"{jobless * 100 / labor:.1f}%" if labor else "",
                "services_staff": staff.get(pos, 0),
                "center": {"x": center[0], "y": center[1]},
                "center_place": place_of(state, center[0], center[1], config),
                "shop_planned": quota[0] if quota and center == pos else None,
                "shop_hired": quota[1] if quota and center == pos else None,
            }
        )
    return sorted(out, key=lambda r: (-r["population"], r["y"], r["x"]))


def shop_rows(island: m.Island, state: IslandState, f: Any) -> list[dict[str, Any]]:
    """商業・サービス業の店の場所（集落）ごとの、割り振った人数と雇えた人数（人の多い順）。"""
    game = get_game()
    defs, config = game.defs, game.config
    housing = fac.housing_kind(config)
    levels = {
        (r.x, r.y): (r.ext or {}).get("level")
        for r in island.facilities.filter(kind=housing).only("x", "y", "ext")
    }
    out = []
    for key, (planned, hired) in f.economy.get(services.QUOTAS, {}).items():
        x, y = (int(v) for v in key.split(","))
        level = levels.get((x, y))
        out.append(
            {
                "x": x,
                "y": y,
                "place": place_of(state, x, y, config),
                "level": defs.name("settlements", level, display.defs_lang(defs)) if level else "",
                "planned": planned,
                "hired": hired,
            }
        )
    return sorted(out, key=lambda r: (-r["planned"], r["y"], r["x"]))


def facility_book(
    island: m.Island, number: int, start: int, end: int, currency: str = ""
) -> dict[str, Any] | None:
    """施設の帳簿の推移（ターンごとの収支の項目と預金・借入・在庫の値打ち）。帳簿も施設もなければ
    None。取り壊した施設も、帳簿が残っていれば返す。"""
    game = get_game()
    row = island.facilities.filter(number=number).first()
    records = list(
        FacilityBook.objects.filter(
            island=island, facility=number, turn__gte=start, turn__lte=end
        ).order_by("turn")
    )
    if row is None and not records:
        return None
    name = gettext("施設（{number} 番）").format(number=number)
    kind_name = ""
    why = None
    if row is not None:
        f = facility_from_row(row)
        if f.kind in game.defs.facilities:
            state = display.island_for_naming(island)
            name = facility_name(game.defs, game.config, state, f)
            why = slowdown.explain(slowdown.Facts(island, state), f)
        kind_name = display.kind_label(game.defs, f.kind, f.recipe)
    used = [key for key, _, _ in display.BOOK_ITEMS if any(r.items.get(key) for r in records)]
    return {
        "island": island.id,
        "number": number,
        "name": name,
        "kind_name": kind_name,
        "currency": currency,
        "from": start,
        "to": end,
        "turns": [r.turn for r in records],
        "items": {key: [r.items.get(key, 0) for r in records] for key in used},
        "labels": {key: label for key, label, _ in display.BOOK_ITEMS if key in used},
        # 収入なら 1、支出なら -1（表の符号。帳簿の額は支出も正の数）
        "signs": {key: sign for key, _, sign in display.BOOK_ITEMS if key in used},
        "deposit": [r.deposit for r in records],
        "debt": [r.debt for r in records],
        "inventory": [r.inventory for r in records],
        # 今の生産調整中・生産停止中のわけと打てる手（W-250。状態が売れ行きの調整でなければ None）
        "slowdown": why,
    }


# --- 財政 -----------------------------------------------------------------------------


def yield_data(island: m.Island) -> dict[str, Any]:
    """保存された国債の区分ごとの利回りと、上限に張り付いた区分（誰にでも）。"""
    maximum = to_basis(get_game().config.get("bonds.max_yield"))
    values = (island.economy or {}).get("finance", {}).get("yields", [])
    rows = [
        {
            "bucket": bucket,
            "name": bucket_name(bucket),
            "rate": display.rate_text(value),
            "yield_capped": value == maximum,
        }
        for bucket, value in enumerate(values)
    ]
    capped = [r["bucket"] for r in rows if r["yield_capped"]]
    return {"yields": rows, "yield_capped": bool(capped), "yield_capped_buckets": capped}


def fiscal_view(
    island: m.Island, stats: dict[str, float], currency: str, mine: bool = False
) -> dict[str, Any]:
    """直近のターンの国庫の収入と支出（仕訳の種類ごと）、借入と返済、予算の項目ごとの予算と
    使った額、税率、国庫と国債の残高。予算の目安（budget_guide）は持ち主だけ。"""
    config = get_game().config

    def flows(side: str) -> list[dict[str, Any]]:
        rows = [
            (name.removeprefix(f"fiscal.{side}."), value)
            for name, value in stats.items()
            if name.startswith(f"fiscal.{side}.")
        ]
        rows.sort(key=lambda r: -r[1])
        return [
            {"kind": kind, "name": flow_name(side, kind), "amount": value} for kind, value in rows
        ]

    def money(value: float) -> str:
        return display.money_text(round(value), currency)

    revenue = [r for r in flows("in") if r["kind"] not in FINANCING["in"]]
    spending = [r for r in flows("out") if r["kind"] not in FINANCING["out"]]
    financing = [{**r, "sign": 1} for r in flows("in") if r["kind"] in FINANCING["in"]] + [
        {**r, "sign": -1} for r in flows("out") if r["kind"] in FINANCING["out"]
    ]
    total_in = sum(r["amount"] for r in revenue)
    total_out = sum(r["amount"] for r in spending)
    policy = island.policy or {}
    budget = policy.get("budget", {})
    items = funds.budget_items(config)
    guides = budget_guide.guide(island) if mine else {}
    budget_rows = [
        {
            "item": item,
            "name": budget_name(item),
            "annual": money(budget.get(item, 0)),
            "per_turn": money(budget.get(item, 0) // TURNS_PER_YEAR),
            "spent": money(stats.get(f"spent.{item}", 0)),
            **(budget_guide.texts(guides[item], currency) if mine else {}),
        }
        for item in items
    ]
    other_spent = [
        {
            "item": name.removeprefix("spent."),
            "name": budget_name(name.removeprefix("spent.")),
            "spent": money(value),
        }
        for name, value in sorted(stats.items())
        if name.startswith("spent.") and name.removeprefix("spent.") not in items
    ]
    return {
        **yield_data(island),
        "revenue": [{**r, "text": money(r["amount"])} for r in revenue],
        "spending": [{**r, "text": money(r["amount"])} for r in spending],
        "financing": [{**r, "text": money(r["sign"] * r["amount"])} for r in financing],
        "total_in": money(total_in),
        "total_out": money(total_out),
        "balance": money(total_in - total_out),
        "deficit": total_in < total_out,
        "budget": budget_rows,
        "other_spent": other_spent,
        # 補助金の予算が 0 か足りず、出している補助が払われていない注意（持ち主だけ。UI-115）
        **(subsidy_budget.view(island, stats) if mine else {}),
        "taxes": stat_rows_policy(
            policy,
            currency,
            display.dismissal_view(island),
            allowance=family.enabled(config),
        ),
        "position": stat_rows(
            stats,
            ["treasury", "debt", "bonds.central_bank", "net_public_debt", "debt_ratio"],
            currency,
        ),
        # 公共事業の人手（W-270）: 直営の作業員・土木業者が届けた工事・業者の単価
        "works": stat_rows(
            stats,
            [
                "works.workers",
                "works.direct",
                "works.contracted",
                "contractor.price",
                "contractor.machines",
                "contractor.machines_working",
            ],
            currency,
        ),
    }


def stat_rows_policy(
    policy: dict[str, Any],
    currency: str,
    dismissal: dict[str, Any] | None = None,
    allowance: bool = False,
) -> list[dict[str, str]]:
    """税率・最低賃金・失業手当（と、allowance が真なら子育ての手当、dismissal を渡せば解雇の
    決まり）の表の行。"""
    rows = []
    for key in ("income_tax", "corporate_tax", "consumption_tax"):
        rows.append(
            {"label": display.message(f"policy_{key}"), "text": f"{policy.get(key, 0) / 100:g}%"}
        )
    wage = policy.get("minimum_wage", 0)
    rows.append(
        {
            "label": display.message("policy_minimum_wage"),
            "text": display.money_text(wage, currency) if wage else gettext("決めていない"),
        }
    )
    benefit = policy.get("unemployment_benefit", 0) / 100
    rows.append(
        {
            "label": display.message("policy_unemployment_benefit"),
            "text": gettext("平均賃金の {benefit}%").format(benefit=f"{benefit:g}")
            if benefit
            else gettext("なし"),
        }
    )
    if allowance:  # 子育ての手当（PO-77）
        rate = policy.get("child_allowance", 0) / 100
        rows.append(
            {
                "label": display.message("policy_child_allowance"),
                "text": gettext("子ども 1 人に平均賃金の {rate}%").format(rate=f"{rate:g}")
                if rate
                else gettext("なし"),
            }
        )
    if dismissal:  # 解雇の決まり（LB-43。display.dismissal_view）
        level = dismissal["dismissal"] or dismissal["dismissal_default"]
        terms = dismissal["dismissal_terms"].get(level, {})
        default = "" if dismissal["dismissal"] else gettext("・経済体制の既定")
        rows.append(
            {
                "label": display.message("policy_dismissal"),
                "text": gettext(
                    "{choice}{default}（1か月に減らせる人は {rate}% と自然に辞める分まで、"
                    "解雇手当は賃金の {months} か月分）"
                ).format(
                    choice=dismissal["dismissal_choices"].get(level, level),
                    default=default,
                    rate=f"{terms.get('rate', 0):g}",
                    months=f"{terms.get('months', 0):g}",
                ),
            }
        )
    return rows


def bond_rows(island: m.Island, currency: str, mine: bool) -> list[dict[str, Any]]:
    """国債の銘柄の一覧（満期の近い順）: 期間・発行と満期のターン・利率・発行額・残高・中央銀行の
    持ち分。持ち主には、銀行ごとの持ち分も。"""
    defs = get_game().defs
    state = display.island_for_naming(island)
    load_money({island.id: state}, Account.objects.filter(island=island))
    state.bonds = [bond_from_row(b) for b in island.bonds.order_by("number")]
    terms = {spec["turns"]: name for name, spec in defs.bond_terms().items()}
    banks = {  # 銀行の名前と位置（同じ名前の国営銀行が2つあっても見分けられるように）
        f"bank:{f.number}": (
            facility_name(defs, get_game().config, state, facility_from_row(f)),
            f"({f.x}, {f.y})",
        )
        for f in island.facilities.filter(kind=get_game().config.get("banking.facility"))
    }
    rows = []
    for b in sorted(state.bonds, key=lambda b: (b.maturity, b.id)):
        held = debt.holders(state, b)
        row = {
            "number": b.id,
            "term": defs.name("finance", terms[b.term], display.defs_lang(defs))
            if b.term in terms
            else gettext("{term} ターン").format(term=b.term),
            "issued": b.issued,
            "maturity": b.maturity,
            "rate": display.rate_text(b.rate),
            "face": display.money_text(b.face, currency),
            "outstanding": display.money_text(debt.outstanding(state, b), currency),
            "central_bank": display.money_text(held.get("cb", 0), currency),
            # 外国の持ち分（フェーズ3-3。非居住者の持ち手 nr:<島>:<主体> の合計）
            "foreign": display.money_text(
                sum(v for h, v in held.items() if abroad.parse_holder(h) is not None), currency
            ),
        }
        if mine:
            row["holders"] = [
                {
                    "name": _holder_name(h, banks),
                    "where": banks.get(h, ("", ""))[1],
                    "amount": display.money_text(v, currency),
                }
                for h, v in held.items()
                if v
            ]
        rows.append(row)
    return rows


def _holder_name(holder: str, banks: dict[str, tuple[str, str]]) -> str:
    """国債の持ち手の表示名（自国の銀行・中央銀行と、外国の政府・中央銀行・銀行）。"""
    foreign = abroad.parse_holder(holder)
    if foreign is not None:
        island_id, entity = foreign
        who = ENTITY_NAMES.get(entity) or (
            gettext("銀行") if entity.startswith("bank:") else entity
        )
        return gettext("{island}の{who}").format(island=display.island_name(island_id), who=who)
    return banks.get(holder, (ENTITY_NAMES.get(holder, holder), ""))[0]


# --- 金融 -----------------------------------------------------------------------------

# 金融の画面と API に出す統計（だれにでも出す国全体の統計）
FINANCE_STATS = [
    "policy_rate",
    "interbank_rate",
    "deposit_rate",
    "money.deposits",
    "money.central_bank",
    "cb_lending",
    "bonds.central_bank",
    "bonds.cb_bought",
    "bonds.cb_sold",
    "bonds.underwritten",
    "loans",
    "loans.arrears",
    "loans.write_off",
    "banks",
]


def finance_stats(stats: dict[str, float]) -> list[str]:
    """金融の統計の名前（国債の利回りの区分と使い道ごとの融資を含む。stats にあるものだけ）。"""
    names = FINANCE_STATS[:3]
    names += sorted(n for n in stats if n.startswith("yield."))
    names += FINANCE_STATS[3:]
    names += sorted(n for n in stats if n.startswith("loans.") and n not in FINANCE_STATS)
    return [n for n in names if n in stats]


def central_bank_view(island: m.Island) -> dict[str, Any]:
    """中央銀行の今の方針（政策金利・独立・国債の売買の額）。"""
    p = display.finance_policy_view(island)
    return {
        "policy_rate": p["policy_rate"],
        "independent": p["cb_independent"],
        "bond_trade": p["cb_bond_trade"],
        "bond_trade_text": p["cb_bond_trade_text"],
        "unlock_turn": p["cb_unlock_turn"],
        "lock_turns": p["cb_lock_turns"],
    }


def bank_rows(island: m.Island, currency: str) -> list[dict[str, Any]]:
    """島の銀行（破綻したものを含む）ごとの帳簿（直近の統計）と、出せる命令（緊急の貸し出し・
    破綻処理）。持ち主にだけ出す。"""
    game = get_game()
    state = display.island_for_naming(island)
    out = []
    for row in island.facilities.filter(kind=game.config.get("banking.facility")).order_by(
        "number"
    ):
        f = facility_from_row(row)
        view = display.bank_view(row, f, state, currency)
        item: dict[str, Any] = {
            "number": f.id,
            "name": facility_name(game.defs, game.config, state, f),
            "owner_name": display.message(f"owner_{f.owner}"),
            "x": f.x,
            "y": f.y,
            "built": f.built,
            **view,
        }
        if f.built and display.order_ok(
            state, f, "emergency_loan", {"x": f.x, "y": f.y, "amount": 0}
        ):
            item["emergency_loan"] = True
        resolve = {"x": f.x, "y": f.y, "method": RESOLUTION_METHODS[0]}
        if display.order_ok(state, f, "resolve_bank", resolve):
            item["resolve_methods"] = {
                method: display.message(f"resolution_{method}") for method in RESOLUTION_METHODS
            }
        out.append(item)
    return out


def finance_data(island: m.Island, mine: bool, currency: str) -> dict[str, Any]:
    """金融の API の中身。だれにでも国全体の統計と中央銀行の方針を、持ち主には銀行ごとの帳簿と
    金融の政策も返す。"""
    turn, stats = display.latest_stats(island)
    names = finance_stats(stats)
    data: dict[str, Any] = {
        **yield_data(island),
        "island": island.id,
        "mine": mine,
        "turn": turn,
        "currency": currency,
        "stats": {n: stats[n] for n in names},
        "labels": {n: stat_label(n)[0] for n in names},
        "units": {n: unit_of(stat_label(n)[1]) for n in names},
        "central_bank": central_bank_view(island),
    }
    if mine:
        data["banks"] = bank_rows(island, currency)
        data["policy"] = display.finance_policy_view(island)
    return data

"""お金の経済（フェーズ2）の共通の部品。

段（hakoniwa_core/modules/ の market・labor・accounts など）はここを通して、施設や家計が
お金を払えるかを調べ、払い、帳簿と統計に残します。お金そのものは hakoniwa_core/ledger.py
だけが動かします。

主体（お金を持つもの）と、施設のお金を誰が払うか:

| 施設 | 払う主体 |
|---|---|
| 独立採算の施設（運送業を含む） | 施設 ``fac:<番号>`` |
| 銀行 | 銀行 ``bank:<番号>`` |
| 国庫直轄の施設 | 政府（支出の項目 state_facilities） |
| 国庫直轄の土木業者 | 政府（支出の項目 construction） |
| 公務員の施設（中央省庁など） | 政府（支出の項目 civil_servants） |
| 工事中の施設（国の工事） | 政府（支出の項目 construction） |
| 工事中の民営工場（民間の参入。フェーズ2-2） | 施設 ``fac:<番号>``（出資と建設資金の融資） |
"""

from __future__ import annotations

from dataclasses import dataclass

from hakoniwa_core import facilities as fac
from hakoniwa_core import ledger
from hakoniwa_core.config import GameConfig
from hakoniwa_core.defs import Defs
from hakoniwa_core.state import (
    ACCOUNTING_SELF,
    ACCOUNTING_TREASURY,
    OWNER_PRIVATE,
    Facility,
    IslandState,
)

# 政府の支出の項目（game.yaml の fiscal.payment_order に並べる）
CONSTRUCTION = "construction"
CIVIL_SERVANTS = "civil_servants"
STATE_FACILITIES = "state_facilities"
UNEMPLOYMENT = "unemployment"
BONDS = "bonds"
WAREHOUSE = "warehouse"
SUBSIDIES = "subsidies"
EDUCATION = "education"  # 教育費（学校と大学。フェーズ2-3）
SECURITY = "security"  # 治安費（警察。フェーズ3-4）
HEALTH = "health"  # 医療費（病院。PO-76。economy/health.py）
CHILD_ALLOWANCE = "child_allowance"  # 子育ての手当（PO-77。economy/family.py）

# 統計: 補助金の予算から払うはずだった補助金（生産・救済・設備投資と、独立採算の商社への輸出補助。
# 国庫直轄の商社の輸出補助は予算を使わないので数えない）と、予算か国庫が足りずに払えなかった額
# （1ターン。UI-115。輸出補助だけの額は前からの trade.export_subsidies・trade.subsidy_unpaid にも）
SUBSIDY_WANTED = "subsidy.wanted"
SUBSIDY_UNPAID = "subsidy.unpaid"
# 統計: 払えなかった補助金のうち、国庫ではなく補助金の予算の 1 ターンの上限（年の予算の月割り）で
# 止まった額（1ターン。UI-115。比例で減らした端数で使った額が上限に届かないことがあり、払うと市中
# 銀行の準備が動くこともあるので、払う前に funds.limit_of で見分ける）
SUBSIDY_CAPPED = "subsidy.capped"

GENERAL = "general"  # 一般の労働者の層（仕事のある家計と、村で自給の農業をしている家計）
OWNERS = "owners"  # 資産を持つ層
ENGINEERS = "engineers"  # 技術者の層（フェーズ2-3）
JOBLESS = "jobless"  # 失業している一般の労働者の家計（バランス調整の回3。Codex E03）


@dataclass(frozen=True)
class Payer:
    """お金を払う側。政府が払うときは支出の項目 item も持つ。"""

    entity: str
    item: str | None = None


def household(layer: str) -> str:
    """家計の層の主体の名前。"""
    return f"hh:{layer}"


def facility_entity(number: int) -> str:
    return f"fac:{number}"


def count_subsidy(island: IslandState, wanted: int, paid: int, capped: bool = False) -> None:
    """補助金の予算から払うはずだった額と払えた額を、このターンの統計に足す（UI-115。払えなかった
    額を画面で知らせるため。払い方は変えない）。capped は、払えなかったのが補助金の予算の 1 ターンの
    上限で止まったためか（払う側が払う前に funds.limit_of で見る）。"""
    if wanted <= 0:
        return
    stats = island.stats
    short = max(0, wanted - paid)
    stats[SUBSIDY_WANTED] = stats.get(SUBSIDY_WANTED, 0) + wanted
    stats[SUBSIDY_UNPAID] = stats.get(SUBSIDY_UNPAID, 0) + short
    if capped and short:
        stats[SUBSIDY_CAPPED] = stats.get(SUBSIDY_CAPPED, 0) + short


def is_bank(config: GameConfig, f: Facility) -> bool:
    return f.kind == config.get("banking.facility")


def is_transport(config: GameConfig, f: Facility) -> bool:
    return f.kind == config.get("freight.facility")


def is_contractor(config: GameConfig, f: Facility) -> bool:
    """土木業者（W-270。公共事業を請け負う。modules/infrastructure/contracts.py）。"""
    return f.kind == config.get("contractor.facility")


def is_public_service(defs: Defs, f: Facility) -> bool:
    """公務員の施設（賃金を国庫が払い、物を作らない）。"""
    return bool(defs.facilities[f.kind].get("public_service"))


def default_accounting(defs: Defs, island: IslandState, kind: str, owner: str) -> str:
    """建てるときの会計の形。公務員の施設はいつも国庫直轄、民営は独立採算、国営は経済体制の既定
    （regimes.yaml の state_accounting）。"""
    if defs.facilities[kind].get("public_service") or defs.facilities[kind].get("monument"):
        return ACCOUNTING_TREASURY  # 記念碑は売り上げがないので、いつも国庫の直轄
    if owner == OWNER_PRIVATE:
        return ACCOUNTING_SELF
    regime = defs.regimes.get(island.regime.get("economy", ""), {})
    return regime.get("state_accounting", ACCOUNTING_TREASURY)


def is_self_supporting(f: Facility) -> bool:
    return f.built and f.accounting == ACCOUNTING_SELF


SEIZED = "foreclosed"  # f.economy: 倒産して銀行が差し押さえ、売りに出している印（差し押さえの記録）


def is_seized(f: Facility) -> bool:
    """倒産して銀行が差し押さえ、売りに出している施設か（管財人のもと。動かしているかは問わない）。"""
    return SEIZED in f.economy


def in_receivership(f: Facility) -> bool:
    """管財人（差し押さえた銀行）が動かしている施設か（FM-59。2026-11-10）。閉鎖の途中で倒産した
    施設は動かさない（run が偽）。"""
    seized = f.economy.get(SEIZED)
    return isinstance(seized, dict) and bool(seized.get("run"))


def is_stopped(f: Facility) -> bool:
    """閉鎖の途中か、差し押さえて管財人が動かしていない施設で、人を雇わず物を作らない施設か（フェーズ
    2-2）。管財人が動かしている施設（FM-59）は止まった施設に入れない。"""
    return "closing" in f.economy or (SEIZED in f.economy and not in_receivership(f))


def is_shut(f: Facility) -> bool:
    """作る力の数えから外す施設か: 止まった施設（is_stopped）と、国が休止にしている国営の施設
    （FM-102）。災害や暴動の一時の休みは入れない。"""
    return is_stopped(f) or fac.is_paused(f)


def is_on_sale(f: Facility) -> bool:
    """居抜きで売りに出している施設か（差し押さえ中か閉鎖の途中。FM-60）。"""
    return SEIZED in f.economy or "closing" in f.economy


def is_private_site(f: Facility) -> bool:
    """民間が自分のお金で建てている工事（民営工場の参入。フェーズ2-2）。"""
    return not f.built and bool(f.ext.get("private_entry"))


def entity_of(config: GameConfig, f: Facility) -> str:
    """施設のお金を持つ主体（独立採算なら施設、銀行なら銀行、ほかは政府）。"""
    if is_bank(config, f) and f.built:
        return ledger.bank_entity(f.id)
    if is_self_supporting(f) or is_private_site(f):
        return facility_entity(f.id)
    return ledger.GOV


def payer_of(defs: Defs, config: GameConfig, f: Facility) -> Payer:
    """施設の賃金・仕入れ・電気代を払う側。"""
    if is_private_site(f):
        return Payer(facility_entity(f.id))
    if not f.built:
        return Payer(ledger.GOV, CONSTRUCTION)
    if is_bank(config, f):
        return Payer(ledger.bank_entity(f.id))
    if is_self_supporting(f):
        return Payer(facility_entity(f.id))
    if is_public_service(defs, f):  # 学校と大学は教育費（定義の budget）
        return Payer(ledger.GOV, defs.facilities[f.kind].get("budget", CIVIL_SERVANTS))
    if is_contractor(config, f):  # 国庫直轄の土木業者は公共事業費から直に払う（IN-35）
        return Payer(ledger.GOV, CONSTRUCTION)
    return Payer(ledger.GOV, STATE_FACILITIES)


def owner_entity(f: Facility) -> str:
    """施設の持ち主（出資と配当の相手）。民営の企業の施設は企業（回7）、ほかの民営は資産を持つ層、
    国営は政府。"""
    if f.owner != OWNER_PRIVATE:
        return ledger.GOV
    number = f.economy.get("firm")
    if number is not None:
        return f"firm:{number}"
    return household(OWNERS)


def layers(config: GameConfig) -> dict[str, dict]:
    """家計の層の設定（game.yaml の household.layers）。"""
    return config.get("household.layers")


def active_layers(island: IslandState) -> list[str]:
    """この島にいる家計の層（人数の記録がある層）。名前の順。"""
    return sorted(island.economy.households)

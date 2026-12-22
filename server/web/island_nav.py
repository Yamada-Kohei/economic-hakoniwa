"""島の画面の入口（UI-71）: 7 つの入口と、その中の小さなタブ。

入口はホーム・地図・施設・「資源・市場」・貿易・経済・国。各ページはテンプレートの page の値で、
どの入口のどのタブかを決める。入口を押すと、その入口の最初のタブのページを開く。
"""

from __future__ import annotations

from typing import Any

from django.urls import reverse
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy

# (入口の名前, [(page, URL の名前, タブの名前), ...])。タブの名前が None のものは計画の画面で、
# 体制で名前が変わる（politics.page_label）。日誌と OWNER_ONLY のタブは持ち主だけ
GROUPS: list[tuple[str | Promise, list[tuple[str, str, str | Promise | None]]]] = [
    (gettext_lazy("ホーム"), [("home", "home", gettext_lazy("ホーム"))]),
    (gettext_lazy("地図"), [("island", "island", gettext_lazy("地図"))]),
    (
        gettext_lazy("施設"),
        [
            ("facilities", "island_facilities", gettext_lazy("施設の一覧")),
            ("chain", "island_chain", gettext_lazy("産業の鎖")),
        ],
    ),
    (gettext_lazy("資源・市場"), [("market", "island_market", gettext_lazy("市場"))]),
    (
        gettext_lazy("貿易"),
        [
            ("trade", "island_trade", gettext_lazy("概要")),
            ("trade_contracts", "trade_contracts", gettext_lazy("契約・入札")),
            ("trade_blocs", "trade_blocs", gettext_lazy("貿易圏")),
            ("trade_fleet", "trade_fleet", gettext_lazy("船と港")),
            ("trade_merchant", "trade_merchant", gettext_lazy("海外の商人")),
            ("fx", "island_fx", gettext_lazy("為替")),
        ],
    ),
    (
        gettext_lazy("経済"),
        [
            ("economy", "island_economy", gettext_lazy("推移と幸福度")),
            ("fiscal", "island_fiscal", gettext_lazy("財政")),
            ("households", "island_households", gettext_lazy("家計")),
            ("finance", "island_finance", gettext_lazy("金融")),
            ("stocks", "island_stocks", gettext_lazy("株式市場")),
        ],
    ),
    (
        gettext_lazy("国"),
        [
            ("diplomacy", "island_diplomacy", gettext_lazy("外交の状態")),
            ("military", "island_military", gettext_lazy("軍")),
            ("politics", "island_politics", gettext_lazy("政治")),
            ("plan", "island_plan", None),
            ("country", "island_country", gettext_lazy("国の紹介")),
            ("diary", "diary", gettext_lazy("日誌")),
            ("log", "turn_log", gettext_lazy("ターンログ")),
        ],
    ),
]


# 持ち主にだけ出すタブ（中身が持ち主だけ。貿易の船と港・海外の商人は UI-03、経済の家計は
# UI-120）。他国の人が URL で開いたときは、そのタブだけ出す
OWNER_ONLY = {"trade_fleet", "trade_merchant", "households"}


def _stocks_enabled() -> bool:
    from hakoniwa_core.economy import stocks
    from server.game import get_game

    return stocks.enabled(get_game().config)


def nav(island_id: int, page: str, plan_label: str = "", mine: bool = False) -> dict[str, Any]:
    """入口の一覧（今の入口に current）と、今の入口の中のタブ（タブが 2 つ以上のときだけ）。"""
    groups = []
    tabs: list[dict[str, Any]] = []
    for name, items in GROUPS:
        shown = []
        for key, url_name, label in items:
            if key == "plan" and not plan_label:
                continue
            if key == "diary" and not mine:
                continue
            if key in OWNER_ONLY and not mine and key != page:
                continue
            if key == "stocks" and key != page and not _stocks_enabled():
                continue  # 株式市場のない世界（切り替えが切）にはタブを出さない
            shown.append(
                {
                    "page": key,
                    "url": reverse(url_name, args=[island_id]),
                    "name": str(label) if label else plan_label,
                    "current": key == page,
                }
            )
        current = any(t["current"] for t in shown)
        groups.append({"name": name, "url": shown[0]["url"], "current": current})
        if current and len(shown) > 1:
            tabs = shown
    return {"groups": groups, "tabs": tabs}

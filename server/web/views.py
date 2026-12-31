"""画面（テンプレート）。島の地図と命令の入力は JavaScript が JSON API（api.py）を使って動かす。"""

from __future__ import annotations

import math

from django.conf import settings as django_settings
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy

from hakoniwa_core import facilities as fac
from hakoniwa_core.defs.kinds import WHEN_SCARCE
from hakoniwa_core.economy import family, needs, producer_services, receivership
from hakoniwa_core.economy import start as economy_start
from hakoniwa_core.npc import replies as npc_replies
from hakoniwa_core.trade import contracts, tradable_goods, traders
from hakoniwa_core.trade import orders as ship_orders
from hakoniwa_core.trade.tenders import CLAIM_TURNS
from hakoniwa_core.units import from_milli
from server.accounts import keys
from server.country import png as flag_png
from server.country import services as country_services
from server.country.models import Flag, MonumentImage
from server.game import get_game
from server.letters.services import own_island
from server.turns.models import TurnLog
from server.web import (
    awards,
    carriage,
    chain,
    chain_map,
    counter,
    country,
    diplomacy,
    display,
    food_signal,
    founding,
    good_page,
    help_topics,
    hospitals,
    households,
    military,
    overview,
    rankings,
    reports,
    stocks_view,
    trade,
)
from server.web import facility_page as facility_views
from server.web import (
    news as news_views,
)
from server.web import politics as politics_views
from server.web import producer_services as upkeep_view
from server.web import top as top_page
from server.world.models import Facility, Island, World
from server.world.services import grid_size


def top(request):
    """島の一覧（トップ）: GDP の順の表（前のターンからの順位の上下つき）と世界の様子・為替の
    相場表に、個人サイトの品（アクセスカウンタ・キリ番とキリ番ゲッター様・閲覧中の人数・最近の
    出来事・歴代の記録・更新履歴・管理人より・リンク集・当サイトのバナー）を添える。"""
    world = World.objects.order_by("id").first()
    own = None
    if request.user.is_authenticated:
        own = Island.objects.filter(owner=request.user).first()
    context: dict = {"world": world, "own": own, "counter": counter.count_visit(request)}
    context["counter_svg"] = counter.seven_segment(context["counter"].number)
    context["getters"] = counter.getters()
    context["banner_html"] = top_page.banner_html(request)
    context["site_jsonld"] = top_page.site_jsonld(request)
    context.update(top_page.page_notes())
    if world is not None:
        base = rankings.default_base(world, own)
        snap = rankings.official_snapshot(world)
        if snap is not None and (base is None or base not in snap[1]):
            base = snap[0]  # 公式の表に無い通貨では見せられないので、基準の通貨で見せる（C-2）
        islands = trade.directory(world)
        context.update(
            rankings.top_data(world, base, islands),
            columns=rankings.TABLE_COLUMNS,
            table_note=rankings.TABLE_NOTE,
            base_name=islands.get(base, {}).get("currency", "") if base is not None else "",
            records=rankings.records(world, islands),
            recent=top_page.recent_events(world),
        )
    return render(request, "web/top.html", context)


def island_page(request, island_id: int):
    """島の地図（UI-71 の入口「地図」）: 俯瞰図・重ね表示・マスの窓・命令の列。"""
    return render(request, "web/island.html", _island_context(request, island_id, "island"))


def island_home_page(request, island_id: int):
    """島のホーム（UI-71 の入口「ホーム」）: 持ち主には今月すべきこと（UI-76）、ほかの人には注意。
    その下に国勢（貿易の 1 行を含む）・資源・前のターンからの主な変化・出来事。"""
    return render(request, "web/island_home.html", _island_context(request, island_id, "home"))


def _island_context(request, island_id: int, page: str) -> dict:
    """島のホームと地図に共通の値。"""
    island = get_object_or_404(Island.objects.select_related("owner", "world"), pk=island_id)
    defs = get_game().defs
    turn, stats = display.latest_stats(island)
    currency = (island.names or {}).get("currency_symbol", "")
    founded = (island.ext or {}).get("founded_turn", 0)
    mine = request.user.is_authenticated and island.owner_id == request.user.id
    logs = display.visible_logs(TurnLog.objects.filter(island=island), mine, island).order_by(
        "-turn", "id"
    )
    last_turn = logs.values_list("turn", flat=True).first()
    regime = [
        {
            "axis": display.message(f"axis_{defs.regimes[r]['axis']}"),
            "name": defs.name("regimes", r, display.defs_lang(defs)),
        }
        for r in (island.regime or {}).values()
        if r in defs.regimes
    ]
    alerts, next_steps, todo = overview.home_lists(island, mine)
    context = {
        "island": island,
        "mine": mine,
        "ai": keys.is_ai_island(island),
        "stats_turn": turn,
        "summary": display.summary(stats, currency),
        # 気をつけたほうがよいこと（国の要約の alerts と同じ文。飢えている層とそのわけも）
        "alerts": alerts,
        # 飢えの前の合図（国の要約の food_security と同じ。UI-98）
        "food_security": food_signal.brief(island, turn),
        # 建国から1年、持ち主に出す「次にすること」（国の要約の next_steps と同じ）
        "next_steps": next_steps,
        "strengths": rankings.island_strengths(island, stats),
        # 賞（国の公開ページと同じ並び。ホームの国勢の欄に出す）
        "awards": awards.holders(island.world, only=island.id).get(island.id, []),
        "goods": display.goods_table(stats, display.latest_markets(island, turn), currency),
        "regime": regime,
        "resources": [
            defs.name("goods", g, display.defs_lang(defs)) for g in island.resources or []
        ],
        "climate": _climate_name(island),
        # 建設の欄で、この島で使えない施設や生産方式を見分けるため
        "resource_ids": island.resources or [],
        "producible": display.producible(island.resources or [], (island.ext or {}).get("climate")),
        "climate_unusable": fac.climate_unusable_recipes(defs, (island.ext or {}).get("climate")),
        # 探鉱（MI-68）: 見出しのようすと、建設の欄の探鉱の命令（国の要約の island.exploration）
        "exploration": overview.exploration_brief(island),
        "capital_name": (island.names or {}).get("capital", ""),
        "logs": display.log_entries(logs.filter(turn=last_turn)) if last_turn is not None else [],
        "log_turn": last_turn,
        "show_guide": island.world.turn - founded < overview.GUIDE_TURNS,
        "page": page,
        "plan_label": politics_views.page_label(island),
    }
    if page == "home":
        # 持ち主の「今月すべきこと」（急ぐ順。国の要約の todo と同じ。UI-76）と、国のまとめの貿易の
        # 1 行（国の要約の trade と同じ。W-247 (8)）
        context["todo"] = todo
        context["trade"] = overview.trade_brief(stats, currency, island)
    return context


def _climate_name(island: Island) -> str:
    """島の気候帯の表示名（フェーズ3-2。気候のない島は空）。"""
    zone = (island.ext or {}).get("climate")
    return get_game().defs.name("climate", zone, display.defs_lang(get_game().defs)) if zone else ""


# --- 島の統計の画面（経済・市場・施設・財政・金融・貿易・為替） ----------------------------
# グラフは JavaScript（static/js/reports/）が統計の API を読んで描く。施設・金融・貿易・為替の中身は
# 島の持ち主だけに出し、ほかの人には国全体の統計だけを出す。財政・金融・貿易の命令は、今の命令の列に
# 足す。


def _report(request, island_id: int, page: str, title: str) -> tuple[Island, dict, dict]:
    """統計の画面に共通の値（島・持ち主か・直近の統計のターン・通貨記号・見出しのリンク）。"""
    island = get_object_or_404(Island.objects.select_related("owner", "world"), pk=island_id)
    turn, stats = display.latest_stats(island)
    context = {
        "island": island,
        "mine": request.user.is_authenticated and island.owner_id == request.user.id,
        "stats_turn": turn,
        "currency": (island.names or {}).get("currency_symbol", ""),
        "page": page,
        "title": title,
        "plan_label": politics_views.page_label(island),
    }
    return island, context, stats


def economy_page(request, island_id: int):
    """経済: 主な指標の直近の値、GDP の内訳と推移のグラフ。"""
    island, context, stats = _report(request, island_id, "economy", gettext("経済"))
    currency = context["currency"]
    gdp_currency = rankings.official_currency(island, context["stats_turn"])
    charts = [{**c, "names": ",".join(c["names"])} for c in reports.economy_charts()]
    context.update(
        tiles=reports.stat_rows(reports.with_fiscal(stats), reports.ECONOMY_TILES, currency),
        gdp_breakdown=reports.gdp_breakdown(stats, gdp_currency),
        summary=display.summary(stats, currency),
        charts=charts,
        choices=reports.stat_choices(island, context["mine"]),
        strengths=rankings.island_strengths(island, stats),
        happiness=reports.happiness_view(island, context["stats_turn"], stats, context["mine"]),
    )
    return render(request, "web/economy.html", context)


def market_page(request, island_id: int):
    """市場: 財ごとの値段と売買の量、選んだ財の推移とこのターンの約定、買えなかった施設。"""
    chosen = request.GET.get("good")
    if chosen in get_game().defs.goods:  # 前の「?good=」の URL は品目のページへ（UI-81）
        return redirect("market_good", island_id, chosen)
    island, context, stats = _report(request, island_id, "market", gettext("市場"))
    rows = reports.market_table(island, stats, context["currency"], context["mine"])
    context.update(
        rows=rows,
        market_turn=reports.market_turn(island),
    )
    if context["mine"]:
        context["short"] = reports.short_facilities(island, display.island_for_naming(island))
    else:
        context["note"] = gettext(
            "約定の相手と、原料を買えずに止まった施設は、島の持ち主だけが見られます。"
        )
    return render(request, "web/market.html", context)


def market_good_page(request, island_id: int, good: str):
    """品目のページ（UI-72・UI-73）: 上に値段と量・作る施設と使う施設・推移、下に打てる手の箱。"""
    if good not in get_game().defs.goods:
        raise Http404
    island, context, stats = _report(request, island_id, "market", "")
    viewer = own_island(request.user)
    view = good_page.good_view(
        island, good, stats, context["currency"], context["mine"], viewer.id if viewer else None
    )
    context.update(item=view, title=view["name"], market_turn=reports.market_turn(island))
    if not context["mine"]:
        context["note"] = gettext(
            "約定の相手と、原料を買えずに止まった施設は、島の持ち主だけが見られます。"
        )
    return render(request, "web/market_good.html", context)


def chain_page(request, island_id: int):
    """産業の鎖（フェーズ3-2）: 品目ごとの作った量・使った量・輸出入・値段の動きと、作る施設と使う
    施設、止まっている工場が待っているもの。ほかの国には見える施設だけ。"""
    island, context, stats = _report(request, island_id, "chain", gettext("産業の鎖"))
    viewer = own_island(request.user)
    context["chain"] = chain.chain_view(
        island, stats, context["currency"], context["mine"], viewer.id if viewer else None
    )
    return render(request, "web/chain.html", context)


OTHERS_NOTE = gettext_lazy("他国の島のため、国全体の統計だけを表示しています。")

# 他国の島の施設の画面に出す、国全体の施設の統計
FACILITY_STATS = [
    "facilities",
    "construction",
    "firms.private",
    "firms.private_sites",
    "profit",
    "firms.entered",
    "firms.bankrupt",
    "firms.closed",
    "firms.abandoned",
    "services.workers",
    "services.sales",
    # 企業向けサービス（設計書 17。切り替えが切の世界には統計が無いので出ない）
    "upkeep.hours",
    "upkeep.paid",
    "upkeep.spared",
    "upkeep.share",
    "producer_services.unused",
]


def facilities_page(request, island_id: int):
    """施設: 自国の全施設の損益・預金・借入と帳簿の推移。他国は国全体の統計と企業の一覧だけ。"""
    island, context, stats = _report(request, island_id, "facilities", gettext("施設"))
    context["stats"] = reports.stat_rows(stats, FACILITY_STATS, context["currency"])
    context["chart_names"] = "facilities,construction,firms.private"
    context["towns"] = reports.town_rows(island)  # 町ごとの働く人（誰にでも。地図と同じ中身）
    context["industry_workers"] = reports.industry_workers(island)  # 円グラフ（誰にでも）
    context["fuel_reserves"] = display.fuel_reserves(island) if context["mine"] else []
    if context["mine"]:
        context["table"] = reports.facility_rows(island, context["currency"])
        context["upkeep"] = upkeep_view.island_info(stats, context["currency"])
    else:
        context["note"] = gettext("他国の島のため、国全体の統計と企業の一覧だけを表示しています。")
        context["firms"] = reports.firm_rows(
            island, display.island_for_naming(island), context["currency"], mine=False
        )
    return render(request, "web/facilities.html", context)


def facility_page(request, island_id: int, number: int):
    """施設のページ（UI-72・UI-73）: 上に「見る」所（状態・人手・投入と産出・収支と借入・
    帳簿の推移・前のターンの結果）、下に「打てる手」の箱（この施設に出せる命令・出ている
    命令・動いている設定）。ほかの人には地図のマスの窓と同じ公開の中身だけ。見えない施設は 404。"""
    island, context, _ = _report(request, island_id, "facilities", gettext("施設"))
    viewer = own_island(request.user)
    data = facility_views.facility_data(
        island, number, context["mine"], viewer.id if viewer else None
    )
    if data is None:
        raise Http404
    context.update(data, title=data["name"])
    if not context["mine"]:
        context["note"] = gettext(
            "他国の施設のため、地図のマスの窓と同じ中身だけを表示しています。"
        )
    return render(request, "web/facility.html", context)


def fiscal_page(request, island_id: int):
    """財政: 国庫の収入と支出、予算と使った額、税率、国債の一覧。持ち主には命令の入力も。"""
    island, context, stats = _report(request, island_id, "fiscal", gettext("財政"))
    context.update(
        fiscal=reports.fiscal_view(island, stats, context["currency"], context["mine"]),
        bonds=reports.bond_rows(island, context["currency"], context["mine"]),
    )
    return render(request, "web/fiscal.html", context)


HOUSEHOLDS_OTHERS_NOTE = gettext_lazy("家計の買い物の中身は、島の持ち主だけが見られます。")


def households_page(request, island_id: int):
    """家計（W-346・UI-120）: 家計の使う額の予定と使った額、品目ごとに注文に取り置いた額・使った額・
    指値の範囲・買えなかったわけ（品物が足りなかった・指値が届かなかった）。中身は持ち主だけ。"""
    island, context, stats = _report(request, island_id, "households", gettext("家計"))
    if context["mine"]:
        context["households"] = households.households_view(
            island, context["stats_turn"], stats, context["currency"]
        )
    else:
        context["note"] = HOUSEHOLDS_OTHERS_NOTE
    return render(request, "web/households.html", context)


def finance_page(request, island_id: int):
    """金融: 中央銀行と金利・国債の利回り・融資の統計。持ち主には銀行の一覧・破綻処理・命令も。"""
    island, context, stats = _report(request, island_id, "finance", gettext("金融"))
    data = reports.finance_data(island, context["mine"], context["currency"])
    banks = data.get("banks", [])
    context.update(
        stats=reports.stat_rows(stats, list(data["stats"]), context["currency"]),
        central_bank=data["central_bank"],
        banks=banks,
        bank_ratio_names=",".join(f"bank.{b['number']}.capital_ratio" for b in banks),
    )
    if not context["mine"]:
        context["note"] = OTHERS_NOTE
    for row in context["stats"]:
        if row["key"].startswith("yield."):
            bucket = int(row["key"].removeprefix("yield."))
            row["yield_capped"] = bucket in data["yield_capped_buckets"]
    return render(request, "web/finance.html", context)


def stocks_page(request, island_id: int):
    """株式市場（設計書 16）: 取引所・株価指数・銘柄の表・株主の内訳・公募の予定。だれにでも
    同じ中身を見せ、持ち主には取引所の命令も出す。"""
    island, context, stats = _report(request, island_id, "stocks", gettext("株式市場"))
    data = stocks_view.stocks_data(
        island, context["mine"], context["currency"], (context["stats_turn"], stats)
    )
    context.update(
        market=data,
        stats=reports.stat_rows(stats, list(data.get("stats", {})), context["currency"]),
    )
    return render(request, "web/stocks.html", context)


TRADE_OTHERS_NOTE = gettext_lazy(
    "他国の島のため、国全体の数と貿易圏の加盟だけを表示しています"
    "（契約・商社・船団・荷の中身は島の持ち主だけが見られます）。"
)


def _trade(request, island_id: int, page: str, title: str, template: str, **pick: str | None):
    """貿易の入口のタブ（UI-71・W-247）。どのタブも中身は JSON API の /trade と同じ trade_data で、
    タブごとにその一部を出す。他国には国全体の数と貿易圏の加盟だけ。pick は API の ?bloc=・?good=
    と同じ、値段を見る貿易圏と財（UI-126）。"""
    island, context, stats = _report(request, island_id, page, title)
    data = trade.trade_data(island, context["mine"], context["currency"], stats, **pick)
    names = trade.TRADE_STATS if context["mine"] else trade.PUBLIC_TRADE_STATS
    # 概要の表の上の方に輸出・輸入・貿易収支の行（overview の rows）があるので、下の統計の行には
    # 出さない（同じ表に同じ行が 2 度出ていた。W-343）
    names = [n for n in names if n not in trade.OVERVIEW_STATS]
    context.update(trade=data, stats=reports.stat_rows(stats, names, context["currency"]))
    if context["mine"] and "contract_carriage" in data:
        if page == "trade":
            context["contract_freight"] = carriage.form_data(data, context["currency"])
        elif page == "trade_contracts":  # 荷を運ぶ船の表に出す契約（終わった契約は出さない）
            context["ship_contracts"] = [c for c in data["contracts"] if c["state"] != "ended"]
    # 選んだ貿易圏や財が見つからなければ（なくなった圏の古いリンクなど）、その欄にそう書く
    picked = {"bloc": "other_bloc", "good": "compare"}
    context["missing"] = [k for k, v in pick.items() if v and data.get(picked[k], 0) is None]
    if not context["mine"]:
        context["note"] = TRADE_OTHERS_NOTE
    return render(request, template, context)


def trade_page(request, island_id: int):
    """貿易の概要（W-247 (5)〜(7)）: 入っている貿易圏・輸出入と収支・運ぶ途中の荷・契約の数と、
    持ち主には「いますべきこと」（ホームの今月すべきことの貿易の行）と、よく使う契約の申し込みを置いた
    打てる手の箱。詳しい一覧は契約・貿易圏・船と港・海外の商人のタブに分ける。"""
    return _trade(request, island_id, "trade", gettext("貿易"), "web/trade.html")


def trade_contracts_page(request, island_id: int):
    """貿易のタブ「契約」: 二国間契約の一覧と、奥に畳んだ産業政策と援助（持ち主だけ）。"""
    return _trade(
        request,
        island_id,
        "trade_contracts",
        gettext("二国間契約と入札"),
        "web/trade_contracts.html",
    )


def trade_blocs_page(request, island_id: int):
    """貿易のタブ「貿易圏」: 加盟している圏（持ち主には圏の値段と代表の設定も）と、持ち主だけの、
    1 つの資源の値段を全部の圏で比べる表（?good=）・ほかの圏とその値段（?bloc=）・圏を作る欄
    （UI-126）。"""
    return _trade(
        request,
        island_id,
        "trade_blocs",
        gettext("貿易圏"),
        "web/trade_blocs.html",
        bloc=request.GET.get("bloc") or None,
        good=request.GET.get("good") or None,
    )


def trade_fleet_page(request, island_id: int):
    """貿易のタブ「船と港」: 商社・船団と港・運ぶ途中の荷と船の貸し出し（持ち主だけ）。"""
    return _trade(request, island_id, "trade_fleet", gettext("船と港"), "web/trade_fleet.html")


def trade_merchant_page(request, island_id: int):
    """貿易のタブ「海外の商人」: 来る期間・値段・1ターンの上限（持ち主だけ）。"""
    return _trade(
        request, island_id, "trade_merchant", gettext("海外の商人"), "web/trade_merchant.html"
    )


def fx_page(request, island_id: int):
    """為替と国際収支: 使っている通貨のレートと推移、貿易収支と国際収支の内訳。持ち主には外貨の
    持ち高と、自国通貨を持つ外国の主体（非居住者の預金）の内訳、為替と資本取引の政策と外国の国債も。"""
    island, context, stats = _report(request, island_id, "fx", gettext("為替と国際収支"))
    data = trade.fx_data(island, context["mine"], context["currency"], history=False)
    currencies = trade.chart_currencies(island, data)
    context.update(
        fx=data,
        # 使っている通貨を先に出し、ほかはたたんでおく（全部の国の通貨が並んで長くなるため。UI-130）
        rates_used=[r for r in data["rates"] if r["uses"]],
        rates_idle=[r for r in data["rates"] if not r["uses"]],
        # 中央銀行に、計画経済の国営の商社の預かり（FX-83）がある
        trader_deposits=any(
            "deposits" in row for h in data.get("holdings", ()) for row in h["currencies"]
        ),
        stats=reports.stat_rows(stats, trade.FX_STATS, context["currency"]),
        bop=reports.stat_rows(stats, trade.BOP_STATS, context["currency"]),
        # 推移のグラフに出す通貨を選ぶ欄。為替の売買量は通貨ごとに1枚のグラフに（縦軸にその通貨の
        # 記号を付ける。W-70）し、選んだ通貨の分だけ出す
        chart_currencies=currencies,
        chart_limit=trade.CHART_CURRENCIES,
        used_currencies=any(c["used"] for c in currencies),
        idle_currencies=sum(not c["used"] for c in currencies),
        band=f"{data['band'] * 100:g}",
    )
    if not context["mine"]:
        context["note"] = OTHERS_NOTE
    return render(request, "web/fx.html", context)


# 政治の画面に出す統計
PLAN_STATS = [
    "plan.queue",
    "plan.forced_saving",
    "plan.turnover_tax",
    "plan.subsidy",
    "plan.subsidy_unpaid",
    "trade.merchant_gap",
    "trade.merchant_premium",
    "trade.price_gap_subsidies",
    "trade.loss_subsidies",
    "labor.mobilized",
    "labor.guaranteed",
]


def politics_page(request, island_id: int):
    """政治（フェーズ3-4）: 体制・政情とその内訳・支持率・議席・次の選挙・採決の履歴・報道と集会の
    扱い・混乱期間。持ち主には政治の命令（報道と集会・議会の解散・憲法改正・経済体制の変更・労働の
    動員・国家元首の名前）の入力欄も。"""
    island, context, _ = _report(request, island_id, "politics", gettext("政治"))
    context["politics"] = politics_views.politics_data(island, context["mine"])
    if not context["mine"]:
        context["note"] = OTHERS_NOTE
    return render(request, "web/politics.html", context)


def diplomacy_page(request, island_id: int):
    """外交（フェーズ4-1）: 戦争の状態・効いている条約・条約の違反の記録と、終わった条約。持ち主には
    返事待ちの条約の提案と、宣戦・条約・署名・断り・取り下げ・破棄の命令の入力欄も。"""
    island, context, _ = _report(request, island_id, "diplomacy", gettext("外交"))
    context["diplomacy"] = diplomacy.diplomacy_data(island, context["mine"])
    return render(request, "web/diplomacy.html", context)


def military_page(request, island_id: int):
    """軍（フェーズ4-2）: 兵と国防費・部隊・艦隊・基地と陣地（持ち主）。ほかの国には兵の総数と
    国防費と見えた艦隊だけ。値は JSON API の /military と同じ（military.py の brief）。"""
    island, context, _ = _report(request, island_id, "military", gettext("軍"))
    viewer = country_services.own_island(request.user)
    context["military"] = military.brief(island, context["mine"], viewer.id if viewer else None)
    return render(request, "web/military.html", context)


def news_page(request):
    """世界の近況: 全部の国の主な出来事（建国・選挙・憲法の改正・災害・倒産・条約・戦争など）。"""
    world = World.objects.order_by("id").first()
    if world is None:
        return render(request, "web/news.html", {"entries": [], "page": None})
    data = news_views.news_data(world, request.GET.get("page"))
    paginator = Paginator(range(data["count"]), news_views.PAGE_SIZE)
    return render(
        request,
        "web/news.html",
        {**data, "page": paginator.get_page(data["page"])},
    )


def country_page(request, island_id: int):
    """国の公開ページ（フェーズ4-1）: 国旗・名前・元首・体制・通貨・人口・紹介文・年表（国ごとの
    紀年の日付）・来訪者の一言。持ち主には紹介文・紀年・国旗の入力欄、ほかの国を持つ人には一言の
    入力欄も。"""
    island, context, _ = _report(request, island_id, "country", gettext("国の紹介"))
    viewer = country_services.own_island(request.user)
    if request.method == "POST":
        try:
            _country_post(request, island, viewer, context["mine"])
        except country_services.CountryError as e:
            context["error"] = e.text
        else:
            return redirect("island_country", island.id)
    context["country"] = country.country_data(island, context["mine"], viewer)
    return render(request, "web/country.html", context)


def orders_page(request, island_id: int):
    """命令のページ（UI-74）: 待っている命令の列の並べ替え・取り消しと、前のターンまでの結果。
    ほかの国の人には、待っている命令のうち前もって公表する物だけを見せる（UI-04。中身は API）。"""
    _, context, _ = _report(request, island_id, "orders", gettext("命令"))
    return render(request, "web/orders.html", context)


def diary_page(request, island_id: int):
    """国の日誌（W-37）: 持ち主だけが読み書きする非公開のメモ欄。ほかの人には 404。"""
    island, context, _ = _report(request, island_id, "diary", gettext("日誌"))
    if not context["mine"]:
        raise Http404
    if request.method == "POST":
        try:
            country_services.set_diary(island, request.POST.get("text", ""))
        except country_services.CountryError as e:
            context["error"] = e.text
        else:
            return redirect(f"{reverse('diary', args=[island.id])}?saved=1")
    context.update(
        diary=country_services.diary_data(island),
        diary_max=country_services.DIARY_MAX,
        saved=request.GET.get("saved") == "1",
    )
    return render(request, "web/diary.html", context)


def _country_post(request, island: Island, viewer: Island | None, mine: bool) -> None:
    """国の公開ページの入力欄（action で見分ける）を受ける。持ち主だけが国自身の欄を書き換える。"""
    action = request.POST.get("action", "")
    if action == "note":
        country_services.post_note(request.user, island, request.POST.get("text", ""))
        return
    if not mine:
        raise country_services.CountryError(gettext("この国の持ち主だけが書き換えられます"), 403)
    if action == "intro":
        country_services.set_intro(island, request.POST.get("intro", ""))
    elif action == "era":
        country_services.set_era(island, request.POST.get("kind", ""), request.POST.get("name"))
    elif action == "new_era":
        country_services.new_era(island, request.POST.get("name"))
    elif action == "flag":
        upload = request.FILES.get("flag")
        if upload is None:
            raise country_services.CountryError(gettext("PNG の画像を選んでください"))
        country_services.set_flag(
            island, upload.read(django_settings.HAKONIWA_FLAG_MAX_KB * 1024 + 1)
        )
    elif action == "flag_design":
        country_services.set_flag_design(
            island,
            {
                "pattern": request.POST.get("pattern"),
                "colors": [request.POST.get(f"color{i}") for i in (1, 2, 3)],
                "emblem": request.POST.get("emblem"),
                "emblem_color": request.POST.get("emblem_color"),
                "emblem_at": request.POST.get("emblem_at"),
            },
        )
    elif action == "flag_clear":
        country_services.clear_flag(island)
    elif action == "monument_image":
        upload = request.FILES.get("image")
        if upload is None:
            raise country_services.CountryError(gettext("PNG の画像を選んでください"))
        country_services.set_monument_image(
            island,
            request.POST.get("number"),
            upload.read(django_settings.HAKONIWA_FLAG_MAX_KB * 1024 + 1),
        )
    elif action == "monument_image_clear":
        country_services.clear_monument_image(island, request.POST.get("number"))
    elif action == "note_hide":
        country_services.hide_note(island, request.POST.get("note"))
    else:
        raise country_services.CountryError(gettext("何をするのか分かりません"))


def island_flag(request, island_id: int):
    """国旗の画像。上げた PNG。上げていない（管理者が隠した）国は、国から決まる仮の旗（SVG）。"""
    island = get_object_or_404(Island.objects.only("id", "name"), pk=island_id)
    flag = Flag.objects.filter(island=island, hidden=False).first()
    if flag is not None:
        body, kind = bytes(flag.png), "image/png"
    else:
        body, kind = flag_png.provisional_flag(island.id, island.name).encode(), "image/svg+xml"
    response = HttpResponse(body, content_type=kind)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    response["Cache-Control"] = "public, max-age=300"
    return response


def monument_image(request, island_id: int, number: int):
    """自作の記念碑の絵。上げた PNG。上げていない（管理者が隠した）ときは仮の絵（SVG）。"""
    island = get_object_or_404(Island.objects.only("id", "name"), pk=island_id)
    get_object_or_404(
        Facility.objects.only("id"), island=island, number=number, kind="monument_custom"
    )
    image = MonumentImage.objects.filter(island=island, number=number, hidden=False).first()
    if image is not None:
        body, kind = bytes(image.png), "image/png"
    else:
        body = flag_png.provisional_monument(island.id, number).encode()
        kind = "image/svg+xml"
    response = HttpResponse(body, content_type=kind)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    response["Cache-Control"] = "public, max-age=300"
    return response


def plan_page(request, island_id: int):
    """計画（フェーズ3-4）: 計画経済の公定価格・生産目標と達成率・重点産業・財ごとの行列と、混合
    経済の値段の上限と下限。持ち主には命令の入力欄も。"""
    island, context, stats = _report(request, island_id, "plan", "")
    context["title"] = context["plan_label"] or gettext("計画")
    context.update(
        plan=politics_views.plan_data(island, context["mine"], stats),
        stats=reports.stat_rows(stats, PLAN_STATS, context["currency"]),
    )
    if not context["mine"]:
        context["note"] = OTHERS_NOTE
    return render(request, "web/plan.html", context)


def turn_log(request, island_id: int):
    """ターンログ。ターンごとに区切り、新しいターンから並べる。"""
    island = get_object_or_404(Island, pk=island_id)
    mine = request.user.is_authenticated and island.owner_id == request.user.id
    turns = (
        display.visible_logs(TurnLog.objects.filter(island=island), mine, island)
        .order_by("-turn")
        .values_list("turn", flat=True)
        .distinct()
    )
    page = Paginator(list(turns), 10).get_page(request.GET.get("page"))
    entries = display.log_entries(
        display.visible_logs(TurnLog.objects.filter(island=island), mine, island)
        .filter(turn__in=list(page))
        .order_by("-turn", "id")
    )
    groups: dict[int, list] = {}
    for entry in entries:
        groups.setdefault(entry["turn"], []).append(entry)
    return render(
        request,
        "web/log.html",
        {
            "island": island,
            "mine": mine,
            "page": page,
            "groups": sorted(groups.items(), reverse=True),
        },
    )


def rankings_page(request):
    """統計の順位（フェーズ3-3）: 部門ごとの順位と、産業ごとの称号と上位の国。お金の額は、選んだ
    通貨（?base=島の番号。決めなければ見る人の国の通貨）に今のレートで直して比べる。"""
    world = World.objects.order_by("id").first()
    data = None
    if world is not None:
        own = None
        if request.user.is_authenticated:
            own = Island.objects.filter(owner=request.user, world=world).first()
        try:
            base = int(request.GET.get("base", ""))
        except ValueError:
            base = None
        if base is None or not world.islands.filter(pk=base).exists():
            base = rankings.default_base(world, own)
        data = rankings.ranking_data(world, base)
    return render(request, "web/rankings.html", {"world": world, "data": data})


def world_map(request):
    """世界マップ: 区画を並べ、島のある区画にはその島へのリンクを置く。"""
    world = World.objects.order_by("id").first()
    rows: list[list[Island | None]] = []
    if world is not None:
        islands = list(world.islands.select_related("owner"))
        grid = max([grid_size(world)] + [max(i.wx, i.wy) + 1 for i in islands])
        at = {(i.wx, i.wy): i for i in islands}
        rows = [[at.get((x, y)) for x in range(grid)] for y in range(grid)]
    own_id = None
    if request.user.is_authenticated:
        own_id = Island.objects.filter(owner=request.user).values_list("id", flat=True).first()
    return render(request, "web/world.html", {"world": world, "rows": rows, "own_id": own_id})


def help_page(request):
    """詳しい仕組みの全部を 1 ページで。話題ごとに分けたページは help_topics_page から。"""
    return render(request, "web/help.html", _help_context())


def help_topics_page(request):
    """手引き「詳しい仕組み」の話題の一覧（UI-123）。"""
    return render(request, "web/help_topics.html", {"topics": help_topics.TOPICS})


def help_topic_page(request, slug: str):
    """手引き「詳しい仕組み」の話題 1 つ（UI-123）。中身は help.html の節を切り出したもの。"""
    topic = help_topics.find(slug)
    if topic is None:
        raise Http404
    page = render_to_string("web/help.html", _help_context())
    return render(
        request,
        "web/help_topic.html",
        {
            "topic": topic,
            "topics": help_topics.TOPICS,
            "contents": help_topics.contents(topic, page),
        },
    )


def help_start_page(request):
    """初めて遊ぶ人向けの入門。詳しい決まりは help_page（詳しい仕組み）にある。"""
    game = get_game()
    return render(
        request,
        "web/help_start.html",
        {
            "statuses": [
                {"name": status_help_name(key), "text": text} for key, text in STATUS_HELP
            ],
            "commute": game.config.get("labor.commute_radius"),
            "base_admin": game.config.get("orders.base_admin_power"),
            # 前もって並べられる命令の数: 行政力の queue_months か月分、最低 base_queue 件（OV-30）
            "base_queue": game.config.get("orders.base_queue"),
            "queue_months": game.config.get("orders.queue_months"),
            "power_fuel_turns": game.config.get("founding.power_fuel_turns"),
            "care": hospitals.help_facts(),
            "careful": _careful_help(game.config),
        },
    )


def _allowance_help(config) -> dict | None:
    """手引きに出す子育ての手当（PO-77）の数（%）: 率の上限 max・その率を払った時に生まれる割合が
    上がる分 more・住民のうち子どもとみなす割合 children。切り替えが切なら None。"""
    if not family.enabled(config):
        return None
    top = config.get("population.child_allowance.max")
    return {
        "max": f"{top * 100:g}",
        "more": f"{top * config.get('population.child_allowance.births') * 100:g}",
        "children": f"{config.get('education.children') * 100:g}",
    }


def _careful_help(config) -> dict:
    """入門の「軽く動かさないほうがいい数値」に出す数（W-255）。"""

    def percent(name: str) -> str:
        return f"{config.get(name) * 100:g}"

    return {
        "indexation": percent("labor.indexation"),
        "max_raise": percent("labor.max_raise"),
        "haircut": percent("bonds.haircut"),
        "default_premium": percent("bonds.default_premium"),
        "default_decay": config.get("bonds.default_decay_turns"),
        "default_exclusion": config.get("bonds.default_exclusion_turns"),
        "default_crunch": config.get("banking.default_crunch_turns"),
        "default_stability": -config.get("politics.events.default"),
        "default_stability_turns": config.get("politics.events.default_turns"),
        "exit_turns": config.get("firms.exit_loss_turns"),
        "entries": config.get("firms.entries_per_turn"),
        "cb_lock_turns": config.get("central_bank.switch_lock_turns"),
        "transition_turns": config.get("politics.transition.turns"),
        "working_years": config.get("education.working_years"),
        "grievance_max": config.get("politics.press.grievance_max"),
    }


# 入門の「施設の状態の言葉」（名前は messages.yaml の status_<key> から引く。stop_ で始まるものは
# そのままの名前。UI-84）。理由の表（hakoniwa_core/stops.py）のどの行にも1つずつ置く（W-34。
# tests/core/test_stops.py が調べる）
STATUS_HELP = (
    (
        "starting",
        gettext_lazy("建ったばかりで、次の更新で動き出します。止まっているわけではありません。"),
    ),
    (
        "construction",
        gettext_lazy("工事中です。人手・資材・お金が足りないと、かっこの中に理由が出ます。"),
    ),
    (
        "workers",
        gettext_lazy("通える範囲に働き手が足りません。町の近くに建てるか、町が育つのを待ちます。"),
    ),
    (
        "engineers",
        gettext_lazy("技術者が足りない分だけ稼働が下がります（いなくても6割は動く）。"),
    ),
    ("input", gettext_lazy("原料が品切れで買えません。原料を作る施設を建てるか、輸入します。")),
    (
        "input_price",
        gettext_lazy(
            "今の売り値では原料代や賃金などの作る費用をまかなえず、止まっています。かっこの中に"
            "製品と原料が出ます。原料が安くなるか、製品が高く売れるようになると戻ります。"
        ),
    ),
    (
        "funds",
        gettext_lazy("施設のお金が足りず原料を買えません。独立採算の施設は預金と融資を見ます。"),
    ),
    (
        "wages",
        gettext_lazy("賃金を払うお金が足りません。売上と賃金・仕入れの釣り合いを見ます。"),
    ),
    ("power", gettext_lazy("発電量が足りません。発電所の燃料か、発電所の数を見ます。")),
    (
        "no_grid",
        gettext_lazy(
            "発電所のある送電網につながっていません。送電線を引いてつなぎます（地図の「インフラの工事」で種類の「送電線」を選びます）。"
        ),
    ),
    (
        "target",
        gettext_lazy(
            "売れ行きに合わせて作る量を減らしながら作り続けています。不具合ではありません。"
            "地図の窓に、目標を下げた理由と打てる手が出ます。"
        ),
    ),
    (
        "stop_target",
        gettext_lazy(
            "売れ行きに合わせて作る量を 0 まで下げ、止まっています（地図に赤い点）。"
            "地図の窓に、理由と打てる手が出ます。"
        ),
    ),
    (
        "budget",
        gettext_lazy("国庫の同じ項目の年の予算が足りません。予算を増やすか、優先度を上げます。"),
    ),
    (
        "staff_plan",
        gettext_lazy("人員計画で決めた人数の枠で人が足りません。計画の画面で枠を見直します。"),
    ),
    (
        "equipment",
        gettext_lazy("設備が傷んで作れる量が減っています。国営なら公共事業費で直します。"),
    ),
    (
        "halted",
        gettext_lazy("災害のほか、戦争・ミサイル・占領でも一時止まります。時間がたつと戻ります。"),
    ),
    (
        "paused",
        gettext_lazy(
            "国が命令で休止にしています。見回りの人だけを残し、再開の命令を出すまで動きません。"
        ),
    ),
    (
        "public_price",
        gettext_lazy("学校・大学の教材が高く、教育費で買えません。教育費を見直します。"),
    ),
    (
        "no_demand",
        gettext_lazy("発電所の送電網に電気を使う所がありません。送電線で町や施設につなぎます。"),
    ),
    (
        "power_price",
        gettext_lazy(
            "電気料金が発電の費用に届きません。燃料の値段か、電気料金の上限を見ます。"
            "ほかの安い発電所で需要が埋まって売れ残ったときも出ます。"
        ),
    ),
    (
        "recipe_change",
        gettext_lazy(
            "生産方式を切り替えたターンだけ、新しい方式のまま稼働が半分になります。"
            "次のターンからは通常どおり動きます。"
        ),
    ),
    (
        "cargo",
        gettext_lazy(
            "港と商社は扱った荷の量に、海運業は航海中の船の数に合わせて動いています。"
            "不具合ではありません。"
        ),
    ),
    (
        "business",
        gettext_lazy("銀行が、預金と融資の大きさに合わせて動いています。不具合ではありません。"),
    ),
    (
        "trading",
        gettext_lazy(
            "証券取引所が、株の売り買いの手数料の収入に合わせて動いています。不具合ではありません。"
        ),
    ),
    (
        "orders",
        gettext_lazy("土木業者が、受けた工事の量に合わせて動いています。不具合ではありません。"),
    ),
    (
        "scrap",
        gettext_lazy(
            "回収業者が、島で集められるくずの量に合わせて動いています。不具合ではありません。"
        ),
    ),
    (
        "riot",
        gettext_lazy(
            "暴動で一時止まっています。食料や失業などの不満が減り、治安が戻ると動き出します。"
        ),
    ),
    (
        "input_price_power",
        gettext_lazy(
            "電気料金が高く、払うと赤字になるので電力を買っていません。休んだ人には休業手当が出ます。"
        ),
    ),
    (
        "funds_power",
        gettext_lazy("電気代を払うお金が足りず、電力を買えません。休んだ人には休業手当が出ます。"),
    ),
)


def status_help_name(key: str) -> str:
    """入門の施設の状態の言葉の名前（画面と同じ文。stop_ で始まるものは止まったときの文）。"""
    return display.message(key if key.startswith("stop_") else f"status_{key}")


def terms_page(request):
    """利用規約（W-215）。記録を持つ日数・時間は設定から出す。"""
    return render(
        request,
        "web/terms.html",
        {
            "remember_days": get_game().config.get("accounts.remember_days"),
            "throttle_hours": django_settings.HAKONIWA_THROTTLE_KEEP_HOURS,
        },
    )


# AI で遊ぶの手引きが hk.py の取り方として出す場所（リポジトリは公開）
HK_PY_URL = (
    "https://raw.githubusercontent.com/Yamada-Kohei/economic-hakoniwa/main/tools/playtest/hk.py"
)


def help_ai_page(request):
    """AI（Claude・ChatGPT など）で遊ぶ人向けの手引き: 鍵の作り方・AI ごとのつなぎ方・頼み方。"""
    interval_minutes = get_game().config.get("turn.interval_minutes")
    base_url = request.build_absolute_uri("/").rstrip("/")
    return render(
        request,
        "web/help_ai.html",
        {
            "base_url": base_url,
            "mcp_url": base_url + "/mcp",
            "hk_url": HK_PY_URL,
            "interval_hours": f"{interval_minutes / 60:g}" if interval_minutes else "",
            "calls_per_minute": django_settings.HAKONIWA_AI_CALLS_PER_MINUTE,
            "mark_turns": keys.MARK_TURNS,
            "max_keys": keys.MAX_KEYS,
        },
    )


def help_chain_page(request):
    """産業のつながりの手引き: 施設の作り方から品目どうしのつながりを図と表で見せる（UI-61）。"""
    return render(request, "web/help_chain.html", {"chain": chain_map.chain_data()})


def help_fx_page(request):
    """為替の効き方と打てる手の手引き（W-252）。数は game.yaml の fx・banking などから。"""
    config = get_game().config

    def percent(name: str) -> str:
        return f"{config.get(name) * 100:g}"

    return render(
        request,
        "web/help_fx.html",
        {
            "fx": {
                "band": percent("fx.band"),
                # 毎ターン同じ向きに値幅いっぱい動いたときの 1 年（12 ターン）の動き
                "band_year": f"{((1 + config.get('fx.band')) ** 12 - 1) * 100:.0f}",
                "keep_turns": config.get("fx.keep_turns"),
                "reserve_share": percent("fx.reserve_share"),
                "swap_quota": percent("fx.swap_quota"),
                "swap_issuer_share": percent("fx.swap_issuer_share"),
                "swap_spread": percent("fx.swap_spread"),
                "swap_repay_other": swap_repay_other_shown(config),
                "peg_band": percent("fx.peg_band"),
                "bank_share": percent("banking.foreign_share"),
                "bank_step": percent("banking.foreign_step"),
                "bank_margin": percent("banking.foreign_margin"),
                "trader_cut": percent("trade.trader_cut"),
                "merchant_turns": config.get("foreign_merchant.turns"),
                "cb_lock_turns": config.get("central_bank.switch_lock_turns"),
            },
        },
    )


def help_hakoniwa_page(request):
    """箱庭を遊んだことのある人向けの手引き。数は同じ手引きの変数を使う。"""
    return render(request, "web/help_hakoniwa.html", _help_context())


def _stocks_help(config) -> dict | None:
    """手引きの「株式市場」の節に出す数（株式市場のない世界は None で、節を出さない）。"""
    spec = config.get("stocks")
    if not spec.get("enabled"):
        return None

    def percent(value: float) -> str:
        return f"{value * 100:g}"

    return {
        "min_firms": spec["exchange_min_firms"],
        "profit_turns": spec["listing_profit_turns"],
        "float": percent(spec["ipo_float"]),
        "band": percent(spec["band"]),
        "ipo_band": percent(spec["ipo_band"]),
        "fee": percent(spec["fee"]),
        "annual_fee": percent(spec["annual_fee"]),
        "offering_min": percent(spec["offering_min"]),
        "discount": percent(spec["offering_discount"]),
        "turnover": percent(spec["turnover"]),
        "retry_turns": spec["offering_retry_turns"],
        "delist_turns": spec["delist_turns"],
        "takeover_turns": spec["takeover_turns"],
        "exit_turns": spec["exchange_exit_turns"],
    }


def _recycling_help(defs, config) -> dict | None:
    """手引きの「鉄くずと都市鉱山」に出す数（設計書 5 の FM-88）。

    切の世界は None で、節を出さない。
    """
    if not config.get("recycling.enabled"):
        return None

    def percent(value: float) -> str:
        return f"{value * 100:g}"

    charge = fac.charge_of(defs, "steel_mill")  # 製鉄所の混ぜる鉄くず（切なら None）
    return {
        "mill_share": percent(from_milli(charge["share"])) if charge else "",
        "reach": percent(config.get("recycling.reach")),
        "loss": percent(config.get("recycling.loss")),
        "entry_share": percent(config.get("recycling.entry_share")),
        "flow_turns": config.get("recycling.flow_turns"),
    }


def _upkeep_help(config) -> dict | None:
    """手引きの「設備の保守（企業向けサービス）」に出す数（設計書 17。切の世界は None で、節を
    出さない）。"""
    if not producer_services.enabled(config):
        return None
    spec = producer_services.settings(config)
    return {
        "saving": f"{spec['upkeep']['saving'] * 100:g}",
        "markup": f"{spec['markup'] * 100:g}",
    }


def _household_power_share(config) -> str | None:
    """手引きの「電力」に出す、家庭が必需品の予算のうち電気に使える割合（%。設計書 4 の LB-47）。

    買える分だけ買う形（power.household_curve）が切の世界は None で、前の文を出す。
    """
    if not config.get("power.household_curve"):
        return None
    return f"{config.get('power.household_necessity_share') * 100:g}"


def _own_fuel_share(config) -> str | None:
    """手引きの「電力」に出す、炭鉱と製油所が自家発電で動ける割合（%。FM-106。切なら None）。"""
    spec = config.get("power.own_fuel")
    return f"{spec['share'] * 100:g}" if spec["enabled"] else None


def _near_ask_width(config) -> str:
    """手引きに出す、売りが余った市場で分け合う値札の差の幅（%。MK-68）。切の世界は空で、行を出さない。"""
    spec = config.get("market.share_near_asks")
    return f"{spec['width'] * 100:g}" if spec["enabled"] else ""


def _refinery_recipe(defs, name: str) -> str:
    """手引きに出す、製油所の作り方の名前。定義にない（切り替えが切の）世界は空で、行を出さない。"""
    if name not in defs.facilities["refinery"]["recipes"]:
        return ""
    return defs.recipe_name("refinery", name, display.defs_lang(defs))


def _receiver_help(config) -> dict | None:
    """手引きの「差し押さえと管財人」に出す、管財人の期限の数（設計書 5 の FM-78・FM-79）。

    歯止めが切の世界は None で、行を出さない。
    """
    if not receivership.limits_on(config):
        return None
    limits = config.get("firms.receiver_limits")
    return {
        "turns": limits["loan_turns"],
        "unpaid": limits["unpaid_turns"] if receivership.budget_on(config) else None,
        "sale": config.get("firms.sale_turns"),
    }


def _help_context() -> dict:
    game = get_game()
    defs = game.defs
    interval_minutes = game.config.get("turn.interval_minutes")
    facilities = [
        {
            "name": defs.name("facilities", fid, display.defs_lang(defs)),
            "terrain": gettext("・").join(
                defs.name("terrain", t, display.defs_lang(defs)) for t in f["terrain"]
            ),
            "notes": _placement_notes(f),
            "workers": f["workers"],
            "recipes": [
                {
                    "id": rid,
                    "name": defs.recipe_name(fid, rid, display.defs_lang(defs)),
                    "inputs": display.goods_list(r["inputs"]),
                    "outputs": display.goods_list(r["outputs"]),
                    "resource": defs.name("goods", r["requires_resource"], display.defs_lang(defs))
                    if r.get("requires_resource")
                    else "",
                }
                for rid, r in f["recipes"].items()
                if not r.get("grade")  # 農場の段階の方式は、段階の説明にまとめる
            ],
        }
        for fid, f in defs.facilities.items()
        if f.get("buildable", True)
    ]
    orders = [
        {"name": defs.name("orders", oid, display.defs_lang(defs)), "cost": o["admin_cost"]}
        for oid, o in defs.orders.items()
    ]
    return {
        "facilities": facilities,
        "orders": orders,
        "commute": game.config.get("labor.commute_radius"),
        "interval_hours": f"{interval_minutes / 60:g}" if interval_minutes else "",
        "base_admin": game.config.get("orders.base_admin_power"),
        "max_admin": game.config.get("orders.max_admin_power"),
        # 前もって並べられる命令の数: 行政力の queue_months か月分、最低 base_queue 件（OV-30）。
        # 手引きの例には、行政力の最大（体制の足し引きの前）の国が並べられる数を出す
        "base_queue": game.config.get("orders.base_queue"),
        "queue_months": game.config.get("orders.queue_months"),
        "queue_most": display.queue_limit(game.config.get("orders.max_admin_power")),
        "power_fuel_turns": game.config.get("founding.power_fuel_turns"),
        "admin_per_office": _admin_people(defs),
        # 金融と企業（フェーズ2-2）の説明に出す数
        "arrears_limit": game.config.get("loans.arrears_limit"),
        "sale_turns": game.config.get("firms.sale_turns"),
        "sale_cut_turns": game.config.get("firms.sale_cut_turns"),
        # 倒産を出した企業の実績（FM-65）
        "track_record_turns": game.config.get("firms.track_record_turns"),
        # 管財人の歯止めと期限（FM-78・FM-79。入の世界だけ行を出す）
        "receiver_help": _receiver_help(game.config),
        # 家庭が電気を買える分だけ買う（LB-47。電気に使える必需品の予算の割合）と、製油所の
        # 化学品寄りの作り方（FM-76）。どちらも入の世界だけ行を出す
        "household_power_share": _household_power_share(game.config),
        "cracking": _refinery_recipe(defs, "petrochemical"),
        # その作り方を電子機器で自動化した作り方（MI-71。入の世界だけ行を出す）
        "cracking_automated": _refinery_recipe(defs, "petrochemical_automated"),
        # 国営の施設の休止（FM-102）の間に残す見回りの人の、定員に対する割合（%）
        "pause_crew": f"{game.config.get('firms.pause_crew') * 100:g}",
        # 民営の工事が、動き出すときの支払いとして集めるターン数（FM-98）
        "opening_turns": economy_start.opening_turns(game.config),
        "site_turns": game.config.get("firms.site_work")["turns"],
        # 小さく建てる（FM-85）: 全力の 1 つ分に対する大きさの刻み（%）。切なら出さない
        "small_unit": _small_unit(game.config),
        "entry_counts_imports": game.config.get("firms.entry_counts_imports"),  # FM-96
        "site_by_return": game.config.get("firms.site_by_return"),  # FM-100
        "fuel_reserve_in_demand": game.config.get("power.fuel_reserve_in_demand"),  # FM-97
        "fuel_reserve_in_plan": game.config.get("power.fuel_reserve_in_plan"),  # FM-105
        "fuel_pays_ask": game.config.get("power.fuel_pays_ask"),  # FM-103
        "own_fuel_share": _own_fuel_share(game.config),  # FM-106
        "care": hospitals.help_facts(),  # 病院（PO-76）
        "allowance": _allowance_help(game.config),  # 子育ての手当（PO-77）
        "unsold_frees_capacity": game.config.get("trade.unsold_frees_capacity"),  # FX-126
        "planned_loss_cover": game.config.get("trade.planned_loss_cover"),  # FX-133
        "connect_first": game.config.get("infrastructure.connect_first"),  # IN-47
        "rate_moves_by_size": game.config.get("fx.rate_moves_by_size"),  # FX-134
        # 値札の近い売り手で分け合う幅（%。MK-68。入の世界だけ行を出す）
        "near_ask_width": _near_ask_width(game.config),
        "cb_lock_turns": game.config.get("central_bank.switch_lock_turns"),
        # 株式市場（設計書 16。ある世界だけ節を出す）
        "stocks_help": _stocks_help(game.config),
        # 鉄くずと都市鉱山（FM-88。入の世界だけ節を出す）
        "recycling_help": _recycling_help(defs, game.config),
        # 企業向けサービス（設計書 17。入の世界だけ節を出す）
        "upkeep_help": _upkeep_help(game.config),
        # 国債の債務不履行の罰
        "default_premium": f"{game.config.get('bonds.default_premium') * 100:g}",
        "default_decay": game.config.get("bonds.default_decay_turns"),
        "default_exclusion": game.config.get("bonds.default_exclusion_turns"),
        "default_crunch": game.config.get("banking.default_crunch_turns"),
        "settlements": [
            {
                "name": defs.name("settlements", sid, display.defs_lang(defs)),
                "capacity": s["capacity"],
                "water": f"{s.get('water', 0) * 100:g}",
                "land_short": bool(s.get("land_short")),
                "materials": display.goods_list(s.get("materials", {})),
            }
            for sid, s in ((sid, defs.settlements[sid]) for sid in defs.settlement_levels())
        ],
        "units": [
            {
                "name": defs.name("goods", g, display.defs_lang(defs)),
                "unit": defs.unit_name(g, display.defs_lang(defs)),
            }
            for g in display.goods_in_order(defs)
            if defs.unit_name(g, display.defs_lang(defs))
        ],
        **_grade_help(game),
        "trade": _trade_help(game),
        "diplomacy": _diplomacy_help(game),
        "awards": _awards_help(game),
        **_per_person_help(game),
        **_goods_help(game),
    }


def _small_unit(config) -> str:
    """手引きに出す、小さく建てる施設（FM-85）の大きさの刻み（全力の 1 つ分に対する %）。"""
    spec = config.get("firms.small_entry")
    return f"{spec['unit'] * 100:g}" if spec["enabled"] else ""


def _staffing_help(config) -> dict:
    """手引きに出す、発電所の雇い方（MK-57）の余裕と、1 ターンに上げる賃金の上限（%）と、技術者も
    同じに集めるか。切なら空。"""
    spec = config.get("power.staffing")
    if not spec["enabled"]:
        return {}
    shown = {key: f"{spec[key] * 100:g}" for key in ("reserve", "max_raise")}
    return {**shown, "engineers": spec["engineers"]}


def _grade_help(game) -> dict:
    """手引きの「施設の建て増しと農場の段階」に出す、段階ごとの人手と産出の割合と工事の資材（W-190）。
    段階のある施設が農場のほかにもあるとき（W-208 の切り替えが入）は、段階の名前の前に施設の名前を
    付ける。grade_kinds は段階のある施設の名前、grade_hands は 2 つ目からの段階も人手が足りないとき
    （標準の計画。W-208）に上げる施設の名前。"""
    defs = game.defs
    lang = display.defs_lang(defs)
    graded = [kind for kind, fdef in defs.facilities.items() if fdef.get("grade_steps")]
    out = []
    hands = []
    for kind in graded:
        fdef = defs.facilities[kind]
        facility = defs.name("facilities", kind, lang)
        if any(step["when"] == WHEN_SCARCE for step in fdef["grade_steps"][1:]):
            hands.append(facility)
        for step, raw in zip(fdef["grade_steps"], fdef["grades"], strict=True):
            name = display.message(f"grade_{step['name']}")
            out.append(
                {
                    "facility": facility,
                    "name": f"{facility} {name}" if len(graded) > 1 else name,
                    "labor": f"{raw['labor'] * 100:g}",
                    "output": f"{raw['output'] * 100:g}",
                    "materials": display.goods_list(step["materials"]),
                    "turns": step["turns"],
                    "machines": step["machines"],
                    # 肥料ありの方式の化学品を倍にする段階（農場の近代化）
                    "chemicals": fac.FERTILIZER in raw.get("scale_inputs", {}),
                    # 前の段階より多く使う原料（牧場の近代化の穀物・林業場の近代化の燃料）
                    "scaled": [
                        {"name": defs.name("goods", good, lang), "times": f"{times:g}"}
                        for good, times in raw.get("scale_inputs", {}).items()
                        if good != fac.FERTILIZER
                    ],
                }
            )
    return {
        "grades": out,
        "grade_kinds": gettext("・").join(defs.name("facilities", kind, lang) for kind in graded),
        "grade_hands": gettext("・").join(hands),
    }


def _per_person_help(game) -> dict:
    """手引きの「資源の単位」に出す、1人1ターンの食料と家庭の電力（見せる単位。W-30）。"""
    config, defs = game.config, game.defs
    food = config.get("population.food_per_person") * defs.weight_scale()
    power = defs.shown_amount(config.get("power.good"), config.get("power.household_use"))
    return {
        "food_per_person": f"{food:g}",
        "power_per_person": f"{power:g}",
        "weight_scale": f"{defs.weight_scale():g}",
    }


def _goods_help(game) -> dict:
    """手引きの「品目と自然条件」（フェーズ3-2）に出す数。"""
    config, defs = game.config, game.defs
    percent = lambda v: f"{v * 100:g}"  # noqa: E731
    necessity = config.get("household.necessity")
    return {
        "climates": [
            {
                "name": defs.name("climate", z, display.defs_lang(defs)),
                "text": founding.climate_text(z),
            }
            for z in config.get("climate.zones")
        ],
        "fertility": [f"{v:g}" for v in config.get("climate.fertility")],
        "necessity": {"share": percent(necessity["share"]), "floor": percent(necessity["floor"])},
        "cars": {
            "wear": percent(config.get("household.cars.wear")),
            "share": percent(config.get("household.cars.share")),
        },
        # 衣料は持ち物（LB-44）: 1年に傷む割合と、必需品の予算に対する上限
        "clothing": {
            "wear": percent(config.get("household.clothing.wear")),
            "share": percent(config.get("household.clothing.share")),
        },
        # 売れ残りの値引き（MK-41。アウトレット）
        "clearance": {
            "ratio": f"{config.get('market.clearance_ratio'):g}",
            "turns": config.get("market.clearance_turns"),
            "floor": percent(config.get("market.clearance_floor")),
            "contracts": config.get("market.contract_clearance"),  # 契約の荷の値引き（MK-66）
        },
        "power_staffing": _staffing_help(config),
        # 技術者の賃金の目安（LB-52）: 平均賃金の何倍か。席の空き率を足すので、上は 2 倍まで
        "engineer_pay": {
            "on": config.get("labor.engineer_pay_cap"),
            "falls": config.get("labor.engineer_pay_cap")
            and config.get("labor.engineer_pay_falls"),
            "ratio": f"{config.get('labor.engineer_wage_ratio'):g}",
            "top": f"{2 * config.get('labor.engineer_wage_ratio'):g}",
        },
        # 国の工事の資材の積算（MK-16・MK-65）: 積算し直すまでのターン数と、付いていく値上がり
        "works": {
            "turns": config.get("household.reprice_turns"),
            "slide": percent(config.get("market.works_price_slide")),
        },
        # 軍のために国が買う指値の上限（MI-73）: 今の値段に対する倍率
        "army_buy": {"times": f"{config.get('military.buy_limit'):g}"},
        "trucks": {
            "drivers": config.get("freight.trucks.drivers"),
            "share": percent(config.get("freight.trucks.max_share")),
        },
        # 土木業者（W-270）: 予定価格の上乗せ（島の平均賃金に対する %）
        "contractor": {
            "margin": percent(config.get("contractor.margin")),
            "machine_workers": config.get("contractor.machines.workers"),
        },
        # 店の付け値（MK-42）: 変動費に乗せる粗利と、屋台の値段に対する上限
        "retail": {
            "markup": percent(config.get("retail.markup")),
            "cap": percent(config.get("retail.posted_cap")),
        },
        "shortage": {
            "share": percent(config.get("records.shortage.share")),
            "turns": config.get("records.shortage.turns"),
        },
        # 食べ物の表: 1 単位で何人前か・食事の質・日持ち（質の低い順）
        "foods": [
            {
                "name": defs.name("goods", g, display.defs_lang(defs)),
                "nutrition": f"{gdef['food']['nutrition']:g}",
                "quality": f"{gdef['food'].get('quality', 0):g}",
                "shelf_life": gdef.get("shelf_life"),
            }
            for g, gdef in sorted(
                ((g, d) for g, d in defs.goods.items() if d.get("food")),
                key=lambda item: (item[1]["food"].get("quality", 0), item[0]),
            )
        ],
        "food_reserve_turns": config.get("food_reserve.turns"),
        "diet": _diet_help(game),
    }


def _diet_help(game) -> dict:
    """手引きの「家計の献立」（LB-20）に出す、所得ごとの献立の目標の割合と値段への反応。

    目標は household.food_target の base（ふつうの所得）と rich（その
    household.food_target_rich_income 倍）で、間は所得の倍率の log の割合で取る（market の
    food_prefs と同じ）。島の初めの値段で食料費の足りる家計は、ちょうどこの割合で食べる。
    """
    config, defs = game.config, game.defs
    settings = config.get("household")
    target = settings["food_target"]
    rich = settings["food_target_rich_income"]
    foods = [
        g
        for g, _ in sorted(
            ((g, d) for g, d in defs.goods.items() if d.get("food")),
            key=lambda item: (item[1]["food"].get("quality", 0), item[0]),
        )
    ]

    def row(times: float) -> dict:
        t = min(1.0, math.log(times) / math.log(rich)) if times > 1 and rich > 1 else 0.0
        shares = {
            g: (1 - t) * target["base"].get(g, 0.0) + t * target["rich"].get(g, 0.0) for g in foods
        }
        total = sum(shares.values()) or 1.0
        return {
            "times": f"{times:g}",
            "parts": [
                {
                    "good": g,
                    "name": defs.name("goods", g, display.defs_lang(defs)),
                    "share": f"{round(shares[g] / total * 100, 1):g}",
                }
                for g in foods
                if shares[g] > 0
            ],
        }

    return {
        "rows": [row(1.0), row(math.sqrt(rich)), row(float(rich))],
        "rich_income": f"{rich:g}",
        "elasticity": f"{settings['food_elasticity']:g}",
    }


def _people(n: int) -> str:
    """人数を「5 万」「1,000」のように（1 万以上は万で数える）。"""
    if n >= 10000 and n % 10000 == 0:
        return gettext("{n} 万").format(n=f"{n // 10000:,}")
    return f"{n:,}"


def _awards_help(game) -> dict:
    """手引きの「国のページ・記念碑・賞」に出す数（game.yaml の awards・monuments）。人数は
    世界の大きさの倍を掛けた後の値（hakoniwa_core/scale.py）で、倍 20 の世界では 20 倍（W-211）。"""
    config = game.config
    years = lambda turns: f"{turns / 12:g}"  # noqa: E731
    return {
        "prosperity": gettext("・").join(_people(int(n)) for n in config.get("awards.prosperity")),
        "peace_kills": _people(int(config.get("awards.peace_kills"))),
        "calm_years": years(config.get("awards.calm_turns")),
        "calamity_count": config.get("awards.calamity_count"),
        "founding_years": years(config.get("monuments.founding_turns")),
        "founding_turns": config.get("monuments.founding_turns"),
        "peace_years": years(config.get("monuments.peace_turns")),
        "peace_turns": config.get("monuments.peace_turns"),
        "cenotaph_dead": _people(int(config.get("monuments.cenotaph_dead"))),
        "ledger_years": years(config.get("monuments.ledger_turns")),
        "ledger_turns": config.get("monuments.ledger_turns"),
        "verification_turns": config.get("monuments.verification_turns"),
    }


def _diplomacy_help(game) -> dict:
    """手引きの「外交と条約」に出す数（game.yaml の diplomacy）。"""
    config = game.config
    return {
        **{k: config.get(f"diplomacy.{k}") for k in diplomacy.RULES},
        "violation_premium": f"{config.get('diplomacy.violation_premium') * 100:g}",
        "violation_premium_max": f"{config.get('diplomacy.violation_premium_max') * 100:g}",
        "hall_per_day": django_settings.HAKONIWA_HALL_PER_DAY,
    }


def swap_repay_other_shown(config) -> bool:
    """手引きに、留守の国の通貨の融通の借りをほかの外貨でも返す決まり（FX-104）を出すか。一人用は
    持ち主のいない島を NPC ユーザーが動かし、留守の国がないので出さない（FX-100 の印の設定）。"""
    return bool(config.get("fx.swap_repay_other")) and django_settings.HAKONIWA_CARETAKER_UNOWNED


def _trade_help(game) -> dict:
    """手引きの「貿易と為替」に出す数（game.yaml の trade・fx・foreign_merchant と定義データ）。"""
    config, defs = game.config, game.defs
    settings = config.get("foreign_merchant")
    least = float(config.get("trade").get("min_shipment", 0) or 0)
    # 仕入れを続ける形（FX-111）で、島に作り手がいれば続けない、買うのを後に回せる物（W-430）。
    # 続ける財を絞る設定（trade.steady_goods）なら、その中の物だけ
    can_wait = [*needs.goods_of(defs, needs.LUXURY), *needs.goods_of(defs, needs.DURABLE)]
    if not (config.get("trade.steady_import") and config.get("trade.steady_luxury_cover")):
        can_wait = []
    if listed := config.get("trade.steady_goods"):
        can_wait = [g for g in can_wait if g in listed]
    return {
        "ship_speed": config.get("trade.ship_speed"),
        "ship_capacity": config.get("trade.ship_capacity") * defs.weight_scale(),
        "ship_life": config.get("trade.ship_life"),
        "start_ships": config.get("trade.start_ships"),
        "fuel": gettext("・").join(
            defs.name("goods", g, display.defs_lang(defs)) for g in config.get("trade.ship_fuel")
        ),
        "port_capacity": config.get("trade.port_capacity") * defs.weight_scale(),
        "trader_cut": f"{config.get('trade.trader_cut') * 100:g}",
        "trader_max": defs.facilities[config.get("trade.trader_facility")].get("max_per_island"),
        # 切なら手引きに出さない: 仕入れを続ける形（FX-111）・建て増し（W-308）・借り換え（BK-59）・
        # 元手を残す形（FX-124）・向きの替わる荷の売り切り（FX-121）
        "steady_turns": config.get("trade.clearance_turns") * config.get("trade.steady_import"),
        "steady_not": gettext("・").join(
            defs.name("goods", g, display.defs_lang(defs)) for g in can_wait
        ),
        "trader_expand": config.get("trade.trader_expand"),
        "trader_keeps_capital": config.get("trade.trader_keeps_capital"),
        "clear_leftover": config.get("trade.clear_leftover_cargo"),
        "leftover_share": f"{config.get('trade.leftover_share') * 100:g}",
        "trade_rollover": config.get("loans.trade_rollover"),
        "trader_capacity": config.get("trade.trader_capacity") * defs.weight_scale(),
        "min_shipment": f"{least:g}" if least > 0 else "",  # 圏の荷の最低の量（MK-53。切なら空）
        "bloc_band": f"{config.get('trade.bloc_band') * 100:g}",
        "cancel_turns": config.get("trade.contract_cancel_turns"),
        "proposal_turns": contracts.KEEP_ENDED,
        # 入札（W-268）: 締め切りの上限・札の下限（上限の %）・罰金の割合（%）
        "tender_max_open_turns": config.get("trade.tender.max_open_turns"),
        "tender_floor_percent": f"{config.get('trade.tender.floor') * 100:g}",
        "tender_penalty_percent": f"{config.get('trade.tender.penalty_rate') * 100:g}",
        "tender_claim_turns": CLAIM_TURNS,
        "fx_band": f"{config.get('fx.band') * 100:g}",
        "merchant_turns": settings["turns"],
        "merchant_taper_from": settings["taper_from"],
        "merchant_multiplier": f"{settings['multiplier']:g}",
        "merchant_buy_multiplier": f"{settings.get('buy_multiplier', 0):g}",
        # 初めの値段に掛ける物価の上限（FX-118）。切なら手引きに出さない
        "price_cap_turns": config.get("records.paid_level_turns"),
        "price_cap": f"{config.get('records.paid_level_cap'):g}",
        "merchant_goods": gettext("・").join(
            defs.name("goods", g, display.defs_lang(defs)) for g in settings["goods"]
        ),
        "tradable": gettext("・").join(
            defs.name("goods", g, display.defs_lang(defs)) for g in tradable_goods(defs)
        ),
        # 船の前注文（FX-60）: 手付け・建造の間に払う割合と、取り消すまでの遅れ
        "order_deposit": f"{config.get('trade.order_deposit') * 100:g}",
        "order_progress": f"{config.get('trade.order_progress') * 100:g}",
        "order_late_turns": config.get("trade.order_late_turns"),
        # 造船所が頼まれた値段で採算を見るか（FX-117）と、見積もりに足すもうけの割合（%）
        "order_price": ship_orders.priced(config),
        "order_markup": f"{config.get('trade.order_price.markup') * 100:g}",
        "contract_bloc_currency": config.get("trade.contract_bloc_currency"),  # FX-112
        "swap_repay_other": swap_repay_other_shown(config),  # FX-104
        # 持ち主のいない国が代表の貿易圏も引き継げるか（FX-13。切り替えが入で、この世界が持ち主の
        # いない島に印を付けるとき。一人用は付けないので、手引きは休止中だけの文のまま）
        "bloc_take_over_unowned": bool(config.get("trade.bloc_take_over_unowned"))
        and django_settings.HAKONIWA_CARETAKER_UNOWNED,
        # 契約の荷の船を手配する側を選べ、ほかの国の空いた船にも載せるか（SH-01・SH-02）
        "contract_carriage": carriage.on(),
        # 輸入の注文をいくつもの圏に分けるか（FX-108。買う圏の選び直し FX-107 と一緒のときだけ）
        "second_bloc_import": traders.second_bloc(config),
        # 留守を預かる政府の契約の返事（FX-100。線は返事の係 GT-50 と同じ）
        "caretaker_max_turns": config.get("trade.caretaker_max_turns"),
        "caretaker_short": f"{npc_replies.SHORT_SHARE * 100:g}",
        "caretaker_buy_premium": f"{npc_replies.BUY_PREMIUM * 100:g}",
        "caretaker_qty_slack": f"{npc_replies.QTY_SLACK:g}",
        "caretaker_budget": f"{npc_replies.BUDGET_SHARE * 100:g}",
        "caretaker_budget_tight": f"{npc_replies.BUDGET_SHARE_TIGHT * 100:g}",
        "caretaker_sell_turns": min(
            config.get("trade.caretaker_max_turns"), npc_replies.SPARE_SPREAD
        ),
        "caretaker_sell_discount": f"{npc_replies.SELL_DISCOUNT * 100:g}",
        "caretaker_spare_spread": npc_replies.SPARE_SPREAD,
    }


def _admin_people(defs) -> int | None:
    """行政力 1 に要る公務員の数（admin_power を持つ施設の係数から）。"""
    rates = [f["admin_power"] for f in defs.facilities.values() if f.get("admin_power")]
    return round(1 / max(rates)) if rates else None


def _placement_notes(f) -> str:
    defs = get_game().defs
    notes = []
    if f.get("zone"):
        notes.append(
            gettext("{zone}に指定したマスのみ").format(
                zone=defs.name("messages", "zone_" + f["zone"], display.defs_lang(defs))
            )
        )
    if f.get("site") == "town":  # 町のマスに入る店。数は町の大きさで決まる（回7）
        shops = [
            f"{defs.name('settlements', level, display.defs_lang(defs))} {s['shops']}"
            for level, s in defs.settlements.items()
            if s.get("shops")
        ]
        per = next(
            (s["people_per_shop"] for s in defs.settlements.values() if s.get("people_per_shop")),
            None,
        )
        more = (
            gettext("。住む人 {per} 人ごとに1つまで増える").format(per=f"{per:,.0f}") if per else ""
        )  # FM-70
        notes.append(
            gettext("町のマスに入る（1つの町に{shops}まで{more}）").format(
                shops=gettext("・").join(shops), more=more
            )
        )
    if f.get("coastal"):
        notes.append(gettext("海に面したマスのみ"))
    if f.get("near_capital") is not None:
        notes.append(gettext("首都から {cells} マス以内").format(cells=f["near_capital"]))
    if f.get("max_per_island") is not None and f.get("limit_by_resources"):
        notes.append(
            gettext("1国 {max} か所まで（掘れる鉱業資源が多ければその数まで）").format(
                max=f["max_per_island"]
            )
        )
    elif f.get("max_per_island") is not None:
        notes.append(gettext("1国 {max} か所まで").format(max=f["max_per_island"]))
    return gettext("・").join(notes)

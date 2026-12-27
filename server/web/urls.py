from django.urls import path, register_converter

from server.web import api, founding, mcp, views


class SignedIntConverter:
    regex = "-?[0-9]+"

    def to_python(self, value: str) -> int:
        return int(value)

    def to_url(self, value: int) -> str:
        return str(value)


register_converter(SignedIntConverter, "sint")

urlpatterns = [
    path("", views.top, name="top"),
    path("found/", founding.page, name="found"),
    path("world/", views.world_map, name="world"),
    path("rankings/", views.rankings_page, name="rankings"),
    path("news/", views.news_page, name="news"),
    path("help/", views.help_page, name="help"),
    path("help/hakoniwa/", views.help_hakoniwa_page, name="help_hakoniwa"),
    path("help/start/", views.help_start_page, name="help_start"),
    path("help/ai/", views.help_ai_page, name="help_ai"),
    path("help/chain/", views.help_chain_page, name="help_chain"),
    path("help/fx/", views.help_fx_page, name="help_fx"),
    path("help/topics/", views.help_topics_page, name="help_topics"),
    path("help/topics/<slug:slug>/", views.help_topic_page, name="help_topic"),
    path("terms/", views.terms_page, name="terms"),
    path("islands/<int:island_id>/", views.island_page, name="island"),
    path("islands/<int:island_id>/home/", views.island_home_page, name="home"),
    path("islands/<int:island_id>/log/", views.turn_log, name="turn_log"),
    path("islands/<int:island_id>/economy/", views.economy_page, name="island_economy"),
    path("islands/<int:island_id>/market/", views.market_page, name="island_market"),
    path("islands/<int:island_id>/market/<str:good>/", views.market_good_page, name="market_good"),
    path("islands/<int:island_id>/chain/", views.chain_page, name="island_chain"),
    path("islands/<int:island_id>/facilities/", views.facilities_page, name="island_facilities"),
    path(
        "islands/<int:island_id>/facilities/<int:number>/",
        views.facility_page,
        name="facility_page",
    ),
    path("islands/<int:island_id>/fiscal/", views.fiscal_page, name="island_fiscal"),
    path("islands/<int:island_id>/households/", views.households_page, name="island_households"),
    path("islands/<int:island_id>/finance/", views.finance_page, name="island_finance"),
    path("islands/<int:island_id>/stocks/", views.stocks_page, name="island_stocks"),
    path("islands/<int:island_id>/trade/", views.trade_page, name="island_trade"),
    # 貿易の入口の中のタブ（W-247。中身は JSON API の /trade と同じ）
    path(
        "islands/<int:island_id>/trade/contracts/",
        views.trade_contracts_page,
        name="trade_contracts",
    ),
    path("islands/<int:island_id>/trade/blocs/", views.trade_blocs_page, name="trade_blocs"),
    path("islands/<int:island_id>/trade/fleet/", views.trade_fleet_page, name="trade_fleet"),
    path(
        "islands/<int:island_id>/trade/merchant/",
        views.trade_merchant_page,
        name="trade_merchant",
    ),
    path("islands/<int:island_id>/fx/", views.fx_page, name="island_fx"),
    path("islands/<int:island_id>/politics/", views.politics_page, name="island_politics"),
    path("islands/<int:island_id>/plan/", views.plan_page, name="island_plan"),
    path("islands/<int:island_id>/diplomacy/", views.diplomacy_page, name="island_diplomacy"),
    path("islands/<int:island_id>/military/", views.military_page, name="island_military"),
    path("islands/<int:island_id>/country/", views.country_page, name="island_country"),
    path("islands/<int:island_id>/diary/", views.diary_page, name="diary"),
    path("islands/<int:island_id>/orders/", views.orders_page, name="island_orders"),
    path("islands/<int:island_id>/flag", views.island_flag, name="island_flag"),
    path(
        "islands/<int:island_id>/monuments/<int:number>/image",
        views.monument_image,
        name="monument_image",
    ),
    path("api/defs", api.defs, name="api_defs"),
    path("api/sprites/<str:name>", api.sprite_bundle, name="api_sprite_bundle"),
    path("api/defs/orders", api.order_defs, name="api_order_defs"),
    path("api/me", api.me, name="api_me"),
    path("api/rankings", api.rankings_data, name="api_rankings"),
    path("api/world", api.world, name="api_world"),
    path("api/updates/seen", api.updates_seen, name="api_updates_seen"),
    path("api/news", api.news, name="api_news"),
    path("api/help", api.help_text, name="api_help"),
    path("api/world/shapes", api.world_shapes, name="api_world_shapes"),
    path("api/world/trade", api.world_trade, name="api_world_trade"),
    path("api/world/fleets", api.world_fleets, name="api_world_fleets"),
    path("api/islands/<int:island_id>/map", api.island_map, name="api_island_map"),
    path("api/islands/<int:island_id>/tiles/<sint:x>,<sint:y>", api.tile, name="api_tile"),
    path("api/islands/<int:island_id>/economy", api.economy, name="api_island_economy"),
    path(
        "api/islands/<int:island_id>/economy/overview",
        api.economy_overview,
        name="api_island_economy_overview",
    ),
    path("api/islands/<int:island_id>/market/<str:good>", api.market, name="api_island_market"),
    path(
        "api/islands/<int:island_id>/facilities/<int:number>/book",
        api.facility_book,
        name="api_facility_book",
    ),
    path(
        "api/islands/<int:island_id>/facilities/<int:number>",
        api.facility,
        name="api_facility",
    ),
    path("api/islands/<int:island_id>/finance", api.finance, name="api_island_finance"),
    path("api/islands/<int:island_id>/stocks", api.stocks, name="api_island_stocks"),
    path("api/islands/<int:island_id>/trade", api.trade, name="api_island_trade"),
    path("api/islands/<int:island_id>/fx", api.fx, name="api_island_fx"),
    path("api/islands/<int:island_id>/politics", api.island_politics, name="api_island_politics"),
    path("api/islands/<int:island_id>/plan", api.island_plan, name="api_island_plan"),
    path(
        "api/islands/<int:island_id>/military",
        api.island_military,
        name="api_island_military",
    ),
    path(
        "api/islands/<int:island_id>/diplomacy",
        api.island_diplomacy,
        name="api_island_diplomacy",
    ),
    path("api/islands/<int:island_id>/country", api.island_country, name="api_island_country"),
    path("api/islands/<int:island_id>/summary", api.summary, name="api_island_summary"),
    path("api/islands/<int:island_id>/changes", api.changes, name="api_island_changes"),
    path("api/islands/<int:island_id>/log", api.turn_log, name="api_island_log"),
    path("api/islands/<int:island_id>/facilities", api.facilities, name="api_island_facilities"),
    path("api/islands/<int:island_id>/fiscal", api.fiscal, name="api_island_fiscal"),
    path(
        "api/islands/<int:island_id>/households",
        api.households,
        name="api_island_households",
    ),
    path("api/islands/<int:island_id>/market", api.market_table, name="api_island_market_table"),
    path("api/islands/<int:island_id>/chain", api.chain, name="api_island_chain"),
    path("api/islands/<int:island_id>/orders", api.orders, name="api_orders"),
    path("api/islands/<int:island_id>/orders/check", api.check, name="api_order_check"),
    path("api/islands/<int:island_id>/orders/items", api.order_items, name="api_order_items"),
    path(
        "api/islands/<int:island_id>/orders/items/<int:order_id>",
        api.order_item,
        name="api_order_item",
    ),
    path(
        "api/islands/<int:island_id>/orders/sequence",
        api.order_sequence,
        name="api_order_sequence",
    ),
    path("api/founding/cells", founding.world_cells, name="api_founding_cells"),
    path("api/founding/random-shape", founding.random_shape, name="api_founding_shape"),
    path("api/founding/terrain", founding.terrain, name="api_founding_terrain"),
    path("api/founding", founding.found, name="api_founding"),
    path("mcp", mcp.endpoint, name="mcp"),  # AI 用の鍵で入る MCP のつなぎ先
]

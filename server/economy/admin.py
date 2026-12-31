from django.contrib import admin

from server.economy import models as m
from server.world.admin_base import KeepRowsAdmin


@admin.register(m.Account)
class AccountAdmin(KeepRowsAdmin):
    list_display = ["island", "name", "balance"]
    list_filter = ["island"]
    search_fields = ["name"]
    kept_because = "勘定は消せません。帳簿の合計が合わなくなり、次のターンの計算が止まるためです"


@admin.register(m.Bond)
class BondAdmin(KeepRowsAdmin):
    list_display = ["island", "number", "issued", "term", "rate", "face"]
    list_filter = ["island"]
    kept_because = "国債は消せません。持ち手の残高だけが帳簿に残り、償還されなくなるためです"


@admin.register(m.Loan)
class LoanAdmin(KeepRowsAdmin):
    list_display = ["island", "number", "lender", "borrower", "purpose", "principal", "rate"]
    list_filter = ["island", "purpose"]
    kept_because = "融資は消せません。残高だけが帳簿に残り、返されなくなるためです"


@admin.register(m.MarketRecord)
class MarketRecordAdmin(admin.ModelAdmin):
    list_display = ["island", "turn", "good", "price", "volume", "demand", "supply"]
    list_filter = ["island", "good"]


@admin.register(m.BlocMarketRecord)
class BlocMarketRecordAdmin(admin.ModelAdmin):
    list_display = [
        "world",
        "turn",
        "bloc",
        "good",
        "currency",
        "price",
        "volume",
        "demand",
        "supply",
    ]
    list_filter = ["world", "bloc", "good"]


@admin.register(m.FacilityBook)
class FacilityBookAdmin(admin.ModelAdmin):
    list_display = ["island", "turn", "facility", "deposit", "debt", "inventory"]
    list_filter = ["island"]

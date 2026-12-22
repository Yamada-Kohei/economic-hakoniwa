import random

from django.contrib import admin, messages
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.shortcuts import redirect

from server.orders.models import Order
from server.turns.services import TurnError, run_turn
from server.world import models as m
from server.world.services import create_sample_island, get_or_create_world

# 試し遊び・テスト用に、管理画面からまとめて進めるターン数
TURNS_AT_ONCE = 10


@admin.register(m.World)
class WorldAdmin(admin.ModelAdmin):
    list_display = ["__str__", "next_turn_at", "paused", "updating_since"]
    readonly_fields = ["turn", "seed", "updating_since", "packs"]
    fields = ["turn", "seed", "next_turn_at", "paused", "updating_since", "packs", "ext"]
    actions = ["advance_turn", "advance_turns"]

    def get_actions(self, request):
        # 「選択された世界の削除」は「今すぐ1ターン進める」のすぐ上に並び、押し間違えると世界ごと
        # 消えるので、一覧の操作から外す（消すときは世界の画面の「削除」から）
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    @admin.action(description="今すぐ1ターン進める")
    def advance_turn(self, request, queryset):
        try:
            result = run_turn(force=True)
        except TurnError as e:
            self.message_user(request, str(e), messages.ERROR)
            return
        self.message_user(request, result.message)

    @admin.action(description=f"今すぐ{TURNS_AT_ONCE}ターン進める（テスト用）")
    def advance_turns(self, request, queryset):
        """1ターンずつ続けて進める（ターンごとにバックアップを取る）。途中で失敗したら、
        そこで止めて、何ターン進んだかを出す。失敗したターンは何も書かれない。"""
        done, seconds = 0, 0.0
        for _ in range(TURNS_AT_ONCE):
            try:
                result = run_turn(force=True)
            except Exception as e:  # 原因はログと管理者へのメールに残っている（run_turn）
                turn = m.World.objects.order_by("id").values_list("turn", flat=True).first()
                self.message_user(
                    request,
                    f"{done} ターン進めたところで止まりました（ターン {turn}）: {e}",
                    messages.ERROR,
                )
                return
            done += 1
            seconds += result.seconds
        self.message_user(
            request, f"{done} ターン進めました（ターン {result.turn}、{seconds:.1f} 秒）"
        )


class TileInline(admin.TabularInline):
    model = m.Tile
    extra = 0
    fields = ["x", "y", "terrain", "population", "zone", "pollution"]
    readonly_fields = ["x", "y"]
    show_change_link = True

    def get_queryset(self, request):
        # 1024 マスすべては重いので、陸地と浅瀬だけ並べる
        return super().get_queryset(request).exclude(terrain="sea")


@admin.register(m.Island)
class IslandAdmin(admin.ModelAdmin):
    """島の管理。放置された国（命令が途絶えた国）は自動で消さず、ここの「命令が途絶えたターン数」と
    「最後のログイン」を見て、休止中にする・無人の島にする（持ち主を外す）を管理者が選ぶ。"""

    list_display = [
        "name",
        "owner",
        "wx",
        "wy",
        "inactive",
        "idle_turns",
        "last_login",
        "created_at",
    ]
    list_filter = ["inactive"]
    search_fields = ["name"]
    actions = ["make_inactive", "make_active", "release_owner"]

    # 島を消すと、貿易圏・外貨・融通・契約の相手がいなくなり、次のターンの計算が止まる（W-372）。
    # 世界を消すときは島も一緒に消えるので、消す権限は残し、島の一覧と画面の「削除」だけを閉じる
    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    def change_view(self, request, object_id, form_url="", extra_context=None):
        context = {**(extra_context or {}), "show_delete": False}
        return super().change_view(request, object_id, form_url, context)

    def delete_view(self, request, object_id, extra_context=None):
        self.message_user(
            request,
            "島は消せません。貿易や外貨の相手がいなくなり、次のターンの計算が止まるためです。"
            "代わりに、島の一覧の操作で休止中にするか、無人の島にしてください",
            messages.ERROR,
        )
        return redirect("admin:world_island_change", object_id)

    def get_queryset(self, request):
        # 命令を最後に実行したターン（実行済みの命令がなければ空）
        return (
            super()
            .get_queryset(request)
            .select_related("owner", "world")
            .annotate(
                last_order_turn=Subquery(
                    Order.objects.filter(island=OuterRef("pk"), executed_turn__isnull=False)
                    .order_by("-executed_turn")
                    .values("executed_turn")[:1]
                )
            )
        )

    @admin.display(description="命令が途絶えたターン数", ordering="last_order_turn")
    def idle_turns(self, obj) -> int:
        """最後に命令を実行したターン（なければ建国のターン）から、いまのターンまで。"""
        since = obj.last_order_turn or (obj.ext or {}).get("founded_turn") or 0
        return max(0, obj.world.turn - since)

    @admin.display(description="最後のログイン", ordering="owner__last_login")
    def last_login(self, obj):
        return obj.owner.last_login if obj.owner else None

    @admin.action(
        description="選んだ島を休止中にする（条約や戦争は残る。休止中の島とは停戦と、相手が払う賠償のない講和だけ結べる）"
    )
    def make_inactive(self, request, queryset):
        at_war = self._at_war(queryset)
        n = self._set_inactive(queryset, True)
        self.message_user(request, f"{n} 島を休止中にしました")
        if at_war:
            self.message_user(
                request,
                f"戦争中・停戦中の島が含まれています（{'・'.join(at_war)}）。休止中の島は兵を動かせず"
                "守れません。相手の国が提案すれば、留守を預かる政府が停戦と、休止中の島が払う賠償のない"
                "講和だけは受けます。そのほかの条約は休止を解いてから結びます",
                messages.WARNING,
            )

    @staticmethod
    def _at_war(queryset) -> list[str]:
        """戦争中・停戦中の島の名前（休止にする前の確かめ）。"""
        names = []
        for island in queryset.select_related("world"):
            wars = ((island.world.ext or {}).get("diplomacy") or {}).get("wars", [])
            for w in wars:
                if w.get("state") in ("war", "ceasefire") and island.id in (
                    w.get("attacker"),
                    w.get("defender"),
                ):
                    names.append(island.name)
                    break
        return names

    @admin.action(description="選んだ島の休止を解く")
    def make_active(self, request, queryset):
        n = self._set_inactive(queryset, False)
        self.message_user(request, f"{n} 島の休止を解きました")

    @staticmethod
    @transaction.atomic
    def _set_inactive(queryset, inactive: bool) -> int:
        """実際に切り替えた島のターンを残す。同じ操作の繰り返しでは起点を動かさない。"""
        # ターン更新も ext 全体を書き戻すため、同じ順序で世界→島の鎖を取る。
        world_ids = set(queryset.values_list("world_id", flat=True))
        worlds = {
            world.pk: world
            for world in m.World.objects.filter(pk__in=world_ids).order_by("pk").select_for_update()
        }
        count = 0
        for island in queryset.select_related("world").select_for_update(of=("self",)):
            if island.inactive == inactive:
                continue
            island.inactive = inactive
            island.ext = dict(island.ext or {})
            island.ext["inactive_from" if inactive else "resumed_turn"] = worlds[
                island.world_id
            ].turn
            island.save(update_fields=["inactive", "ext"])
            count += 1
        return count

    @admin.action(description="選んだ島を無人の島にする（持ち主を外す。島は残る）")
    def release_owner(self, request, queryset):
        n = queryset.exclude(owner=None).update(owner=None)
        self.message_user(request, f"{n} 島の持ち主を外しました")

    def get_fields(self, request, obj=None):
        if obj is None:
            return ["name", "owner"]
        return [
            "name",
            "owner",
            "wx",
            "wy",
            "size",
            "capital_x",
            "capital_y",
            "resources",
            "regime",
            "names",
            "inactive",
            "ext",
        ]

    def get_readonly_fields(self, request, obj=None):
        return ["wx", "wy", "size", "capital_x", "capital_y"] if obj else []

    def get_inlines(self, request, obj):
        return [TileInline] if obj else []

    def save_model(self, request, obj, form, change):
        if change:
            super().save_model(request, obj, form, change)
            return
        # 新しい島: 空いている区画に、ランダムな形・資源・体制で建国した島を作る
        created = create_sample_island(
            get_or_create_world(), obj.name, random.Random(), owner=obj.owner
        )
        obj.pk = created.pk
        obj.refresh_from_db()


@admin.register(m.Tile)
class TileAdmin(admin.ModelAdmin):
    list_display = ["island", "x", "y", "terrain", "population", "zone", "pollution"]
    list_filter = ["terrain", "zone"]


@admin.register(m.Facility)
class FacilityAdmin(admin.ModelAdmin):
    list_display = ["island", "number", "kind", "x", "y", "owner", "built", "workers", "status"]
    list_filter = ["kind", "built", "owner"]
    search_fields = ["name"]


@admin.register(m.Stock)
class StockAdmin(admin.ModelAdmin):
    list_display = ["island", "facility", "good", "made_turn", "quantity"]
    list_filter = ["good"]


@admin.register(m.StatRecord)
class StatRecordAdmin(admin.ModelAdmin):
    list_display = ["island", "turn", "name", "value"]
    list_filter = ["name"]

from django.contrib import admin
from django.http import Http404, HttpResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html

from server.feedback.models import BugReport, ReportShot

# 管理画面では送られた中身を読むだけにして、状態・本人への返事・管理者用のメモを扱う
SHOWN = [
    "user",
    "island",
    "world_turn",
    "kind",
    "text",
    "url",
    "version",
    "via",
    "context",
    "created_at",
    "replied_at",
    "screenshot",
]


@admin.register(BugReport)
class BugReportAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "status",
        "kind",
        "short_text",
        "user",
        "island",
        "version",
        "has_shot",
        "created_at",
    ]
    list_display_links = ["id", "short_text"]
    list_editable = ["status"]
    list_filter = ["status", "kind", "via", "version"]
    search_fields = ["text", "reply", "note", "url", "user__username"]
    date_hierarchy = "created_at"
    fields = [*SHOWN, "status", "reply", "note"]
    readonly_fields = SHOWN
    actions = ["mark_working", "mark_done"]

    def has_add_permission(self, request) -> bool:
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("shot")

    def get_urls(self):
        # 画面の写真は管理者だけが、この道で受け取る（画面には貼り込まない）
        return [
            path(
                "<int:object_id>/shot/",
                self.admin_site.admin_view(self.shot_view),
                name="feedback_bugreport_shot",
            ),
            *super().get_urls(),
        ]

    def shot_view(self, request, object_id):
        report = self.get_object(request, str(object_id))
        if report is None or not self.has_view_or_change_permission(request, report):
            raise Http404
        try:
            shot: ReportShot = report.shot
        except ReportShot.DoesNotExist:
            raise Http404 from None
        response = HttpResponse(bytes(shot.data), content_type=shot.content_type)
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "default-src 'none'"
        response["Cache-Control"] = "private, max-age=3600"
        return response

    @admin.display(description="画面の写真")
    def screenshot(self, obj):
        try:
            shot = obj.shot
        except ReportShot.DoesNotExist:
            return "なし"
        url = reverse("admin:feedback_bugreport_shot", args=[obj.pk])
        return format_html(
            '<a href="{0}" target="_blank">'
            '<img src="{0}" alt="" style="max-width:480px;max-height:480px"></a>'
            "<br>{1}×{2}（{3} KB）",
            url,
            shot.width,
            shot.height,
            len(shot.data) // 1024,
        )

    @admin.display(description="写真", boolean=True)
    def has_shot(self, obj) -> bool:
        return hasattr(obj, "shot")

    def change_view(self, request, object_id, form_url="", extra_context=None):
        if request.method == "GET":
            obj = self.get_object(request, object_id)
            if obj is not None and self.has_view_or_change_permission(request, obj):
                # 一覧を開いただけでは読んだことにせず、ほかの状態を上書きしない
                BugReport.objects.filter(pk=obj.pk, status="new").update(status="read")
        return super().change_view(request, object_id, form_url, extra_context)

    def save_model(self, request, obj, form, change) -> None:
        if "reply" in form.changed_data:
            obj.replied_at = timezone.now() if obj.reply else None
        super().save_model(request, obj, form, change)

    @admin.display(description="何が起きたか")
    def short_text(self, obj) -> str:
        return obj.text[:60]

    @admin.action(description="選んだ報告を「対応中」にする")
    def mark_working(self, request, queryset):
        queryset.update(status="working")

    @admin.action(description="選んだ報告を「済み」にする")
    def mark_done(self, request, queryset):
        queryset.update(status="done")

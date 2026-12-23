"""管理画面の部品（島の今の状態の表で使う）。"""

from django.contrib import admin, messages
from django.shortcuts import redirect


class KeepRowsAdmin(admin.ModelAdmin):
    """行を消せない表の管理（UI-40）。島の今の状態の行が 1 つ欠けると、次のターンの計算が止まるか、
    相手のない残高が帳簿に残る。

    世界を消すときは一緒に消え、そのときこの表の消す権限も見られる。だから権限は残し、一覧の操作と
    1 行の画面の「削除」だけを閉じる。
    """

    kept_because = ""  # 消せないわけと、代わりの操作（番地を直に開いたときに出す）

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions

    def change_view(self, request, object_id, form_url="", extra_context=None):
        context = {**(extra_context or {}), "show_delete": False}
        return super().change_view(request, object_id, form_url, context)

    def delete_view(self, request, object_id, extra_context=None):
        self.message_user(request, self.kept_because, messages.ERROR)
        return redirect(f"admin:{self.opts.app_label}_{self.opts.model_name}_change", object_id)

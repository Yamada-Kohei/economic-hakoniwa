"""不具合・要望の報告の JSON API。送れるのはログインした人（画面と AI の入り口で同じ）。

POST /api/bug-reports  {"text", "kind"?, "url"?, "client"?, "screenshot"?}
  → 201 {"id": 報告番号, ...}
  screenshot は画面の写真 1 枚（PNG か JPEG の base64。3MB・縦横 4096 まで）。
GET  /api/bug-reports  自分が送った報告の一覧（状態・返事・返事を書いた時刻つき）
書き込み（POST）には、ほかの API と同じく Django の CSRF の印が要る（AI 用の鍵は要らない）。

Steam 版の口（ログインなし・CSRF なし。遊んでいる機械ごとの印 install で歯止めをかける）:
POST /api/steam/bug-reports
  {"text", "kind"?, "install", "version"?, "client"?, "screenshot"?} → 201 {"id", "message"}
GET  /api/steam/bug-reports?install=…  その install が送った報告の状態と返事（上の GET と同じ形）
"""

from __future__ import annotations

from typing import Any

from django.http import JsonResponse
from django.utils.translation import gettext
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from server import jsonbody
from server.accounts.clientip import client_ip
from server.feedback import services
from server.feedback.models import BugReport

JSON = {"json_dumps_params": {"ensure_ascii": False}}
LIST_MAX = 50


def _json(data: Any, status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, **JSON)


def _error(text: str, status: int) -> JsonResponse:
    return _json({"error": text}, status=status)


def _read_json(request) -> dict[str, Any]:
    """本文を JSON の辞書として読む（写真の base64 が入るので BODY_MAX まで）。

    Django の request.body は DATA_UPLOAD_MAX_MEMORY_SIZE（2.5MB）で断るので、この口だけ自分で
    読む。長さの印がない送り方でも、上限を 1 バイト超えたところで読むのをやめる。
    """
    try:
        if int(request.META.get("CONTENT_LENGTH") or 0) > services.BODY_MAX:
            raise OverflowError
        # MCP の中の呼び出し（server/web/mcp.py の call）は、読み終えた本文を _body に置いて渡す
        raw = getattr(request, "_body", None)
        if raw is None:
            raw = request.read(services.BODY_MAX + 1)
        if len(raw) > services.BODY_MAX:
            raise OverflowError
    except OverflowError:
        raise services.ReportError(
            gettext("本文が大きすぎます（画面の写真は 3MB まで）"), 413
        ) from None
    except ValueError:
        raise services.ReportError(gettext("JSON で送ってください")) from None
    try:
        data = jsonbody.loads(raw or b"{}")
    except ValueError:
        raise services.ReportError(gettext("JSON で送ってください")) from None
    if not isinstance(data, dict):
        raise services.ReportError(gettext("JSON で送ってください"))
    return data


@require_http_methods(["GET", "POST"])
def bug_reports(request):
    if not request.user.is_authenticated:
        return _error(gettext("ログインしてください"), 403)
    if request.method == "GET":
        rows = BugReport.objects.filter(user=request.user)[:LIST_MAX]
        return _json({"reports": [services.view(r) for r in rows]})
    try:
        data = _read_json(request)
    except services.ReportError as e:
        return _error(e.text, e.status)
    text, kind, url = data.get("text", ""), data.get("kind", ""), data.get("url", "")
    if not all(isinstance(v, str) for v in (text, kind, url)):
        return _error(gettext("text・kind・url は文字列で送ってください"), 400)
    via = str(data.get("via") or ("api" if getattr(request, "api_key", None) else "web"))
    try:
        report = services.submit(
            request.user,
            text,
            kind,
            url,
            data.get("client"),
            via=via,
            screenshot=data.get("screenshot"),
        )
    except services.ReportError as e:
        return _error(e.text, e.status)
    return _json(
        {
            "id": report.pk,
            "message": gettext("ありがとうございます。報告番号は {number} です").format(
                number=report.pk
            ),
            "version": report.version,
        },
        status=201,
    )


@csrf_exempt
@require_http_methods(["GET", "POST"])
def steam_bug_reports(request):
    """Steam 版の口。ログインも CSRF の印も要らない（ブラウザからの送りではないので）。"""
    if request.method == "GET":
        try:
            install = services.check_install(request.GET.get("install"))
        except services.ReportError as e:
            return _error(e.text, e.status)
        rows = BugReport.objects.filter(via="steam", context__install=install)[:LIST_MAX]
        return _json({"reports": [services.view(r) for r in rows]})
    try:
        data = _read_json(request)
    except services.ReportError as e:
        return _error(e.text, e.status)
    text, kind = data.get("text", ""), data.get("kind", "")
    if not all(isinstance(v, str) for v in (text, kind)):
        return _error(gettext("text・kind は文字列で送ってください"), 400)
    try:
        report = services.submit_steam(
            text,
            kind,
            data.get("install"),
            data.get("version"),
            data.get("client"),
            data.get("screenshot"),
            client_ip(request),
        )
    except services.ReportError as e:
        return _error(e.text, e.status)
    return _json(
        {
            "id": report.pk,
            "message": gettext("ありがとうございます。報告番号は {number} です").format(
                number=report.pk
            ),
        },
        201,
    )

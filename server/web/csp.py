"""通常の HTML 画面の Content-Security-Policy（CSP）。

画像応答（国旗・記念碑）には、views.py が自分で厳しい CSP を付けている。ここは、その外の
HTML 画面に付ける方。XSS（外から入り込んだ文字がスクリプトとして動くこと）が起きても、
読み込み元を絞って被害を小さくする、二重目の守り。

段階（環境変数 HAKONIWA_CSP。server/settings.py）:

1. report-only（既定）: Content-Security-Policy-Report-Only を付ける。何も止めず、違反だけを
   ブラウザが /csp-report/ へ送り、`hakoniwa.csp` として標準エラー（本番は journal）に残す。
2. enforce: Content-Security-Policy を付けて違反を止める。1 で本物の違反が出ないと確かめてから。
3. off: 付けない（問題が出たときの退避）。

決まり:
- script-src は 'self' だけ。インラインのスクリプトは置かない（置くと止まる）。外のファイルにする。
  データを渡すだけの `<script type="application/json">`（json_script）は動かさないので対象外。
- style-src には 'unsafe-inline' が要る（画面のあちこちで style 属性を使い、JS も style を書く）。
  スクリプトを止めるのが本題なので、ここは許す。
- 画像は data: と blob: も許す（島の絵は SVG を data: で渡す）。
- 記録に接続元の IP は書かない（アクセスは記録しない 10-26 の決まり）。URL の問い合わせは捨てる。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

logger = logging.getLogger("hakoniwa.csp")

REPORT_PATH = "/csp-report/"

POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "font-src 'self'",
        "connect-src 'self'",
        "worker-src 'self'",
        "manifest-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        # X-Frame-Options: DENY（Django の既定）と同じ
        "frame-ancestors 'none'",
        f"report-uri {REPORT_PATH}",
    ]
)

_HEADERS = {
    "report-only": "Content-Security-Policy-Report-Only",
    "enforce": "Content-Security-Policy",
}


class ContentSecurityPolicyMiddleware:
    """HTML の応答に CSP を付ける。すでに自分で付けている応答（画像）は変えない。"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        name = _HEADERS.get(getattr(settings, "HAKONIWA_CSP", "report-only"))
        if (
            name is None
            or response.has_header("Content-Security-Policy")
            or response.has_header(name)
            or not response.get("Content-Type", "").startswith("text/html")
        ):
            return response
        response[name] = POLICY
        return response


# 違反の記録の出しすぎを防ぐ（1 プロセス・1 分あたりの上限）。壊れた画面や悪意ある送り手が
# journal をあふれさせないための歯止めで、数え漏れがあってもよい。
_MAX_BODY = 8192
_MAX_LOGS_PER_MINUTE = 30
_lock = threading.Lock()
_window = {"minute": 0, "count": 0}


def _allow_log() -> bool:
    minute = int(time.time() // 60)
    with _lock:
        if _window["minute"] != minute:
            _window["minute"], _window["count"] = minute, 0
        _window["count"] += 1
        return _window["count"] <= _MAX_LOGS_PER_MINUTE


def _clean(value: object, limit: int = 200) -> str:
    """記録に書く値: 文字列だけ、URL は問い合わせ・断片を捨て、改行や制御文字を除く。"""
    if not isinstance(value, str):
        return ""
    if "://" in value:
        parts = urlsplit(value)
        value = f"{parts.scheme}://{parts.netloc}{parts.path}"
    return "".join(c if c.isprintable() else " " for c in value)[:limit]


@csrf_exempt
@require_POST
def report(request):
    """ブラウザが送る違反の報告（application/csp-report か application/json）を記録する。"""
    if len(request.body) <= _MAX_BODY and _allow_log():
        try:
            data = json.loads(request.body)
            body = data.get("csp-report") if isinstance(data, dict) else None
            if isinstance(body, dict):
                logger.warning(
                    "violation %s: blocked=%s document=%s source=%s:%s",
                    _clean(body.get("effective-directive") or body.get("violated-directive")),
                    _clean(body.get("blocked-uri")),
                    _clean(body.get("document-uri")),
                    _clean(body.get("source-file")),
                    _clean(str(body.get("line-number", "")), 10),
                )
        except ValueError:
            pass
    return HttpResponse(status=204)

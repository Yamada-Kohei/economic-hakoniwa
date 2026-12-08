"""検索エンジン向けのサイトマップ（/sitemap.xml）。

公開している固定ページと、全ての島の公開ページ（地図）の URL を並べる。
サイトが検索エンジンにまだ知られていない状態だったので、発見の入口として置く。
"""

from __future__ import annotations

from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.urls import reverse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET

from server.world.models import Island

# (URL 名, 更新の目安, 優先度)。ログインなしで読める固定ページだけを並べる。
# 建国（found）はログインの画面へ転送されるので入れない（転送される URL は検索エンジンが嫌う）。
STATIC_PAGES = [
    ("top", "daily", "1.0"),
    ("world", "daily", "0.8"),
    ("rankings", "daily", "0.8"),
    ("news", "daily", "0.7"),
    ("help", "weekly", "0.6"),
    ("help_hakoniwa", "weekly", "0.5"),
    ("help_start", "weekly", "0.6"),
    ("help_ai", "weekly", "0.5"),
    ("help_chain", "weekly", "0.5"),
    ("help_fx", "weekly", "0.5"),
    ("terms", "monthly", "0.3"),
]


@require_GET
@cache_control(public=True, max_age=3600)
def sitemap(request) -> HttpResponse:
    urls = [
        (request.build_absolute_uri(reverse(name)), changefreq, priority)
        for name, changefreq, priority in STATIC_PAGES
    ]
    urls += [
        (request.build_absolute_uri(reverse("island", args=[island_id])), "daily", "0.6")
        for island_id in Island.objects.order_by("id").values_list("id", flat=True)
    ]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc, changefreq, priority in urls:
        lines.append(
            f"<url><loc>{escape(loc)}</loc>"
            f"<changefreq>{changefreq}</changefreq>"
            f"<priority>{priority}</priority></url>"
        )
    lines.append("</urlset>")
    return HttpResponse("\n".join(lines), content_type="application/xml")

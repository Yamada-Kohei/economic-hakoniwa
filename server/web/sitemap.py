"""検索エンジン向けのサイトマップ（/sitemap.xml）と robots.txt（UI-113）。

公開している固定ページ、手引きの話題ごとのページ、紹介文のある国の紹介、掲示板のスレッドの URL を
並べる。サイトが検索エンジンにまだ知られていない状態だったので、発見の入口として置く。
検索に載せない画面（server/web/context.py の search_noindex。島の地図・市場・施設など）は並べない。
中身が変わった時刻（lastmod）は、記録のある物（国の紹介・スレッド）だけに書く。検索エンジンは、
実際と合わない時刻が混じると、そのサイトの時刻を全部信じなくなる。
robots.txt はサイトマップの場所を教え、ログインの画面や POST だけの受け口など、
検索に出しても意味のない所を読みに来ないよう頼む。
"""

from __future__ import annotations

from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.urls import reverse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

from server.board.models import Thread
from server.country import services as country_services
from server.web import help_topics

# (URL 名, 更新の目安, 優先度)。ログインなしで読める固定ページだけを並べる。
# 建国（found）はログインの画面へ転送されるので入れない（転送される URL は検索エンジンが嫌う）。
STATIC_PAGES = [
    ("top", "daily", "1.0"),
    ("world", "daily", "0.8"),
    ("rankings", "daily", "0.8"),
    ("news", "daily", "0.7"),
    ("board", "daily", "0.6"),
    ("hall", "daily", "0.5"),
    ("help_topics", "weekly", "0.6"),
    ("help_hakoniwa", "weekly", "0.5"),
    ("help_start", "weekly", "0.6"),
    ("help_ai", "weekly", "0.5"),
    ("help_chain", "weekly", "0.5"),
    ("help_fx", "weekly", "0.5"),
    ("terms", "monthly", "0.3"),
]
MAX_THREADS = 1000  # 並べる掲示板のスレッドの数（書き込みの新しい順）


@require_safe
@cache_control(public=True, max_age=3600)
def sitemap(request) -> HttpResponse:
    pages = [
        (reverse(name), changefreq, priority, None) for name, changefreq, priority in STATIC_PAGES
    ]
    pages += [
        (reverse("help_topic", args=[topic.slug]), "weekly", "0.6", None)
        for topic in help_topics.TOPICS
    ]
    countries = country_services.introduced().order_by("island_id")
    pages += [
        (reverse("island_country", args=[island_id]), "daily", "0.5", updated_at)
        for island_id, updated_at in countries.values_list("island_id", "updated_at")
    ]
    threads = Thread.objects.filter(hidden=False).order_by("-updated_at", "-id")
    pages += [
        (reverse("board_thread", args=[thread_id]), "daily", "0.4", updated_at)
        for thread_id, updated_at in threads.values_list("id", "updated_at")[:MAX_THREADS]
    ]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for path, changefreq, priority, updated_at in pages:
        changed = updated_at.isoformat(timespec="seconds") if updated_at else ""
        lines.append(
            f"<url><loc>{escape(request.build_absolute_uri(path))}</loc>"
            f"{f'<lastmod>{changed}</lastmod>' if changed else ''}"
            f"<changefreq>{changefreq}</changefreq>"
            f"<priority>{priority}</priority></url>"
        )
    lines.append("</urlset>")
    return HttpResponse("\n".join(lines), content_type="application/xml")


# robots.txt で読みに来ないよう頼む所。ログインの画面とログインへ転送される所（建国・公電）、
# POST だけの受け口（MCP・CSP の報告・表示言語の切り替え）。島の画面の地図などが読む /api/ は、
# 検索エンジンが画面を組み立てるのに要るので外さない。
ROBOTS_DISALLOW = (
    "/accounts/",
    "/found/",
    "/letters/",
    "/mcp",
    "/csp-report/",
    "/i18n/",
)


@require_safe
@cache_control(public=True, max_age=3600)
def robots_txt(request) -> HttpResponse:
    """検索エンジン向けの robots.txt（UI-113）。全部を読んでよいとし、サイトマップの場所を教える。

    公開サーバーでもこの内容がそのまま返る（Cloudflare は何も足さない。2026-12-19 に確かめた）。
    """
    lines = ["User-agent: *"]
    lines += [f"Disallow: {path}" for path in ROBOTS_DISALLOW]
    lines += ["", f"Sitemap: {request.build_absolute_uri('/sitemap.xml')}"]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")

"""手引き（/help/ など）を、見出しごとの文字にして返す（画面の外から読むため）。

AI 用の道具 guide（mcp.py）と同じ手引きのページを元にする。Steam 版（Godot）の画面は、
HTML を描かずに、ここで切った見出しと段落を自分の部品で並べる。"""

from __future__ import annotations

import html
import re
from typing import Any

from django.http import HttpRequest
from django.urls import reverse
from django.utils.translation import gettext_lazy

# (which, URL の名前, 表に出す名前)。順は手引きの一覧（help_guides.html）と同じ。
PAGES = (
    ("start", "help_start", gettext_lazy("入門")),
    ("general", "help", gettext_lazy("詳しい仕組み")),
    ("chain", "help_chain", gettext_lazy("産業のつながり")),
    ("fx", "help_fx", gettext_lazy("為替の効き方")),
    ("ai", "help_ai", gettext_lazy("AI で遊ぶ")),
    ("hakoniwa", "help_hakoniwa", gettext_lazy("箱庭民向け")),
)
_MARK = "\x00"


def page_list() -> list[dict[str, str]]:
    return [
        {"which": which, "title": str(title), "path": reverse(name)} for which, name, title in PAGES
    ]


def _plain(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment)).split())


def sections(page: str) -> list[dict[str, Any]]:
    """ページの <main> を {level, heading, text}（text は段落ごとに改行）の並びにする。
    見出しの前の文は heading が空の 1 つ目になる。表のセルは字下げ（タブ）で区切る。"""
    body = re.search(r"(?is)<main\b[^>]*>(.*)</main>", page)
    page = body.group(1) if body else page
    page = re.sub(r"(?is)<(script|style|nav|summary)\b.*?</\1>", "", page)
    page = re.sub(r'(?is)<a\b[^>]*target="_blank"[^>]*>.*?</a>', "", page)  # 図の「拡大して見る」
    page = re.sub(
        r"(?is)<h([1-4])\b[^>]*>(.*?)</h\1>",
        lambda m: f"\n{_MARK}{m.group(1)}{_MARK}{_plain(m.group(2))}\n",
        page,
    )
    page = re.sub(r"(?i)<li\b[^>]*>", "\n・", page)
    page = re.sub(
        r"(?i)<br\s*/?>|</(p|div|li|tr|table|section|dt|dd|figure|figcaption)>", "\n", page
    )
    page = re.sub(r"(?i)</t[dh]>", "\t", page)
    out: list[dict[str, Any]] = [{"level": 0, "heading": "", "lines": []}]
    for raw in page.splitlines():
        if raw.startswith(_MARK):
            _, level, heading = raw.split(_MARK, 2)
            out.append({"level": int(level), "heading": heading, "lines": []})
            continue
        line = _plain(raw.replace("\t", "\x01")).replace("\x01", "\t").strip(" \t")
        if line:
            out[-1]["lines"].append(line)
    return [
        {"level": s["level"], "heading": s["heading"], "text": "\n".join(s["lines"])}
        for s in out
        if s["heading"] or s["lines"]
    ]


def help_data(request: HttpRequest, which: str | None) -> dict[str, Any] | None:
    """which の手引き（見出しごと）。知らない which は None。"""
    from django.urls import resolve

    for key, name, title in PAGES:
        if key == which:
            path = reverse(name)
            response = resolve(path).func(request)
            content = response.content.decode()
            return {
                "which": key,
                "title": str(title),
                "path": path,
                "pages": page_list(),
                "sections": sections(content),
            }
    return None

"""手引き（/help/ など）を、見出しごとの段落と表にして返す（画面の外から読むため）。

AI 用の道具 guide（mcp.py）と同じ手引きのページを元にする。Steam 版（Godot）の画面は、
HTML を描かずに、ここで切った見出し・段落・表を自分の部品で並べる。"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Any

from django.http import HttpRequest
from django.urls import resolve, reverse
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
_SKIP = {
    "script",
    "style",
    "nav",
    "summary",
}  # 中身を文字にしない（目次・図の「文字で読む」の見出し）
_BREAK = {"p", "div", "section", "ul", "ol", "dl", "figure", "figcaption", "br", "details", "aside"}
_HEADINGS = {"h1", "h2", "h3", "h4"}


def page_list() -> list[dict[str, str]]:
    return [
        {"which": which, "title": str(title), "path": reverse(name)} for which, name, title in PAGES
    ]


def _squash(parts: list[str]) -> str:
    return " ".join("".join(parts).split())


class _Reader(HTMLParser):
    """手引きのページの <main> を、見出しで区切った段落・表の並びにする。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.sections: list[dict[str, Any]] = [{"level": 0, "heading": "", "blocks": []}]
        self._has_main = False
        self._in_main = False
        self._skip: list[str] = []  # 読み飛ばしている要素の名前（入れ子の数え）
        self._text: list[str] = []
        self._kind = "p"  # 今ためている文の種類（p・li・dt）
        self._heading: int | None = None
        self._table: dict[str, Any] | None = None
        self._row: list[tuple[str, bool]] | None = None
        self._cell: list[str] | None = None
        self._cell_head = False
        self._caption = False

    @property
    def _on(self) -> bool:
        """本文の中か（main が無いページは全部）。"""
        return (self._in_main or not self._has_main) and not self._skip

    def read(self, page: str) -> None:
        self._has_main = "<main" in page
        self.feed(page)
        self.close()
        self._flush()

    def _add(self, block: dict[str, Any]) -> None:
        self.sections[-1]["blocks"].append(block)

    def _flush(self) -> None:
        text = _squash(self._text)
        self._text = []
        if text and self._heading is None and self._table is None:
            self._add({"type": self._kind, "text": text})
        self._kind = "p"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "main":
            self._in_main = True
            return
        if tag in _SKIP or (tag == "a" and ("target", "_blank") in attrs):
            self._skip.append(tag)  # 図の「拡大して見る」のリンクも捨てる
            return
        if not self._on:
            return
        if tag in _HEADINGS:
            self._flush()
            self._heading = int(tag[1])
        elif tag == "table":
            self._flush()
            self._table = {"type": "table", "caption": "", "rows": [], "head_rows": 0}
        elif tag == "caption":
            self._caption = True
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in {"th", "td"} and self._row is not None:
            self._cell, self._cell_head = [], tag == "th"
        elif tag == "li":
            self._flush()
            self._kind = "li"
        elif tag == "dt":
            self._flush()
            self._kind = "dt"
        elif tag in _BREAK or tag == "dd":
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag == "main":
            self._flush()
            self._in_main = False
            return
        if self._skip:
            if tag == self._skip[-1]:
                self._skip.pop()
            return
        if not self._on:
            return
        if tag in _HEADINGS and self._heading is not None:
            heading = _squash(self._text)
            self._text = []
            self.sections.append({"level": self._heading, "heading": heading, "blocks": []})
            self._heading = None
        elif tag in {"th", "td"} and self._cell is not None and self._row is not None:
            self._row.append((_squash(self._cell), self._cell_head))
            self._cell = None
        elif tag == "caption":
            if self._table is not None:
                self._table["caption"] = _squash(self._text)
            self._text = []
            self._caption = False
        elif tag == "tr" and self._row is not None and self._table is not None:
            if self._row:
                self._table["rows"].append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            rows = self._table.pop("rows")
            head = 0
            while head < len(rows) and all(is_head for _, is_head in rows[head]):
                head += 1
            self._table["head_rows"] = head  # 先頭の見出しだけの行の数
            self._table["rows"] = [[text for text, _ in row] for row in rows]
            self._add(self._table)
            self._table = None
        elif tag in {"li", "dt", "dd", *_BREAK}:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self._on:
            return
        if self._cell is not None:
            self._cell.append(data)
        elif self._heading is not None or self._caption or self._table is None:
            self._text.append(data)


def _plain(block: dict[str, Any]) -> str:
    if block["type"] == "table":
        return "\n".join(" / ".join(row) for row in block["rows"])
    return ("- " if block["type"] == "li" else "") + block["text"]


def sections(page: str) -> list[dict[str, Any]]:
    """ページの <main> を {level, heading, blocks, text} の並びにする。blocks は段落（p）・
    箇条書き（li）・用語（dt）・表（table: caption・rows・head_rows）。text は blocks をつないだ
    文字（検索用）。見出しの前の文は heading が空の 1 つ目になる。"""
    reader = _Reader()
    reader.read(page)
    return [
        {**s, "text": "\n".join(_plain(b) for b in s["blocks"])}
        for s in reader.sections
        if s["heading"] or s["blocks"]
    ]


def help_data(request: HttpRequest, which: str | None) -> dict[str, Any] | None:
    """which の手引き（見出しごと）。知らない which は None。"""
    for key, name, title in PAGES:
        if key == which:
            path = reverse(name)
            content = resolve(path).func(request).content.decode()
            return {
                "which": key,
                "title": str(title),
                "path": path,
                "pages": page_list(),
                "sections": sections(content),
            }
    return None

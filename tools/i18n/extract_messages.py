"""画面（server）と計算（hakoniwa_core）の両方から文言を拾い、.po を作る。

使い方:
    python tools/i18n/extract_messages.py [--lang en] [--dry-run]

拾う対象:
- Python（server/ と hakoniwa_core/、移行ファイルと試験は除く）:
  gettext / gettext_lazy / gettext_noop / ngettext / ngettext_lazy /
  pgettext / pgettext_lazy の直接の引数（文字列定数）。
- テンプレート（server/templates/ の .html）: {% translate "..." %} の文言と、
  {% blocktranslate %} の中身。文言の組み立ては Django 本体（templatize と
  各 Node の実行時）に合わせる: translate の文は % を %% にし（実行時の
  引き当てが %% の形なので、% を含む文はそのままでは引けない）、
  {% translate "..." as 名前 %} の形も拾う。blocktranslate は、地の文の
  % は %% にし、{{ 名前 }} は %(名前)s の置き場にする。{% plural %} が
  あれば複数形も拾う。中に別の {% %} タグがあるなど、Django の決まりに
  合わないブロックは拾わずに「拾えない」として数と場所を知らせる。
  {{ 値|default:_("...") }} のような、フィルタの引数の _("...") も拾う
  （% の扱いは translate と同じ）。{% comment %} の中は拾わない。
- JS（server/static/js/ の .js）: gettext / gettext_noop / ngettext /
  pgettext / npgettext の直接の引数（文字列リテラル。${ } を含む
  テンプレートリテラルは文言にできないので拾わない）。出力先は
  djangojs.po（Django の JavaScriptCatalog のドメイン）。

既にある .po の訳は、文言（文脈つき）が同じなら引き継ぐ。
出力先は server/locale/<lang>/LC_MESSAGES/（カタログは1か所）。
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pofile import Entry, parse_po, write_po  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
LOCALE_DIR = REPO / "server" / "locale"

_SINGLE = {"gettext", "gettext_lazy", "gettext_noop"}
_PLURAL = {"ngettext", "ngettext_lazy"}
_CONTEXT = {"pgettext", "pgettext_lazy"}


def _call_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _const_str(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def collect_python(root: Path) -> dict[tuple[str | None, str], Entry]:
    found: dict[tuple[str | None, str], Entry] = {}
    for path in sorted(root.resolve().rglob("*.py")):
        if "migrations" in path.parts or "tests" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        rel = path.relative_to(REPO).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node.func)
            if name is None:
                continue
            entry: Entry | None = None
            if name in _SINGLE and node.args:
                msgid = _const_str(node.args[0])
                if msgid is not None:
                    entry = Entry(msgid=msgid)
            elif name in _PLURAL and len(node.args) >= 2:
                msgid = _const_str(node.args[0])
                plural = _const_str(node.args[1])
                if msgid is not None and plural is not None:
                    entry = Entry(msgid=msgid, msgid_plural=plural, msgstr_plural=["", ""])
            elif name in _CONTEXT and len(node.args) >= 2:
                context = _const_str(node.args[0])
                msgid = _const_str(node.args[1])
                if context is not None and msgid is not None:
                    entry = Entry(msgid=msgid, context=context)
            if entry is not None:
                key = entry.key()
                if key in found:
                    found[key].refs.append(f"{rel}:{node.lineno}")
                else:
                    entry.refs.append(f"{rel}:{node.lineno}")
                    found[key] = entry
    return found


# テンプレートを {{ }}・{% %}・{# #} と地の文に分ける（Django の Lexer と同じ区切り）。
_TOKEN_RE = re.compile(r"({{.*?}}|{%.*?%}|{#.*?#})", re.S)
_TRANSLATE_OPEN_RE = re.compile(r"^trans(?:late)?\s+")
_BLOCKTRANS_OPEN_RE = re.compile(r"^blocktrans(?:late)?\b")
_BLOCKTRANS_END_RE = re.compile(r"^endblocktrans(?:late)?$")
_CONTEXT_RE = re.compile(r"""\bcontext\s+("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""")
_QUOTED_RE = re.compile(r"""^("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""")
_FILTER_ARG_RE = re.compile(r"""\b_\(("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\)""")


def _parse_translate(body: str) -> Entry | None:
    """{% translate "..." %} 系のタグ1つから文言を読む。

    形は {% translate "文" %} / {% translate "文" as 名前 %} /
    {% translate "文" context "文脈" %}。変数が相手のときは None
    （実行時に決まるので拾えない。Django の makemessages も拾わない）。
    文の % は実行時の引き当てに合わせて %% にする。
    """
    rest = body[_TRANSLATE_OPEN_RE.match(body).end() :]
    m = _QUOTED_RE.match(rest)
    if m is None:
        return None
    msgid = ast.literal_eval(m.group(1)).replace("%", "%%")
    context: str | None = None
    cm = _CONTEXT_RE.search(rest[m.end() :])
    if cm is not None:
        context = ast.literal_eval(cm.group(1))
    return Entry(msgid=msgid, context=context)


def _trim_whitespace(text: str) -> str:
    """Django の trim_whitespace と同じ（trimmed の blocktranslate 用）。"""
    return re.sub(r"\s*\n\s*", " ", text.strip())


def _parse_blocktranslate(
    tokens: list[tuple[str, str, int]], start: int
) -> tuple[Entry | None, int, str | None]:
    """tokens[start] の {% blocktranslate %} から1ブロック分を読む。

    戻り値は (Entry, 次に読む位置, 拾えない理由)。拾えたら理由は None。
    文言の組み立ては Django の BlockTranslateNode.render_token_list と同じ:
    地の文は % を %% にし、{{ 名前 }} は %(名前)s にする。
    """
    _kind, open_tag, lineno = tokens[start]
    options = open_tag[_BLOCKTRANS_OPEN_RE.match(open_tag).end() :]
    # 指定（with / count / context / trimmed / asvar）を Django のパーサと
    # 同じに読む。with や count の後ろの「名前=値」は束縛で、値の中の
    # count などの語は指定ではない（例: with n=page.paginator.count）。
    words = re.findall(r"""(?:[^\s"']|"[^"]*"|'[^']*')+""", options)
    trimmed = False
    has_count = False
    context: str | None = None
    j = 0
    while j < len(words):
        word = words[j]
        if word in ("with", "count"):
            has_count = has_count or word == "count"
            j += 1
            while j < len(words) and re.match(r"^\w+=", words[j]):
                j += 1
        elif word == "context":
            m = _CONTEXT_RE.match("context " + (words[j + 1] if j + 1 < len(words) else ""))
            if m is None:
                return None, start + 1, f"{lineno} 行: context が文字列でないので拾えない"
            context = ast.literal_eval(m.group(1))
            j += 2
        elif word == "trimmed":
            trimmed = True
            j += 1
        elif word == "asvar":
            j += 2
        else:
            j += 1
    singular: list[str] = []
    plural: list[str] = []
    parts = singular
    seen_plural = False
    i = start + 1
    while i < len(tokens):
        kind, body, _line = tokens[i]
        if kind == "block":
            if _BLOCKTRANS_END_RE.match(body):
                if has_count and not seen_plural:
                    return None, i + 1, f"{lineno} 行: count があるのに plural がない"
                msgid = "".join(singular)
                msgid_plural = "".join(plural) if seen_plural else None
                if trimmed:
                    msgid = _trim_whitespace(msgid)
                    if msgid_plural is not None:
                        msgid_plural = _trim_whitespace(msgid_plural)
                entry = Entry(
                    msgid=msgid,
                    context=context,
                    msgid_plural=msgid_plural,
                    msgstr_plural=["", ""] if msgid_plural is not None else [],
                )
                return entry, i + 1, None
            if body == "plural":
                seen_plural = True
                parts = plural
                i += 1
                continue
            return None, i + 1, f"{lineno} 行: 中に別のタグ {{% {body} %}} がある"
        if kind == "var":
            parts.append(f"%({body})s")
        elif kind == "text":
            parts.append(body.replace("%", "%%"))
        # コメント（{# #}）は文言に入らない
        i += 1
    return None, i, f"{lineno} 行: endblocktranslate がない"


def _without_comments(tokens: list[tuple[str, str, int]]) -> list[tuple[str, str, int]]:
    """{% comment %} から {% endcomment %} までを外す（中のタグと変数は、画面では読まれない）。"""
    kept: list[tuple[str, str, int]] = []
    inside = False
    for token in tokens:
        kind, body, _lineno = token
        word = body.partition(" ")[0] if kind == "block" else ""
        if inside:
            inside = word != "endcomment"
        elif word == "comment":
            inside = True
        else:
            kept.append(token)
    return kept


def collect_templates(
    root: Path,
) -> tuple[dict[tuple[str | None, str], Entry], int, list[str]]:
    """テンプレートから文言を集める。

    戻り値は (文言, {% blocktranslate %} の総数, 拾えなかった場所と理由)。
    """
    found: dict[tuple[str | None, str], Entry] = {}
    total = 0
    unextracted: list[str] = []

    def add(entry: Entry, ref: str) -> None:
        key = entry.key()
        if key in found:
            found[key].refs.append(ref)
        else:
            entry.refs.append(ref)
            found[key] = entry

    for path in sorted(root.resolve().rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(REPO).as_posix()
        # {% %}・{{ }}・{# #} の並びにする（地の文は kind="text"）。
        tokens: list[tuple[str, str, int]] = []
        pos = 0
        for m in _TOKEN_RE.finditer(text):
            if m.start() > pos:
                tokens.append(("text", text[pos : m.start()], 0))
            raw = m.group(0)
            lineno = text.count("\n", 0, m.start()) + 1
            if raw.startswith("{{"):
                tokens.append(("var", raw[2:-2].strip(), lineno))
            elif raw.startswith("{#"):
                tokens.append(("comment", raw[2:-2], lineno))
            else:
                tokens.append(("block", raw[2:-2].strip(), lineno))
            pos = m.end()
        if pos < len(text):
            tokens.append(("text", text[pos:], 0))
        tokens = _without_comments(tokens)
        for kind, body, lineno in tokens:
            if kind in ("var", "block"):
                for m in _FILTER_ARG_RE.finditer(body):
                    msgid = ast.literal_eval(m.group(1)).replace("%", "%%")
                    add(Entry(msgid=msgid), f"{rel}:{lineno}")
        i = 0
        while i < len(tokens):
            kind, body, lineno = tokens[i]
            if kind == "block" and _BLOCKTRANS_OPEN_RE.match(body):
                total += 1
                entry, nxt, reason = _parse_blocktranslate(tokens, i)
                if entry is not None:
                    add(entry, f"{rel}:{lineno}")
                else:
                    unextracted.append(f"{rel}: {reason}")
                i = max(nxt, i + 1)
            elif kind == "block" and _TRANSLATE_OPEN_RE.match(body):
                entry = _parse_translate(body)
                if entry is not None:
                    add(entry, f"{rel}:{lineno}")
                i += 1
            else:
                i += 1
    return found, total, unextracted


# ---------------------------------------------------------------------- JS

_JS_CALL_RE = re.compile(r"\b(gettext_noop|ngettext|npgettext|pgettext|gettext)\s*\(")


def _js_unescape(raw: str) -> str:
    """JS の文字列リテラルの中身（引用符の内側）を、実際の文字列に戻す。"""
    out: list[str] = []
    i = 0
    simple = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
    while i < len(raw):
        c = raw[i]
        if c != "\\" or i + 1 >= len(raw):
            out.append(c)
            i += 1
            continue
        nxt = raw[i + 1]
        if nxt in simple:
            out.append(simple[nxt])
            i += 2
        elif nxt == "x":
            out.append(chr(int(raw[i + 2 : i + 4], 16)))
            i += 4
        elif nxt == "u" and raw[i + 2 : i + 3] == "{":
            end = raw.index("}", i)
            out.append(chr(int(raw[i + 3 : end], 16)))
            i = end + 1
        elif nxt == "u":
            out.append(chr(int(raw[i + 2 : i + 6], 16)))
            i += 6
        elif nxt == "\n":
            i += 2  # 行の継続
        else:
            out.append(nxt)
            i += 2
    return "".join(out)


def _js_string_args(text: str, pos: int, limit: int = 3) -> list[str | None] | None:
    """呼び出しの開き括弧の直後から、文字列リテラルの引数を順に読む。

    文字列でない引数に当たったら None（その引数は読めない印）。
    ${ } を含むテンプレートリテラルは文言にできないので None。
    """
    args: list[str | None] = []
    i, n = pos, len(text)
    while len(args) < limit:
        while i < n and (
            text[i] in " \t\r\n" or text.startswith("//", i) or text.startswith("/*", i)
        ):
            if text.startswith("//", i):
                end = text.find("\n", i)
                i = n if end < 0 else end + 1
            elif text.startswith("/*", i):
                end = text.find("*/", i + 2)
                i = n if end < 0 else end + 2
            else:
                i += 1
        if i >= n:
            return args
        quote = text[i]
        if quote not in "'\"`":
            args.append(None)
            return args
        j = i + 1
        buf: list[str] = []
        has_expr = False
        while j < n:
            d = text[j]
            if d == "\\":
                buf.append(text[j : j + 2])
                j += 2
                continue
            if quote == "`" and d == "$" and text[j + 1 : j + 2] == "{":
                has_expr = True
                break
            if d == quote:
                break
            if quote != "`" and d == "\n":
                return args
            buf.append(d)
            j += 1
        if has_expr or j >= n:
            args.append(None)
            return args
        args.append(_js_unescape("".join(buf)))
        i = j + 1
        # 次の引数まで（カンマ）読み飛ばす。閉じ括弧なら終わり。
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i < n and text[i] == ",":
            i += 1
            continue
        return args
    return args


def collect_js(root: Path) -> dict[tuple[str | None, str], Entry]:
    """JS の gettext 系の呼び出しから文言を拾う。"""
    found: dict[tuple[str | None, str], Entry] = {}
    for path in sorted(root.resolve().rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(REPO).as_posix()
        for m in _JS_CALL_RE.finditer(text):
            name = m.group(1)
            args = _js_string_args(text, m.end())
            if not args:
                continue
            entry: Entry | None = None
            if name in ("gettext", "gettext_noop") and args[0] is not None:
                entry = Entry(msgid=args[0])
            elif (
                name == "ngettext"
                and len(args) >= 2
                and args[0] is not None
                and args[1] is not None
            ):
                entry = Entry(msgid=args[0], msgid_plural=args[1], msgstr_plural=["", ""])
            elif (
                name == "pgettext"
                and len(args) >= 2
                and args[0] is not None
                and args[1] is not None
            ):
                entry = Entry(msgid=args[1], context=args[0])
            elif (
                name == "npgettext"
                and len(args) >= 3
                and args[0] is not None
                and args[1] is not None
                and args[2] is not None
            ):
                entry = Entry(
                    msgid=args[1], msgid_plural=args[2], context=args[0], msgstr_plural=["", ""]
                )
            if entry is not None:
                line = text.count("\n", 0, m.start()) + 1
                key = entry.key()
                if key in found:
                    found[key].refs.append(f"{rel}:{line}")
                else:
                    entry.refs.append(f"{rel}:{line}")
                    found[key] = entry
    return found


def _write_catalog(
    found: dict[tuple[str | None, str], Entry], out_path: Path, lang: str, dry_run: bool, label: str
) -> None:
    kept = 0
    if out_path.exists():
        for old in parse_po(out_path.read_text(encoding="utf-8")):
            key = old.key()
            if key in found and not old.obsolete:
                if old.msgid_plural is not None:
                    if any(old.msgstr_plural):
                        found[key].msgstr_plural = old.msgstr_plural
                        kept += 1
                elif old.msgstr:
                    found[key].msgstr = old.msgstr
                    kept += 1
    entries = sorted(found.values(), key=lambda e: (e.context or "", e.msgid))
    translated = sum(1 for e in entries if e.msgstr or any(e.msgstr_plural))
    print(f"{label}: {len(entries)} 件（訳の引き継ぎ {kept} 件、訳あり {translated} 件）")
    if dry_run:
        return
    header = (
        "Project-Id-Version: hakoniwa 1\n"
        f"POT-Creation-Date: {datetime.now():%Y-%m-%d %H:%M}+0900\n"
        "Content-Type: text/plain; charset=UTF-8\n"
        "Content-Transfer-Encoding: 8bit\n"
        f"Language: {lang}\n"
        "Plural-Forms: nplurals=2; plural=(n != 1);\n"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(write_po(entries, header), encoding="utf-8")
    print(f"書きました: {out_path.relative_to(REPO)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="文言を拾って .po を作る")
    parser.add_argument("--lang", default="en", help="作る言語（既定は en）")
    parser.add_argument("--dry-run", action="store_true", help="数だけ出して書かない")
    args = parser.parse_args()

    found: dict[tuple[str | None, str], Entry] = {}
    for root in (REPO / "server", REPO / "hakoniwa_core"):
        for key, entry in collect_python(root).items():
            if key in found:
                found[key].refs.extend(entry.refs)
            else:
                found[key] = entry
    templates, bt_total, bt_unextracted = collect_templates(REPO / "server" / "templates")
    for key, entry in templates.items():
        if key in found:
            found[key].refs.extend(entry.refs)
        else:
            found[key] = entry
    print(
        f"{{% blocktranslate %}} は {bt_total} 件"
        f"（拾えた {bt_total - len(bt_unextracted)} 件、拾えない {len(bt_unextracted)} 件）"
    )
    for where in bt_unextracted:
        print(f"  拾えない: {where}")
    lc_dir = LOCALE_DIR / args.lang / "LC_MESSAGES"
    _write_catalog(
        found, lc_dir / "django.po", args.lang, args.dry_run, "文言（Python・テンプレート）"
    )
    js_found = collect_js(REPO / "server" / "static" / "js")
    _write_catalog(js_found, lc_dir / "djangojs.po", args.lang, args.dry_run, "文言（JS）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

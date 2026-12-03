"""画面（server）と計算（hakoniwa_core）の両方から文言を拾い、.po を作る。

使い方:
    python tools/i18n/extract_messages.py [--lang en] [--dry-run]

拾う対象:
- Python（server/ と hakoniwa_core/、移行ファイルと試験は除く）:
  gettext / gettext_lazy / gettext_noop / ngettext / ngettext_lazy /
  pgettext / pgettext_lazy の直接の引数（文字列定数）。
- テンプレート（server/templates/ の .html）: {% translate "..." %} の文言。
  {% blocktranslate %} は数だけ知らせて拾わない（道具のある環境で
  Django の makemessages に任せる分。docs/i18n.md の「訳の土台」）。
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


_TRANSLATE_RE = re.compile(r"""\{%\s*translate\s+("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\s*%\}""")


def collect_templates(root: Path) -> tuple[dict[tuple[str | None, str], Entry], int]:
    found: dict[tuple[str | None, str], Entry] = {}
    blocktranslate = 0
    for path in sorted(root.resolve().rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        blocktranslate += text.count("{% blocktranslate")
        rel = path.relative_to(REPO).as_posix()
        for m in _TRANSLATE_RE.finditer(text):
            msgid = ast.literal_eval(m.group(1))
            key = (None, msgid)
            if key in found:
                found[key].refs.append(rel)
            else:
                found[key] = Entry(msgid=msgid, refs=[rel])
    return found, blocktranslate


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
    templates, blocktranslate = collect_templates(REPO / "server" / "templates")
    for key, entry in templates.items():
        if key in found:
            found[key].refs.extend(entry.refs)
        else:
            found[key] = entry
    print(f"{{% blocktranslate %}} は {blocktranslate} 件（この道具では拾わない）")
    lc_dir = LOCALE_DIR / args.lang / "LC_MESSAGES"
    _write_catalog(
        found, lc_dir / "django.po", args.lang, args.dry_run, "文言（Python・テンプレート）"
    )
    js_found = collect_js(REPO / "server" / "static" / "js")
    _write_catalog(js_found, lc_dir / "djangojs.po", args.lang, args.dry_run, "文言（JS）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

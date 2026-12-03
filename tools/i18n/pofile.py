"""PO ファイルの読み書きと MO への変換（標準ライブラリだけ）。

むぎの VM には gettext の道具（xgettext / msgfmt）が無いので、要る分だけを
ここでまかなう。対応する形は、このリポジトリのカタログで使う範囲:
msgctxt / msgid / msgid_plural / msgstr / msgstr[n] / 複数行の文字列 /
コメント（#・#・ #:・#~ など）。
"""

from __future__ import annotations

import ast
import re
import struct
from dataclasses import dataclass, field


@dataclass
class Entry:
    msgid: str
    msgstr: str = ""
    context: str | None = None
    msgid_plural: str | None = None
    msgstr_plural: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    obsolete: bool = False

    def key(self) -> tuple[str | None, str]:
        return (self.context, self.msgid)


_STR_RE = re.compile(r'"(?:[^"\\]|\\.)*"')


def _unquote(token: str) -> str:
    return ast.literal_eval(token)


def parse_po(text: str) -> list[Entry]:
    """PO の文字列を Entry の並びにする。ヘッダ（msgid ""）も1件として返す。"""
    entries: list[Entry] = []
    current: Entry | None = None
    target: str | None = (
        None  # "msgid" / "msgid_plural" / "msgstr" / "msgctxt" / 数字（複数形の番号）
    )
    obsolete = False
    pending_refs: list[str] = []

    def flush() -> None:
        nonlocal current
        if current is not None:
            current.obsolete = obsolete
            entries.append(current)
            current = None

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#~"):
            obsolete = True
            line = line[2:].strip()
        if not line:
            flush()
            obsolete = False
            target = None
            continue
        if line.startswith("#"):
            if line.startswith("#:"):
                pending_refs.extend(line[2:].split())
            target = None
            continue
        if line.startswith("msgctxt"):
            flush()
            obsolete = False
            current = Entry(msgid="", refs=pending_refs)
            pending_refs = []
            target = "msgctxt"
            m = _STR_RE.search(line)
            if m:
                current.context = _unquote(m.group(0))
            continue
        if line.startswith("msgid_plural"):
            target = "msgid_plural"
            m = _STR_RE.search(line)
            if m and current is not None:
                current.msgid_plural = _unquote(m.group(0))
            continue
        if line.startswith("msgid"):
            if current is not None and current.msgid == "" and current.context is not None:
                # msgctxt の直後の msgid は同じ Entry の続き
                target = "msgid"
                m = _STR_RE.search(line)
                if m:
                    current.msgid = _unquote(m.group(0))
                continue
            flush()
            obsolete = False
            current = Entry(msgid="", refs=pending_refs)
            pending_refs = []
            target = "msgid"
            m = _STR_RE.search(line)
            if m:
                current.msgid = _unquote(m.group(0))
            continue
        if line.startswith("msgstr["):
            num = int(re.search(r"\[(\d+)\]", line).group(1))
            target = f"plural:{num}"
            m = _STR_RE.search(line)
            if m and current is not None:
                while len(current.msgstr_plural) <= num:
                    current.msgstr_plural.append("")
                current.msgstr_plural[num] = _unquote(m.group(0))
            continue
        if line.startswith("msgstr"):
            target = "msgstr"
            m = _STR_RE.search(line)
            if m and current is not None:
                current.msgstr = _unquote(m.group(0))
            continue
        if line.startswith('"'):
            m = _STR_RE.search(line)
            if m and current is not None:
                value = _unquote(m.group(0))
                if target == "msgid":
                    current.msgid += value
                elif target == "msgid_plural":
                    current.msgid_plural = (current.msgid_plural or "") + value
                elif target == "msgstr":
                    current.msgstr += value
                elif target == "msgctxt":
                    current.context = (current.context or "") + value
                elif target and target.startswith("plural:"):
                    num = int(target.split(":")[1])
                    current.msgstr_plural[num] += value
            continue
    flush()
    return entries


def _quote(text: str) -> str:
    out = []
    for ch in text:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def write_po(entries: list[Entry], header: str) -> str:
    """Entry の並びを PO の文字列にする。ヘッダは msgid "" の msgstr として渡す。"""
    lines = ['msgid ""', f"msgstr {_quote(header)}", ""]
    for e in entries:
        if e.msgid == "" and e.context is None:
            continue  # ヘッダは先頭に書いた
        for ref in e.refs[:3]:
            lines.append(f"#: {ref}")
        if e.context is not None:
            lines.append(f"msgctxt {_quote(e.context)}")
        lines.append(f"msgid {_quote(e.msgid)}")
        if e.msgid_plural is not None:
            lines.append(f"msgid_plural {_quote(e.msgid_plural)}")
            forms = e.msgstr_plural or ["", ""]
            for i, form in enumerate(forms):
                lines.append(f"msgstr[{i}] {_quote(form)}")
        else:
            lines.append(f"msgstr {_quote(e.msgstr)}")
        lines.append("")
    return "\n".join(lines)


def compile_mo(entries: list[Entry]) -> bytes:
    """Entry の並びを MO のバイト列にする。無訳（空の msgstr）は入れない
    （実行時に文言そのものへ落ちるように）。ヘッダだけは空でも入れる。"""
    messages: dict[str, str] = {}
    for e in entries:
        if e.obsolete:
            continue
        key = f"{e.context}\x04{e.msgid}" if e.context is not None else e.msgid
        if e.msgid_plural is not None:
            forms = e.msgstr_plural
            if not any(forms):
                continue
            # MO の複数形は、キーを「単数形 \x00 複数形」にして初めて
            # gettext の ngettext が引ける（値の \x00 区切りだけでは引けない）。
            messages[f"{key}\x00{e.msgid_plural}"] = "\x00".join(forms)
        else:
            if not e.msgstr and e.msgid != "":
                continue
            messages[key] = e.msgstr
    keys = sorted(messages)
    ids = b""
    strs = b""
    offsets = []
    for k in keys:
        id_b = k.encode("utf-8")
        str_b = messages[k].encode("utf-8")
        offsets.append((len(ids), len(id_b), len(strs), len(str_b)))
        ids += id_b + b"\x00"
        strs += str_b + b"\x00"
    n = len(keys)
    keystart = 28 + n * 16
    valuestart = keystart + len(ids)
    output = [struct.pack("Iiiiiii", 0x950412DE, 0, n, 28, 28 + n * 8, 0, 0)]
    for o1, l1, _o2, _l2 in offsets:
        output.append(struct.pack("ii", l1, keystart + o1))
    for _o1, _l1, o2, l2 in offsets:
        output.append(struct.pack("ii", l2, valuestart + o2))
    output.append(ids)
    output.append(strs)
    return b"".join(output)

"""server/locale の .po を .mo にする（標準ライブラリだけ）。

使い方:
    python tools/i18n/compile_messages.py

Django と計算側（標準ライブラリの gettext）は、どちらも
server/locale/<言語>/LC_MESSAGES/django.mo を読む。訳を直したらこれを回す。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pofile import compile_mo, parse_po  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
LOCALE_DIR = REPO / "server" / "locale"


def main() -> int:
    po_files = sorted(LOCALE_DIR.glob("*/LC_MESSAGES/*.po"))
    if not po_files:
        print("対象の .po がありません（先に extract_messages.py を回してください）")
        return 1
    for po_path in po_files:
        entries = parse_po(po_path.read_text(encoding="utf-8"))
        mo_path = po_path.with_suffix(".mo")
        mo_path.write_bytes(compile_mo(entries))
        translated = sum(
            1 for e in entries if not e.obsolete and (e.msgstr or any(e.msgstr_plural))
        )
        print(f"{po_path.relative_to(REPO)} → {mo_path.name}（訳あり {translated} 件）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

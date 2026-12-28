"""画面の命令の欄の名前が、その命令の中身（orders.yaml の payload）にあるかを確かめる。

中身に無い名前の欄があると、その欄を使った命令は必ず「命令の内容が不正です」で断られる
（物の援助の「無期限」がそうだった）。画面のプログラムが中身の形に直してから送る欄だけを、下の表に書く。
"""

from __future__ import annotations

import re
from pathlib import Path

from server.game import get_game

TEMPLATES = Path(__file__).resolve().parents[2] / "server" / "templates" / "web"
FORM = re.compile(r'<form\b[^>]*\bdata-order="([a-z_]+)"[^>]*>(.*?)</form>', re.S)
FIELD = re.compile(r'\bname="([a-z_]+)"')
# 画面のプログラム（server/static/js）が、送る前にほかの名前や符号に直す欄
CONVERTED = {
    "set_fx_intervention": {"side"},  # 買い・売り → 額の符号
    "set_foreign_bonds": {"side"},
    "form_unit": {"cell"},  # 座標の選び → x・y
    "set_staff_plan": {"cap", "clear"},  # 施設ごとの行 → plans
    "set_export_plan": {"none", "quantity"},  # 財ごとの行 → plans
    "send_aid": {"currency_of"},  # 自国・相手 → 通貨の番号
    "propose_contract": {"currency_of"},
}
BUILT_BY_SCRIPT = {"propose_treaty"}  # 条項ごとの欄から terms を作る


def test_every_field_of_an_order_form_belongs_to_the_order():
    orders = get_game().defs.orders
    forms, wrong = 0, []
    for path in sorted(TEMPLATES.glob("*.html")):
        for kind, body in FORM.findall(path.read_text(encoding="utf-8")):
            forms += 1
            if kind in BUILT_BY_SCRIPT:
                continue
            known = set(orders[kind]["payload"].get("properties", {})) | CONVERTED.get(kind, set())
            wrong += [(path.name, kind, name) for name in FIELD.findall(body) if name not in known]
    assert forms > 50 and wrong == []

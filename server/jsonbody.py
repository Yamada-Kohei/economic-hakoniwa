"""リクエストの本文の JSON を読む。

Python の json は NaN・Infinity・-Infinity と、1e999 のように大きすぎて inf になる数を黙って
数として読むが、JSON の決まりにはなく、PostgreSQL の JSONB にも入らない。入り口で断って、
保存の途中で 500 にならないようにする。
読めないものは ValueError にする（JSON として壊れている場合も同じ）。

3.0 のように小数の形で書いた整数は、整数 3 として読む。JSON では同じ数で、ブラウザは 3 と書くが、
数を全部小数の形で書く道具もある。命令の整数の欄（島や通貨の番号など）は、整数の形の数だけを通す
（hakoniwa_core/orders.py の PayloadValidator）。
"""

from __future__ import annotations

import json
import math
from typing import Any

from django.utils.translation import gettext


def _reject(name: str) -> Any:
    raise ValueError(gettext("JSON に {name} は書けません").format(name=name))


# 小数（倍精度）で、整数をずれなく表せる範囲
_EXACT = 2**53


def _number(text: str) -> float | int:
    """小数点か指数のある数。整数に等しければ整数にする（_EXACT 以上なら小数のまま）。"""
    value = float(text)
    if not math.isfinite(value):  # 1e999 のような、大きすぎて inf になる数
        raise ValueError(gettext("JSON の数が大きすぎます"))
    return int(value) if value.is_integer() and abs(value) < _EXACT else value


def loads(raw: bytes | str) -> Any:
    try:
        return json.loads(raw, parse_constant=_reject, parse_float=_number)
    except RecursionError as e:  # 深く入れ子にした本文
        raise ValueError(gettext("JSON の入れ子が深すぎます")) from e
    except UnicodeDecodeError as e:
        raise ValueError(gettext("JSON を UTF-8 として読めません")) from e

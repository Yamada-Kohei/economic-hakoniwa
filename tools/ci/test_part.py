"""自動の試験のファイルを、いくつかの組に分ける（CI で、組ごとに別の機械で回すため）。

    python tools/ci/test_part.py 2/3    # tests/ の下を 3 つに分けた 2 つ目
    python tools/ci/test_part.py 1/3 tests/server tests/core/test_dates.py

その組で回すファイルを、1 行に 1 つ出す。どのファイルも、ちょうど 1 つの組に入る。1 つのファイルは
分けない（同じファイルの試験は、育てた世界を使い回すため）。長いファイルから順に、そのときいちばん軽い
組へ配る。SLOW に無いファイルはみな同じ長さとみなすので、試験を足しても、ここを直さなくてよい。
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PATTERNS = ("test_*.py", "*_test.py")  # pytest が試験とみなす名前（pyproject.toml で替えていない）

# 飛び抜けて長いファイルの秒（2026-12-31 に、全部の試験を 4 並びで測った値）。組の長さをそろえる
# ためだけに使う。名前が変わったり消えたりした物は、無いものとして読み飛ばす
OTHERS = 7
SLOW = {
    "tests/core/test_balance_round6.py": 66,
    "tests/core/test_bank_bond_bans.py": 32,
    "tests/core/test_carriage_war.py": 71,
    "tests/core/test_closed_accounts.py": 30,
    "tests/core/test_contract_bloc_currency.py": 41,
    "tests/core/test_contract_carriage.py": 43,
    "tests/core/test_contract_clearance.py": 30,
    "tests/core/test_diplomacy.py": 31,
    "tests/core/test_diplomacy_economic.py": 33,
    "tests/core/test_farm_grades.py": 52,
    "tests/core/test_finance.py": 43,
    "tests/core/test_fresh_bloc_choice.py": 28,
    "tests/core/test_gate.py": 126,
    "tests/core/test_housing_floor.py": 49,
    "tests/core/test_measure.py": 42,
    "tests/core/test_measure_resume.py": 182,
    "tests/core/test_military_veins.py": 28,
    "tests/core/test_phase3_3.py": 121,
    "tests/core/test_phase3_4.py": 193,
    "tests/core/test_plan_fx_priority.py": 31,
    "tests/core/test_public_housing.py": 32,
    "tests/core/test_shocks.py": 215,
    "tests/core/test_steady_import.py": 54,
    "tests/core/test_trade.py": 29,
    "tests/core/test_turn_aftercare.py": 32,
    "tests/core/test_turn_relief.py": 79,
    "tests/core/test_turn_rerun.py": 46,
    "tests/core/test_w55_expected_inflation.py": 52,
    "tests/server/test_all_screens.py": 92,
    "tests/server/test_bad_input.py": 81,
    "tests/server/test_country.py": 31,
    "tests/server/test_letters_push.py": 36,
    "tests/server/test_relief_drill.py": 28,
    "tests/server/test_save_resume.py": 53,
    "tests/server/test_switch_on_running_world.py": 91,
    "tests/server/test_trade.py": 55,
}


def test_files(targets: Iterable[str] = ("tests",), root: Path = REPO) -> list[str]:
    """targets（置き場所かファイル）の下の試験のファイル。root からの道で、名前の順。"""
    found: set[Path] = set()
    for target in targets:
        path = root / target
        if path.is_file():
            found.add(path)
        elif path.is_dir():
            found.update(p for pattern in PATTERNS for p in path.rglob(pattern))
        else:
            raise SystemExit(f"見つかりません: {target}")
    return sorted(p.relative_to(root).as_posix() for p in found)


def split(files: Iterable[str], parts: int) -> list[list[str]]:
    """files を parts 組に分ける。同じ files なら、いつも同じ分け方になる。"""
    groups: list[list[str]] = [[] for _ in range(parts)]
    weights = [0] * parts
    for name in sorted(files, key=lambda f: (-SLOW.get(f, OTHERS), f)):
        lightest = weights.index(min(weights))
        groups[lightest].append(name)
        weights[lightest] += SLOW.get(name, OTHERS)
    return [sorted(group) for group in groups]


def main(argv: list[str]) -> None:
    number, _, parts = argv[0].partition("/")
    if not (number.isdigit() and parts.isdigit() and 1 <= int(number) <= int(parts)):
        raise SystemExit("組は「2/3」のように書きます。")
    group = split(test_files(argv[1:] or ["tests"]), int(parts))[int(number) - 1]
    if not group:  # 空のまま渡すと、pytest が試験を全部回してしまう
        raise SystemExit(f"{argv[0]} の組に試験のファイルがありません。組の数を減らしてください。")
    print("\n".join(group))


if __name__ == "__main__":
    main(sys.argv[1:])

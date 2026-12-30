"""自動の試験のファイルを、いくつかの組に分ける（CI で、組ごとに別の機械で回すため）。

    python tools/ci/test_part.py 2/6    # tests/ の下を 6 つに分けた 2 つ目
    python tools/ci/test_part.py 1/6 tests/server tests/core/test_dates.py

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

# 飛び抜けて長いファイルの秒（2026-12-31、GitHub の自動の試験〔PostgreSQL、4 並び〕の記録の、長い
# 試験の和。記録に出ない物は、手元で測った値の 1.2 倍）と、ほかのファイルの平均の秒（OTHERS）。
# 組の長さをそろえるためだけに使う。名前が変わったり消えたりした物は、無いものとして読み飛ばす
OTHERS = 19
SLOW = {
    "tests/core/test_balance_round6.py": 79,
    "tests/core/test_bank_bond_bans.py": 38,
    "tests/core/test_carriage_war.py": 85,
    "tests/core/test_closed_accounts.py": 36,
    "tests/core/test_contract_bloc_currency.py": 49,
    "tests/core/test_contract_carriage.py": 52,
    "tests/core/test_contract_clearance.py": 36,
    "tests/core/test_diplomacy.py": 37,
    "tests/core/test_diplomacy_economic.py": 40,
    "tests/core/test_far_import.py": 52,
    "tests/core/test_farm_grades.py": 62,
    "tests/core/test_finance.py": 57,
    "tests/core/test_fresh_bloc_choice.py": 34,
    "tests/core/test_gate.py": 247,
    "tests/core/test_housing_floor.py": 63,
    "tests/core/test_measure.py": 50,
    "tests/core/test_measure_resume.py": 247,
    "tests/core/test_migration.py": 58,
    "tests/core/test_military_veins.py": 34,
    "tests/core/test_owners_cap.py": 28,
    "tests/core/test_phase3_3.py": 145,
    "tests/core/test_phase3_4.py": 232,
    "tests/core/test_plan_fx_priority.py": 37,
    "tests/core/test_public_housing.py": 87,
    "tests/core/test_recession_round4.py": 40,
    "tests/core/test_shocks.py": 258,
    "tests/core/test_steady_import.py": 65,
    "tests/core/test_trade.py": 35,
    "tests/core/test_trader_dispose.py": 60,
    "tests/core/test_turn_aftercare.py": 38,
    "tests/core/test_turn_relief.py": 95,
    "tests/core/test_turn_rerun.py": 55,
    "tests/core/test_w55_expected_inflation.py": 62,
    "tests/server/test_all_screens.py": 207,
    "tests/server/test_bad_input.py": 200,
    "tests/server/test_country.py": 37,
    "tests/server/test_english_pages.py": 45,
    "tests/server/test_letters_push.py": 43,
    "tests/server/test_phase1.py": 63,
    "tests/server/test_relief_drill.py": 34,
    "tests/server/test_save_resume.py": 108,
    "tests/server/test_switch_on_running_world.py": 231,
    "tests/server/test_trade.py": 66,
    "tests/server/test_turns.py": 41,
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
        raise SystemExit("組は「2/6」のように書きます。")
    group = split(test_files(argv[1:] or ["tests"]), int(parts))[int(number) - 1]
    if not group:  # 空のまま渡すと、pytest が試験を全部回してしまう
        raise SystemExit(f"{argv[0]} の組に試験のファイルがありません。組の数を減らしてください。")
    print("\n".join(group))


if __name__ == "__main__":
    main(sys.argv[1:])

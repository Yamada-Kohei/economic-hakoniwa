"""W-203 の 3b で落ちた安全線①（銀行）の追跡（W-338 の歯止め 2 版目、2026-12-17）。

3b と同じ台本 w203_probe.py をそのまま回し（結果は変えない）、次を書き足す:

1. 全部の島の銀行ごとの、毎ターン末の自己資本（純資産）・貸出残高・破綻の印
   （<name>.bankdig.jsonl の "nw"）
2. 銀行の自己資本がマイナスになったか、破綻した島は、その前 36 ターンと後 12 ターンの銀行ごとの
   貸借の内訳・そのターンの損益の項目・用途ごとの貸出残高と大口の借り手・島の管財人と倒産の数え
   （"detail"）
3. 全部の島の banks.write_off（呼んだ場所 2 段・貸し手・借り手・用途・額。"write_off"）
4. 自己資本がマイナスになった銀行ごとの、前 36 ターンの貸し倒れの合計を、呼んだ場所・用途ごとに
   まとめた物（<name>.bankdig-summary.json）

記録だけで結果は変えない: 出力の <name>.json の digest が、同じ版・同じ設定の 3b の組と同じかで
確かめる（README）。

使い方（作業ツリーの直下で）:
    python bank_dig.py --limits on|off --arm on|off --scenario independent --seed 2 --turns 300 \\
        --name NAME
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

# 受付は台本を runpy.run_path で回すので、隣の w203_probe.py を読めるように置き場を足す
sys.path.insert(0, str(Path(__file__).resolve().parent))

import w203_probe as probe  # noqa: E402

from hakoniwa_core import simulate  # noqa: E402
from hakoniwa_core.economy import banks, books  # noqa: E402

BEFORE = 36
AFTER = 12

T = [0]
WRITE_OFFS: list[dict[str, Any]] = []
NW_LINES: list[dict[str, Any]] = []
DETAILS: list[dict[str, Any]] = []


def _where(frame) -> str | None:
    if frame is None:
        return None
    path = Path(frame.f_code.co_filename)
    return f"{path.parent.name}/{path.name}:{frame.f_lineno} {frame.f_code.co_name}"


def _install_write_off_hook() -> None:
    orig = banks.write_off

    def wrapped(island, loan, amount):
        if amount > 0:
            caller = sys._getframe(1)
            WRITE_OFFS.append(
                {
                    "t": T[0],
                    "island": island.id,
                    "where": _where(caller),
                    "where2": _where(caller.f_back),
                    "lender": loan.lender,
                    "borrower": loan.borrower,
                    "purpose": getattr(loan, "purpose", None),
                    "amount": int(amount),
                }
            )
        return orig(island, loan, amount)

    banks.write_off = wrapped


def _bank_state(island, config, bank: str, t: int) -> dict[str, Any] | None:
    f = banks.facility_of(island, bank)
    if f is None:
        return None
    failed_turn = f.economy.get("failed")
    if failed_turn is not None:
        return {"failed": failed_turn}
    return {
        "nw": int(banks.net_worth(island, config, bank, t)),
        "loans": int(banks.loans_of(island, bank)),
    }


def _detail(island, config, t: int) -> dict[str, Any]:
    from hakoniwa_core.economy import debt as _debt
    from hakoniwa_core.trade import abroad as _abroad

    items = books.facility_items(island)
    rec: dict[str, Any] = {
        "t": t,
        "island": island.id,
        "regime": dict(island.regime),
        "cpi": island.stats.get("cpi"),
        "gdp": island.stats.get("gdp"),
        "stats": {
            k: v
            for k, v in island.stats.items()
            if k.startswith(
                ("receivership.", "firms.", "loans.", "bank", "policy_rate", "deposit_rate")
            )
        },
        "banks": {},
    }
    by_purpose: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    rows: dict[str, list[list[Any]]] = defaultdict(list)
    for loan in island.loans:
        if not str(loan.lender).startswith("bank:"):
            continue
        left = int(banks.outstanding(island, loan))
        purpose = str(getattr(loan, "purpose", None))
        by_purpose[loan.lender][purpose] += left
        rows[loan.lender].append([loan.borrower, purpose, left])
    for b in banks.bank_list(island):
        f = banks.facility_of(island, b)
        if f is None:
            continue
        if f.economy.get("failed") is not None:
            rec["banks"][b] = {"failed": f.economy.get("failed")}
            continue
        top = sorted(rows.get(b, []), key=lambda x: -x[2])
        try:
            sheet = {
                "net_worth": int(banks.net_worth(island, config, b, t)),
                "reserves": banks.reserves_of(island, b),
                "loans": banks.loans_of(island, b),
                "bonds_face": banks.bonds_held(island, b),
                "bonds_value": banks.bond_value(island, config, b, t),
                "bonds_cost": _debt.cost_of(island, b),
                "interbank_lent": banks.interbank_lent(island, b),
                "foreign": _abroad.foreign_assets(island, b),
                "deposits": banks.deposits_of(island, b),
                "gov_deposit": banks.government_deposit(island, b),
                "interbank_borrowed": banks.interbank_borrowed(island, b),
                "cb_borrowed": banks.cb_borrowed(island, b),
            }
        except Exception as e:  # noqa: BLE001  （記録の失敗で回しを止めない）
            sheet = {"error": repr(e)}
        rec["banks"][b] = {
            **sheet,
            "pl": dict(items.get(banks.bank_number(b), {})),
            "by_purpose": dict(by_purpose.get(b, {})),
            "top_borrowers": top[:8],
        }
    return rec


def _recorder(config):
    rings: dict[int, deque] = defaultdict(lambda: deque(maxlen=BEFORE))
    follow: dict[int, int] = {}
    seen: set[tuple[int, int]] = set()
    failed_before: dict[int, set[str]] = defaultdict(set)

    def record(world, t: int) -> None:
        line: dict[str, Any] = {}
        for island in world.islands.values():
            if not getattr(island, "has_economy", True):
                continue
            states = {}
            trigger = False
            for b in banks.bank_list(island):
                st = _bank_state(island, config, b, t)
                if st is None:
                    continue
                states[b] = st
                if "nw" in st and st["nw"] < 0:
                    trigger = True
                if "failed" in st and b not in failed_before[island.id]:
                    failed_before[island.id].add(b)
                    trigger = True
            if not states:
                continue
            line[str(island.id)] = states
            detail = _detail(island, config, t)
            ring = rings[island.id]
            ring.append(detail)
            if trigger:
                for d in ring:
                    key = (d["t"], island.id)
                    if key not in seen:
                        seen.add(key)
                        DETAILS.append(d)
                follow[island.id] = t + AFTER
            elif follow.get(island.id, -1) >= t:
                key = (t, island.id)
                if key not in seen:
                    seen.add(key)
                    DETAILS.append(detail)
        NW_LINES.append({"t": t, "islands": line})

    return record


def _summary(name: str) -> dict[str, Any]:
    """自己資本がマイナスになった（か破綻した）銀行ごとに、前 BEFORE ターンの貸し倒れを、
    呼んだ場所・用途ごとに足す。"""
    negative: list[dict[str, Any]] = []
    for line in NW_LINES:
        for iid, states in line["islands"].items():
            for b, st in states.items():
                if "nw" in st and st["nw"] < 0:
                    negative.append({"t": line["t"], "island": int(iid), "bank": b, "nw": st["nw"]})
    failures = []
    known: dict[tuple[int, str], int] = {}
    for line in NW_LINES:
        for iid, states in line["islands"].items():
            for b, st in states.items():
                if "failed" in st and (int(iid), b) not in known:
                    known[(int(iid), b)] = st["failed"]
                    failures.append({"t": st["failed"], "island": int(iid), "bank": b})
    causes = []
    targets = {(n["island"], n["bank"]): n["t"] for n in negative}
    for f in failures:
        targets.setdefault((f["island"], f["bank"]), f["t"])
    for (iid, b), t in sorted(targets.items()):
        sums: dict[str, int] = defaultdict(int)
        by_purpose: dict[str, int] = defaultdict(int)
        for w in WRITE_OFFS:
            if w["island"] == iid and w["lender"] == b and t - BEFORE < w["t"] <= t:
                sums[f"{w['where']} <- {w['where2']}"] += w["amount"]
                by_purpose[str(w["purpose"])] += w["amount"]
        causes.append(
            {
                "island": iid,
                "bank": b,
                "first_turn": t,
                "write_offs_by_caller": dict(sorted(sums.items(), key=lambda kv: -kv[1])),
                "write_offs_by_purpose": dict(sorted(by_purpose.items(), key=lambda kv: -kv[1])),
            }
        )
    return {
        "name": name,
        "receiver_limits": probe.RECEIVER_LIMITS,
        "negative_capital_turns": negative,
        "bank_failures": failures,
        "causes": causes,
        "write_off_records": len(WRITE_OFFS),
        "detail_records": len(DETAILS),
    }


def main(argv: list[str]) -> int:
    limits = argv[argv.index("--limits") + 1]
    if limits not in ("on", "off"):
        raise SystemExit("--limits は on か off")
    i = argv.index("--limits")
    argv = argv[:i] + argv[i + 2 :]
    name = argv[argv.index("--name") + 1]
    probe.RECEIVER_LIMITS = limits == "on"

    _install_write_off_hook()
    original = simulate.load_game

    def load_game(path=None):
        game = original(path)
        record = _recorder(game.config)
        run = game.engine.run_turn

        def run_turn(world):
            T[0] = world.turn + 1
            report = run(world)
            record(world, world.turn)
            return report

        game.engine.run_turn = run_turn
        return game

    simulate.load_game = load_game
    try:
        code = probe.main(argv)
    finally:
        simulate.load_game = original
        with open(f"{name}.bankdig.jsonl", "w", encoding="utf-8") as fh:
            for rec in NW_LINES:
                fh.write(json.dumps({"nw": rec}, ensure_ascii=False, default=str) + "\n")
            for rec in DETAILS:
                fh.write(json.dumps({"detail": rec}, ensure_ascii=False, default=str) + "\n")
            for rec in WRITE_OFFS:
                fh.write(json.dumps({"write_off": rec}, ensure_ascii=False, default=str) + "\n")
        with open(f"{name}.bankdig-summary.json", "w", encoding="utf-8") as fh:
            json.dump(_summary(name), fh, ensure_ascii=False, indent=1, default=str)
    print(f"bank_dig: probe exit {code}, write_offs {len(WRITE_OFFS)}, details {len(DETAILS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

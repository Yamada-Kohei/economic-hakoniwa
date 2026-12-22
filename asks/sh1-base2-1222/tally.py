"""sh1-base-1222 の集計: 直す前の main の指紋を、走りごとにそのまま並べる（本番の測り sh1-carriage の線 1 が読む）。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

TURNS = {"plan": 500, "open": 500, "war": 300}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    man = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    base = Path(man.get("work_dir") or Path(args.manifest).resolve().parent)
    digests, bad = {}, []
    for name, info in sorted(man["runs"].items()):
        files = [base / p for p in info.get("artifacts", {}).values()]
        probe = next((p for p in files if p.name.endswith(".sh1.json") and p.exists()), None)
        if probe is None:
            bad.append(name)
            continue
        data = json.loads(probe.read_text(encoding="utf-8"))
        key = name.removeprefix("sh1b-main-")
        digests[key] = data["digests"]
        if len(data["digests"]) != TURNS[data["scenario"]] // 20:
            bad.append(name)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    text = json.dumps(digests, ensure_ascii=False, indent=1)
    (out / "table.md").write_text(f"## 直す前の main の指紋（20 ターンごと）\n\n```json\n{text}\n```\n", encoding="utf-8")
    note = f"{len(digests)} 本" + (f"、そろわない物 {'・'.join(bad)}" if bad else "")
    line = {"id": "done", "verdict": "pass" if len(digests) == 4 and not bad else "hold", "note": note}
    (out / "tally-result.json").write_text(json.dumps({"lines": [line]}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

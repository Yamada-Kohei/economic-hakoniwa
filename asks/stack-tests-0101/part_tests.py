"""見直し待ちの直しを全部重ねた木で、全部の pytest を、いくつかの組に分けて回す。

作業ツリーは、ほかの組も同時に使うので変えない。手元に写しを作り、そこで訳の .mo を作り直し、腕 on
なら切り替えを入にしてから回す。終わったら写しを消す。

腕: next は main に入る時の既定のまま。on は、切で入る切り替え（下の ON）を全部入にする。

    python part_tests.py --arm next --part 1/12 --out next-p01.json
"""

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ON = (  # (節, 行の初めの名前, 前, 後)
    ("market", "whole_offers: false", "whole_offers: true"),
    ("market", "ask_low_after_freight: {enabled: false,", "ask_low_after_freight: {enabled: true,"),
    ("trade", "ask_at_restock: false", "ask_at_restock: true"),
    ("trade", "steady_net_by_good: false", "steady_net_by_good: true"),
    ("trade", "plan_second_bloc: false", "plan_second_bloc: true"),
    ("equipment", "power_keeps_up: false", "power_keeps_up: true"),
    ("equipment", "repair_with_subsidy: false", "repair_with_subsidy: true"),
    ("equipment", "generations:\n    enabled: false", "generations:\n    enabled: true"),
    ("firms", "state_funds_at_traded: false", "state_funds_at_traded: true"),
    ("firms", "group_project: false", "group_project: true"),
    ("firms", "small_build: {enabled: false,", "small_build: {enabled: true,"),
    ("firms", "reopen_closing: false", "reopen_closing: true"),
    ("bonds", "reopen: false", "reopen: true"),
    ("population", "health: {enabled: false,", "health: {enabled: true,"),
    ("population", "child_allowance: {enabled: false,", "child_allowance: {enabled: true,"),
)
# 設計書の差分は入れていないので、設計書とコードを突き合わせる試験は手元で回した（ここでは外す）
SKIP = ("test_docs_match.py", "test_spec_design.py", "test_default_off_switches.py")
LEAVE_OUT = shutil.ignore_patterns(".git", "uketsuke-run", "runs", "__pycache__", ".venv", "venv")


def switch_on(root: Path) -> None:
    path = root / "game.yaml"
    text = path.read_text(encoding="utf-8")
    for section, before, after in ON:
        body = re.search(rf"^{section}:.*?(?=^[a-z_]+:|\Z)", text, re.S | re.M)
        assert body, section
        hits = list(re.finditer(r"^  " + re.escape(before), body.group(0), re.M))
        assert len(hits) == 1, (section, before, len(hits))
        at = body.start() + hits[0].start() + 2
        text = text[:at] + after + text[at + len(before) :]
    path.write_text(text, encoding="utf-8", newline="\n")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--arm", choices=("next", "on"), required=True)
    p.add_argument("--part", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--only", default="")  # 試し: この言葉を含むファイルだけ
    a = p.parse_args()
    here = Path.cwd()
    started = time.perf_counter()
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", HK_SCALE="1")
    env["DJANGO_DEBUG"] = "1"
    disk = "/var/tmp" if os.path.isdir("/var/tmp") else None  # /tmp がメモリーの計算機がある
    base = Path(tempfile.mkdtemp(prefix="stack-", dir=disk))
    root = base / "tree"
    try:
        shutil.copytree(here, root, ignore=LEAVE_OUT, symlinks=True)
        if a.arm == "on":
            switch_on(root)
        py = [sys.executable, "-X", "utf8"]
        mo = subprocess.run(
            [*py, "tools/i18n/compile_messages.py"],
            cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", check=False,
        )  # fmt: skip
        parts = subprocess.run(
            [*py, "tools/ci/test_part.py", a.part],
            cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", check=True,
        )  # fmt: skip
        files = [f for f in parts.stdout.split() if not f.endswith(SKIP) and a.only in f]
        assert files, "回すファイルが無い"  # 無いまま pytest を呼ぶと、全部の試験が回る
        report = base / "report.xml"
        args = ["-q", "--tb=short", "-rfE", "-p", "no:cacheprovider", "-W", "ignore"]
        run = subprocess.run(
            [*py, "-m", "pytest", *args, f"--junitxml={report}", *files],
            cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=False,
        )  # fmt: skip
        text = run.stdout
        xml = report.read_text(encoding="utf-8") if report.exists() else ""
        bad = [line for line in text.splitlines() if re.match(r"(FAILED|ERROR) ", line)]
        out = {
            "arm": a.arm,
            "part": a.part,
            "python": platform.python_version(),
            "system": platform.system(),
            "files": len(files),
            "mo": mo.returncode,
            "code": run.returncode,
            "count": dict(re.findall(r'(tests|failures|errors|skipped)="(\d+)"', xml[:2000])),
            "bad": bad,
            "seconds": round(time.perf_counter() - started, 1),
            "text": text[-400_000:] if run.returncode else text[-3000:],
            "errors_text": run.stderr[-20_000:],
        }
    finally:
        shutil.rmtree(base, ignore_errors=True)
    (here / a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(a.arm, a.part, out["count"], "終わりのコード", out["code"], out["seconds"], "秒")
    return 0


if __name__ == "__main__":
    sys.exit(main())

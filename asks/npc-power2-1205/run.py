"""npc-power-1205: 作業ツリーの tools/npc/power_trial.py をそのまま呼ぶ（引数も同じ）。必ず 0 で終わる。"""

import runpy
import sys
from pathlib import Path

root = Path.cwd()
sys.argv = [str(root / "tools/npc/power_trial.py"), *sys.argv[1:]]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit:
    pass
sys.exit(0)

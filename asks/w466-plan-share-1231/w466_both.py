"""w466-plan-share: 腕 both（FM-105 と FX-131 が入）だけを、新しく作った世界（--kind new）と 49 島の写し（--kind copy）で回す。数え方は w466_new_probe.py・w466_copy_probe.py のまま。

    python w466_both.py --kind new --scenario plan --seed 107 --turns 500 --name w466-both-plan-s107
"""

import sys


def main(argv: list[str]) -> int:
    i = argv.index("--kind")
    kind, rest = argv[i + 1], argv[:i] + argv[i + 2 :]
    if kind not in ("new", "copy"):
        raise SystemExit("--kind は new か copy")
    if kind == "new":
        import w466_new_probe as probe
    else:
        import w466_copy_probe as probe
    return probe.main(["--arm", "both", *rest])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

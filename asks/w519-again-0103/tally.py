"""w519-again の読み: 1 回目（w519-look-0101）と 2 回目（w519-again-0103）を合わせた 32 組で、組（set）に FX-144 を
足した腕（scar）を、足した分だけの線で読む。読み方は README.md（回す前に決めた）。

python -I tally.py <w487-look-0101 の結果> <w519-look-0101 の結果> <w519-again-0103 の結果>"""

import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SEEDS = {"plan": range(361, 366), "open": range(361, 364), "small": range(391, 395), "independent": (361, 362), "none": (361,), "war": (361,)}  # fmt: skip


def module(name, path, near=None):
    if near:
        sys.path.insert(0, near)
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def asks(name):
    for base in (os.path.join(HERE, ".."), "/tmp/asks-wt/asks"):
        p = os.path.join(base, name, "tally.py")
        if os.path.exists(p):
            return p
    raise SystemExit(f"{name}/tally.py が無い")


first = os.path.dirname(asks("w519-look-0101"))
look = module("look519", asks("w519-look-0101"), near=os.path.dirname(asks("w487-look-0101")))
t = look.t


def rows(get):
    out = []
    for scene, seeds in get["seeds"].items():
        for seed in seeds:
            v = [t.view(get[a][0], f"{get[a][1]}-{a}-full-{scene}-s{seed}") for a in ("set", "scar")]
            turns = 500 if scene in t.LONG else 300
            if any(x is None or x["w"]["turns"] != turns for x in v):
                print("そろっていない:", scene, seed)
                continue
            assert v[0]["s"]["switch"] in ([True, True], [True, True, False]) and v[1]["s"]["switch"] == [True] * 3
            out.append((scene, seed, *v))
    return out


def read(title, pairs, collapse):
    print(f"\n######## {title}（{len(pairs)} 組）")
    limits = {"燃料の無い火力の月": 0.90, "停電の島×月": 1.05, "電気の足りない割合": 1.05, "足りない割合の和": 1.01, "4 つの食べ物": 1.03, "失業率 20% 超": 1.07,
              "倒産と閉鎖": 1.04, "計画経済の足りない割合": 1.03, "計画経済の食べ物": 1.05}  # fmt: skip
    ok = {}
    for name, f in look.LOOKS.items():
        a, b = t.both(pairs, f)
        text = f"{name} {a:,.6g} → {b:,.6g}（{t.ratio((a, b)):.3f} 倍、揺れ ±{look.noise(pairs, f):.3f}"
        if name in limits:
            ok[name] = t.line("・", f"{text}、線 {limits[name]} 倍まで）", t.ratio((a, b)) <= limits[name])
        elif name == "実質 GDP":
            ok[name] = t.line("・", f"{text}、線 0.994 倍以上）", t.ratio((a, b)) >= 0.994)
        elif name == "崩れ":
            ok[name] = t.line("・", f"{text}、線 +{collapse} まで）", b <= a + collapse)
        else:
            print(f"・ 並べるだけ  {text}）")
    return ok


def main(old, mid, new):
    one = rows({"seeds": t.FULL, "set": (old, "w487k"), "scar": (mid, "w519k")})
    two = rows({"seeds": SEEDS, "set": (new, "w519a"), "scar": (new, "w519a")})
    if len(one) != 16:
        raise SystemExit("1 回目の組が足りない")
    read("1 回目だけ", one, 15)
    if len(two) != 16:
        print("2 回目がそろっていない:", len(two), "/ 16")
        return 1
    alone = read("2 回目だけ", two, 15)
    both = read("合わせた 32 組", one + two, 30)
    add = all(both.values()) and alone["燃料の無い火力の月"]
    print("\n先に決めた読み方:", "FX-144 を組に足して、見直しを頼む" if add else "FX-144 は作らない")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))

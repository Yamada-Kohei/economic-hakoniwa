"""tally.py <by-run の場所>: でたらめな命令の点検の結果を表にする。止まった組と、受け付けの誤りを、同じわけごとにまとめる。"""
import collections, glob, json, os, sys

rows = [json.load(open(p, encoding="utf-8")) for p in sorted(glob.glob(os.path.join(sys.argv[1], "*", "rand31-*.json")))]
print("戻った組", len(rows), "/ 32")
for arm, label in (("next", "既定のまま"), ("all", "入にするかもしれない切り替えを全部入に")):
    r = [x for x in rows if x["arm"] == arm]
    o = collections.Counter()
    kinds = collections.Counter()
    for x in r:
        for k in ("queued", "done", "failed"):
            o[k] += x["orders"][k]
        kinds.update(x["orders"]["kinds"])
    stop = [x for x in r if x["stopped"]]
    err = collections.Counter((e.get("type"), e.get("kind"), str(e.get("message", e.get("error")))[:120]) for x in r for e in x["accept_errors"])
    print(f"\n== {arm}（{label}） {len(r)} 組、合計 {sum(x['turns_done'] for x in r)} ターン、命令 {o['queued']}（実行 {o['done']}・失敗 {o['failed']}）、命令の種類 {len(kinds)}")
    print("止まった組:", len(stop), "" if stop else "（なし）", "　受け付けの誤り:", sum(err.values()))
    for x in stop:
        s = {k: v for k, v in x["stopped"].items() if k != "orders"}
        print(f"  種 {x['seed']}: {json.dumps(s, ensure_ascii=False)[:900]}")
    for k, n in err.most_common(20):
        print("  受け付け", n, k)
    short = [x["seed"] for x in r if not x["stopped"] and x["turns_done"] < x["turns"]]
    if short:
        print("  途中までの組:", short)
print("\n判定:", "合格（止まった組も受け付けの誤りも 0）" if rows and len(rows) == 32 and not any(x["stopped"] or x["accept_errors"] for x in rows) else "見直し（上のわけを直す）")

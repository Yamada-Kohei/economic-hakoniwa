"""kinds.py <腕 a の印> <腕 b の印> <所>…: 倒産・閉鎖を施設の種類で比べる（計画経済でない国）"""
import json,glob,sys,collections,os,re
a,b=sys.argv[1:3]; T={a:collections.Counter(),b:collections.Counter()}; n=collections.Counter()
for d in sys.argv[3:]:
    for p in glob.glob(d+'/*.w444.json'):
        m=re.match(r'(w\d+k-\w+?)-full-(.*)\.w444\.json$',os.path.basename(p))
        if not m or m[1] not in T: continue
        n[m[1]]+=1
        for k,v in json.load(open(p))['events'].items():
            e,kind,grp,per=(k.split('|')+['','',''])[:4]
            if grp=='other' and e in ('facility_bankrupt','facility_closed'): T[m[1]][e[9:]+' '+kind]+=v
print(n)
for x in sorted(set(T[a])|set(T[b]),key=lambda x:-abs(T[b][x]-T[a][x]))[:22]: print(f'{x:44s} {T[a][x]:6d} → {T[b][x]:6d}  {T[b][x]-T[a][x]:+d}')

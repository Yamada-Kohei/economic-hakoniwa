// 手引き「産業のつながり」の図と表（/help/chain/）。データは server/web/chain_map.py が作る
(function(){
const D=JSON.parse(document.getElementById('chain-data').textContent);
const G=D.goods, F=D.facs, S=D.sinks;
// 作り方の量は書いてあるとおりに（量の刻みは小数第 3 位まで。chain_map の _amounts）
const fmt=v=>Number(v).toLocaleString('ja-JP',{maximumFractionDigits:3});
const tierCls=g=>({1:'raw',2:'mid',3:'fin'})[G[g].tier]||'fin';
const tierName={raw:gettext('原料'),mid:gettext('中間財'),fin:gettext('最終財')};
const dot=gettext('・');
const gname=g=>G[g]?G[g].n:g;
const isArms=g=>G[g]&&G[g].arms;

// 図の列（並べ方だけ。中身はデータから）
const COLS=D.cols;
const COLHEAD=[gettext('原料'),gettext('一次加工'),gettext('加工'),gettext('組み立て'),gettext('完成品'),gettext('使い道')];
const colOf={}; COLS.forEach((c,i)=>c.forEach(g=>colOf[g]=i));

// 線: 施設の作り方の「使う物 → 作る物」
const isExtra=r=>r.auto||r.grade>0; // auto: 電子機器で自動化した作り方（アルミ版の自動化も。MI-70）
const EDGES=new Map();
const has=(list,g)=>list.some(x=>x[0]===g);
// 原料に混ぜられる物（製鉄所の鉄くず。f.mix は [品目, 産出のうちそれから作れる割合]）の説明
const mixNote=f=>interpolate(gettext('安いときは、作る量の %(share)s までを混ぜて作る'),{share:`${Math.round(f.mix[1]*100)}%`},true);
for(const f of F){
  const rs=f.r.filter(r=>r.out.length);
  const outs=new Set(rs.flatMap(r=>r.out.map(x=>x[0])));
  for(const o of outs){
    const base=rs.filter(r=>!isExtra(r)&&has(r.out,o));
    const all=rs.filter(r=>has(r.out,o));
    const ins=new Set(all.flatMap(r=>r.in.map(x=>x[0])));
    for(const i of ins){
      const solid=base.length>0&&base.every(r=>has(r.in,i));
      const onlyAuto=all.filter(r=>has(r.in,i)).every(r=>r.auto);
      const k=i+'>'+o;
      const e=EDGES.get(k)||{i,o,solid:false,auto:true,via:new Set()};
      e.solid=e.solid||solid; e.auto=e.auto&&onlyAuto; e.via.add(f.n);
      EDGES.set(k,e);
    }
    if(f.mix){ // 混ぜられる物からも線を引く（混ぜないときもあるので点線）
      const k=f.mix[0]+'>'+o;
      const e=EDGES.get(k)||{i:f.mix[0],o,solid:false,via:new Set()};
      e.auto=false; e.via.add(f.n);
      EDGES.set(k,e);
    }
  }
}
// 作るのに電力が要る品目
const needsPower=new Set([...EDGES.values()].filter(e=>e.i==='electricity').map(e=>e.o));

const opt={arms:false,power:false,auto:false};
let sel=null; // {type:'g'|'s', id}

const NW=104,NH=28,GAPY=8,COLW=142,PADX=14,PADT=34;
const svgNS='http://www.w3.org/2000/svg';
const el=(t,a={},p)=>{const n=document.createElementNS(svgNS,t);for(const k in a)n.setAttribute(k,a[k]);if(p)p.appendChild(n);return n;};

function visibleGoods(){
  return COLS.map(c=>c.filter(g=>G[g]&&(opt.arms||!isArms(g))));
}
function visEdges(){
  return [...EDGES.values()].filter(e=>{
    if(!opt.arms&&(isArms(e.i)||isArms(e.o)))return false;
    if(e.i==='electricity'&&!opt.power)return false;
    if(e.auto&&!opt.auto)return false;
    return colOf[e.i]!==undefined&&colOf[e.o]!==undefined;
  });
}
function visSinks(){return S.filter(s=>opt.arms||s.id!=='army');}

let POS={}, svg;
function draw(){
  const cols=visibleGoods(), sinks=visSinks();
  const rows=Math.max(...cols.map(c=>c.length),sinks.length);
  const H=PADT+rows*(NH+GAPY)+12, W=PADX*2+5*COLW+NW;
  POS={};
  const chart=document.getElementById('chain-chart'); chart.innerHTML='';
  svg=el('svg',{viewBox:`0 0 ${W} ${H}`,width:W,height:H,role:'img','aria-label':gettext('品目どうしのつながりの図')},chart);
  COLHEAD.forEach((h,i)=>el('text',{x:PADX+i*COLW+NW/2,y:20,'text-anchor':'middle',class:'colhead'},svg).textContent=h);
  const place=(list,ci,key)=>{
    const off=PADT+(rows-list.length)*(NH+GAPY)/2;
    list.forEach((id,j)=>POS[key+id]={x:PADX+ci*COLW,y:off+j*(NH+GAPY)});
  };
  cols.forEach((c,i)=>place(c,i,'g:'));
  place(sinks.map(s=>s.id),5,'s:');
  const eg=el('g',{},svg), ng=el('g',{},svg);
  const ve=visEdges();
  for(const e of ve){
    const a=POS['g:'+e.i], b=POS['g:'+e.o]; if(!a||!b)continue;
    let d;
    const ay=a.y+NH/2, by=b.y+NH/2;
    if(colOf[e.o]>colOf[e.i]){const x1=a.x+NW,x2=b.x,m=(x2-x1)*.5;d=`M${x1},${ay} C${x1+m},${ay} ${x2-m},${by} ${x2},${by}`;}
    else if(colOf[e.o]<colOf[e.i]){const x1=a.x,x2=b.x+NW,m=Math.max(30,(x1-x2)*.5);d=`M${x1},${ay} C${x1-m},${ay} ${x2+m},${by} ${x2},${by}`;}
    else{const x=a.x+NW,bul=26+Math.abs(by-ay)*.12;d=`M${x},${ay} C${x+bul},${ay} ${x+bul},${by} ${x},${by}`;}
    const p=el('path',{d,class:'edge'+(e.solid?'':' opt')+(e.i==='electricity'?' pow':''),'marker-end':''},eg);
    p.dataset.i=e.i;p.dataset.o=e.o;
  }
  for(const s of sinks){
    const b=POS['s:'+s.id];
    for(const g of s.g){
      const a=POS['g:'+g]; if(!a)continue;
      const x1=a.x+NW,x2=b.x,ay=a.y+NH/2,by=b.y+NH/2,m=(x2-x1)*.4;
      const p=el('path',{d:`M${x1},${ay} C${x1+m},${ay} ${x2-m},${by} ${x2},${by}`,class:'edge sinkE'},eg);
      p.dataset.g=g;p.dataset.s=s.id;
    }
  }
  const mk=(key,label,cls,extra)=>{
    const p=POS[key]; const g=el('g',{class:'node '+cls,transform:`translate(${p.x},${p.y})`,tabindex:0,role:'button','aria-label':label},ng);
    el('rect',{width:NW,height:NH,rx:5},g);
    el('text',{x:9,y:NH/2+5,'font-size':13},g).textContent=label;
    if(extra)extra(g);
    g.dataset.key=key;
    const go=()=>{const [t,id]=key.split(':');select(sel&&sel.id===id?null:{type:t,id});};
    g.addEventListener('click',go);
    g.addEventListener('keydown',ev=>{if(ev.key==='Enter'||ev.key===' '){ev.preventDefault();go();}});
    return g;
  };
  cols.flat().forEach(gid=>mk('g:'+gid,gname(gid),tierCls(gid),g=>{
    if(needsPower.has(gid)&&!opt.power)el('text',{x:NW-14,y:NH/2+4,class:'bolt'},g).textContent='⚡';
  }));
  sinks.forEach(s=>mk('s:'+s.id,s.n,'sink'));
  applySel();
}

function closure(start,dir,ve){
  const out=new Set(), st=[start];
  while(st.length){const x=st.pop();for(const e of ve){const [a,b]=dir==='up'?[e.o,e.i]:[e.i,e.o];if(a===x&&!out.has(b)&&b!==start){out.add(b);st.push(b);}}}
  return out;
}
function applySel(){
  if(!svg)return;
  svg.classList.toggle('dim',!!sel);
  svg.querySelectorAll('.node').forEach(n=>n.classList.remove('sel','up','down','hit'));
  svg.querySelectorAll('.edge').forEach(p=>p.classList.remove('up','down','on'));
  if(!sel){renderPanel();return;}
  const ve=visEdges();
  if(sel.type==='g'){
    const up=closure(sel.id,'up',ve), down=closure(sel.id,'down',ve);
    svg.querySelectorAll('.node').forEach(n=>{const k=n.dataset.key;
      if(k==='g:'+sel.id)n.classList.add('sel');
      else if(up.has(k.slice(2))&&k.startsWith('g:'))n.classList.add('up');
      else if(down.has(k.slice(2))&&k.startsWith('g:'))n.classList.add('down');});
    svg.querySelectorAll('.edge:not(.sinkE)').forEach(p=>{const i=p.dataset.i,o=p.dataset.o;
      if((o===sel.id||up.has(o))&&up.has(i))p.classList.add('up');
      else if((i===sel.id||down.has(i))&&down.has(o))p.classList.add('down');});
    svg.querySelectorAll('.edge.sinkE').forEach(p=>{if(p.dataset.g===sel.id){p.classList.add('on');const n=svg.querySelector(`[data-key="s:${p.dataset.s}"]`);n&&n.classList.add('hit');}});
    renderPanel(up,down);
  }else{
    const s=S.find(x=>x.id===sel.id);
    svg.querySelector(`[data-key="s:${s.id}"]`).classList.add('sel');
    svg.querySelectorAll('.edge.sinkE').forEach(p=>{if(p.dataset.s===s.id){p.classList.add('on');const n=svg.querySelector(`[data-key="g:${p.dataset.g}"]`);n&&n.classList.add('hit');}});
    renderPanel();
  }
}
function select(s){sel=s;applySel();}

// chain_data の単位は表示名（英語では複数形）。表では統計と違って日本語の数と単位の間を空けない。
const unitFormats=new Map([
  [gettext(' トン').trim(),n=>ngettext('%(count)sトン','%(count)sトン',n)],
  [gettext(' 台').trim(),n=>ngettext('%(count)s台','%(count)s台',n)],
  [gettext(' 個').trim(),n=>ngettext('%(count)s個','%(count)s個',n)],
  [gettext(' 隻').trim(),n=>ngettext('%(count)s隻','%(count)s隻',n)],
  [gettext(' 組').trim(),n=>ngettext('%(count)s組','%(count)s組',n)],
  [gettext(' ガロン').trim(),n=>ngettext('%(count)sガロン','%(count)sガロン',n)],
  [gettext(' バレル').trim(),n=>ngettext('%(count)sバレル','%(count)sバレル',n)],
  [gettext(' 人月').trim(),n=>ngettext('%(count)s人月','%(count)s人月',n)],
]);
function quantity(amount,unit,value){
  if(!unit)return amount;
  const format=unitFormats.get(unit);
  return format?interpolate(format(value),{count:amount},true)
    :interpolate(gettext('%(amount)s%(unit)s'),{amount,unit},true);
}
const goodLabel=(g,q)=>q===undefined?gname(g):interpolate(gettext('%(name)s %(quantity)s'),{
  name:gname(g),quantity:quantity(`<span class="num">${fmt(q)}</span>`,G[g]?.u,q)
},true);
const gspan=(g,q)=>`<span class="g${g==='electricity'?' e':''}">${goodLabel(g,q)}</span>`;
const chip=g=>`<button type="button" class="chip ${tierCls(g)}" data-g="${g}">${gname(g)}</button>`;
const recName=(f,r)=>r.rn||(f.r.length>1?r.id:'');
// 作り方の並び rs で作る物の名前（同じ名前は 1 つに。物を作らない学校などは ''）
const outNames=rs=>[...new Set(rs.flatMap(r=>r.out.map(x=>gname(x[0]))))].join(dot);
function renderPanel(up,down){
  const P=document.getElementById('chain-panel');
  if(!sel){P.innerHTML=`<p class="hint">${gettext('図の品目か使い道を押すと、ここに作る施設・使う施設・さかのぼると要る原料が出ます。下の表の品目名からも選べます。')}</p>`;return;}
  if(sel.type==='s'){
    const s=S.find(x=>x.id===sel.id);
    P.innerHTML=`<div class="title"><b>${s.n}</b><span class="tag sink">${gettext('使い道')}</span></div><p class="small">${s.note}</p><div class="chips">${s.g.filter(g=>opt.arms||!isArms(g)).map(chip).join('')}</div>`;
    bindChips(P);return;
  }
  const g=sel.id, info=G[g], cls=tierCls(g);
  const makers=[],users=[];
  for(const f of F)for(const r of f.r){
    const o=r.out.find(x=>x[0]===g); if(o)makers.push({f,r});
    const i=r.in.find(x=>x[0]===g); if(i)users.push({f,r,q:i[1]});
  }
  const item=(name,detail)=>`<li>${interpolate(gettext('%(name)s: %(detail)s'),{name,detail},true)}</li>`;
  const mk=makers.map(({f,r})=>{
    const name=`<b>${f.n}</b>`, recipe=recName(f,r);
    const label=recipe?interpolate(gettext('%(name)s（%(recipe)s）'),{name,recipe},true):name;
    const inputs=r.in.length?r.in.map(x=>gspan(x[0],x[1])).join(dot):gettext('材料なし');
    const outputs=r.out.map(x=>gspan(x[0],x[1])).join(dot);
    return item(label,interpolate(r.res?gettext('%(inputs)s → %(outputs)s ・鉱脈が要る'):gettext('%(inputs)s → %(outputs)s'),{inputs,outputs},true));
  }).concat(F.filter(f=>f.mix&&f.r.some(r=>has(r.out,g))).map(f=>item(`<b>${f.n}</b>`,
    interpolate(gettext('%(good)s（%(note)s）'),{good:gspan(f.mix[0]),note:mixNote(f)},true))))
    .join('')||`<li>${gettext('どの施設も作らない')}</li>`;
  const byFac=new Map();
  users.forEach(u=>{const k=u.f.n;const cur=byFac.get(k)||[];cur.push(u);byFac.set(k,cur);});
  const us=[...byFac.entries()].map(([n,list])=>{
    const outs=outNames(list.map(u=>u.r));
    const qs=[...new Set(list.map(u=>fmt(u.q)))];
    const amount=quantity(qs.join(gettext(' / ')),info.u,qs.length===1?list[0].q:qs.length);
    return item(`<b>${n}</b>`,outs
      ?interpolate(gettext('%(inputs)s → %(outputs)s'),{inputs:amount,outputs:outs},true)
      :interpolate(gettext('%(amount)s（教材として使う）'),{amount},true));})
    // 混ぜて使う施設（混ぜる量はそのときの値段と手元しだいなので、量でなく割合の上限を書く）
    .concat(F.filter(f=>f.mix&&f.mix[0]===g).map(f=>item(`<b>${f.n}</b>`,
      interpolate(gettext('%(inputs)s → %(outputs)s'),{inputs:mixNote(f),outputs:outNames(f.r)},true))))
    .join('')||`<li>${gettext('工場の材料には使わない')}</li>`;
  const sk=S.filter(s=>s.g.includes(g)).map(s=>s.n).join(gettext('、'))||gettext('なし');
  const raws=[...(up||[])].filter(x=>G[x]&&G[x].tier===1);
  P.innerHTML=`<div class="title"><b>${info.n}</b><span class="tag ${cls}">${tierName[cls]}</span><span class="small">${interpolate(gettext('単位 %(unit)s'),{unit:info.u||'—'},true)}</span></div>
  <div class="kv">
    <div>${gettext('作る施設')}</div><div><ul>${mk}</ul></div>
    <div>${gettext('材料に使う施設')}</div><div><ul>${us}</ul></div>
    <div>${gettext('最後に使う所')}</div><div>${sk}</div>
    <div>${gettext('さかのぼると要る原料')}</div><div class="chips">${raws.length?raws.map(chip).join(''):`<span class="small">${gettext('なし（これ自体が原料、または材料なしで作る）')}</span>`}</div>
    <div>${gettext('これを使って作る物')}</div><div class="chips">${down&&down.size?[...down].map(chip).join(''):`<span class="small">${gettext('なし')}</span>`}</div>
  </div>
  <p class="small">${gettext('今の図に出している線（兵器・電力・自動化の切り替え）でたどっています。')}</p>`;
  bindChips(P);
}
function bindChips(root){root.querySelectorAll('.chip[data-g],.g-link').forEach(b=>b.addEventListener('click',()=>{
  const g=b.dataset.g; if(isArms(g)&&!opt.arms){opt.arms=true;document.getElementById('chain-arms').checked=true;draw();}
  select({type:'g',id:g}); document.getElementById('chain-chart').scrollIntoView({behavior:'smooth',block:'start'});
}));}

// 産業ごとの表
// chain_data の ind は産業の識別子でなく表示名。品目名と区別して packs の industries.yaml と訳をそろえる。
const categories={commerce:gettext('商業'),education:gettext('教育'),health:gettext('医療')};
const ORDER=[
  pgettext('産業の分類','農業'),pgettext('産業の分類','鉱業'),pgettext('産業の分類','エネルギー'),
  pgettext('産業の分類','鉄鋼業'),pgettext('産業の分類','非鉄'),pgettext('産業の分類','石油'),
  pgettext('産業の分類','食品'),pgettext('産業の分類','繊維'),pgettext('産業の分類','消費財'),
  pgettext('産業の分類','機械'),pgettext('産業の分類','電子機器'),pgettext('産業の分類','自動車'),
  pgettext('産業の分類','造船'),pgettext('産業の分類','兵器'),categories.commerce,categories.education,
  categories.health
];
const groupOf=f=>f.ind||categories[f.cat]||gettext('その他');
function renderTable(){
  const groups=new Map();
  F.forEach(f=>{const k=groupOf(f);(groups.get(k)||groups.set(k,[]).get(k)).push(f);});
  const keys=[...groups.keys()].sort((a,b)=>(ORDER.indexOf(a)+99)%99-(ORDER.indexOf(b)+99)%99);
  const link=(g,q)=>`<button type="button" class="chip ${tierCls(g)} g-link" data-g="${g}" style="padding:0 6px">${goodLabel(g,q)}</button>`;
  const recHtml=(f,r)=>{
    const lab=recName(f,r);
    const labor=r.labor<1?interpolate(gettext('人手 %(percent)s%'),{percent:Math.round(r.labor*100)},true):'';
    const harvest=r.grow?interpolate(ngettext('収穫まで %(count)s か月','収穫まで %(count)s か月',r.grow),{count:r.grow},true):'';
    return `<div class="rec">${lab||labor||harvest?`<span class="rn">${[lab,labor,harvest].filter(Boolean).join(gettext(' ・ '))}</span>`:''}
      <div class="flow">${r.in.length?r.in.map(x=>link(x[0],x[1])).join(''):`<span class="small">${gettext('材料なし')}</span>`}<span class="arrow">→</span>${r.out.length?r.out.map(x=>link(x[0],x[1])).join(''):`<span class="small">${f.cat==='health'?categories.health:gettext('教育の水準')}</span>`}</div></div>`;
  };
  document.getElementById('chain-table').innerHTML=keys.map(k=>`<div class="ind"><h3>${k}</h3>${groups.get(k).map(f=>{
    const st=f.staff||{}; const total=Object.values(st).reduce((a,b)=>a+b,0);
    const place=[f.terrain.join(dot),f.coastal?gettext('海に面する'):'',f.water?gettext('水が集まる所'):'',f.zone==='commercial'?gettext('商業地'):'',f.r.some(r=>r.res)?gettext('鉱脈が要る'):''].filter(Boolean).join(dot);
    const main=f.r.filter(r=>!r.grade), grades=f.r.filter(r=>r.grade);
    const workers=st.engineer
      ?interpolate(gettext('人手 %(total)s（技術者 %(engineers)s）'),{total:fmt(total),engineers:fmt(st.engineer)},true)
      :interpolate(gettext('人手 %(total)s'),{total:fmt(total)},true);
    const build=interpolate(ngettext('建てる: %(count)s か月','建てる: %(count)s か月',f.turns),{count:f.turns||'—'},true);
    const materials=f.mat.map(([g,q])=>interpolate(gettext('%(name)s %(quantity)s'),{name:gname(g),quantity:quantity(fmt(q),G[g].u,q)},true));
    return `<div class="card"><div class="head"><b>${f.n}</b><span class="small num">${workers}</span></div>
      <div class="meta"><span>${interpolate(gettext('場所: %(place)s'),{place:place||'—'},true)}</span><span>${[build,...materials].join(dot)}</span></div>
      ${main.map(r=>recHtml(f,r)).join('')}
      ${f.mix?`<div class="rec"><span class="rn">${mixNote(f)}</span><div class="flow">${link(f.mix[0])}</div></div>`:''}
      ${grades.length?`<details><summary>${interpolate(ngettext('機械化・近代化した作り方（%(count)s）','機械化・近代化した作り方（%(count)s）',grades.length),{count:grades.length},true)}</summary>${grades.map(r=>recHtml(f,r)).join('')}</details>`:''}
    </div>`;}).join('')}</div>`).join('');
  bindChips(document.getElementById('chain-table'));
}
function renderSinks(){
  document.getElementById('chain-sinks').innerHTML=S.map(s=>`<div><b>${s.n}</b><span class="small">${s.note}</span><div class="chips">${s.g.map(chip).join('')}</div></div>`).join('');
  bindChips(document.getElementById('chain-sinks'));
}

document.getElementById('chain-arms').addEventListener('change',e=>{opt.arms=e.target.checked;if(sel&&!opt.arms&&(isArms(sel.id)||sel.id==='army'))sel=null;draw();});
document.getElementById('chain-power').addEventListener('change',e=>{opt.power=e.target.checked;draw();});
document.getElementById('chain-auto').addEventListener('change',e=>{opt.auto=e.target.checked;draw();});
const chartEl=document.getElementById('chain-chart'), fitBtn=document.getElementById('chain-fit');
fitBtn.addEventListener('click',()=>{const on=chartEl.classList.toggle('fit');fitBtn.textContent=on?gettext('元の大きさで見る'):gettext('画面の幅に合わせる');});
document.getElementById('chain-clear').addEventListener('click',()=>select(null));
if(window.innerWidth>=900){chartEl.classList.add('fit');fitBtn.textContent=gettext('元の大きさで見る');}
draw(); renderTable(); renderSinks();
})();

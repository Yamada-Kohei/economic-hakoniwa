// 連なった山（山塊）: 辺でつながった山のマス（施設のないもの）をひとまとまりとして、
// 真ん中ほど高い一つの山の形に描く。マスが多いほど頂上を高くする。見た目だけで、ゲームの計算
// （地形のマス・高さ・当たり判定）は変えない。1 マスだけの山は、これまでどおり terrain/mountain の絵。
//
// 形の作り方: 各マスを SUB×SUB の小さな格子に分け、格子の点ごとに高さを決める。
// 峰ごとに f = (縁までの距離) / (縁までの距離 + 峰までの距離) を求め、高さ = 峰の高さ × f^GAMMA の
// いちばん高いもの。縁（山でないマスとの境）で 0、峰で最大、その間はなめらかにつながり、峰と峰の間は
// 鞍部になる。主峰は縁から一番遠い点、大きな山塊には低めの峰を足す。中腹には座標から決まる揺らぎで
// 尾根と谷を刻み、裾から中腹のなだらかな所には針葉樹を植える（乱数は使わず、いつも同じ形）。
// 隣のマスと共有する点は同じ式で決まるので、マスの境目で段差が出ない。描くのはマスごと（奥から手前の
// 順は renderer.js のまま）で、マスの中も升を奥から手前へ描くので、手前の斜面や建物が奥を正しく隠す。

const TIP = 0.5; // 頂上の丸み（マスの幅を 1 として）
const FOOT = 0.45; // 裾の立ち上がりの幅（マスの幅を 1 として）
const SITE_SHARE = 0.9; // 山塊の中に建つ施設の平らな所の高さ（その場所の山の高さに対する割合。少し削った台地）
const SITE_CLEAR = -4; // 施設のすぐ手前の斜面が、平らな所より高くてよい分（ピクセル。負なら低く）
const SITE_SLOPE = 16; // 施設から手前へ 1 マス進むごとに許す高さ（ピクセル）
const SITE_FOOT = 0.8; // 施設の平らな所から元の斜面へ戻る幅（マスの幅を 1 として）
const SITE_RELAX = 150; // 帯の外や奥へ、抑えを緩める速さ（ピクセル）
const PEAK_GAP = 1.8; // 峰どうしの間（マスの幅を 1 として）
const RELIEF = 0.45; // 尾根と谷の深さ（中腹の高さに対する割合）
const PEAK_STEEP = 70; // 峰の高さの上限 = PEAK_STEEP × (縁までの距離 + 0.6)。縁の近くで尖りすぎない
const TREE_LINE = 0.6; // 木が生える高さの上限（頂上の高さに対する割合）
const TREE_DENSITY = 1.1; // 裾での木の多さ（升ごとに植える割合。上ほど減る）
const TREE_LIT = "#346630"; // 木の明るい側（森の地形の絵と同じ）
const TREE_SHADE = "#2a5226"; // 木の暗い側
const ROCK_FROM = 0.45; // これより上（頂上の高さに対する割合）から、面ごとの陰の岩肌に変えていく
const ROCK_FULL = 0.75; // ここで岩肌になりきる
const SMOOTH_CONTRAST = 1.3; // 裾から中腹のなめらかな陰の強さ
const SMOOTH_MIN = 0.78; // その陰のいちばん暗いところ（暗すぎると汚れのように見える）
const SUB = 4; // 1 マスの格子の分け方（4×4 の升に、三角形 32 枚）
const GAMMA = 1.3; // 1 より大きいと裾がなだらかに広がり、上ほど急になる（実際の山の形）
const PEAK_BASE = 40; // 頂上の高さの物差し（ピクセル）。1 マスの山の絵の頂上（上面の真ん中から 40 ほど）
const PEAK_POWER = 0.42; // マスの数 k に対して高さ = PEAK_BASE × k^PEAK_POWER
const PEAK_MAX = 150; // 高さの上限（ピクセル）
const SNOW_FROM = 105; // 頂上がこれより高い山だけ雪を載せる（ピクセル）
const LIGHT = normalize([-0.22, 0.55, 1]); // 光の向き（u: 右下、v: 左下、上）。左の面（v 向き）が明るく、右の面（u 向き）が暗い
const Z_UNIT = 30; // 高さのピクセルを格子の単位に直す割り（陰の付き方だけに使う）

// 色: 裾は平地の色、林の緑、草と岩の混じり、岩、雪（地形の絵 terrain/mountain の色から）
const PALETTE = [
  [0.0, [140, 193, 99]],
  [0.18, [86, 144, 66]],
  [0.4, [62, 108, 49]],
  [0.58, [127, 140, 93]],
  [0.78, [138, 128, 110]],
  [1.0, [163, 153, 132]],
];
const SNOW = [236, 239, 242];

const cache = new WeakMap();

/**
 * 地図の山塊を求める。返り値は { tiles, sites }。
 * - tiles: マスの番号 → 山塊（施設のない山のマス。山のマスが 2 つ以上つながった山塊だけ）
 * - sites: マスの番号 → { cluster, lift }（山塊の中に建つ施設のマス。lift は中腹の平らな所の高さ（ピクセル））
 * 同じ地図・同じ施設の並びなら作り直さない（煙の動きで毎秒何度も描き直すため）。
 */
export function massifTiles(map, defs, facilityAt = facilityIndex(map)) {
  const key = signature(map, facilityAt);
  const hit = cache.get(map);
  if (hit && hit.key === key) return hit.result;
  const result = buildMassifs(map, defs, facilityAt);
  cache.set(map, { key, result });
  return result;
}

/**
 * 山塊の中に建つ施設を持ち上げる高さ（地面の段の単位）。地図の当たり判定（main.js の heightOf）が
 * 絵と同じ所を指すように使う。山塊がなければ 0。
 */
export function massifSiteSteps(map, defs, x, y) {
  const site = massifTiles(map, defs).sites.get(y * map.size + x);
  return site ? site.lift / (defs.theme?.step_height || 8) : 0;
}

function facilityIndex(map) {
  const at = new Map();
  for (const f of map.facilities || []) at.set(f.y * map.size + f.x, f);
  return at;
}

const MASSIF_TERRAIN = "mountain";

function signature(map, facilityAt) {
  // 山のマスと、そこに建つ施設の並び（変わったら作り直す）
  const t = map.terrain;
  let s = `${map.size}:`;
  for (let i = 0; i < t.length; i++) if (t[i] === MASSIF_TERRAIN) s += facilityAt.has(i) ? `${i}f,` : `${i},`;
  return s;
}

export function buildMassifs(map, defs, facilityAt) {
  const n = map.size;
  // 山塊は山のマスのつながり（施設の建つ山のマスも含める。鉱山があっても山は一つ）
  const isMountain = (x, y) => x >= 0 && y >= 0 && x < n && y < n && map.terrain[y * n + x] === MASSIF_TERRAIN;
  const isSite = (x, y) => facilityAt.has(y * n + x);
  const seen = new Uint8Array(n * n);
  const tiles = new Map();
  const sites = new Map();
  for (let y0 = 0; y0 < n; y0++) {
    for (let x0 = 0; x0 < n; x0++) {
      if (seen[y0 * n + x0] || !isMountain(x0, y0)) continue;
      const cells = [];
      const stack = [[x0, y0]];
      seen[y0 * n + x0] = 1;
      while (stack.length) {
        const [x, y] = stack.pop();
        cells.push([x, y]);
        for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
          const nx = x + dx, ny = y + dy;
          if (isMountain(nx, ny) && !seen[ny * n + nx]) {
            seen[ny * n + nx] = 1;
            stack.push([nx, ny]);
          }
        }
      }
      // 施設のない山のマスが 2 つ以上のときだけ一つの山に描く（1 つなら、これまでどおりの絵）
      const bare = cells.filter(([x, y]) => !isSite(x, y));
      if (bare.length < 2) continue;
      const cluster = makeCluster(cells, isSite);
      for (const [x, y] of bare) tiles.set(y * n + x, cluster);
      for (const [key, lift] of cluster.sites) {
        const [x, y] = key.split(",").map(Number);
        sites.set(y * n + x, { cluster, lift });
      }
    }
  }
  return { tiles, sites };
}

function makeCluster(cells, isSite) {
  const member = new Set(cells.map(([x, y]) => `${x},${y}`));
  // 縁の外のマス（8 方向の隣で山塊に入らないもの。地図の外も含む）。縁までの距離はこの正方形までの距離
  const outside = [];
  const outSeen = new Set();
  for (const [x, y] of cells) {
    for (let dy = -1; dy <= 1; dy++) {
      for (let dx = -1; dx <= 1; dx++) {
        const k = `${x + dx},${y + dy}`;
        if (member.has(k) || outSeen.has(k)) continue;
        outSeen.add(k);
        outside.push([x + dx, y + dy]);
      }
    }
  }
  const edgeDist = (u, v) => {
    let best = Infinity;
    for (const [ox, oy] of outside) {
      const du = u < ox ? ox - u : u > ox + 1 ? u - ox - 1 : 0;
      const dv = v < oy ? oy - v : v > oy + 1 ? v - oy - 1 : 0;
      const d = du * du + dv * dv;
      if (d < best) best = d;
    }
    return Math.sqrt(best);
  };
  // 丸めた縁までの距離: 外のマスを正方形ではなく円（半径 0.5）とみなす。等高線がマスの角の
  // 階段に沿わず丸くなり、段々畑のような筋が出ない。縁で 0 にするのは edgeDist の方
  const roundDist = (u, v) => {
    let best = Infinity;
    for (const [ox, oy] of outside) {
      const d = Math.hypot(u - ox - 0.5, v - oy - 0.5) - 0.5;
      if (d < best) best = d;
    }
    return Math.max(0, best);
  };
  // 頂上: 施設のないマスのうち、縁から一番遠い格子の点（マスの真ん中とは限らない。2×2 のまとまり
  // なら 4 マスの角）。同じなら山塊の重心に近い点、それも同じなら先に見つけた点（座標の小さい方）
  const cu = cells.reduce((a, [x]) => a + x + 0.5, 0) / cells.length;
  const cv = cells.reduce((a, [, y]) => a + y + 0.5, 0) / cells.length;
  let summit = null;
  for (const [x, y] of cells) {
    if (isSite(x, y)) continue;
    for (let j = 1; j <= SUB; j++) {
      for (let i = 1; i <= SUB; i++) {
        const u = x + i / SUB, v = y + j / SUB;
        if ((i === SUB && isSite(x + 1, y)) || (j === SUB && isSite(x, y + 1))
          || (i === SUB && j === SUB && isSite(x + 1, y + 1))) continue; // 施設のマスの縁の点は平らなので除く
        const d = roundDist(u, v);
        const c = (u - cu) ** 2 + (v - cv) ** 2;
        if (!summit || d > summit.d + 1e-9 || (Math.abs(d - summit.d) < 1e-9 && c < summit.c - 1e-9)) {
          summit = { u, v, d, c };
        }
      }
    }
  }
  // 峰: いちばん高い主峰のほかに、大きな山塊には低めの峰をいくつか立てる（一つの円すいに見えない
  // ように）。縁から遠いマスの真ん中から、ほかの峰と PEAK_GAP 以上離れたものを選ぶ
  const summits = [{ u: summit.u, v: summit.v, w: 1 }];
  const extra = Math.floor((cells.length - 3) / 6);
  if (extra > 0) {
    const candidates = cells
      .filter(([x, y]) => !isSite(x, y))
      .map(([x, y]) => ({ u: x + 0.5, v: y + 0.5, d: roundDist(x + 0.5, y + 0.5), r: hash01(x * 7 + 3, y * 13 + 5) }))
      .filter((c) => c.d >= 0.3)
      .sort((p, q) => q.d + 0.3 * q.r - (p.d + 0.3 * p.r));
    for (const c of candidates) {
      if (summits.length > extra) break;
      if (summits.some((s) => Math.hypot(s.u - c.u, s.v - c.v) < PEAK_GAP)) continue;
      summits.push({ u: c.u, v: c.v, w: 0.55 + 0.25 * c.r, d: c.d });
    }
  }
  const peak = Math.min(PEAK_MAX, PEAK_BASE * cells.length ** PEAK_POWER, PEAK_STEEP * (summit.d + 0.6));
  // 縁に近い峰は低くする（細い塔のように尖らないように）
  for (const s of summits) if (s.d !== undefined) s.w = Math.min(s.w, (PEAK_STEEP * (s.d + 0.6)) / peak);
  const natural = (u, v, gu, gv) => {
    const de = edgeDist(u, v);
    if (de <= 1e-9) return 0;
    const dr = Math.max(roundDist(u, v), 1e-6);
    // 峰ごとの山の高さのうち、いちばん高いもの（峰と峰の間は鞍部になる）
    let best = 0;
    let fMain = 0;
    for (const s of summits) {
      const ds = Math.hypot(u - s.u, v - s.v, TIP) - TIP; // 頂上を少し丸める
      const f = dr / (dr + ds);
      const h = s.w * f ** GAMMA;
      if (h > best) best = h;
      if (s.w === 1) fMain = f;
    }
    // 尾根と谷: 座標から決まるなめらかな揺らぎ（乱数は使わない）を、中腹ほど強くかける。
    // 尾根の形にするため、揺らぎの真ん中を折り返す（1 - |2n - 1|）
    // 格子（1/4 マス）より細かい揺らぎは三角形の明暗のトゲトゲになるので、大きな波だけにする
    const n = valueNoise(u / 1.3, v / 1.3);
    const ridge = 1 - Math.abs(2 * n - 1);
    const mid = Math.sin(Math.PI * Math.min(1, Math.max(fMain, best)));
    const relief = 1 + RELIEF * (ridge - 0.55) * mid;
    // 裾: 縁から FOOT までは、なめらかに立ち上げる（縁でぎざぎざの崖にならないように）
    const e = Math.min(1, de / FOOT);
    return peak * best * relief * e * e * (3 - 2 * e);
  };
  // 山塊の中に建つ施設のマスは、中腹の平らな所（高さ lift）にする。縁に接するマスは地面の高さのまま
  const siteLift = new Map();
  for (const [x, y] of cells) {
    if (!isSite(x, y)) continue;
    const onEdge = outside.some(([ox, oy]) => Math.abs(ox - x) <= 1 && Math.abs(oy - y) <= 1);
    const lift = onEdge ? 0 : (SITE_SHARE * natural(x + 0.5, y + 0.5, x * SUB + 2, y * SUB + 2));
    siteLift.set(`${x},${y}`, Math.round(lift));
  }
  // 施設の手前の斜面は、施設にかぶらない高さまでに抑える。画面で同じ縦の帯（u - v の差が 0.8 まで）
  // の手前（u + v が大きい）の点ほど強く抑える。手前へ 1 進むごとに画面では 16 ピクセル下がるので
  // そのぶんは許す。帯の外や奥へは急に緩めるが、途中で途切れさせない（途切れると崖の筋が出る）
  const siteLimit = (u, v) => {
    let limit = Infinity;
    for (const [key, lift] of siteLift) {
      const [x, y] = key.split(",").map(Number);
      const side = Math.abs((u - v) - (x - y));
      const ahead = (u + v) - (x + y + 1);
      const l = lift + SITE_CLEAR + (ahead > 0 ? SITE_SLOPE * ahead : -SITE_RELAX * ahead)
        + SITE_RELAX * Math.max(0, side - 0.8);
      if (l < limit) limit = l;
    }
    return limit;
  };
  // 施設の平らな所のまわりは、平らな所の高さから SITE_FOOT かけてなめらかに元の斜面へ戻す
  // （縁に接する施設は地面の高さなので、隣の斜面が崖にならないように）
  const nearSite = (u, v, h) => {
    let out = h;
    for (const [key, lift] of siteLift) {
      const [x, y] = key.split(",").map(Number);
      const du = u < x ? x - u : u > x + 1 ? u - x - 1 : 0;
      const dv = v < y ? y - v : v > y + 1 ? v - y - 1 : 0;
      const d = Math.hypot(du, dv);
      if (d >= SITE_FOOT) continue;
      const e = d / SITE_FOOT;
      const blended = lift + (h - lift) * e * e * (3 - 2 * e);
      if (blended < out) out = blended;
    }
    return out;
  };
  const heights = new Map();
  const heightAt = (gu, gv) => {
    // gu, gv は格子の番号（マスの座標 × SUB）。共有する点は同じ番号なので同じ高さ
    const k = gu * 100003 + gv;
    let h = heights.get(k);
    if (h !== undefined) return h;
    const u = gu / SUB, v = gv / SUB;
    // 施設のマスに含まれる点（縁の点は隣のマスと共有）は、その平らな所の高さ（複数なら低い方）
    let flat = Infinity;
    for (const x of [Math.floor(u), Math.ceil(u) - 1]) {
      for (const y of [Math.floor(v), Math.ceil(v) - 1]) {
        const l = siteLift.get(`${x},${y}`);
        if (l !== undefined && l < flat) flat = l;
      }
    }
    h = flat < Infinity ? flat : Math.min(nearSite(u, v, natural(u, v, gu, gv)), siteLimit(u, v));
    heights.set(k, h);
    return h;
  };
  return { size: cells.length, peak, summits, heightAt, sites: siteLift, tris: new Map() };
}

/** なめらかな揺らぎ 0〜1（整数の格子点に決まった数を置き、その間をなめらかにつなぐ。乱数は使わない）。 */
function valueNoise(x, y) {
  const x0 = Math.floor(x), y0 = Math.floor(y);
  const fx = x - x0, fy = y - y0;
  const sx = fx * fx * (3 - 2 * fx), sy = fy * fy * (3 - 2 * fy);
  const a = hash01(x0, y0), b = hash01(x0 + 1, y0), c = hash01(x0, y0 + 1), d = hash01(x0 + 1, y0 + 1);
  return a + (b - a) * sx + (c - a) * sy + (a - b - c + d) * sx * sy;
}

/** 格子の点ごとに決まった 0〜1 の数（座標の混ぜ合わせ。乱数は使わない）。 */
function hash01(a, b) {
  let h = (Math.imul(a, 73856093) ^ Math.imul(b, 19349663)) >>> 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177) >>> 0;
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

function normalize([a, b, c]) {
  const l = Math.hypot(a, b, c);
  return [a / l, b / l, c / l];
}

function paletteAt(t) {
  for (let k = 1; k < PALETTE.length; k++) {
    const [t1, c1] = PALETTE[k];
    if (t <= t1) {
      const [t0, c0] = PALETTE[k - 1];
      const r = (t - t0) / (t1 - t0);
      return c0.map((v, j) => v + (c1[j] - v) * r);
    }
  }
  return PALETTE[PALETTE.length - 1][1];
}

/**
 * 山塊の 1 マスぶんを描く。(px, top) はそのマスの上面のひし形の上の頂点（地面を持ち上げた後）。
 * 升を奥から手前へ、升の中は奥の三角形から描くので、マスの中でも手前の斜面が奥を隠す。
 */
export function drawMassifTile(ctx, cluster, x, y, px, top, theme, res = 0) {
  const tris = tileTriangles(cluster, x, y, theme);
  // 絵（色をなめらかに混ぜた画像）にできる所では、その絵を置く。できない所（試験など）は三角形で描く
  const img = res > 0 ? tileImage(cluster, x, y, theme, tris, res) : null;
  if (img) {
    ctx.drawImage(img.canvas, px + img.bx, top + img.by, img.bw, img.bh);
    for (const item of tris) if (item.tree) drawTree(ctx, item, px, top);
    return;
  }
  ctx.save();
  ctx.lineJoin = "round";
  ctx.lineWidth = 0.6;
  for (const item of tris) {
    if (item.tree) {
      drawTree(ctx, item, px, top);
      continue;
    }
    const { p, color } = item;
    ctx.fillStyle = color;
    ctx.strokeStyle = color;
    ctx.beginPath();
    ctx.moveTo(px + p[0], top + p[1]);
    ctx.lineTo(px + p[2], top + p[3]);
    ctx.lineTo(px + p[4], top + p[5]);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
  }
  ctx.restore();
}

/** 絵を描くための canvas を作る。作れない所（node の試験など）は null。 */
function makeCanvas(w, h) {
  if (typeof OffscreenCanvas !== "undefined") return new OffscreenCanvas(w, h);
  if (typeof document !== "undefined" && document.createElement) {
    const c = document.createElement("canvas");
    c.width = w;
    c.height = h;
    return c;
  }
  return null;
}

/**
 * 1 マスぶんの山の絵。三角形の 3 つの点の色を、三角形の中で点からの近さに応じて混ぜて塗る
 * （裾から中腹で三角形の明暗のトゲトゲが出ない）。岩場だけ面の色に寄せて多角形の岩肌を残す。
 * res は拡大前の 1 ピクセルを何ピクセルで描くか。山塊ごと・res ごとに覚えておく。
 */
function tileImage(cluster, x, y, theme, tris, res) {
  const key = `img:${x},${y},${theme.tile_width},${theme.tile_height},${res}`;
  if (cluster.tris.has(key)) return cluster.tris.get(key);
  const faces = tris.filter((t) => !t.tree);
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const { p } of faces) {
    for (let k = 0; k < 6; k += 2) {
      minX = Math.min(minX, p[k]); maxX = Math.max(maxX, p[k]);
      minY = Math.min(minY, p[k + 1]); maxY = Math.max(maxY, p[k + 1]);
    }
  }
  const pad = 1;
  const bx = Math.floor(minX) - pad, by = Math.floor(minY) - pad;
  const bw = Math.ceil(maxX) + pad - bx, bh = Math.ceil(maxY) + pad - by;
  const W = bw * res, H = bh * res;
  const canvas = makeCanvas(W, H);
  const c2 = canvas?.getContext?.("2d");
  if (!c2 || !c2.createImageData) {
    cluster.tris.set(key, null);
    return null;
  }
  const image = c2.createImageData(W, H);
  const data = image.data;
  // 縁を少し広げて塗り、隣の三角形・隣のマスとの間にすき間（下の地面の色の筋）が出ないようにする
  const grow = 0.6;
  for (const f of faces) {
    const xs = [(f.p[0] - bx) * res, (f.p[2] - bx) * res, (f.p[4] - bx) * res];
    const ys = [(f.p[1] - by) * res, (f.p[3] - by) * res, (f.p[5] - by) * res];
    const area = (xs[1] - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (ys[1] - ys[0]);
    if (Math.abs(area) < 1e-6) continue;
    const sign = area > 0 ? 1 : -1;
    // 各辺の長さ（広げる量をピクセルにそろえるため）
    const len = [0, 1, 2].map((k) => Math.hypot(xs[(k + 2) % 3] - xs[(k + 1) % 3], ys[(k + 2) % 3] - ys[(k + 1) % 3]) || 1);
    const x0 = Math.max(0, Math.floor(Math.min(...xs) - 1)), x1 = Math.min(W - 1, Math.ceil(Math.max(...xs) + 1));
    const y0 = Math.max(0, Math.floor(Math.min(...ys) - 1)), y1 = Math.min(H - 1, Math.ceil(Math.max(...ys) + 1));
    const [ca, cb, cc] = f.v;
    const rock = f.rock;
    for (let yy = y0; yy <= y1; yy++) {
      const py = yy + 0.5;
      for (let xx = x0; xx <= x1; xx++) {
        const px = xx + 0.5;
        // 重心座標（各頂点の重み）。辺からの距離（ピクセル）で内外を決める
        const w0 = sign * ((xs[1] - px) * (ys[2] - py) - (xs[2] - px) * (ys[1] - py));
        const w1 = sign * ((xs[2] - px) * (ys[0] - py) - (xs[0] - px) * (ys[2] - py));
        const w2 = sign * ((xs[0] - px) * (ys[1] - py) - (xs[1] - px) * (ys[0] - py));
        if (w0 / len[0] < -grow || w1 / len[1] < -grow || w2 / len[2] < -grow) continue;
        const a0 = Math.max(0, w0), a1 = Math.max(0, w1), a2 = Math.max(0, w2);
        const sum = a0 + a1 + a2 || 1;
        const k = (yy * W + xx) * 4;
        for (let ch = 0; ch < 3; ch++) {
          const g = (ca[ch] * a0 + cb[ch] * a1 + cc[ch] * a2) / sum;
          data[k + ch] = g + (f.fc[ch] - g) * rock;
        }
        data[k + 3] = 255;
      }
    }
  }
  c2.putImageData(image, 0, 0);
  const img = { canvas, bx, by, bw, bh };
  cluster.tris.set(key, img);
  return img;
}

/**
 * 1 マスぶんの三角形（描く順、位置は上面のひし形の上の頂点から）と色。山塊ごとに覚えておく
 * （煙の動きで毎秒何度も描き直すため）。
 */
export function tileTriangles(cluster, x, y, theme) {
  const key = `${x},${y},${theme.tile_width},${theme.tile_height}`;
  const hit = cluster.tris.get(key);
  if (hit) return hit;
  const hw = theme.tile_width / 2 / SUB;
  const hh = theme.tile_height / 2 / SUB;
  const gx = x * SUB, gy = y * SUB;
  const grid = [];
  for (let j = 0; j <= SUB; j++) {
    for (let i = 0; i <= SUB; i++) {
      const h = cluster.heightAt(gx + i, gy + j);
      // 点ごとの面の向き（両隣の高さの差）から明るさと色を決める。三角形の色は 3 つの点の平均にし、
      // 隣の三角形と色がなめらかにつながるようにする（裾で明暗の三角形が並ばない）
      const du = (cluster.heightAt(gx + i + 1, gy + j) - cluster.heightAt(gx + i - 1, gy + j)) / 2;
      const dv = (cluster.heightAt(gx + i, gy + j + 1) - cluster.heightAt(gx + i, gy + j - 1)) / 2;
      const nx = -du / Z_UNIT, ny = -dv / Z_UNIT;
      const lambert = (nx * LIGHT[0] + ny * LIGHT[1] + LIGHT[2]) / Math.hypot(nx, ny, 1);
      const vshade = shadeOf(lambert);
      const vt = h / Math.max(cluster.peak, 1);
      const vrgb = paletteAt(Math.min(1, vt * 1.05));
      // 点の陰は両隣の平均なので、面の陰より弱く出る。そのぶん強めて立体感を保つ。裾は平地になじませる
      const vs = Math.max(SMOOTH_MIN, 1 + (vshade - 1) * SMOOTH_CONTRAST * smoothstep(0.01, 0.14, vt));
      const vcol = vrgb.map((c) => Math.max(0, Math.min(255, c * vs)));
      grid.push({ sx: (i - j) * hw, sy: (i + j) * hh - h, h, i, j, vshade, vrgb, vcol });
    }
  }
  const at = (i, j) => grid[j * (SUB + 1) + i];
  const tris = [];
  for (let s = 0; s <= 2 * (SUB - 1); s++) {
    for (let i = Math.max(0, s - SUB + 1); i <= Math.min(s, SUB - 1); i++) {
      const j = s - i;
      const a = at(i, j), b = at(i + 1, j), c = at(i + 1, j + 1), d = at(i, j + 1);
      // 升を左右の頂点（b と d）を結ぶ線で奥（a 側）と手前（c 側）に分け、奥から描く
      tris.push(triangle(a, b, d, cluster, gx, gy));
      tris.push(triangle(b, c, d, cluster, gx, gy));
      // 裾から中腹の、なだらかな所には針葉樹を植える（森の地形の絵と同じ形と色）。升の手前の斜面より先に描く
      const tree = treeAt(a, b, c, d, cluster, gx + i, gy + j);
      if (tree) tris.push(tree);
    }
  }
  cluster.tris.set(key, tris);
  return tris;
}

/** 光の当たり具合（平らな面で 1、左上を向く面は明るく、右下を向く面は暗く）。 */
function shadeOf(lambert) {
  return Math.max(0.6, Math.min(1.12, 0.35 + (0.65 * lambert) / LIGHT[2]));
}

function smoothstep(a, b, x) {
  const e = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return e * e * (3 - 2 * e);
}

/** 升（a 奥・b 右・c 手前・d 左）に木を 1 本植えるか。植えるなら置き場所と大きさ。 */
function treeAt(a, b, c, d, cluster, ci, cj) {
  const hAvg = (a.h + b.h + c.h + d.h) / 4;
  const t = hAvg / Math.max(cluster.peak, 1);
  if (t < 0.03 || t > TREE_LINE) return null;
  const steep = Math.max(a.h, b.h, c.h, d.h) - Math.min(a.h, b.h, c.h, d.h);
  if (steep > 30) return null; // 急な所は岩肌
  const r = hash01(ci * 5 + 1, cj * 11 + 2);
  if (r > TREE_DENSITY * (1 - t / TREE_LINE)) return null;
  const k = 1.1 + 0.6 * hash01(ci + 41, cj + 23);
  const ox = (hash01(ci + 3, cj + 9) - 0.5) * 6;
  const x = (a.sx + b.sx + c.sx + d.sx) / 4 + ox;
  const y = (a.sy + b.sy + c.sy + d.sy) / 4 + 2;
  return { tree: true, x, y, w: 5.4 * k, h: 9.4 * k };
}

function drawTree(ctx, t, px, top) {
  const x = px + t.x, y = top + t.y;
  ctx.fillStyle = TREE_LIT;
  ctx.beginPath();
  ctx.moveTo(x - t.w / 2, y);
  ctx.lineTo(x, y - t.h);
  ctx.lineTo(x, y + t.w * 0.25);
  ctx.closePath();
  ctx.fill();
  ctx.fillStyle = TREE_SHADE;
  ctx.beginPath();
  ctx.moveTo(x + t.w / 2, y);
  ctx.lineTo(x, y - t.h);
  ctx.lineTo(x, y + t.w * 0.25);
  ctx.closePath();
  ctx.fill();
}

function triangle(p, q, r, cluster, gx, gy) {
  // 面の向き（u, v, 高さ）から明るさを決める
  const ux = q.i - p.i, uy = q.j - p.j, uz = (q.h - p.h) / Z_UNIT;
  const vx = r.i - p.i, vy = r.j - p.j, vz = (r.h - p.h) / Z_UNIT;
  let nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
  if (nz < 0) { nx = -nx; ny = -ny; nz = -nz; }
  const nl = Math.hypot(nx, ny, nz) || 1;
  const lambert = (nx * LIGHT[0] + ny * LIGHT[1] + nz * LIGHT[2]) / nl;
  const ci = Math.min(p.i, q.i, r.i) + gx, cj = Math.min(p.j, q.j, r.j) + gy;
  const hAvg = (p.h + q.h + r.h) / 3;
  const t = hAvg / Math.max(cluster.peak, 1);
  // 上の岩場だけ面ごとの陰（多角形の岩肌）にし、裾から中腹は点の陰の平均でなめらかにする
  const rock = smoothstep(ROCK_FROM, ROCK_FULL, t);
  const jitter = 1 + 0.06 * rock * (hash01(ci * 2 + (p.i === q.i ? 1 : 0), cj * 3 + 7) - 0.5);
  // 点の陰は両隣の平均なので、面の陰より弱く出る。そのぶん強めて立体感を保つ
  const smooth = 1 + ((p.vshade + q.vshade + r.vshade) / 3 - 1) * SMOOTH_CONTRAST;
  const rawShade = (smooth + (shadeOf(lambert) - smooth) * rock) * jitter;
  // 裾は陰を弱めて周りの平地になじませる
  const shade = 1 + (rawShade - 1) * smoothstep(0.01, 0.14, t);
  let rgb = p.vrgb.map((v, k) => (v + q.vrgb[k] + r.vrgb[k]) / 3);
  if (cluster.peak >= SNOW_FROM) {
    // 雪は頂上の近くだけ。雪の線は格子ごとに少し揺らし、縁をぎざぎざにする
    const snowLine = 0.8 + 0.06 * hash01(ci + 11, cj + 5);
    if (t > snowLine) {
      const r2 = Math.min(1, (t - snowLine) / 0.08);
      rgb = rgb.map((v, k) => v + (SNOW[k] - v) * r2);
    }
  }
  const fc = rgb.map((v) => Math.round(Math.max(0, Math.min(255, v * shade))));
  const color = `rgb(${fc.join(",")})`;
  // 絵に塗るとき（rasterTile）は、3 つの点の色を三角形の中でなめらかに混ぜ（裾から中腹）、
  // 岩場だけ面の色（fc）に寄せる。rock が 0 なら三角形の境目は見えない
  return { p: [p.sx, p.sy, q.sx, q.sy, r.sx, r.sy], color, v: [p.vcol, q.vcol, r.vcol], fc, rock: Math.max(rock, t > 0.78 ? 1 : 0) };
}

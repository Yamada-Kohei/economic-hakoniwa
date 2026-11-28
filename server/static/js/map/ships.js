// 港の商船（案6）と母港の艦隊（W-100）: 表示の切り替えと、海マスへの置き場所決め。
// 描画そのものは renderer.js（drawShips）。置き場所は座標だけで決める（乱数は使わない）。
// 商船と艦隊は描画を共用し、凡例と切替は分ける（掲示板 #5806 の決め）。
//
// 置き方（11-29 本人「港の周辺にあってもしょうがない。いろんなとこにあってほしい」「貿易量によって」）:
// - 商船は島のまわりの海（陸から 2〜5 マス）にばらばらに浮かべる。隻数はこの島を出入りする
//   航海中の荷の量（API の sea_traffic）。
// - 母港に繋留中の艦隊は、軍港の沖（陸から 1 マス以上、軍港から 2〜4 マス）に浮かべる。
// - 場所は座標と島の番号から決める（乱数なし。同じ地図なら同じ所）。船どうしは離す。
// - 艦隊の複数艦種は、大きい艦種から順に割り当てる。

export const MERCHANT_KEY = "hakoniwa:map-ships-merchant";
export const FLEET_KEY = "hakoniwa:map-ships-fleet";

function readShown(storage, key) {
  try {
    return storage?.getItem(key) !== "off";
  } catch {
    return true;
  }
}

function writeShown(storage, key, shown) {
  try {
    storage?.setItem(key, shown ? "on" : "off");
  } catch {
    // プライベートの窓など
  }
}

/** 商船を出すか。覚えていなければ出す。 */
export function readMerchantShown(storage) {
  return readShown(storage, MERCHANT_KEY);
}

export function writeMerchantShown(storage, shown) {
  writeShown(storage, MERCHANT_KEY, shown);
}

/** 艦隊を出すか。覚えていなければ出す。 */
export function readFleetShown(storage) {
  return readShown(storage, FLEET_KEY);
}

export function writeFleetShown(storage, shown) {
  writeShown(storage, FLEET_KEY, shown);
}

export const MERCHANT_CAP = 12; // 商船を描く隻数の上限
export const FLEET_SHIP_CAP = 4; // 1 つの艦隊で描く隻数の上限
export const FLEET_CAP = 12; // 艦隊の船を描く合計の上限
export const MERCHANT_SPACING = 3; // 商船どうしを離すマス数
export const FLEET_SPACING = 2; // 艦隊の船どうしを離すマス数

// 艦種の大きさ（絵の船体の長さの順）。艦隊は大きい艦種から順に置く
const SHIP_LENGTH = { transport: 4, frigate: 3, submarine: 2, corvette: 1 };

const cheb = (a, b) => Math.max(Math.abs(a.x - b.x), Math.abs(a.y - b.y));

function hash(x, y, seed) {
  let h = (x * 374761393 + y * 668265263 + seed * 2147483647) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return (h ^ (h >>> 16)) >>> 0;
}

/** 海のマスと、いちばん近い陸までのマス数（斜めも 1 と数える）。陸がなければ Infinity。 */
export function seaCells(map, defs) {
  const n = map.size;
  const isLand = (i) => Boolean(defs.terrain[map.terrain[i]]?.land);
  const dist = new Array(n * n).fill(Infinity);
  let frontier = [];
  for (let i = 0; i < n * n; i++) if (isLand(i)) {
    dist[i] = 0;
    frontier.push(i);
  }
  for (let d = 1; frontier.length; d++) {
    const next = [];
    for (const i of frontier) {
      const x = i % n;
      const y = (i - x) / n;
      for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
        const nx = x + dx;
        const ny = y + dy;
        if (nx < 0 || ny < 0 || nx >= n || ny >= n) continue;
        const j = ny * n + nx;
        if (dist[j] <= d) continue;
        dist[j] = d;
        next.push(j);
      }
    }
    frontier = next;
  }
  const out = [];
  for (let i = 0; i < n * n; i++) if (dist[i] > 0) out.push({ x: i % n, y: Math.floor(i / n), land: dist[i] });
  return out;
}

/** 候補のマスを島ごとに決まった順に並べ、置いた船から離れたマスを count 個まで選ぶ。 */
function scatter(candidates, count, spacing, taken, seed) {
  const order = [...candidates].sort((a, b) => hash(a.x, a.y, seed) - hash(b.x, b.y, seed));
  const out = [];
  for (const c of order) {
    if (out.length >= count) break;
    if (taken.some((t) => cheb(t, c) < spacing)) continue;
    taken.push(c);
    out.push(c);
  }
  return out;
}

/**
 * 船の置き場所を決める。placed は "x,y" → [{ name, dx, dy, flip, fleet }] の Map
 * （1 マス 1 隻）。凡例に出す隻数の集計も一緒に返す。
 */
function plan(map, defs, shown) {
  const placed = new Map();
  const taken = [];
  const seed = map.id ?? 0;
  const sea = seaCells(map, defs);
  const put = (cell, name, fleet) => {
    placed.set(`${cell.x},${cell.y}`, [
      { name, dx: 0, dy: 0, flip: hash(cell.x, cell.y, seed + 1) % 2 === 1, fleet },
    ]);
  };

  // 艦隊が先（母港にいるのは確定した隻数）。軍港の沖に艦種ごとに置く
  let fleetTotal = 0;
  let fleetPlaced = 0;
  if (shown.fleet && (map.harbor_fleets || []).length) {
    const bases = (map.facilities || []).filter((f) => f.kind === "naval_base" && f.built);
    const fleets = [...map.harbor_fleets].sort(
      (a, b) => (SHIP_LENGTH[b.army] ?? 0) - (SHIP_LENGTH[a.army] ?? 0),
    );
    fleets.forEach((f, i) => {
      const count = Math.min(f.ships ?? 1, FLEET_SHIP_CAP, FLEET_CAP - fleetTotal);
      if (count <= 0) return;
      fleetTotal += count;
      const base = bases[i % Math.max(bases.length, 1)];
      if (!base) return;
      const near = sea.filter((c) => c.land >= 1 && cheb(c, base) >= 2 && cheb(c, base) <= 4);
      for (const c of scatter(near, count, FLEET_SPACING, taken, seed + i)) {
        put(c, `ship/${f.army}`, true);
        fleetPlaced++;
      }
    });
  }

  // 商船はあと。島のまわりの海にばらばらに
  const traffic = map.sea_traffic;
  const merchantKnown = Number.isFinite(traffic);
  let merchantTotal = 0;
  let merchantPlaced = 0;
  if (shown.merchant && merchantKnown && traffic > 0) {
    merchantTotal = Math.min(traffic, MERCHANT_CAP);
    const around = sea.filter((c) => c.land >= 2 && c.land <= 5);
    for (const c of scatter(around, merchantTotal, MERCHANT_SPACING, taken, seed)) {
      put(c, "ship/merchant", false);
      merchantPlaced++;
    }
  }
  return { placed, merchantKnown, merchantTotal, merchantPlaced, fleetTotal, fleetPlaced };
}

/** 船の置き場所。"x,y" → [{ name, dx, dy, flip, fleet }] の Map。 */
export function placeShips(map, defs, shown) {
  return plan(map, defs, shown).placed;
}

/** 凡例に出す隻数（データの隻数と、地図に描けた隻数）。 */
export function shipCounts(map, defs, shown) {
  const { merchantKnown, merchantTotal, merchantPlaced, fleetTotal, fleetPlaced } = plan(
    map,
    defs,
    shown,
  );
  return { merchantKnown, merchantTotal, merchantPlaced, fleetTotal, fleetPlaced };
}

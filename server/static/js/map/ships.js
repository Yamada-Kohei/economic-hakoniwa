// 港の商船（案6）と母港の艦隊（W-100）: 表示の切り替えと、海マスへの置き場所決め。
// 描画そのものは renderer.js（drawShips）。置き場所は座標だけで決める（乱数は使わない）。
// 商船と艦隊は描画を共用し、凡例と切替は分ける（掲示板 #5806 の決め）。
//
// 置き方の決め（掲示板 #6140・#6144、11-29 に本人の指摘で岸壁への横付けに直した）:
// - 船は施設に接する海マスの、施設側の辺（岸壁）に沿って横付けする。1 マスに
//   縦 2 隻 × 2 列の 4 隻まで。手前の辺（y が大きい側、次に x が大きい側）を先に使う。
// - 割り当ては docked の艦（実データで確定している隻数）を先にし、商船はそのあと
//   （確定している方を、換算の入る商船で隠さない）。
// - 接する海マスが尽きたら描くのはそこまで（凡例に「空きマスが足りない船は省略」と添える）。
// - 艦隊の複数艦種は、大きい艦種から順に割り当てる。
// - 表示の切り替えのたびに割り当ては計算し直す（main.js が描き直しのたびに呼ぶ）。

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

export const MERCHANT_CAP = 4; // 商船を描く隻数の上限
export const FLEET_SHIP_CAP = 4; // 1 つの艦隊で描く隻数の上限
export const FLEET_CAP = 12; // 艦隊の船を描く合計の上限

// 艦種の大きさ（絵の船体の長さ。tools/sprites/ship_sprites.py の置き方の比）。
// 艦隊は大きい艦種から順にマスへ割り当てる（掲示板 #6140）
const SHIP_LENGTH = { transport: 42, frigate: 42, submarine: 38, corvette: 34 };

// 施設に辺で接するマス（使う順）と、そのマスの中で岸壁に沿って横付けする位置。
// x が増えると画面の右下、y が増えると左下。船の絵は右下向き（x 軸に沿う）で、
// y 軸に沿う辺では左右を反転する。位置は海マスの真ん中からの画面上のずれ（ピクセル）
const ALONG = [0.894, 0.447]; // 岸壁に沿う向き（x 軸）
function slots(mid, out, along) {
  const at = (o, a) => ({
    dx: Math.round(mid[0] + out[0] * o + along[0] * a),
    dy: Math.round(mid[1] + out[1] * o + along[1] * a),
  });
  return [at(6, -11), at(6, 11), at(16, -9), at(16, 11)];
}
const QUAYS = [
  { d: [0, 1], flip: false, slots: slots([16, -8], [-0.894, 0.447], ALONG) },
  { d: [1, 0], flip: true, slots: slots([-16, -8], [0.894, 0.447], [-ALONG[0], ALONG[1]]) },
  { d: [0, -1], flip: false, slots: slots([-16, 8], [0.894, -0.447], ALONG) },
  { d: [-1, 0], flip: true, slots: slots([16, 8], [-0.894, -0.447], [-ALONG[0], ALONG[1]]) },
];

/** 施設 (fx, fy) に辺で接する海マスを、使う順で返す（それぞれの横付けの位置つき）。 */
export function berthCells(map, defs, fx, fy) {
  const n = map.size;
  const out = [];
  for (const q of QUAYS) {
    const x = fx + q.d[0];
    const y = fy + q.d[1];
    if (x < 0 || y < 0 || x >= n || y >= n) continue;
    if (defs.terrain[map.terrain[y * n + x]]?.land) continue;
    out.push({ x, y, flip: q.flip, slots: q.slots });
  }
  return out;
}

/**
 * 停泊させる船の割り当てを決める。placed は "x,y" → [{ name, dx, dy, flip, fleet }] の Map
 * （1 マス 4 隻まで。奥の船から順）。凡例に出す隻数の集計も一緒に返す。
 * データは地図の API の port_ships（港にいる商船の隻数）と
 * harbor_fleets（母港に繋留中の艦隊）。
 */
function plan(map, defs, shown) {
  const placed = new Map();
  const put = (cells, name, fleet) => {
    for (const c of cells) {
      const k = `${c.x},${c.y}`;
      const here = placed.get(k) || [];
      if (here.length >= c.slots.length) continue;
      const { dx, dy } = c.slots[here.length];
      placed.set(k, [...here, { name, dx, dy, flip: c.flip, fleet }].sort((a, b) => a.dy - b.dy));
      return true;
    }
    return false;
  };

  // 艦隊が先（docked は実データで確定）。艦隊ごとに母港（軍港）へ割り当て、
  // 軍港の数より艦隊が多いときは、残りを全部の軍港の停泊マスの寄せ集めへ流す
  let fleetTotal = 0;
  let fleetPlaced = 0;
  if (shown.fleet && (map.harbor_fleets || []).length) {
    const bases = (map.facilities || []).filter((f) => f.kind === "naval_base" && f.built);
    const baseCells = bases.map((f) => berthCells(map, defs, f.x, f.y));
    const pooled = [...new Map(baseCells.flat().map((c) => [`${c.x},${c.y}`, c])).values()];
    const fleets = [...map.harbor_fleets].sort(
      (a, b) => (SHIP_LENGTH[b.army] ?? 0) - (SHIP_LENGTH[a.army] ?? 0),
    );
    fleets.forEach((f, i) => {
      const cells = baseCells[i] ?? pooled;
      const count = Math.min(f.ships ?? 1, FLEET_SHIP_CAP);
      for (let j = 0; j < count && fleetTotal < FLEET_CAP; j++) {
        fleetTotal++;
        if (put(cells, `ship/${f.army}`, true)) fleetPlaced++;
      }
    });
  }

  // 商船はあと。港に接する海マスへ座標順に 1 隻ずつ、尽きたらそこまで
  const merchantKnown = Boolean(map.port_ships);
  let merchantTotal = 0;
  let merchantPlaced = 0;
  if (shown.merchant && map.port_ships && map.port_ships.count > 0) {
    merchantTotal = map.port_ships.count;
    const cells = berthCells(map, defs, map.port_ships.x, map.port_ships.y);
    const total = Math.min(merchantTotal, MERCHANT_CAP);
    for (let i = 0; i < total; i++) {
      if (put(cells, "ship/merchant", false)) merchantPlaced++;
    }
  }
  return { placed, merchantKnown, merchantTotal, merchantPlaced, fleetTotal, fleetPlaced };
}

/** 停泊中の船の置き場所。"x,y" → [{ name, dx, dy, flip, fleet }] の Map。 */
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

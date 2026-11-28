// node --test tests/js/map-ships.test.mjs
// 港の商船（案6）と母港の艦隊（W-100）: 切り替えの覚え方と、海マスへの置き場所決め。
// 置き場所は座標だけで決まり（乱数なし）、同じ入力では同じ結果になること。
// 置き方: 施設に辺で接する海マス（手前を先に）の岸壁に沿って横付けする。1 マス 4 隻まで、
// docked の艦が先、尽きたら描くのはそこまで（11-29 本人の指摘で放射状の置き方をやめた）。
import test from "node:test";
import assert from "node:assert/strict";
import {
  FLEET_CAP,
  FLEET_KEY,
  FLEET_SHIP_CAP,
  MERCHANT_CAP,
  MERCHANT_KEY,
  berthCells,
  placeShips,
  readFleetShown,
  readMerchantShown,
  shipCounts,
  writeFleetShown,
  writeMerchantShown,
} from "../../server/static/js/map/ships.js";

function memory() {
  const items = new Map();
  return { getItem: (k) => items.get(k) ?? null, setItem: (k, v) => items.set(k, String(v)) };
}

test("覚えていなければ商船も艦隊も出す", () => {
  assert.equal(readMerchantShown(memory()), true);
  assert.equal(readFleetShown(memory()), true);
  assert.equal(readMerchantShown(null), true);
  assert.equal(readFleetShown(null), true);
});

test("商船と艦隊は別々に覚える", () => {
  const storage = memory();
  writeMerchantShown(storage, false);
  assert.equal(storage.getItem(MERCHANT_KEY), "off");
  assert.equal(readMerchantShown(storage), false);
  assert.equal(readFleetShown(storage), true);
  writeFleetShown(storage, false);
  assert.equal(storage.getItem(FLEET_KEY), "off");
  assert.equal(readFleetShown(storage), false);
  writeMerchantShown(storage, true);
  assert.equal(readMerchantShown(storage), true);
});

test("覚えられない窓でも止まらず、出したままにする", () => {
  const broken = {
    getItem: () => {
      throw new Error("denied");
    },
    setItem: () => {
      throw new Error("denied");
    },
  };
  assert.doesNotThrow(() => writeMerchantShown(broken, false));
  assert.doesNotThrow(() => writeFleetShown(broken, false));
  assert.equal(readMerchantShown(broken), true);
  assert.equal(readFleetShown(broken), true);
});

// 5x5 の地図。全部海で、指定したマスだけ陸にできる
function fakeMap({ land = [], facilities = [], ...rest } = {}) {
  const size = 5;
  const terrain = Array.from({ length: size * size }, (_, i) => (land.includes(i) ? "plain" : "sea"));
  return { size, terrain, facilities, ...rest };
}
const DEFS = { terrain: { sea: { land: false }, plain: { land: true } } };
const ON = { merchant: true, fleet: true };

const names = (list) => list.map((v) => v.name);

test("停泊マスは辺で接する海マスを手前から返し、陸と斜めは除く", () => {
  const map = fakeMap({ land: [2 * 5 + 3] }); // (3,2) は陸
  const cells = berthCells(map, DEFS, 2, 2);
  assert.deepEqual(cells.map((c) => `${c.x},${c.y}`), ["2,3", "2,1", "1,2"]);
  assert.equal(cells[0].slots.length, 4);
});

test("商船は手前の 1 マスに岸壁に沿って並べる", () => {
  const map = fakeMap({ port_ships: { x: 2, y: 2, count: 3 } });
  const placed = placeShips(map, DEFS, ON);
  assert.deepEqual([...placed.keys()], ["2,3"]);
  const ships = placed.get("2,3");
  assert.deepEqual(names(ships), ["ship/merchant", "ship/merchant", "ship/merchant"]);
  // 奥の船（dy の小さい物）から順に描く。y 軸の辺（x+1 の隣）でないので反転しない
  assert.deepEqual([...ships].sort((a, b) => a.dy - b.dy), ships);
  assert.ok(ships.every((s) => !s.flip && !s.fleet));
  // 施設の側（画面の右上）の辺に寄せる
  assert.ok(ships.every((s) => s.dx > -8 && s.dy < 12));
});

test("商船の隻数には上限がある", () => {
  const map = fakeMap({ port_ships: { x: 2, y: 2, count: 99 } });
  const all = [...placeShips(map, DEFS, ON).values()].flat();
  assert.equal(all.length, MERCHANT_CAP);
});

test("商船を消すと商船だけ消え、港の材料がなければ何も出ない", () => {
  const map = fakeMap({ port_ships: { x: 2, y: 2, count: 3 } });
  assert.equal(placeShips(map, DEFS, { merchant: false, fleet: true }).size, 0);
  assert.equal(placeShips(fakeMap({}), DEFS, ON).size, 0);
  assert.equal(placeShips(fakeMap({ port_ships: { x: 2, y: 2, count: 0 } }), DEFS, ON).size, 0);
});

test("艦隊は軍港の隣に艦種ごとに置き、隻数の上限と合計の上限がある", () => {
  const base = { x: 2, y: 2, kind: "naval_base", built: true };
  const map = fakeMap({
    facilities: [base],
    harbor_fleets: [
      { army: "frigate", ships: 99, mine: true },
      { army: "submarine", ships: null, mine: false }, // 見えた艦隊は隻数なし → 1 隻
    ],
  });
  const all = [...placeShips(map, DEFS, ON).values()].flat();
  assert.equal(all.filter((s) => s.name === "ship/frigate").length, FLEET_SHIP_CAP);
  assert.equal(all.filter((s) => s.name === "ship/submarine").length, 1);
  assert.ok(all.every((s) => s.fleet));
  assert.ok(all.length <= FLEET_CAP);
});

test("艦隊は大きい艦種から割り当てる", () => {
  // 軍港 (0,0) の停泊マスは (0,1)・(1,0)。小さい艦種が先に届いても、大きい艦種から
  const map = fakeMap({
    facilities: [{ x: 0, y: 0, kind: "naval_base", built: true }],
    harbor_fleets: [
      { army: "corvette", ships: 4, mine: true },
      { army: "transport", ships: 2, mine: true },
    ],
  });
  const placed = placeShips(map, DEFS, ON);
  assert.deepEqual(names(placed.get("0,1")).sort(), ["ship/corvette", "ship/corvette", "ship/transport", "ship/transport"]);
  assert.deepEqual(names(placed.get("1,0")), ["ship/corvette", "ship/corvette"]);
  assert.ok(placed.get("1,0").every((s) => s.flip)); // y 軸の辺は反転
});

test("軍港がなければ艦隊は出ない。艦隊を消すと艦隊だけ消える", () => {
  const fleets = [{ army: "frigate", ships: 2, mine: true }];
  assert.equal(placeShips(fakeMap({ harbor_fleets: fleets }), DEFS, ON).size, 0);
  const withBase = fakeMap({
    facilities: [{ x: 0, y: 0, kind: "naval_base", built: true }],
    harbor_fleets: fleets,
  });
  assert.equal(placeShips(withBase, DEFS, { merchant: true, fleet: false }).size, 0);
});

test("同じ入力では同じ置き場所になる（決め打ち）", () => {
  const map = fakeMap({
    facilities: [{ x: 0, y: 0, kind: "naval_base", built: true }],
    port_ships: { x: 4, y: 4, count: 4 },
    harbor_fleets: [{ army: "transport", ships: 3, mine: true }],
  });
  assert.deepEqual(placeShips(map, DEFS, ON), placeShips(map, DEFS, ON));
});

// 港と軍港が海マスを分け合う例（掲示板 #6143・#6145・#6147 の割り当て試験）。
// 港 (2,2) と軍港 (4,2) の両方に接する海マスは共有マス (3,2) だけ。他の隣は全部陸。
const HARBOR_LAND = [
  [2, 2], [4, 2], // 港と軍港のマス
  [2, 1], [1, 2], [2, 3], [4, 1], [4, 3],
].map(([x, y]) => y * 5 + x);
function harborMap(rest) {
  return fakeMap({
    land: HARBOR_LAND,
    facilities: [{ x: 4, y: 2, kind: "naval_base", built: true }],
    port_ships: { x: 2, y: 2, count: 1 },
    harbor_fleets: [{ army: "frigate", ships: 1, mine: true }],
    ...rest,
  });
}

test("共有マスは docked の艦が先に取り、商船は残りの位置に入る", () => {
  const map = harborMap({ port_ships: { x: 2, y: 2, count: 4 } });
  const placed = placeShips(map, DEFS, ON);
  assert.deepEqual([...placed.keys()], ["3,2"]);
  const here = placed.get("3,2");
  assert.equal(here.filter((s) => s.name === "ship/frigate").length, 1);
  assert.equal(here.filter((s) => s.name === "ship/merchant").length, 3); // 4 隻目は省略
  // 凡例の隻数: データ 4 隻に対して地図に出たのは 3 隻、艦隊オフなら 4 隻
  assert.deepEqual(shipCounts(map, DEFS, ON), {
    merchantKnown: true, merchantTotal: 4, merchantPlaced: 3, fleetTotal: 1, fleetPlaced: 1,
  });
  assert.equal(shipCounts(map, DEFS, { merchant: true, fleet: false }).merchantPlaced, 4);
});

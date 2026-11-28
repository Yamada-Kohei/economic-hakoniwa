// node --test tests/js/map-ships.test.mjs
// 港の商船（案6）と母港の艦隊（W-100）: 切り替えの覚え方と、海マスへの置き場所決め。
// 置き場所は座標だけで決まり（乱数なし）、同じ入力では同じ結果になること。
// 置き方: 商船は島のまわりの海（陸から 2〜5 マス）に、この島を出入りする貿易の荷の量に応じた
// 隻数をばらばらに浮かべる。艦隊は軍港の沖。座標と島の番号で決まり、船どうしは離す。
import test from "node:test";
import assert from "node:assert/strict";
import {
  FLEET_CAP,
  FLEET_KEY,
  FLEET_SHIP_CAP,
  MERCHANT_CAP,
  MERCHANT_KEY,
  FLEET_SPACING,
  MERCHANT_SPACING,
  seaCells,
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

// 20x20 の地図。真ん中の 4x4（8〜11）が陸で、残りは海
const DEFS = { terrain: { sea: { land: false }, plain: { land: true } } };
const ON = { merchant: true, fleet: true };
const SIZE = 20;
function islandMap(rest = {}) {
  const terrain = Array.from({ length: SIZE * SIZE }, (_, i) => {
    const x = i % SIZE;
    const y = Math.floor(i / SIZE);
    return x >= 8 && x <= 11 && y >= 8 && y <= 11 ? "plain" : "sea";
  });
  return { id: 1, size: SIZE, terrain, facilities: [], ...rest };
}
const cells = (placed) => [...placed.keys()].map((k) => k.split(",").map(Number));
const cheb = ([ax, ay], [bx, by]) => Math.max(Math.abs(ax - bx), Math.abs(ay - by));
const landDistance = ([x, y]) => Math.max(8 - x, x - 11, 8 - y, y - 11, 0);

test("海のマスごとに、いちばん近い陸までのマス数を返す", () => {
  const sea = seaCells(islandMap(), DEFS);
  assert.equal(sea.length, SIZE * SIZE - 16);
  assert.equal(sea.find((c) => c.x === 7 && c.y === 7).land, 1);
  assert.equal(sea.find((c) => c.x === 0 && c.y === 9).land, 8);
});

test("商船は貿易の量だけ、島のまわりの海にばらばらに離して浮かべる", () => {
  const placed = placeShips(islandMap({ sea_traffic: 6 }), DEFS, ON);
  const at = cells(placed);
  assert.equal(at.length, 6);
  assert.ok(at.every((c) => landDistance(c) >= 2 && landDistance(c) <= 5));
  at.forEach((a, i) => at.slice(i + 1).forEach((b) => assert.ok(cheb(a, b) >= MERCHANT_SPACING)));
  assert.ok([...placed.values()].every((v) => v.length === 1 && v[0].name === "ship/merchant"));
  // 同じ地図なら同じ所
  assert.deepEqual(placed, placeShips(islandMap({ sea_traffic: 6 }), DEFS, ON));
});

test("商船の数は貿易の量で変わり、上限がある。量がなければ出ない", () => {
  const count = (n) => placeShips(islandMap({ sea_traffic: n }), DEFS, ON).size;
  assert.equal(count(0), 0);
  assert.equal(count(2), 2);
  assert.ok(count(999) <= MERCHANT_CAP);
  assert.equal(placeShips(islandMap(), DEFS, ON).size, 0);
  assert.equal(placeShips(islandMap({ sea_traffic: 3 }), DEFS, { merchant: false, fleet: true }).size, 0);
});

test("艦隊は軍港の沖に離して置き、隻数の上限がある", () => {
  const map = islandMap({
    facilities: [{ x: 8, y: 8, kind: "naval_base", built: true }],
    harbor_fleets: [
      { army: "corvette", ships: 2, mine: true },
      { army: "frigate", ships: 99, mine: true },
      { army: "submarine", ships: null, mine: false },
    ],
  });
  const placed = placeShips(map, DEFS, ON);
  const all = [...placed.values()].flat();
  assert.equal(all.filter((s) => s.name === "ship/frigate").length, FLEET_SHIP_CAP);
  assert.equal(all.filter((s) => s.name === "ship/submarine").length, 1);
  assert.ok(all.every((s) => s.fleet));
  assert.ok(all.length <= FLEET_CAP);
  const at = cells(placed);
  assert.ok(at.every((c) => cheb(c, [8, 8]) >= 2 && cheb(c, [8, 8]) <= 4));
  at.forEach((a, i) => at.slice(i + 1).forEach((b) => assert.ok(cheb(a, b) >= FLEET_SPACING)));
  assert.equal(placeShips(map, DEFS, { merchant: true, fleet: false }).size, 0);
});

test("軍港がなければ艦隊は描かず、隻数は数える", () => {
  const map = islandMap({ harbor_fleets: [{ army: "frigate", ships: 2, mine: true }] });
  assert.equal(placeShips(map, DEFS, ON).size, 0);
  assert.deepEqual(shipCounts(map, DEFS, ON), {
    merchantKnown: false, merchantTotal: 0, merchantPlaced: 0, fleetTotal: 2, fleetPlaced: 0,
  });
});

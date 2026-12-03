// node --test tests/js/map-massif.test.mjs
// 連なった山（massif.js）: 辺でつながった山のマスを一つの山に描くこと。1 マスの山は絵のまま、
// 大きい山ほど高いこと、縁で高さ 0（隣の平地と段差なし）、山の中の施設は平らな所に建つことを確かめる。
import test from "node:test";
import assert from "node:assert/strict";
import { buildMassifs, massifSiteSteps, tileTriangles } from "../../server/static/js/map/massif.js";
import { drawIsland } from "../../server/static/js/map/renderer.js";

const theme = {
  tile_width: 64, tile_height: 32, step_height: 8,
  terrain: { plain: { top: "#8a8", left: "#686", right: "#464" }, mountain: { top: "#987", left: "#765", right: "#654" } },
  fallback: { top: "#888", left: "#666", right: "#444" },
  facilities: {}, facility_fallback: { color: "#999", height: 1 }, facility_unit: 8,
  construction: "#f80", capital_roof: "#c9a227",
};
const defs = {
  terrain: { plain: { height: 1, land: true }, mountain: { height: 1, land: true } },
  housing: "housing", settlements: {}, facilities: { mine: { category: "industry" } }, theme,
};

/** n×n の平地に、mountains の座標を山にした地図。 */
function mapWith(n, mountains, facilities = []) {
  const terrain = Array(n * n).fill("plain");
  for (const [x, y] of mountains) terrain[y * n + x] = "mountain";
  return { size: n, terrain, facilities };
}
function facilityIndex(map) {
  return new Map(map.facilities.map((f) => [f.y * map.size + f.x, f]));
}
function block(x0, y0, w, h) {
  const out = [];
  for (let y = y0; y < y0 + h; y++) for (let x = x0; x < x0 + w; x++) out.push([x, y]);
  return out;
}

test("つながった山のマスは一つの山塊、1 マスだけの山と斜めだけの隣は山塊にしない", () => {
  const map = mapWith(10, [[1, 1], [2, 1], [2, 2], [5, 5], [7, 7], [8, 8]]);
  const { tiles } = buildMassifs(map, defs, facilityIndex(map));
  const a = tiles.get(1 * 10 + 1);
  assert.ok(a);
  assert.equal(tiles.get(1 * 10 + 2), a);
  assert.equal(tiles.get(2 * 10 + 2), a);
  assert.equal(a.size, 3);
  assert.equal(tiles.has(5 * 10 + 5), false); // 1 マスは絵のまま
  assert.equal(tiles.has(7 * 10 + 7), false); // 斜めに接するだけなら別の山（どちらも 1 マス）
  assert.equal(tiles.has(8 * 10 + 8), false);
});

test("マスが多い山ほど頂上が高い", () => {
  const small = mapWith(12, block(1, 1, 2, 1));
  const big = mapWith(12, block(1, 1, 5, 5));
  const peakOf = (map) => buildMassifs(map, defs, facilityIndex(map)).tiles.get(1 * 12 + 1).peak;
  assert.ok(peakOf(big) > peakOf(small) * 1.5, `${peakOf(big)} > ${peakOf(small)}`);
  assert.ok(peakOf(big) <= 95); // 高すぎると裏のマスが隠れる（12-04）
});

test("縁の点は高さ 0（平地と段差なし）、真ん中は高い", () => {
  const map = mapWith(10, block(2, 2, 3, 3));
  const cluster = buildMassifs(map, defs, facilityIndex(map)).tiles.get(2 * 10 + 2);
  const SUB = 4;
  // 外周の格子の点
  for (let k = 0; k <= 3 * SUB; k++) {
    assert.equal(cluster.heightAt(2 * SUB + k, 2 * SUB), 0);
    assert.equal(cluster.heightAt(2 * SUB, 2 * SUB + k), 0);
    assert.equal(cluster.heightAt(5 * SUB, 2 * SUB + k), 0);
    assert.equal(cluster.heightAt(2 * SUB + k, 5 * SUB), 0);
  }
  const center = cluster.heightAt(3.5 * SUB, 3.5 * SUB);
  assert.ok(center > 0.8 * cluster.peak, `${center} / ${cluster.peak}`);
  // 隣のマスと共有する点は、どちらから聞いても同じ高さ（同じ関数・同じ格子の番号）
  assert.equal(cluster.heightAt(3 * SUB, 3 * SUB + 2), cluster.heightAt(3 * SUB, 3 * SUB + 2));
});

test("山塊の中に建つ施設は平らな所に建ち、縁に接する施設は地面の高さ", () => {
  const facilities = [{ x: 3, y: 3, kind: "mine", built: true }, { x: 1, y: 3, kind: "mine", built: true }];
  const map = mapWith(10, block(1, 1, 5, 5), facilities);
  const { tiles, sites } = buildMassifs(map, defs, facilityIndex(map));
  assert.equal(tiles.has(3 * 10 + 3), false);
  const inner = sites.get(3 * 10 + 3);
  const edge = sites.get(3 * 10 + 1);
  assert.ok(inner.lift > 20, `${inner.lift}`);
  assert.equal(edge.lift, 0);
  // 施設のマスの格子の点はみな同じ高さ（平ら）
  const SUB = 4;
  for (let j = 0; j <= SUB; j++) for (let i = 0; i <= SUB; i++) {
    assert.equal(inner.cluster.heightAt(3 * SUB + i, 3 * SUB + j), inner.lift);
  }
  assert.equal(massifSiteSteps(map, defs, 3, 3), inner.lift / 8);
  assert.equal(massifSiteSteps(map, defs, 0, 0), 0);
});

test("三角形は 1 マス 32 枚（ほかに裾の木）で、作った物を覚えておく", () => {
  const map = mapWith(12, block(2, 2, 5, 5));
  const cluster = buildMassifs(map, defs, facilityIndex(map)).tiles.get(2 * 12 + 2);
  const tris = tileTriangles(cluster, 2, 2, theme);
  const faces = tris.filter((t) => !t.tree);
  assert.equal(faces.length, 32);
  assert.equal(tileTriangles(cluster, 2, 2, theme), tris);
  for (const t of faces) assert.match(t.color, /^rgb\(\d+,\d+,\d+\)$/);
  // 裾のマス（角）には木が生え、頂上の近くには生えない
  assert.ok(tris.some((t) => t.tree));
});

test("大きな山塊には峰が二つ以上ある（一つの円すいにしない）", () => {
  const map = mapWith(14, block(1, 1, 6, 6));
  const cluster = buildMassifs(map, defs, facilityIndex(map)).tiles.get(1 * 14 + 1);
  assert.ok(cluster.summits.length >= 2, `${cluster.summits.length}`);
  assert.equal(cluster.summits[0].w, 1);
  for (const s of cluster.summits.slice(1)) assert.ok(s.w < 1);
});

/** 描いた物を記録するだけの canvas の文脈。 */
function recorder() {
  const calls = [];
  return new Proxy({ canvas: { width: 640, height: 480 }, calls }, {
    get(target, key) {
      if (key in target) return target[key];
      return (...args) => { calls.push([key, ...args]); };
    },
    set(target, key, value) { target[key] = value; return true; },
  });
}

test("絵があるとき、山塊のマスには山の絵を置かず、1 マスの山には置く。絵なしでは山塊にしない", () => {
  const MOUNTAIN = { name: "mountain-image" };
  const sprites = new Map([["terrain/mountain", { img: MOUNTAIN, w: 64, h: 57, ax: 32, ay: 57 }]]);
  const map = mapWith(8, [[1, 1], [2, 1], [5, 5]]);
  const view = { scale: 1, offsetX: 0, offsetY: 0, dpr: 1 };
  const ctx = recorder();
  drawIsland(ctx, map, defs, view, { sprites });
  const mountainDraws = ctx.calls.filter((c) => c[0] === "drawImage" && c[1] === MOUNTAIN);
  assert.equal(mountainDraws.length, 1); // 1 マスの (5, 5) だけ
  const plain = recorder();
  drawIsland(plain, map, defs, view, {});
  const plainTris = plain.calls.filter((c) => c[0] === "lineTo").length;
  assert.ok(ctx.calls.filter((c) => c[0] === "lineTo").length > plainTris + 60);
});

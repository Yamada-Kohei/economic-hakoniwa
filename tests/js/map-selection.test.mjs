// node --test tests/js/map-selection.test.mjs
// 選んだマスの印（12-04、プレイヤーから「山とかどこ選択してるか分からない」）: 選んだマスと印を付けたマスは、
// 島（手前のマスの山・建物・木）を描き終えてから一番上に描き、山の裏のマスを選んでも隠れないこと。
import test from "node:test";
import assert from "node:assert/strict";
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
  housing: "housing", settlements: {}, facilities: {}, theme,
};
const view = { scale: 1, offsetX: 0, offsetY: 0, dpr: 1 };
const sprites = new Map([["terrain/mountain", { img: {}, w: 64, h: 57, ax: 32, ay: 57 }]]);

/** 描いた物と、塗り・線の色の切り替えを順に記録する canvas の文脈。 */
function recorder() {
  const calls = [];
  return new Proxy({ canvas: { width: 640, height: 480 }, calls }, {
    get(target, key) {
      if (key in target) return target[key];
      return (...args) => { calls.push([key, ...args]); };
    },
    set(target, key, value) {
      if (key === "fillStyle" || key === "strokeStyle") calls.push([`set:${key}`, value]);
      target[key] = value;
      return true;
    },
  });
}

/** 8×8 の平地の真ん中に 4×4 の山塊。 */
function mountainMap() {
  const n = 8;
  const terrain = Array(n * n).fill("plain");
  for (let y = 2; y < 6; y++) for (let x = 2; x < 6; x++) terrain[y * n + x] = "mountain";
  return { size: n, terrain, facilities: [] };
}

function lastIndex(calls, pred) {
  for (let i = calls.length - 1; i >= 0; i--) if (pred(calls[i])) return i;
  return -1;
}

test("山の裏のマスを選んでも、選んだ印（黄色の枠と矢印）は山塊を描き終えたあとに描く", () => {
  const map = mountainMap();
  const ctx = recorder();
  drawIsland(ctx, map, defs, view, { sprites, selected: { x: 2, y: 2 } }); // 山塊の一番奥のマス
  const calls = ctx.calls;
  const yellow = calls.findIndex((c) => c[0] === "set:strokeStyle" && c[1] === "#ffeb3b");
  assert.ok(yellow > 0, "選んだ印が描かれていない");
  // 印より後に、地形・山の色で塗ることはない（印が上に残る）
  const terrainFill = lastIndex(calls, (c) => c[0] === "set:fillStyle" && typeof c[1] === "string" && !/255, 235, 59|#ffeb3b/.test(c[1]));
  assert.ok(terrainFill < yellow, `印のあとに別の色で塗っている: ${JSON.stringify(calls[terrainFill])}`);
  // 下向きの矢印も描く（枠だけでは高い建物の陰で見落とす）
  assert.equal(calls.filter((c) => c[0] === "set:fillStyle" && c[1] === "#ffeb3b").length, 1);
});

test("印を付けたマスも一番上に、選んでいなければ黄色の印は描かない", () => {
  const map = mountainMap();
  const ctx = recorder();
  drawIsland(ctx, map, defs, view, { sprites, marked: new Set(["3,3"]) });
  const calls = ctx.calls;
  const orange = calls.findIndex((c) => c[0] === "set:strokeStyle" && c[1] === "#ff5722");
  assert.ok(orange > 0);
  assert.ok(lastIndex(calls, (c) => c[0] === "set:fillStyle") < orange);
  assert.equal(calls.some((c) => c[1] === "#ffeb3b"), false);
});

test("地図の外の座標を選んでいても描かずに済ませる", () => {
  const ctx = recorder();
  drawIsland(ctx, mountainMap(), defs, view, { sprites, selected: { x: 9, y: 0 }, marked: new Set(["-1,2"]) });
  assert.equal(ctx.calls.some((c) => c[1] === "#ffeb3b" || c[1] === "#ff5722"), false);
});

test("選んだマスを隠す手前の山だけを透かす（奥の山・横に外れた山・何も選んでいないときは透かさない）", async () => {
  const { coversSelected } = await import("../../server/static/js/map/renderer.js");
  const sel = { x: 3, y: 3 };
  assert.equal(coversSelected(sel, 3, 3), true); // そのマス
  assert.equal(coversSelected(sel, 4, 4), true); // 真手前
  assert.equal(coversSelected(sel, 4, 3), true); // 手前の隣
  assert.equal(coversSelected(sel, 2, 2), false); // 奥
  assert.equal(coversSelected(sel, 5, 3), false); // 横に外れた
  assert.equal(coversSelected(sel, 10, 10), false); // 遠すぎる手前
  assert.equal(coversSelected(null, 3, 3), false);
  // 透かすときは半透明で描く（ブラウザでない試験では globalAlpha を下げて描く）
  const alphas = [];
  const calls = [];
  const ctx = new Proxy({ canvas: { width: 640, height: 480 }, calls }, {
    get(target, key) { return key in target ? target[key] : (...args) => calls.push([key, ...args]); },
    set(target, key, value) { if (key === "globalAlpha") alphas.push(value); target[key] = value; return true; },
  });
  drawIsland(ctx, mountainMap(), defs, view, { sprites, selected: { x: 2, y: 2 } });
  assert.ok(alphas.some((a) => a > 0 && a < 0.6), JSON.stringify(alphas));
  const none = [];
  const ctx2 = new Proxy({ canvas: { width: 640, height: 480 } }, {
    get(target, key) { return key in target ? target[key] : () => {}; },
    set(target, key, value) { if (key === "globalAlpha") none.push(value); target[key] = value; return true; },
  });
  drawIsland(ctx2, mountainMap(), defs, view, { sprites });
  assert.equal(none.some((a) => a < 0.6 && a > 0), false);
});

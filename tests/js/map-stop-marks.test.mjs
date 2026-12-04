// node --test tests/js/map-stop-marks.test.mjs
// 止まった施設の印（12-05 本人が選んだ案 1「朱の丸札」）: 理由の組の絵を建物の右上に、島を描き終えてから
// 描くこと、切り替えで消せること、絵がないときは前の赤い点にすること、出すかどうかを覚えること。
import test from "node:test";
import assert from "node:assert/strict";
import { drawIsland, drawStopped } from "../../server/static/js/map/renderer.js";
import { STOP_MARKS_KEY, readStopMarksShown, writeStopMarksShown } from "../../server/static/js/map/stopmarktoggle.js";

const theme = {
  tile_width: 64, tile_height: 32, step_height: 8,
  terrain: { plain: { top: "#8a8", left: "#686", right: "#464" } },
  fallback: { top: "#888", left: "#666", right: "#444" },
  facilities: {}, facility_fallback: { color: "#999", height: 1 }, facility_unit: 8,
  construction: "#f80", power_line: "#111", no_development: "#111",
};
const defs = {
  terrain: { plain: { height: 0 } },
  housing: "housing", settlements: {},
  facilities: { mill: { category: "industry" } },
  theme,
};
const view = { scale: 1, offsetX: 0, offsetY: 0, dpr: 1 };
const MILL = { name: "mill" };
const POWER = { name: "stop-power" };
const OTHER = { name: "stop-other" };
const sprites = new Map([
  ["facility/mill", { img: MILL, w: 64, h: 60, ax: 32, ay: 60 }],
  ["overlay/stop_power", { img: POWER, w: 15, h: 15, ax: 7.5, ay: 7.5 }],
  ["overlay/stop_other", { img: OTHER, w: 15, h: 15, ax: 7.5, ay: 7.5 }],
]);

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

function island(facilities) {
  return { size: 2, terrain: ["plain", "plain", "plain", "plain"], facilities };
}

const draws = (ctx, img) => ctx.calls.filter((c) => c[0] === "drawImage" && c[1] === img);

test("止まった施設には組の印を、全部の建物を描いたあとに描く", () => {
  const ctx = recorder();
  const map = island([
    { kind: "mill", x: 0, y: 0, built: true, stopped: true, stop: "power" },
    { kind: "mill", x: 1, y: 1, built: true, stopped: false, stop: "" },
  ]);
  drawIsland(ctx, map, defs, view, { sprites });
  const marks = draws(ctx, POWER);
  assert.equal(marks.length, 1);
  const lastMill = ctx.calls.lastIndexOf(draws(ctx, MILL).at(-1));
  assert.ok(ctx.calls.indexOf(marks[0]) > lastMill, "印は手前の建物より後に描く");
});

test("切り替えで消すと印を描かない", () => {
  const ctx = recorder();
  const map = island([{ kind: "mill", x: 0, y: 0, built: true, stopped: true, stop: "power" }]);
  drawIsland(ctx, map, defs, view, { sprites, stopMarks: false });
  assert.equal(draws(ctx, POWER).length, 0);
  assert.equal(ctx.calls.filter((c) => c[0] === "arc").length, 0);
});

test("印は建物の右上。背の高い建物でもマスの上の頂点から離れすぎない", () => {
  const ctx = recorder();
  const f = { kind: "mill", built: true, stopped: true, stop: "power" };
  drawStopped(ctx, f, defs, 100, 50, theme, sprites, { ax: 32, ay: 20 });
  const [, , x, y] = draws(ctx, POWER)[0];
  assert.equal(x + 7.5, 100 + 64 * 0.28);
  assert.equal(y + 7.5, 50 + 32 - 20 + 8); // 低い建物: 絵の上の端から少し下
  const tall = recorder();
  drawStopped(tall, f, defs, 100, 50, theme, sprites, { ax: 32, ay: 90 });
  assert.equal(draws(tall, POWER)[0][3] + 7.5, 50 - 12); // 高い建物: マスの上の頂点の少し上まで
});

test("組の絵がなければその他の印、印の絵がなければ前の赤い点", () => {
  const ctx = recorder();
  drawStopped(ctx, { kind: "mill", stopped: true, stop: "mystery" }, defs, 0, 0, theme, sprites, null);
  assert.equal(draws(ctx, OTHER).length, 1);
  const bare = recorder();
  drawStopped(bare, { kind: "mill", stopped: true, stop: "power" }, defs, 0, 0, theme, new Map(), null);
  assert.equal(bare.calls.filter((c) => c[0] === "arc").length, 1);
  const house = recorder();
  drawStopped(house, { kind: "housing", stopped: true, stop: "power" }, defs, 0, 0, theme, sprites, null);
  assert.equal(house.calls.length, 0);
});

function memory() {
  const items = new Map();
  return { getItem: (k) => items.get(k) ?? null, setItem: (k, v) => items.set(k, String(v)) };
}

test("覚えていなければ出し、消したことと出したことを覚える", () => {
  const storage = memory();
  assert.equal(readStopMarksShown(storage), true);
  assert.equal(readStopMarksShown(null), true);
  writeStopMarksShown(storage, false);
  assert.equal(storage.getItem(STOP_MARKS_KEY), "off");
  assert.equal(readStopMarksShown(storage), false);
  writeStopMarksShown(storage, true);
  assert.equal(readStopMarksShown(storage), true);
  const broken = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
  assert.equal(readStopMarksShown(broken), true);
  writeStopMarksShown(broken, false);
});

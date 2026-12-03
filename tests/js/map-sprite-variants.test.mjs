// node --test tests/js/map-sprite-variants.test.mjs
// 複数パターンの絵（docs/map-art.md「複数パターン」）: 施設の look（建てた時に決まる番号）から
// look % 数 + 1 のパターン（~2・~3）を選ぶ。規模の絵が足りないときはパターンを残して規模を外す
// （規模が上がってもパターンが変わらない）。計画経済の商社は =planned の絵（theme.regime_looks）。
import test from "node:test";
import assert from "node:assert/strict";
import { drawIsland, variantMark } from "../../server/static/js/map/renderer.js";

const theme = {
  tile_width: 64, tile_height: 32, step_height: 8,
  terrain: {
    plain: { top: "#8a8", left: "#686", right: "#464" },
    sea: { top: "#36c", left: "#25a", right: "#148" },
  },
  fallback: { top: "#888", left: "#666", right: "#444" },
  facilities: {}, facility_fallback: { color: "#999", height: 1 }, facility_unit: 8,
  construction: "#f80", capital_roof: "#c9a227", power_line: "#111", no_development: "#111",
  size_tiers: [2, 5, 8],
  sprite_variants: {
    "facility/trading": 3, "facility/trading=planned": 2, "facility/department_store": 3,
    "housing/city": 2, "facility/port": 2,
  },
  regime_looks: { trading: ["planned"] },
};
const defs = {
  terrain: { plain: { height: 0, land: true }, sea: { height: 0 } },
  housing: "housing", settlements: { village: {}, city: {} },
  facilities: {
    trading: { sprite: "trading" },
    department_store: { sprite: "department_store" },
    port: { coastal: true, sprite: "port" },
  },
  theme,
};
const view = { scale: 1, offsetX: 0, offsetY: 0, dpr: 1 };

function spritesOf(...names) {
  return new Map(names.map((n) => [n, { img: { name: n }, w: 64, h: 60, ax: 32, ay: 60 }]));
}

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

function draw(facility, sprites, extra = {}) {
  const ctx = recorder();
  const map = {
    size: 3, terrain: Array(9).fill("plain"), capital: null, capital_buildings: [],
    facilities: [{ x: 1, y: 1, built: true, size: 1, ...facility }], ...extra,
  };
  drawIsland(ctx, map, defs, view, { sprites });
  return ctx.calls.filter((c) => c[0] === "drawImage").map((c) => c[1].name);
}

test("look % 数 + 1 のパターン。パターン 1 は名前のままの絵", () => {
  assert.equal(variantMark(theme, "facility/trading", 0), "");
  assert.equal(variantMark(theme, "facility/trading", 1), "~2");
  assert.equal(variantMark(theme, "facility/trading", 5), "~3");
  assert.equal(variantMark(theme, "facility/bank", 5), ""); // 数を書いていない絵はパターン 1 だけ
  assert.equal(variantMark(theme, "facility/trading", undefined), "");
});

test("パターンの絵を描く", () => {
  const sprites = spritesOf("facility/trading", "facility/trading~2", "facility/trading~3");
  assert.deepEqual(draw({ kind: "trading", look: 0 }, sprites), ["facility/trading"]);
  assert.deepEqual(draw({ kind: "trading", look: 4 }, sprites), ["facility/trading~2"]);
  assert.deepEqual(draw({ kind: "trading", look: 2 }, sprites), ["facility/trading~3"]);
});

test("規模が上がってもパターンは同じ。規模の絵が足りなければパターンを残して規模を外す", () => {
  const sprites = spritesOf(
    "facility/department_store", "facility/department_store@s3",
    "facility/department_store~2", "facility/department_store~2@s2",
  );
  const f = { kind: "department_store", look: 1 };
  assert.deepEqual(draw({ ...f, size: 1 }, sprites), ["facility/department_store~2"]);
  assert.deepEqual(draw({ ...f, size: 3 }, sprites), ["facility/department_store~2@s2"]);
  // ~2@s3 がなくても @s3（パターン 1）には回らない
  assert.deepEqual(draw({ ...f, size: 6 }, sprites), ["facility/department_store~2"]);
});

test("パターンの絵がまだ無ければ名前のままの絵（地図は割れない）", () => {
  const sprites = spritesOf("facility/trading");
  assert.deepEqual(draw({ kind: "trading", look: 1 }, sprites), ["facility/trading"]);
});

test("計画経済の島の商社は =planned の絵、そのパターンも選ぶ", () => {
  const sprites = spritesOf(
    "facility/trading", "facility/trading~2", "facility/trading=planned", "facility/trading=planned~2",
  );
  const planned = { regime: { politics: "totalitarian", economy: "planned" } };
  const market = { regime: { politics: "democracy", economy: "market" } };
  assert.deepEqual(draw({ kind: "trading", look: 0 }, sprites, planned), ["facility/trading=planned"]);
  assert.deepEqual(draw({ kind: "trading", look: 1 }, sprites, planned), ["facility/trading=planned~2"]);
  assert.deepEqual(draw({ kind: "trading", look: 1 }, sprites, market), ["facility/trading~2"]);
});

test("住宅地の段階もパターンを選ぶ", () => {
  const sprites = spritesOf("housing/city", "housing/city~2", "housing/village");
  assert.deepEqual(draw({ kind: "housing", level: "city", look: 3 }, sprites), ["housing/city~2"]);
  assert.deepEqual(draw({ kind: "housing", level: "city", look: 2 }, sprites), ["housing/city"]);
  assert.deepEqual(draw({ kind: "housing", level: "village", look: 3 }, sprites), ["housing/village"]);
});

test("海沿いの施設は向きを先に決め、その向きの中でパターンと規模を探す", () => {
  const terrain = ["plain", "plain", "plain", "plain", "plain", "plain", "plain", "sea", "plain"]; // 海は左下
  const sprites = spritesOf("facility/port", "facility/port@sw", "facility/port~2@sw", "facility/port~2");
  const names = draw({ kind: "port", look: 1, size: 2 }, sprites, { terrain });
  assert.deepEqual(names, ["facility/port~2@sw"]);
});

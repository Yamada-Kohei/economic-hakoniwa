// node --test tests/js/map-flags-power-tint.test.mjs
// 12-04 本人の絵の手直しのうちコードの側（作業表 C3・C5・C6）:
// C3 兵舎・建国記念碑・慰霊碑にもその国の旗を立てる（絵の flag_anchor の位置）、
// C5 送電線は建物のあるマスに出さず、隣の建物のマスへも線を引かない（鉄塔の絵があれば鉄塔と電線）、
// C6 塗り分けの重ね表示で、建物の値（人口・幸福度・電力・工事中）は土地でなく建物を染める。
import test from "node:test";
import assert from "node:assert/strict";
import { catalogStubs } from "./island-catalog.mjs";
import { drawIsland } from "../../server/static/js/map/renderer.js";
import { drawTinted, tintStrength } from "../../server/static/js/map/sprites.js";

Object.assign(globalThis, catalogStubs());
const { overlayList } = await import("../../server/static/js/map/overlays/index.js");

const theme = {
  tile_width: 64, tile_height: 32, step_height: 8,
  terrain: { plain: { top: "#8a8", left: "#686", right: "#464" } },
  fallback: { top: "#888", left: "#666", right: "#444" },
  power_line: "#111", no_development: "#111",
};
const defs = {
  terrain: { plain: { height: 0 } },
  housing: "housing", settlements: { town: {} },
  facilities: {
    barracks: { category: "military", sprite: "barracks" },
    monument_founding: { category: "monument", sprite: "monument_founding" },
    factory: { category: "industry", sprite: "factory" },
  },
  infrastructure: {},
  theme,
};
const view = { scale: 1, offsetX: 0, offsetY: 0, dpr: 1 };
const FLAG = { name: "flag-image" };
const flag = { img: FLAG, w: 90, h: 60 };
const sprite = (name, extra = {}) => ({ img: { name }, w: 64, h: 40, ax: 32, ay: 40, ...extra });

function blankMap(n, extra = {}) {
  return {
    size: n, terrain: Array(n * n).fill("plain"), facilities: [], power_line: Array(n * n).fill(0),
    population: Array(n * n).fill(0), happiness: Array(n * n).fill(null), power: Array(n * n).fill(null),
    capital: null, capital_buildings: [], ...extra,
  };
}

/** 描いた物を記録する canvas の文脈。塗った時の fillStyle と、線を引いた時の strokeStyle も残す。 */
function recorder() {
  const calls = [];
  const state = { canvas: { width: 640, height: 480 }, calls, fillStyle: null, strokeStyle: null };
  return new Proxy(state, {
    get(target, key) {
      if (key in target) return target[key];
      return (...args) => {
        if (key === "fill") calls.push(["fill", target.fillStyle]);
        else if (key === "stroke") calls.push(["stroke", target.strokeStyle]);
        else calls.push([key, ...args]);
      };
    },
    set(target, key, value) { target[key] = value; return true; },
  });
}

const images = (ctx, name) => ctx.calls.filter((c) => c[0] === "drawImage" && c[1]?.name === name);
const flagDraws = (ctx) => ctx.calls.filter((c) => c[0] === "drawImage" && c[1] === FLAG);

// ---- C3 国旗 ----

test("C3: 絵に flag_anchor のある施設（兵舎・建国記念碑）には、その位置に旗を立てる", () => {
  for (const kind of ["barracks", "monument_founding"]) {
    const ctx = recorder();
    const name = defs.facilities[kind].sprite;
    const sprites = new Map([[`facility/${name}`, sprite(name, { flagAnchor: { x: 22, y: 31 } })]]);
    const map = blankMap(2, { facilities: [{ x: 0, y: 0, kind, built: true, size: 1 }] });
    drawIsland(ctx, map, defs, view, { sprites, flag });
    assert.equal(flagDraws(ctx).length, 1, kind);
    // 竿の下端は絵の基準点 (32, 40) から見た flag_anchor (22, 31)。地面に立てる旗は竿を長くする
    const at = ctx.calls.indexOf(flagDraws(ctx)[0]);
    const move = ctx.calls.slice(at).find((c) => c[0] === "moveTo");
    const line = ctx.calls.slice(at).find((c) => c[0] === "lineTo");
    assert.equal(move[1], 22 - 32);
    assert.equal(move[2], theme.tile_height - 40 + 31);
    assert.ok(move[2] - line[2] > 14, "地面の旗の竿は屋根の上の旗より長い");
    // 建物の絵のあとに旗
    assert.ok(at > ctx.calls.indexOf(images(ctx, name)[0]));
  }
});

test("C3: flag_anchor のない施設・工事中・旗の画像がないときは立てない", () => {
  const sprites = new Map([
    ["facility/factory", sprite("factory")],
    ["facility/barracks", sprite("barracks", { flagAnchor: { x: 22, y: 31 } })],
  ]);
  const plain = recorder();
  drawIsland(plain, blankMap(2, { facilities: [{ x: 0, y: 0, kind: "factory", built: true }] }), defs, view, { sprites, flag });
  assert.equal(flagDraws(plain).length, 0);
  const site = recorder();
  drawIsland(site, blankMap(2, { facilities: [{ x: 0, y: 0, kind: "barracks", built: false }] }), defs, view, { sprites, flag });
  assert.equal(flagDraws(site).length, 0);
  const off = recorder();
  drawIsland(off, blankMap(2, { facilities: [{ x: 0, y: 0, kind: "barracks", built: true }] }), defs, view, { sprites, flag: null });
  assert.equal(flagDraws(off).length, 0);
});

// ---- C5 送電線 ----

/** color の線で引いた（その色で stroke した道の）moveTo・lineTo。 */
function strokedWith(ctx, color) {
  const out = [];
  let path = [];
  for (const c of ctx.calls) {
    if (c[0] === "beginPath") path = [];
    else if (c[0] === "moveTo" || c[0] === "lineTo") path.push(c);
    else if (c[0] === "stroke" && c[1] === color) out.push(...path);
  }
  return out;
}

/** 3×3 の島の真ん中の列（x = 1）に送電網、(1, 0) に工場。 */
function powerMap() {
  const map = blankMap(3, { facilities: [{ x: 1, y: 0, kind: "factory", built: true }] });
  for (const y of [0, 1, 2]) map.power_line[y * 3 + 1] = 1;
  return map;
}

test("C5: 鉄塔の絵がないときは線で描き、建物のマスとその向きには線を引かない", () => {
  const ctx = recorder();
  const map = powerMap();
  drawIsland(ctx, map, defs, view, { sprites: new Map([["facility/factory", sprite("factory")]]) });
  // 線は (1, 1) と (1, 2) のマスで、互いの向きへの半分ずつ（2 本）。工場 (1, 0) へ向けた線はない
  const lines = strokedWith(ctx, theme.power_line).filter((c) => c[0] === "lineTo");
  assert.equal(lines.length, 2);
  // (1, 1) の真ん中から奥（y - 1、工場の向き = 画面の右上）へ伸びる線がない
  const { px, py } = { px: (1 - 1) * 32, py: (1 + 1) * 16 };
  const center = { x: px, y: py + 16 };
  for (const [, x, y] of lines) assert.ok(!(x > center.x && y < center.y), `工場の向きの線 (${x}, ${y})`);
});

test("C5: 鉄塔の絵があればマスの真ん中に鉄塔を立て、奥の隣の鉄塔とだけ電線でつなぐ", () => {
  const ctx = recorder();
  const map = powerMap();
  const sprites = new Map([
    ["facility/factory", sprite("factory")],
    ["overlay/pylon", sprite("pylon")],
    ["overlay/pylon@y", sprite("pylon-y")],
  ]);
  drawIsland(ctx, map, defs, view, { sprites });
  // 建物のない (1, 1)・(1, 2) に 1 本ずつ。工場の (1, 0) には立てない。電線は y の向きなので腕木は x の向き
  assert.equal(images(ctx, "pylon").length, 2);
  assert.equal(images(ctx, "pylon-y").length, 0);
  // 電線は (1, 1)-(1, 2) の 1 区間だけ: 腕木 2 段 × 左右 = 4 本
  assert.equal(ctx.calls.filter((c) => c[0] === "quadraticCurveTo").length, 4);
});

test("C5: x の向きに通る送電線は腕木が y の向きの鉄塔（overlay/pylon@y）", () => {
  const ctx = recorder();
  const map = blankMap(3);
  for (const x of [0, 1, 2]) map.power_line[1 * 3 + x] = 1;
  const sprites = new Map([["overlay/pylon", sprite("pylon")], ["overlay/pylon@y", sprite("pylon-y")]]);
  drawIsland(ctx, map, defs, view, { sprites });
  assert.equal(images(ctx, "pylon-y").length, 3);
  assert.equal(ctx.calls.filter((c) => c[0] === "quadraticCurveTo").length, 8);
});

// ---- C6 重ね表示で建物を染める ----

const byId = Object.fromEntries(overlayList(defs).map((o) => [o.id, o]));

test("C6: 建物を染める重ね表示は人口・幸福度・電力・工事中で、土地の値（汚染・区域・運賃）は染めない", () => {
  for (const id of ["population", "happiness", "power", "works"]) assert.equal(typeof byId[id].building, "function", id);
  for (const id of ["pollution", "zone", "freight"]) assert.equal(byId[id].building, undefined, id);
  const map = { size: 2, population: [500, 0, 0, 0], power: [400, null, null, null], power_line: [0, 1, 1, 0], facilities: [] };
  assert.ok(byId.power.building(map, 0));
  assert.equal(byId.power.building(map, 1), null); // 住民のいない施設は染めず、送電線の青は土地に
  const works = { size: 2, facilities: [{ x: 0, y: 0, built: false }], infra_queue: [] };
  assert.ok(byId.works.building(works, 0, defs, works.facilities[0]));
  assert.equal(byId.works.building(works, 0, defs, { built: true }), null);
});

test("C6: 塗り分けのとき、住宅のマスは土地を塗らず、建物のないマスや染めない重ね表示は今までどおり土地を塗る", () => {
  const sprites = new Map([["housing/town", sprite("town")]]);
  const map = blankMap(2, { facilities: [{ x: 0, y: 0, kind: "housing", level: "town", built: true, look: 1 }] });
  map.population[0] = 5000;
  map.pollution = [6, 6, 6, 6];
  const color = byId.population.color(map, 0, defs);
  const pop = recorder();
  drawIsland(pop, map, defs, view, { sprites, overlay: byId.population, overlayMode: "fill" });
  assert.equal(pop.calls.filter((c) => c[0] === "fill" && c[1] === color).length, 0, "住宅のマスの土地を塗らない");
  assert.equal(images(pop, "town").length, 1); // 試験の環境では染めた絵を作れないので元の絵で描く
  const dirt = recorder();
  drawIsland(dirt, map, defs, view, { sprites, overlay: byId.pollution, overlayMode: "fill" });
  const dirtColor = byId.pollution.color(map, 0, defs);
  assert.equal(dirt.calls.filter((c) => c[0] === "fill" && c[1] === dirtColor).length, 4, "汚染は土地を塗る");
});

test("C6: 染めた絵は色ごとに 1 度だけ作って使い回し、色の濃さで染める強さを変える", () => {
  const made = [];
  class FakeCanvas {
    constructor(w, h) { this.width = w; this.height = h; this.ops = []; made.push(this); }
    getContext() {
      const ops = this.ops;
      return new Proxy({}, {
        get: (_, key) => (...args) => ops.push([key, ...args]),
        set: (_, key, value) => { ops.push([`=${key}`, value]); return true; },
      });
    }
  }
  const saved = globalThis.OffscreenCanvas;
  globalThis.OffscreenCanvas = FakeCanvas;
  try {
    const s = sprite("house");
    const ctx = recorder();
    drawTinted(ctx, s, 10, 20, "hsla(280, 85%, 50%, 0.5)");
    drawTinted(ctx, s, 50, 20, "hsla(280, 85%, 50%, 0.5)");
    drawTinted(ctx, s, 90, 20, "hsla(120, 80%, 45%, 0.6)");
    assert.equal(made.length, 2, "同じ色は作り直さない");
    const ops = made[0].ops;
    assert.deepEqual(ops.find((o) => o[0] === "=globalCompositeOperation"), ["=globalCompositeOperation", "source-atop"]);
    assert.deepEqual(ops.find((o) => o[0] === "=fillStyle"), ["=fillStyle", "hsl(280, 85%, 50%)"]);
    const draws = ctx.calls.filter((c) => c[0] === "drawImage");
    assert.equal(draws.length, 3);
    assert.equal(draws[0][1], made[0]);
    assert.deepEqual(draws[1].slice(2), [50 - 32, 20 - 40, 64, 40]);
  } finally {
    globalThis.OffscreenCanvas = saved;
  }
  assert.ok(tintStrength("hsla(0, 0%, 0%, 0.8)") > tintStrength("hsla(0, 0%, 0%, 0.25)"));
  assert.ok(tintStrength("hsla(0, 0%, 0%, 1)") <= 0.85);
  assert.equal(tintStrength("#336699"), 0.62);
});

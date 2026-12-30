// node --test tests/js/founding-capital.test.mjs
// 建国の画面: 選んだ首都のマスを海に戻すと、首都の表示も自動選択に戻ることと、英語の文が効くことを確かめる。
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { catalogStubs } from "./island-catalog.mjs";

const source = readFileSync(new URL("../../server/static/js/founding/main.js", import.meta.url), "utf8")
  .replace(/^import .*;\r?\n/gm, "");
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;

const N = 6; // 1 マスを 10 ピクセルにする
const LAND = [[1, 1], [2, 1], [1, 2], [2, 2]];
const REPLIES = {
  "/defs": {
    founding: {
      size: N, land_min: 2, land_max: 9, terrain_edits: 5, max_resources: 2, land_terrains: ["plain"], sea_terrain: "sea",
      name_max: {}, name_labels: {}, place_styles: {}, place_style: "",
    },
    terrain: { plain: { name: "平地", land: true }, sea: { name: "海", land: false } },
    theme: { terrain: {}, fallback: { top: "#000" } },
    mining: {}, axes: {}, regimes: {}, facilities: {},
  },
  "/world": { grid: 1, islands: [] },
  "/cells": { free: [[0, 0]], rows: [], zones: [] },
  "/shapes": { islands: [] },
};

/** 画面を作り、マスを押す手と、送った後の返事を待つ手を返す。 */
async function open(catalog = {}) {
  const elements = new Map();
  const quiet = new Proxy({}, { get: () => () => {}, set: () => true });
  const element = (id) => {
    if (!elements.has(id)) {
      const handlers = {};
      elements.set(id, {
        dataset: { defs: "/defs", world: "/world", cells: "/cells", shapes: "/shapes", shape: "/shape", terrain: "/terrain", seed: "1" },
        style: { setProperty() {} }, width: N * 10, height: N * 10, textContent: "", innerHTML: "", handlers,
        addEventListener: (event, handler) => { handlers[event] = handler; },
        click: () => handlers.click?.({ target: { closest: () => null } }),
        getContext: () => quiet, setPointerCapture() {}, add() {}, querySelectorAll: () => [],
        getBoundingClientRect: () => ({ left: 0, top: 0, width: N * 10, height: N * 10 }),
      });
    }
    return elements.get(id);
  };
  let tool = "land";
  const timers = [];
  const settle = async () => {
    while (timers.length) await timers.pop()();
    await new Promise((done) => setImmediate(done));
    while (timers.length) await timers.pop()();
  };
  const scope = {
    document: {
      getElementById: element, querySelectorAll: () => [], querySelector: () => ({ value: tool }),
    },
    location: {}, Option: class {}, drawAllIslands() {}, escapeHtml: String,
    getJson: async (url) => REPLIES[url],
    sendJson: async (url) => ({
      ok: true,
      data: url === "/shape" ? { land: LAND } : { terrain: [], suggested_capital: [2, 2], capital_terrain: [], problems: [] },
    }),
    setTimeout: (callback) => { timers.length = 0; timers.push(callback); return 1; },
    clearTimeout() {},
    ...catalogStubs(catalog),
  };
  await new AsyncFunction(...Object.keys(scope), source)(...Object.values(scope));
  await settle();
  return {
    status: () => element("shape-status").textContent,
    problems: () => element("found-problems").innerHTML,
    push: (id) => element(id).click(),
    async press(kind, [x, y]) {
      tool = kind;
      element("founding-map").handlers.pointerdown({ clientX: x * 10 + 5, clientY: y * 10 + 5, pointerId: 1 });
      await settle();
    },
  };
}

test("首都のマスを海に戻すと、首都の表示も自動選択に戻る", async () => {
  const page = await open();
  assert.match(page.status(), /^陸地 4 マス（2〜9）.*首都: 自動選択（薄い赤の印）$/);
  await page.press("capital", [1, 1]);
  assert.match(page.status(), /首都: \(1, 1\)$/);
  await page.press("sea", [2, 1]);
  assert.match(page.status(), /^陸地 3 マス.*首都: \(1, 1\)$/, "ほかのマスを海にしても、首都は残る");
  await page.press("sea", [1, 1]);
  assert.match(page.status(), /^陸地 2 マス.*首都: 自動選択（薄い赤の印）$/);
});

test("建国の画面の文に、英語のカタログが効く", async () => {
  const manual = "陸地 %(count)s マス（%(min)s〜%(max)s）・地形の変更 %(edits)s / %(limit)s ・ 首都: (%(capital)s)";
  const page = await open({
    [manual]: ["%(count)s tile, capital (%(capital)s)", "%(count)s tiles, capital (%(capital)s)"],
    "世界マップの区画を選んでください。": "Select a plot on the world map.",
  });
  await page.press("capital", [2, 2]);
  assert.equal(page.status(), "4 tiles, capital (2, 2)");
  page.push("found-button");
  assert.equal(page.problems(), "<li>Select a plot on the world map.</li>");
});

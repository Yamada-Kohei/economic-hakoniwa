// node --test tests/js/expand-check.test.mjs
// 建て増しの欄（同じマスに同じ施設を建てる）にも、新しく建てる時と同じ確かめを出す（UI-145）。前は資材と
// 工期だけを出して命令を足していたので、病院を建て増した人には、新しく医療の届く人の見込みも、医療費の
// 足りない注意も出なかった（AI の道具には出ていた。ネオンの見直し #10549）。
import test from "node:test";
import assert from "node:assert/strict";
import { TilePanel } from "../../server/static/js/island/panel.js";
import { catalogStubs } from "./island-catalog.mjs";

Object.assign(globalThis, catalogStubs());
globalThis.document = {
  getElementById: () => null,
  querySelector: () => ({ value: "token" }),
  createElement: (name) => `<${name}>`,
};

const HOSPITAL = { x: 3, y: 4, kind: "hospital", built: true };

function panel(problem) {
  const p = Object.create(TilePanel.prototype);
  p.tile = { x: 3, y: 4 };
  p.request = 1;
  p.defs = { housing: "housing", facilities: { hospital: { recipes: { default: { inputs: { consumer_goods: 3 } } } } } };
  p.producible = new Set(); // 消費財は島で作れない
  p.map = { facilities: [HOSPITAL] };
  const expand = { facility: "hospital", label: "建て増し（規模 2）", materials: [], turns: 6, problem };
  p.info = { facility: { ...HOSPITAL, expand } };
  return p;
}

test("建て増しの欄は、できる時は確かめの欄を、できない時はわけだけを出す", () => {
  const ready = panel("").actionsHtml(panel("").info);
  const form = ready.match(/<form class="actions" data-form="expand" data-check>[\s\S]*?<\/form>/)[0];
  assert.match(form, /data-slot="commute"/);
  assert.match(form, /data-slot="check" aria-live="polite"/);
  const blocked = panel("<工事中>").actionsHtml(panel("<工事中>").info);
  assert.match(blocked, /現状では建設できません: &lt;工事中&gt;/);
  assert.doesNotMatch(blocked, /data-check|data-slot="check"/);
});

test("病院の建て増しでも、新しく医療の届く人の見込みと医療費の注意を出す", async () => {
  const old = { fetch: globalThis.fetch, FormData: globalThis.FormData };
  const p = panel("");
  const commute = { textContent: "", added: [], append(...nodes) { this.added.push(...nodes); } };
  const check = { textContent: "" };
  const parts = {
    "[data-form=build], [data-form=expand][data-check]": "the expand form",
    "[data-slot=check]": check,
    "[data-slot=commute]": commute,
  };
  p.el = { dataset: { checkUrl: "/check" }, querySelector: (sel) => parts[sel] ?? null };
  const sent = [];
  globalThis.FormData = class {
    constructor(form) { assert.equal(form, "the expand form"); }
    get(name) { return name === "facility" ? "hospital" : null; }
  };
  globalThis.fetch = async (url, options) => {
    sent.push([url, JSON.parse(options.body)]);
    const data = {
      ok: true, commute: { radius: 6, labor: 1000, employed: 900 },
      health: { text: "新しく 200,000 人に医療が届く見込みです。" }, notes: ["人手が足りません", "医療費が足りません。"],
    };
    return { ok: true, status: 200, json: async () => data };
  };
  try {
    await p.checkBuild();
  } finally {
    Object.assign(globalThis, old);
  }
  assert.deepEqual(sent, [["/check", { kind: "build", payload: { facility: "hospital", x: 3, y: 4 } }]]);
  assert.match(commute.textContent, /労働者 1,000 人/);
  assert.deepEqual(commute.added, ["<br>", "新しく 200,000 人に医療が届く見込みです。"]);
  // 島で作れない原料の注意は、新しく建てる時だけ（建て増しは、今の作り方のまま）
  assert.equal(check.textContent, "人手が足りません\n医療費が足りません。"); // 注意は 1 つずつ行を分ける
});

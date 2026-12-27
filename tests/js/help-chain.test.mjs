// node --test tests/js/help-chain.test.mjs
// 手引き「産業のつながり」（UI-61）: 図の品目を押したときの説明に、原料に混ぜられる物（製鉄所の鉄くず）も出す。
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const SCRIPT = readFileSync(new URL("../../server/static/js/help-chain.js", import.meta.url), "utf8");

const good = (n, tier) => ({ n, tier, u: "トン", consumer: false, arms: false });
const recipe = (id, input, out) => ({ id, rn: "", in: input, out, labor: 1, auto: false, grade: 0, res: false, grow: null });
const plant = (id, n, r, mix = null) => ({
  id, n, cat: "industry", ind: "鉄鋼業", terrain: ["平地"], staff: { general: 10 }, turns: 6, mat: [], mix, r: [r],
});
const DATA = {
  goods: { iron_ore: good("鉄鉱石", 1), iron_scrap: good("鉄くず", 1), steel: good("鋼鉄", 2) },
  facs: [
    plant("steel_mill", "製鉄所", recipe("default", [["iron_ore", 250]], [["steel", 125]]), ["iron_scrap", 0.2]),
    plant("electric_furnace", "電炉", recipe("default", [["iron_scrap", 27.5]], [["steel", 25]])),
  ],
  cols: [["iron_ore", "iron_scrap"], ["steel"], [], [], []],
  sinks: [{ id: "build", n: "工事・インフラ", note: "", g: ["steel"] }],
};

/** 図と説明を描くのに要る所だけの document のまね（SVG の部品は木のまま持ち、クラスか data-key で探す）。 */
function fakePage(data) {
  const byId = new Map();
  const element = () => {
    const node = {
      attributes: {}, children: [], dataset: {}, listeners: {}, innerHTML: "", textContent: "",
      setAttribute(k, v) { this.attributes[k] = String(v); if (k === "class") this.names = new Set(String(v).split(/\s+/)); },
      appendChild(child) { this.children.push(child); return child; },
      addEventListener(type, fn) { this.listeners[type] = fn; },
      all() { return this.children.flatMap((c) => [c, ...c.all()]); },
      querySelectorAll(selector) {
        const key = /^\[data-key="(.+)"\]$/.exec(selector)?.[1];
        const [want, skip] = [selector.replace(/:not\(.*\)/, ""), /:not\(\.(\w+)\)/.exec(selector)?.[1]];
        return this.all().filter((c) => (key ? c.dataset.key === key
          : want.split(".").filter(Boolean).every((n) => c.names.has(n)) && !c.names.has(skip)));
      },
      querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; },
      names: new Set(),
    };
    node.classList = {
      add: (...n) => n.forEach((x) => node.names.add(x)),
      remove: (...n) => n.forEach((x) => node.names.delete(x)),
      toggle: (n, on = !node.names.has(n)) => { node.names[on ? "add" : "delete"](n); return on; },
    };
    return node;
  };
  const document = {
    getElementById(id) {
      if (!byId.has(id)) byId.set(id, element());
      return byId.get(id);
    },
    createElementNS: element,
  };
  document.getElementById("chain-data").textContent = JSON.stringify(data);
  vm.runInNewContext(SCRIPT, {
    document,
    window: { innerWidth: 400 },
    gettext: (msgid) => msgid,
    interpolate: (fmt, obj) => fmt.replace(/%\((\w+)\)s/g, (_m, k) => obj[k]),
  });
  return {
    chart: document.getElementById("chain-chart"),
    press(good) {
      document.getElementById("chain-chart").querySelector(`[data-key="g:${good}"]`).listeners.click();
      return document.getElementById("chain-panel").innerHTML;
    },
  };
}

const row = (html, label) => html.split(`<div>${label}</div>`)[1].split("</ul>")[0];

test("鉄くずを押すと、使う施設に、材料にする電炉と、混ぜて使う製鉄所が出る", () => {
  const users = row(fakePage(DATA).press("iron_scrap"), "材料に使う施設");
  assert.match(users, /<li><b>電炉<\/b>: 27\.5トン → 鋼鉄<\/li>/);
  assert.match(users, /<li><b>製鉄所<\/b>: 安いときは、作る量の 20% までを混ぜて作る → 鋼鉄<\/li>/);
});

test("鋼鉄を押すと、製鉄所が鉄くずを混ぜることも作る施設に出る", () => {
  const makers = row(fakePage(DATA).press("steel"), "作る施設");
  assert.match(makers, /<li><b>製鉄所<\/b>: <span class="g">鉄くず<\/span>（安いときは、作る量の 20% までを混ぜて作る）<\/li>/);
});

test("混ぜるだけの物からも、作る物へ点線を引く。混ぜない世界では引かず、説明にも出さない", () => {
  const edges = (facs) => fakePage({ ...DATA, facs }).chart.querySelectorAll(".edge:not(.sinkE)")
    .filter((p) => p.dataset.i === "iron_scrap").map((p) => p.names.has("opt"));
  const [mill, furnace] = DATA.facs;
  assert.deepEqual(edges([mill]), [true]);
  assert.deepEqual(edges([mill, furnace]), [false], "電炉には必ず要るので実線");
  assert.deepEqual(edges([{ ...mill, mix: null }]), []);
  const users = row(fakePage({ ...DATA, facs: [{ ...mill, mix: null }, furnace] }).press("iron_scrap"), "材料に使う施設");
  assert.doesNotMatch(users, /製鉄所/);
});

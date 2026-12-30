// node --test tests/js/help-chain.test.mjs
// 手引き「産業のつながり」（UI-61）: 図の品目を押したときの説明に、原料に混ぜられる物（製鉄所の鉄くず）も出す。
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { catalogStubs } from "./island-catalog.mjs";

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
function fakePage(data, catalog = {}) {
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
    ...catalogStubs(catalog),
  });
  return {
    chart: document.getElementById("chain-chart"),
    table: document.getElementById("chain-table").innerHTML,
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

test("英語の図・表・品目の説明は訳と月数の形を使い、産業の順を保つ", () => {
  const farm = {
    ...plant("farm", "Farm", { ...recipe("default", [], [["grain", 12]]), grow: 1 }),
    ind: "Agriculture", terrain: ["Plains", "Hills"], turns: 1,
  };
  const page = fakePage({
    goods: {
      grain: { ...good("Grain", 1), u: "tons" }, coal: { ...good("Coal", 1), u: "tons" },
      retail: { ...good("Retail", 3), u: "units" },
    },
    facs: [
      { ...farm, ind: null, cat: "commerce", id: "market", n: "Market", r: [recipe("default", [], [["retail", 5]])] },
      { ...farm, ind: "Mining", id: "mine", n: "Mine", turns: 2, r: [recipe("default", [], [["coal", 1]])] },
      farm,
    ],
    cols: [["grain", "coal"], [], [], ["retail"], []],
    sinks: [{ id: "house", n: "Households", g: ["grain"] }, { id: "town", n: "Towns", g: ["grain"] }],
  }, {
    "原料": "Raw materials", "一次加工": "Primary processing", "加工": "Processing",
    "組み立て": "Assembly", "完成品": "Finished goods", "使い道": "Use",
    "品目どうしのつながりの図": "Diagram of links between goods",
    "産業の分類|農業": "Agriculture", "産業の分類|鉱業": "Mining", "商業": "Commerce",
    "人手 %(total)s": "Workers: %(total)s", "場所: %(place)s": "Place: %(place)s",
    "収穫まで %(count)s か月": ["Harvest in %(count)s month", "Harvest in %(count)s months"],
    "建てる: %(count)s か月": ["Build: %(count)s month", "Build: %(count)s months"],
    "材料なし": "No inputs", "・": ", ", "、": ", ", "%(amount)s%(unit)s": "%(amount)s %(unit)s",
    " トン": " tons", "%(count)sトン": ["%(count)s ton", "%(count)s tons"],
    "単位 %(unit)s": "Unit: %(unit)s", "作る施設": "Producers", "材料に使う施設": "Users",
    "工場の材料には使わない": "No factory uses this good", "最後に使う所": "Final uses",
    "さかのぼると要る原料": "Raw materials needed", "これを使って作る物": "Goods made from this",
    "なし（これ自体が原料、または材料なしで作る）": "No raw materials needed", "なし": "None",
    "今の図に出している線（兵器・電力・自動化の切り替え）でたどっています。": "Only visible links are traced.",
  });
  const svg = page.chart.children[0];
  const heads = svg.querySelectorAll(".colhead").map((n) => n.textContent);
  const panel = page.press("grain");
  assert.equal(heads[0], "Raw materials");
  assert.deepEqual([...page.table.matchAll(/<h3>(.*?)<\/h3>/g)].map((m) => m[1]), ["Agriculture", "Mining", "Commerce"]);
  assert.match(page.table, /Plains, Hills/);
  assert.match(page.table, /Build: 1 month<\/span>/);
  assert.match(page.table, /Build: 2 months<\/span>/);
  assert.match(page.table, /Harvest in 1 month<\/span>/);
  assert.match(page.table, /1<\/span> ton<\/button>/);
  assert.match(panel, /Households, Towns/);
  assert.match(panel, /12<\/span> tons/);
  for (const text of [svg.attributes["aria-label"], ...heads, page.table, panel]) {
    assert.doesNotMatch(text, /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}、。・（）「」／：]/u);
  }
});

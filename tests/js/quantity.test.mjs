// node --test tests/js/quantity.test.mjs
// 量と数の書き方（W-343・UI-116）と、推移のグラフを折りたたむボタン（W-344・UI-117）。
// formatQuantity はサーバーの hakoniwa_core.units.quantity_text と同じ決まり（tests/core/test_quantity_text.py）。
import test from "node:test";
import assert from "node:assert/strict";
import { formatQuantity } from "../../server/static/js/quantity.js";
import { foldTargets, setup } from "../../server/static/js/chart-fold.js";

test("10 以上は整数に四捨五入して三桁区切り", () => {
  assert.equal(formatQuantity(17806.9), "17,807");
  assert.equal(formatQuantity(266.625), "267");
  assert.equal(formatQuantity(12.5), "13");
  assert.equal(formatQuantity(9.95), "10");
  assert.equal(formatQuantity(-1234.5), "-1,235");
  assert.equal(formatQuantity(486183), "486,183");
});

test("10 未満は小数第 1 位まで、0 になってしまう小さな量だけ有効数字 2 桁", () => {
  assert.equal(formatQuantity(0.73), "0.7");
  assert.equal(formatQuantity(2.25), "2.3");
  assert.equal(formatQuantity(3), "3");
  assert.equal(formatQuantity(0.055), "0.1");
  assert.equal(formatQuantity(0.049), "0.049");
  assert.equal(formatQuantity(0), "0");
});

test("数でない物は - にする", () => {
  for (const v of [null, undefined, "", NaN, Infinity, "abc"]) assert.equal(formatQuantity(v), "-");
});

/** テンプレートの形（.section-head の中に見出し・期間の切り替え・ボタン、同じ箱に .charts と表）をまねる。 */
function element(classes = [], id = "") {
  const node = {
    classList: { contains: (c) => classes.includes(c) },
    id,
    hidden: false,
    children: [],
    parentElement: null,
    dataset: {},
    attributes: {},
    listeners: {},
    textContent: "",
    setAttribute(k, v) { this.attributes[k] = String(v); },
    getAttribute(k) { return this.attributes[k] ?? null; },
    addEventListener(type, fn) { this.listeners[type] = fn; },
    append(...kids) {
      for (const kid of kids) { kid.parentElement = this; this.children.push(kid); }
    },
    closest(selector) {
      const wanted = selector.replace(/^\./, "");
      for (let p = this; p; p = p.parentElement) if (p.classList.contains(wanted)) return p;
      return null;
    },
    querySelector(selector) {
      const wanted = selector.replace(/^\./, "");
      for (const kid of this.children) if (kid.classList.contains(wanted)) return kid;
      return null;
    },
  };
  return node;
}

function page(key = "island_economy") {
  const box = element(["section"]);
  const head = element(["section-head"]);
  const range = element(["chart-range"]);
  const button = element(["chart-fold"]);
  button.hidden = true;
  button.dataset.foldKey = key;
  button.dataset.foldLabel = "グラフをたたむ";
  button.dataset.openLabel = "グラフを開く";
  button.setAttribute("aria-expanded", "true");
  head.append(element(["h2"]), range, button);
  const charts = element(["charts"], "charts");
  const table = element(["table"]);
  box.append(head, charts, table);
  return { root: { querySelectorAll: () => [button] }, button, range, charts, table };
}

function storage() {
  const items = new Map();
  globalThis.window = {
    localStorage: {
      getItem: (k) => (items.has(k) ? items.get(k) : null),
      setItem: (k, v) => items.set(k, String(v)),
      removeItem: (k) => items.delete(k),
    },
  };
  return items;
}

test("グラフの折りたたみは同じ箱の .charts と期間の切り替えだけを隠し、端末に覚える", () => {
  const items = storage();
  const { root, button, range, charts, table } = page();
  assert.deepEqual(foldTargets(button).charts, [charts]);
  setup(root);
  assert.equal(button.hidden, false, "JavaScript が動けばボタンを出す");
  assert.equal(button.getAttribute("aria-controls"), "charts");
  assert.equal(charts.hidden, false, "既定は開いたまま");

  button.listeners.click();
  assert.equal(charts.hidden, true);
  assert.equal(range.hidden, true);
  assert.equal(table.hidden, false, "表は隠さない");
  assert.equal(button.getAttribute("aria-expanded"), "false");
  assert.equal(button.textContent, "グラフを開く");
  assert.equal(items.get("chart-fold:island_economy:0"), "1");

  const again = page();
  setup(again.root);
  assert.equal(again.charts.hidden, true, "次に開いたときもたたんだまま");
  again.button.listeners.click();
  assert.equal(again.charts.hidden, false);
  assert.equal(items.has("chart-fold:island_economy:0"), false);
});

test("グラフの無い箱ではボタンを出さない", () => {
  storage();
  const { root, button, box } = (() => {
    const p = page("island_trade");
    p.charts.parentElement.children.splice(1, 1);
    return { ...p, box: p.charts.parentElement };
  })();
  assert.ok(box);
  setup(root);
  assert.equal(button.hidden, true);
});

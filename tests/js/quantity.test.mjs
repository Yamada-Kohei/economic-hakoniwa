// node --test tests/js/quantity.test.mjs
// 量と数の書き方（W-343・UI-116）と、推移のグラフを折りたたむボタン（W-344・UI-117）。
// formatQuantity はサーバーの hakoniwa_core.units.quantity_text と同じ決まり（tests/core/test_quantity_text.py）。
import test from "node:test";
import assert from "node:assert/strict";
import { formatQuantity } from "../../server/static/js/quantity.js";
import { foldKey, foldTargets, setup } from "../../server/static/js/chart-fold.js";

test("10 以上は整数に四捨五入して三桁区切り", () => {
  assert.equal(formatQuantity(17806.9), "17,807");
  assert.equal(formatQuantity(266.625), "267");
  assert.equal(formatQuantity(12.5), "13");
  assert.equal(formatQuantity(9.95), "10");
  assert.equal(formatQuantity(-1234.5), "-1,235");
  assert.equal(formatQuantity(486183), "486,183");
});

test("10 未満は小数第 1 位まで、1 に満たない量は有効数字 2 桁", () => {
  assert.equal(formatQuantity(0.73), "0.73");
  assert.equal(formatQuantity(0.7), "0.7");
  assert.equal(formatQuantity(0.996), "1");
  assert.equal(formatQuantity(1.04), "1");
  assert.equal(formatQuantity(2.25), "2.3");
  assert.equal(formatQuantity(3), "3");
  assert.equal(formatQuantity(0.05), "0.05", "倍の 0.1 と書かない");
  assert.equal(formatQuantity(0.125), "0.13");
  assert.equal(formatQuantity(-0.25), "-0.25");
  assert.equal(formatQuantity(0.049), "0.049");
  assert.equal(formatQuantity(0), "0");
});

test("数でない物は - にする", () => {
  for (const v of [null, undefined, "", NaN, Infinity, "abc"]) assert.equal(formatQuantity(v), "-");
  // 真偽値と空白だけの文字も（Number(true) は 1、Number(" ") は 0 になる。ネオンの見直し #9524）
  for (const v of [true, false, " ", "\t"]) assert.equal(formatQuantity(v), "-");
  assert.equal(formatQuantity("12.5"), "13", "数の文字は数として書く");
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

function page(key = "island_economy", boxId = "", chartsId = "charts") {
  const box = element(["section"], boxId);
  const head = element(["section-head"]);
  const range = element(["chart-range"]);
  const button = element(["chart-fold"]);
  button.hidden = true;
  button.dataset.foldKey = key;
  button.dataset.foldLabel = "グラフをたたむ";
  button.dataset.openLabel = "グラフを開く";
  button.setAttribute("aria-expanded", "true");
  head.append(element(["h2"]), range, button);
  const charts = element(["charts"], chartsId);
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
  assert.equal(items.get("chart-fold:island_economy:charts"), "1", "グラフの id で覚える");

  const again = page();
  setup(again.root);
  assert.equal(again.charts.hidden, true, "次に開いたときもたたんだまま");
  again.button.listeners.click();
  assert.equal(again.charts.hidden, false);
  assert.equal(items.has("chart-fold:island_economy:charts"), false);
});

test("持ち主にだけ出る箱があっても、ほかの国の画面と同じ箱を覚える（id で覚える）", () => {
  // 施設の一覧: 持ち主には帳簿（#book-detail）と国全体の統計の 2 つ、ほかの国の人には統計の 1 つだけ。
  // 何番目かで覚えると、持ち主の 1 つ目とほかの国の 1 つ目が違う箱になる（ネオンの見直し #9524）
  const items = storage();
  const book = page("island_facilities", "book-detail", "book-charts");
  const stats = page("island_facilities");
  setup({ querySelectorAll: () => [book.button, stats.button] });
  stats.button.listeners.click();
  assert.equal(items.get("chart-fold:island_facilities:charts"), "1");
  const other = page("island_facilities");
  setup(other.root);
  assert.equal(other.charts.hidden, true, "ほかの国の画面でも統計のグラフはたたんだまま");
  const otherBook = page("island_facilities", "book-detail", "book-charts");
  setup(otherBook.root);
  assert.equal(otherBook.charts.hidden, false, "帳簿はたたんでいない");
});

test("id が無い箱は、画面の中で何番目のボタンかで覚える", () => {
  const items = storage();
  const first = page("island_trade", "", "");
  const second = page("island_trade", "", "");
  setup({ querySelectorAll: () => [first.button, second.button] });
  second.button.listeners.click();
  assert.equal(items.get("chart-fold:island_trade:1"), "1");
});

test("箱の id で覚えた箱は、ほかの箱のたたみに響かない（.charts に id が無いとき）", () => {
  // 3 つの分かれ道（.charts の id・箱の id・何番目か）のうち、箱の id の道（ネオンの見直し #9638）
  const items = storage();
  const book = page("island_facilities", "book-detail", "");
  const stats = page("island_facilities");
  setup({ querySelectorAll: () => [book.button, stats.button] });
  book.button.listeners.click();
  assert.equal(items.get("chart-fold:island_facilities:book-detail"), "1");
  assert.equal(items.size, 1);
  assert.equal(book.charts.hidden, true);
  assert.equal(stats.charts.hidden, false, "統計のグラフはたたまない");
});

test(".charts の id を箱の id より先に見る", () => {
  storage();
  const { button } = page("island_facilities", "book-detail", "book-charts");
  assert.equal(foldKey(button, "island_facilities", 0), "island_facilities:book-charts");
});

test("1 つの箱に見出しと .charts の組を 2 つ並べても、組ごとにたたんで覚える", () => {
  const items = storage();
  const first = page("island_economy", "detail", "first-charts");
  // 同じ箱（#detail）に 2 つ目の組（見出しとボタン、.charts）を足す
  const box = first.charts.parentElement;
  const head = element(["section-head"]);
  const button = element(["chart-fold"]);
  button.hidden = true;
  button.dataset.foldKey = "island_economy";
  button.dataset.foldLabel = "グラフをたたむ";
  button.dataset.openLabel = "グラフを開く";
  button.setAttribute("aria-expanded", "true");
  head.append(element(["h2"]), button);
  const charts = element(["charts"], "second-charts");
  box.append(head, charts);
  assert.deepEqual(foldTargets(first.button).charts, [first.charts]);
  assert.deepEqual(foldTargets(button).charts, [charts]);
  setup({ querySelectorAll: () => [first.button, button] });
  button.listeners.click();
  assert.equal(items.get("chart-fold:island_economy:second-charts"), "1");
  assert.equal(charts.hidden, true);
  assert.equal(first.charts.hidden, false, "1 つ目の組はたたまない");
});

test("id の無い箱の番号は、前に id の付いた箱があってもずれない", () => {
  // 条件で出る id の付いた箱の後ろに id の無い箱があっても、id の無いボタンだけで数える（#9638）
  const items = storage();
  const owner = page("island_trade", "owner-only", "");
  const plain = page("island_trade", "", "");
  setup({ querySelectorAll: () => [owner.button, plain.button] });
  plain.button.listeners.click();
  assert.equal(items.get("chart-fold:island_trade:0"), "1");
  const other = page("island_trade", "", "");
  setup(other.root);
  assert.equal(other.charts.hidden, true, "id の付いた箱が出ない画面でも同じ箱を覚える");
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

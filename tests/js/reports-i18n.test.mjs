// 統計の API は系列名と単位を画面の言語で返す。英語の表示と、図の見出しとの重複の省略を確かめる。
import test from "node:test";
import assert from "node:assert/strict";
import { catalogStubs } from "./island-catalog.mjs";
import { LineChart } from "../../server/static/js/chart/line.js";

const japanese = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}、。・（）／]/u;
Object.assign(globalThis, catalogStubs({
  "の人数": ": number of people",
  "歳入の系列|・": " · ",
  "歳出と品目の系列|・": " / ",
  "人": " people",
  "%(count)s人": ["%(count)s person", "%(count)s people"],
  " トン": " tons", "%(count)s トン": ["%(count)s ton", "%(count)s tons"],
  " 隻": " ships",
  "%(count)s 隻": ["%(count)s ship", "%(count)s ships"],
  "%(ratio)s 倍": "%(ratio)sx",
  "ターン %(turn)s": "Turn %(turn)s",
  "%(name)sの推移": "Trend of %(name)s",
  "%(name)sの値段": "Price of %(name)s",
  "値段（1%(unit)s）": "Price (per unit; counted in %(unit)s)",
  "%(name)sの量": "Quantity of %(name)s",
  "売買量": "Trade volume",
  "買い注文": "Buy Orders",
  "売り注文": "Sell Orders",
  "%(date)s: 値段 %(price)s（%(kind)s。最後の約定 %(last)s）・売買量 %(volume)s（買い注文 %(demand)s・売り注文 %(supply)s）":
    "%(date)s: Price %(price)s (%(kind)s, last trade on %(last)s), trade volume %(volume)s (buy orders %(demand)s, sell orders %(supply)s)",
  "（%(owner)s） ・ %(status)s": " (%(owner)s), %(status)s",
  "買い手": "Buyer", "売り手": "Seller", "量": "Quantity", "代金": "Amount Paid",
  "1%(unit)sあたり": "Per unit (%(unit)s)", "中身": "Contents", "記録はありません。": "There are no records.",
}));
globalThis.document = { documentElement: { lang: "en" }, getElementById: () => null };
const { ChartGroup, formatValue } = await import("../../server/static/js/reports/common.js");

test("目盛りの大きな数、人数、船の数と倍率を英語で出す", () => {
  assert.equal(formatValue(10000, "money", "$"), "$10K");
  assert.equal(formatValue(1, " people", "", true), "1 person");
  assert.equal(formatValue(2, " people", "", true), "2 people");
  assert.equal(formatValue(1, " tons", "", true), "1 ton");
  assert.equal(formatValue(2, " tons", "", true), "2 tons");
  assert.equal(formatValue(1, " ships"), "1 ship");
  assert.equal(formatValue(2, " ships"), "2 ships");
  assert.equal(formatValue(1.25, "ratio"), "1.25x");
});

test("円グラフの英語の系列名は共通の部分だけを取り除く", () => {
  const group = new ChartGroup([], {});
  group.pieOf = () => {};
  function labels(prefix, first, second, suffix = "") {
    const a = prefix + "a" + suffix, b = prefix + "b" + suffix;
    const item = {
      figure: { dataset: { pie: prefix + "*" } },
      slider: { parentElement: {} }, date: {}, chart: { setData() {} },
    };
    group.drawPie(item, {
      turns: [1], labels: { [a]: first, [b]: second }, units: {}, series: { [a]: [2], [b]: [3] },
    });
    return item.pie.series.map((s) => s.label);
  }
  assert.deepEqual(labels("fiscal.in.", "Income · Tax", "Income · Fees"), ["Tax", "Fees"]);
  assert.deepEqual(labels("export.", "Export / Fruit / Nuts", "Export / Wood"), ["Fruit / Nuts", "Wood"]);
  assert.deepEqual(labels("spent.", "A / Loans", "B / Fees"), ["A / Loans", "B / Fees"]);
  assert.deepEqual(labels("layer.", "Workers: number of people", "Engineers: number of people", ".persons"), ["Workers", "Engineers"]);
});

test("資源の推移は見出し・凡例・直近の約定・表を訳し、値を一度だけエスケープする", async (t) => {
  const slots = {};
  const charts = [];
  const detail = {
    dataset: { url: "/market/wood", good: "wood", currency: "$", mine: "1", islandUrl: "/island/" },
    addEventListener() {},
    querySelector(selector) {
      if (selector.startsWith("[data-chart=")) return { querySelector() {}, append() {} };
      return slots[selector] ??= {};
    },
  };
  Object.assign(document, {
    getElementById: (id) => id === "market-detail" ? detail : null,
    createElement: () => ({ append() {}, setAttribute(key, value) { this[key] = value; }, addEventListener() {} }),
    querySelector: () => null,
  });
  globalThis.ResizeObserver = class { observe() {} };
  t.mock.method(LineChart.prototype, "setData", function (_turns, series) {
    charts.push([this.canvas["aria-label"], ...series.map((s) => s.label)]);
  });
  t.mock.method(globalThis, "fetch", async () => ({
    ok: true,
    json: async () => ({
      name: "Wood", unit: "t", turns: [5],
      latest: { turn: 5, price: 9, price_kind: "old", price_kind_name: "A&B", observed_turn: 2, volume: 0, demand: 5, supply: 0 },
      trades: [{ buyer_name: "<A>", seller_name: "B", quantity: 1, amount: 9, price: 9 }],
      short: [{ x: 1, y: 2, name: "Mill", owner_name: "A&B", status_text: "Stopped", hint: "<check>" }],
    }),
  }));
  await import("../../server/static/js/reports/good.js");
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(slots["[data-slot=title]"].textContent, "Trend of Wood");
  assert.deepEqual(charts, [
    ["Price of Wood", "Price (per unit; counted in t)"],
    ["Quantity of Wood", "Trade volume", "Buy Orders", "Sell Orders"],
  ]);
  assert.match(slots["[data-slot=latest]"].innerHTML, /Price \$9 \(A&amp;B, last trade on Turn 2\)/);
  assert.match(slots["[data-slot=trades]"].innerHTML, /<th>Per unit \(t\)<\/th>[\s\S]*<td>&lt;A&gt;<\/td>/);
  assert.match(slots["[data-slot=short]"].innerHTML, /Mill<\/a> \(A&amp;B\), Stopped.*&lt;check&gt;/);
  assert.doesNotMatch(JSON.stringify([charts, slots]), japanese);
});

// node --test tests/js/currency-charts.test.mjs
// 為替の画面の「推移」で、グラフに出す通貨を選ぶ欄（UI-130）。
import test from "node:test";
import assert from "node:assert/strict";
import { COLORS, seriesColors } from "../../server/static/js/chart/line.js";
import { ChartGroup } from "../../server/static/js/reports/common.js";
import { applyCurrencies, currencyLabels, limitCurrencies, mountCurrencyCharts, pickedCurrencies } from "../../server/static/js/reports/currency-charts.js";

/** テンプレート（server/templates/web/fx.html）の #charts をまねる: 通貨を選ぶ欄・線を並べるグラフ・売買量のグラフ。 */
function page(currencies, limit = 10) {
  const boxes = currencies.map(([id, name, checked]) => ({ value: id, checked, disabled: false, dataset: { name } }));
  const listeners = [];
  const choice = {
    dataset: { limit: String(limit) },
    querySelectorAll: () => boxes,
    addEventListener: (type, fn) => listeners.push([type, fn]),
  };
  const lines = ["fx.", "fx.dealt."].map((head) => ({ dataset: { currencies: head, names: "" }, hidden: false }));
  const volumes = currencies.map(([id]) => ({ dataset: { volume: id, names: `fx.volume.${id}` }, hidden: true }));
  const whole = { dataset: { names: "trade.exports,trade.imports" }, hidden: false };
  const root = {
    dataset: { url: "/api/islands/1/economy", turn: "358", currency: "Lm" },
    closest: () => null,
    querySelector: (q) => (q === "#chart-currencies" ? choice : null),
    querySelectorAll: (q) => ({
      "figure[data-currencies]": lines,
      "figure[data-volume]": volumes,
      "figure[data-names], figure[data-pie]": [...lines, whole, ...volumes],
    })[q],
  };
  const change = () => listeners.filter(([type]) => type === "change").forEach(([, fn]) => fn());
  return { root, choice, boxes, lines, volumes, change };
}

const THREE = [["10", "両", true], ["8", "大和圓", true], ["32", "デッカイ", false]];

test("選んだ通貨の線と、売買量のグラフだけを出す", () => {
  const { root, choice, boxes, lines, volumes } = page(THREE);
  assert.deepEqual(pickedCurrencies(choice), ["10", "8"]);
  applyCurrencies(root, pickedCurrencies(choice));
  assert.deepEqual(lines.map((f) => f.dataset.names), ["fx.10,fx.8", "fx.dealt.10,fx.dealt.8"]);
  assert.deepEqual(volumes.map((f) => f.hidden), [false, false, true]);
  // 1 つも選ばないときは、通貨ごとのグラフを全部隠す
  for (const box of boxes) box.checked = false;
  applyCurrencies(root, pickedCurrencies(choice));
  assert.deepEqual(lines.map((f) => [f.dataset.names, f.hidden]), [["", true], ["", true]]);
  assert.ok(volumes.every((f) => f.hidden));
});

test("上限まで選んだら、ほかの通貨は選べない（外せばまた選べる）", () => {
  const { choice, boxes } = page(THREE, 2);
  limitCurrencies(choice);
  assert.deepEqual(boxes.map((b) => b.disabled), [false, false, true]);
  boxes[0].checked = false;
  limitCurrencies(choice);
  assert.deepEqual(boxes.map((b) => b.disabled), [false, false, false]);
});

test("線の名前は通貨の名前だけ", () => {
  const { root, choice } = page(THREE);
  const labels = currencyLabels(root, choice);
  assert.equal(labels["fx.10"], "両");
  assert.equal(labels["fx.dealt.32"], "デッカイ");
});

/** 頼んだ URL を控え、答えを後から 1 つずつ返せる fetch。 */
function fakeServer() {
  const asked = [];
  globalThis.fetch = (url) => new Promise((resolve) => {
    const names = decodeURIComponent(url.match(/names=([^&]*)/)[1]).split(",");
    const series = Object.fromEntries(names.map((n) => [n, [1, 2]]));
    const units = Object.fromEntries(names.map((n) => [n, "fx"]));
    const labels = Object.fromEntries(names.map((n) => [n, `長い名前 ${n}`]));
    asked.push({ names, answer: () => resolve({ ok: true, json: async () => ({ turns: [357, 358], series, units, labels }) }) });
  });
  return asked;
}
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

test("選んでいない通貨の系列は頼まず、選び直すと読み直す", async () => {
  globalThis.document = { addEventListener() {} };
  const asked = fakeServer();
  const drawn = [];
  const chartOf = ChartGroup.prototype.chartOf;
  ChartGroup.prototype.chartOf = (item) => ({ setData: (turns, series) => drawn.push([item.figure, series.map((s) => s.label)]) });
  try {
    const { root, boxes, lines, volumes, change } = page(THREE);
    mountCurrencyCharts(root);
    const whole = ["trade.exports", "trade.imports"];
    assert.deepEqual(asked[0].names, ["fx.10", "fx.8", "fx.dealt.10", "fx.dealt.8", ...whole, "fx.volume.10", "fx.volume.8"]);
    boxes[1].checked = false;
    boxes[2].checked = true;
    change();
    assert.deepEqual(asked[1].names, ["fx.10", "fx.32", "fx.dealt.10", "fx.dealt.32", ...whole, "fx.volume.10", "fx.volume.32"]);
    // 後から頼んだ分が先に届き、前の分が遅れて届いても、後の分のまま
    asked[1].answer();
    await settle();
    const count = drawn.length;
    assert.deepEqual(drawn.find(([figure]) => figure === lines[0])[1], ["両", "デッカイ"]);
    assert.ok(!drawn.some(([figure]) => figure === volumes[1]), "外した通貨のグラフは描かない");
    asked[0].answer();
    await settle();
    assert.equal(drawn.length, count);
  } finally {
    ChartGroup.prototype.chartOf = chartOf;
  }
});

test("線を足したり外したりしても、残った線の色は変わらない", () => {
  const first = seriesColors([{ key: "a" }, { key: "b" }, { key: "c" }]);
  assert.deepEqual([...first.values()], COLORS.slice(0, 3));
  const next = seriesColors([{ key: "b" }, { key: "d" }, { key: "c" }], first);
  assert.equal(next.get("b"), COLORS[1]);
  assert.equal(next.get("c"), COLORS[2]);
  assert.equal(next.get("d"), COLORS[0], "空いた色を使う");
  // 色の数を超えた線は、前と同じく並べた順にくり返す。色を決めてある線はその色のまま
  const many = seriesColors([...Array(12).keys()].map((n) => ({ key: `k${n}` })));
  assert.deepEqual([...many.values()], [...COLORS, COLORS[0], COLORS[1]]);
  assert.equal(seriesColors([{ key: "a", color: "#000000" }]).get("a"), "#000000");
});

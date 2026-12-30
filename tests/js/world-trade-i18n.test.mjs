// 世界マップの凡例・航路・吹き出しを、英語のカタログとサーバーの英語の暦で描く。
import test from "node:test";
import assert from "node:assert/strict";
import { drawTrade } from "../../server/static/js/world/trade.js";
import { drawFleets } from "../../server/static/js/world/fleets.js";
import { catalogStubs } from "./island-catalog.mjs";

const japanese = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}、。・（）／：]/u;
Object.assign(globalThis, catalogStubs({
  "・": ", ",
  "他国の航路を消す": "Hide routes",
  "他国の航路を出す": "Show routes",
  "貿易圏: %(blocs)s": "Trade blocs: %(blocs)s",
  "港あり": "Has a port",
  "決済通貨 %(currency)s・代表 %(leader)s・誰でも入れる": "Open to all, %(leader)s, %(currency)s",
  "決済通貨 %(currency)s・代表 %(leader)s・承認制": "Approval required, %(leader)s, %(currency)s",
  "貿易圏はまだありません。": "No trade blocs yet.",
  "%(name)s %(amount)s %(unit)s: %(date)sに着く": "%(amount)s %(unit)s of %(name)s, arrival: %(date)s",
  "%(from)s → %(to)s: 船 %(ships)s 隻分（%(load)s トン）": [
    "%(from)s to %(to)s: %(ships)s shipload (%(load)s t)",
    "%(from)s to %(to)s: %(ships)s shiploads (%(load)s t)",
  ],
  "%(from)s → %(to)s: 荷 %(count)s 件": [
    "%(from)s to %(to)s: %(count)s shipment",
    "%(from)s to %(to)s: %(count)s shipments",
  ],
  "運ぶ途中の荷はありません。": "There is no cargo in transit.",
  "%(name)s（他国）": "%(name)s (foreign fleet)",
}));

function element() {
  return {
    style: { getPropertyValue: () => "2" }, children: [],
    setAttribute(key, value) { this[key] = value; },
    getAttribute(key) { return this[key]; },
    addEventListener(event, callback) { this[event] = callback; },
    append(child) { this.children.push(child); },
  };
}

function render(data) {
  const toggle = element();
  const calendar = { turns_per_year: 12, first_year: 1, date: "{month}/{year}", with_turn: "Turn {turn}" };
  globalThis.document = {
    createElementNS: element, createElement: element,
    getElementById: (id) => id === "hakoniwa-calendar" ? { textContent: JSON.stringify(calendar) } : toggle,
  };
  const grid = element();
  const cell = { title: "Plot" };
  grid.querySelector = () => ({ closest: () => cell });
  const blocs = element();
  const routes = element();
  const section = { querySelector: (key) => key === '[data-slot="blocs"]' ? blocs : routes };
  drawTrade(grid, data, section);
  return { grid, title: cell.title, toggle, blocs: blocs.innerHTML, routes: routes.innerHTML };
}

test("世界の貿易は加盟条件、船と荷の単複、品目の着く日、航路の表示切替を訳す", () => {
  const bloc = { members: [{ name: "A&B" }, { name: "<B>" }], rep_name: "A&B", currency_name: "<coin>" };
  const route = { from: 1, to: 2, from_name: "A&B", to_name: "<B>" };
  const cargo = [{ name: "<Steel>", amount: 3, unit: "t", arrive: 8 }];
  const { title, toggle, blocs, routes } = render({
    blocs: [{ ...bloc, id: 1, name: "North", open: true }, { ...bloc, id: 2, name: "South", open: false }],
    islands: [{ id: 1, port: true, blocs: [1, 2], wx: 0, wy: 0 }, { id: 2, blocs: [], wx: 1, wy: 0 }],
    routes: [
      { ...route, ships: 1, load: 40, mine: true, cargo },
      { ...route, ships: 1.5, load: 60 },
      { ...route, ships: 0, shipments: 1 },
      { ...route, ships: 0, shipments: 2 },
    ],
  });
  assert.equal(title, "Plot\nTrade blocs: North, South\nHas a port");
  assert.equal(toggle.textContent, "Show routes");
  toggle.click();
  assert.equal(toggle.textContent, "Hide routes");
  assert.ok(blocs.includes("Open to all, A&amp;B, &lt;coin&gt;"));
  assert.ok(blocs.includes("Approval required, A&amp;B, &lt;coin&gt;"));
  assert.ok(blocs.includes("A&amp;B, &lt;B&gt;"));
  for (const label of ["1 shipload (40 t)", "1.5 shiploads (60 t)", "1 shipment</li>", "2 shipments</li>"]) {
    assert.ok(routes.includes(`A&amp;B to &lt;B&gt;: ${label}`));
  }
  assert.ok(routes.includes("3 t of &lt;Steel&gt;, arrival: Turn 8"));
  assert.doesNotMatch(title + blocs + routes, japanese);
});

test("貿易圏・航路がないときの案内と、他国の艦隊だけに付く印を訳す", () => {
  const { grid, toggle, blocs, routes } = render({ blocs: [], islands: [], routes: [] });
  assert.equal(toggle.hidden, true);
  assert.ok(blocs.includes("No trade blocs yet."));
  assert.ok(routes.includes("There is no cargo in transit."));
  const fleet = { x: 0, y: 0, name: "Fleet", army: "navy" };
  drawFleets(grid, { mine: [fleet], seen: [fleet] }, new Map([["fleet/navy", { img: { src: "ship" } }]]));
  const titles = grid.children.at(-1).children.map((mark) => mark.children[0].title);
  assert.deepEqual(titles, ["Fleet", "Fleet (foreign fleet)"]);
  assert.doesNotMatch(blocs + routes + titles.join(""), japanese);
});

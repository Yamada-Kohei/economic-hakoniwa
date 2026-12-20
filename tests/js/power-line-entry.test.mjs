// node --test tests/js/power-line-entry.test.mjs
// 送電線を引く入口は、地図の「インフラの工事」の 1 つだけ（W-345・UI-118）。前は地図に「送電線の敷設」
// のボタンもあり、インフラの工事の種類の「送電線」と同じ物なのに入口が 2 つあって紛らわしかった。
import test from "node:test";
import assert from "node:assert/strict";
import { TilePanel } from "../../server/static/js/island/panel.js";

// ブラウザでは Django の JavaScript の訳の表が gettext を置く（種類の区切り「・」も訳す。#9524）
globalThis.gettext = (s) => s;

function panel() {
  const p = Object.create(TilePanel.prototype);
  p.defs = {
    infrastructure: {
      road: { name: "道路" },
      rail: { name: "鉄道" },
      water: { name: "上下水道" },
      power: { name: "送電線" },
    },
  };
  return p;
}

test("地図でマスを選んで出す命令に「送電線の敷設」は出さず、インフラの工事に種類を添える", () => {
  const html = panel().markButtonsHtml();
  assert.ok(!html.includes("送電線の敷設"), html);
  assert.ok(!html.includes('data-mark="power_line"'), html);
  assert.ok(html.includes('data-mark="infrastructure">インフラの工事（道路・鉄道・上下水道・送電線）</button>'), html);
});

test("インフラの種類が読めないときは、命令の名前だけを出す", () => {
  const p = panel();
  p.defs = {};
  assert.equal(p.markLabel("infrastructure"), "インフラの工事");
  assert.equal(p.markLabel("no_dev_on"), "開発禁止区域の指定");
});

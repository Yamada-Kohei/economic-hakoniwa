// node --test tests/js/panel-i18n.test.mjs
// 英語のカタログを渡し、語順・単複・場合分けと、名前のエスケープを確かめる。
import test from "node:test";
import assert from "node:assert/strict";
import { TilePanel } from "../../server/static/js/island/panel.js";
import { catalogStubs } from "./island-catalog.mjs";

const japanese = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}、。・（）／]/u;

Object.assign(globalThis, catalogStubs({
  "種類": "Type",
  "段階": "Grade",
  "機械": "Machinery",
  "%(pct)s%（使う分だけそろえています）": "%(pct)s% (only enough machinery for current use)",
  "%(pct)s%（傷んだ分は手作業に戻ります）": "%(pct)s% (manual labor replaces worn machinery)",
  "所有": "Ownership",
  "%(owner)s・%(accounting)s": "%(owner)s, %(accounting)s",
  "従業者": "Employees",
  "%(workers)s / %(count)s 人": ["%(workers)s / %(count)s person", "%(workers)s / %(count)s people"],
  "作付けの切り替え": "Switching Planting",
  "作り替えの途中: ": "In the middle of conversion: ",
  "地名の変更（この区画: %(place)s）": "Rename place (current: %(place)s)",
  "新しい地名": "New place name",
  "命令に追加": "Add to Orders",
  "管財人": "Receiver",
  "%(bank)sが管財人として動かしながら売りに出しています。売り値 %(price)s（売れなければ%(date)sに下げます）。売れないまま動かない・赤字・設備の傷みが続けば取り壊します":
    "For sale at %(price)s. %(bank)s is operating it. Next cut: %(date)s.",
  "%(bank)sが管財人として動かしながら売りに出しています。売り値 %(price)s（売り値は下限です）。売れないまま動かない・赤字・設備の傷みが続けば取り壊します":
    "For sale at %(price)s. %(bank)s is operating it. Minimum price.",
  "%(bank)sが止めたまま売りに出しています。売り値 %(price)s（売れなければ%(date)sに下げます）。売れないまま動かない・赤字・設備の傷みが続けば取り壊します":
    "For sale at %(price)s. %(bank)s has stopped operations. Next cut: %(date)s.",
  "%(bank)sが止めたまま売りに出しています。売り値 %(price)s（売り値は下限です）。売れないまま動かない・赤字・設備の傷みが続けば取り壊します":
    "For sale at %(price)s. %(bank)s has stopped operations. Minimum price.",
}));

// 日付の書式はサーバーが渡す。
globalThis.document = {
  getElementById: (id) => id === "hakoniwa-calendar"
    ? { textContent: JSON.stringify({ turns_per_year: 12, first_year: 1, date: "{month}/{year}", with_turn: "Turn {turn}" }) }
    : null,
};

const facility = {
  kind: "factory", kind_name: "Factory", name: "A&B", owner_name: "Private", accounting_name: "Independent accounting",
  built: true, stock: [],
};

function panel() {
  const p = Object.create(TilePanel.prototype);
  p.el = { dataset: {} };
  p.defs = { facilities: { factory: {} } };
  return p;
}

test("施設の欄は見出しと区切りを訳し、必要な人数で単数・複数を選ぶ", () => {
  const p = panel();
  const one = p.facilityHtml({ ...facility, workers: 0, workers_needed: 1 });
  assert.ok(one.includes("<h3>A&amp;B</h3>"));
  assert.ok(one.includes("<th>Type</th><td>Factory</td>"));
  assert.ok(one.includes("<th>Ownership</th><td>Private, Independent accounting</td>"));
  assert.ok(one.includes("<th>Employees</th><td>0 / 1 person</td>"));
  const many = p.facilityHtml({ ...facility, workers: 1, workers_needed: 2 });
  assert.ok(many.includes("<th>Employees</th><td>1 / 2 people</td>"));
  assert.doesNotMatch(one + many, japanese);
});

test("使う分だけそろえる機械は、全量でも傷みと区別して訳す", () => {
  const farm = { ...facility, grade_name: "Mechanized", machines: 0.4 };
  const row = (attrs) => panel().facilityHtml({ ...farm, ...attrs });
  assert.ok(row({}).includes("40% (manual labor replaces worn machinery)"));
  assert.ok(row({ machines: 1 }).includes("<th>Machinery</th><td>100%</td>"));
  for (const machines of [0.4, 1]) {
    const html = row({ machines, machines_by_use: true });
    assert.ok(html.includes(`${machines * 100}% (only enough machinery for current use)`));
    assert.doesNotMatch(html, /worn machinery/);
  }
});

test("作付けの切り替えはサーバーの英語の文から先頭の見出しだけを除く", () => {
  const p = panel();
  const farm = { ...facility, kind: "farm", kind_name: "Farm", workers: 1, workers_needed: 1 };
  const row = (text) => p.facilityHtml({ ...farm, transition: { text } });
  const prefix = "In the middle of conversion: ";
  const body = "Field A. In the middle of conversion: Field B.";
  for (const text of [prefix + body, body]) {
    assert.ok(row(text).includes(`<th>Switching Planting</th><td>${body}</td>`));
  }
});

test("命令の欄は見出し・入力欄・ボタンを訳し、地名を一度だけエスケープする", () => {
  const html = panel().actionsHtml({ facility, place: "A&B <port>" });
  assert.ok(html.includes("<h4>Rename place (current: A&amp;B &lt;port&gt;)</h4>"));
  assert.ok(html.includes('placeholder="New place name"'));
  assert.ok(html.includes('<button type="submit">Add to Orders</button>'));
  assert.doesNotMatch(html, japanese);
});

test("管財人の行は稼働の有無と次の値下げの有無ごとに、文全体を訳す", () => {
  for (const running of [true, false]) {
    for (const next_cut of [17, null]) {
      const foreclosed = { running, next_cut, bank: "A&B <Bank>", price: "¤500" };
      const html = panel().facilityHtml({ ...facility, foreclosed });
      const status = running ? "is operating it" : "has stopped operations";
      const cut = next_cut ? "Next cut: Turn 17." : "Minimum price.";
      assert.ok(html.includes(`<th>Receiver</th><td>For sale at ¤500. A&amp;B &lt;Bank&gt; ${status}. ${cut}</td>`), html);
      assert.doesNotMatch(html, japanese);
    }
  }
});

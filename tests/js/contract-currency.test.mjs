// node --test tests/js/contract-currency.test.mjs
// 契約の申し込みの通貨の欄: 相手を替えると、選べる貿易圏の決済通貨の選びが替わる（FX-112）。値段の欄の下の
// 注意（UI-131）の文は tests/js/amount-note.test.mjs
import test from "node:test";
import assert from "node:assert/strict";

import { currencyNumber, fillBlocCurrencies } from "../../server/static/js/reports/contract-currency.js";

/** <select> の代わり（選びを消すと初めの選びに戻り、ない値を入れると何も選ばない所は、本物と同じ）。 */
function select(...values) {
  const box = {
    options: [],
    selectedIndex: 0,
    get value() {
      return box.options[box.selectedIndex]?.value ?? "";
    },
    set value(value) {
      box.selectedIndex = box.options.findIndex((o) => o.value === value);
    },
    querySelectorAll: () => box.options.filter((o) => o.bloc),
    append(rows) {
      for (const value of rows) add(value, true);
    },
  };
  function add(value, bloc) {
    const option = {
      value,
      bloc,
      remove() {
        const index = box.options.indexOf(option);
        box.options.splice(index, 1);
        if (index === box.selectedIndex) box.selectedIndex = 0;
        else if (index < box.selectedIndex) box.selectedIndex -= 1;
      },
    };
    box.options.push(option);
  }
  for (const value of values) add(value, false);
  return box;
}

/** 申し込みの欄。currencies は、相手の国の番号 → 選べる決済通貨の番号（サーバーの <template> の代わり）。 */
function form(currencies) {
  const f = {
    note: { lost: null }, // 値段の欄の見張り（amount-note.js）の代わり
    elements: { partner: { value: "3" }, currency_of: select("self", "partner") },
    querySelector(selector) {
      const [, partner] = /^template\[data-currencies-of="(\d+)"\]$/.exec(selector);
      const rows = currencies[partner];
      return rows ? { content: { cloneNode: () => [...rows] } } : null;
    },
    change(partner) {
      f.elements.partner.value = partner;
      fillBlocCurrencies(f, f.note, (id) => [Number(id), `通貨${id}`]);
    },
  };
  f.change("3"); // 画面を開いたとき
  return f;
}

const values = (f) => f.elements.currency_of.options.map((o) => o.value);

test("選んだ相手と一緒に入っている圏の決済通貨だけが並ぶ", () => {
  const f = form({ 3: ["2"], 4: ["2", "7"] });
  assert.deepEqual(values(f), ["self", "partner", "2"]);
  f.change("4");
  assert.deepEqual(values(f), ["self", "partner", "2", "7"]);
  f.change("5"); // 同じ圏のない相手
  assert.deepEqual(values(f), ["self", "partner"]);
  assert.equal(f.note.lost, null); // 選んでいない通貨がなくなっても知らせない
});

test("選んでいた通貨は、新しい相手でも選べれば残り、選べなければ自国の通貨に戻して知らせる", () => {
  const f = form({ 3: ["2"], 4: ["2", "7"] });
  f.change("4");
  f.elements.currency_of.value = "2";
  f.change("3");
  assert.equal(f.elements.currency_of.value, "2");
  assert.equal(f.note.lost, null);
  f.change("4");
  f.elements.currency_of.value = "7";
  f.change("3");
  assert.equal(f.elements.currency_of.value, "self");
  assert.deepEqual(f.note.lost, [7, "通貨7"]);
});

test("値段を入れ直すか通貨を選び直すまでに、また選べる相手に戻れば選び直す", () => {
  const f = form({ 4: ["2", "7"] });
  f.change("4");
  f.elements.currency_of.value = "7";
  f.change("3");
  f.change("5"); // どちらの相手でも選べない
  assert.deepEqual(f.note.lost, [7, "通貨7"]);
  f.change("4");
  assert.equal(f.elements.currency_of.value, "7");
  assert.equal(f.note.lost, null);
  f.change("3");
  f.note.lost = null; // 値段を入れ直したか、通貨を選び直した
  f.change("4");
  assert.equal(f.elements.currency_of.value, "self");
});

test("選んでいた決済通貨を発行した国に相手を替えたら、相手の国の通貨にする", () => {
  const f = form({ 4: ["2", "7"], 7: ["2"] });
  f.change("4");
  f.elements.currency_of.value = "7";
  f.change("7");
  assert.equal(f.elements.currency_of.value, "partner");
  assert.equal(f.note.lost, null);
});

test("相手の国の通貨は、相手を替えても選んだまま", () => {
  const f = form({ 3: ["2"] });
  f.elements.currency_of.value = "partner";
  f.change("5");
  assert.equal(f.elements.currency_of.value, "partner");
  assert.equal(f.note.lost, null);
});

test("命令に書く通貨は国の番号。自国の通貨なら書かない", () => {
  assert.equal(currencyNumber("self", 3), undefined);
  assert.equal(currencyNumber("partner", 3), 3);
  assert.equal(currencyNumber("2", 3), 2);
  assert.equal(currencyNumber(undefined, 3), undefined); // 通貨の欄のない命令
});

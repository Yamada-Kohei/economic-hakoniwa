// node --test tests/js/contract-currency.test.mjs
// 契約の申し込みの通貨の欄: 相手を替えると、選べる貿易圏の決済通貨の選びが替わる（FX-112）
import test from "node:test";
import assert from "node:assert/strict";

import {
  currencyNumber,
  fillBlocCurrencies,
  showCurrencyReset,
} from "../../server/static/js/reports/contract-currency.js";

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
  const note = { textContent: "", dataset: { text: "戻しました" } };
  return {
    note,
    elements: { partner: { value: "3" }, currency_of: select("self", "partner") },
    querySelector(selector) {
      if (selector === ".currency-reset") return note;
      const [, partner] = /^template\[data-currencies-of="(\d+)"\]$/.exec(selector);
      const rows = currencies[partner];
      return rows ? { content: { cloneNode: () => [...rows] } } : null;
    },
  };
}

const values = (f) => f.elements.currency_of.options.map((o) => o.value);

test("選んだ相手と一緒に入っている圏の決済通貨だけが並ぶ", () => {
  const f = form({ 3: ["2"], 4: ["2", "7"] });
  fillBlocCurrencies(f);
  assert.deepEqual(values(f), ["self", "partner", "2"]);
  f.elements.partner.value = "4";
  fillBlocCurrencies(f);
  assert.deepEqual(values(f), ["self", "partner", "2", "7"]);
  f.elements.partner.value = "5"; // 同じ圏のない相手
  fillBlocCurrencies(f);
  assert.deepEqual(values(f), ["self", "partner"]);
});

test("選んでいた通貨は、新しい相手でも選べれば残り、選べなければ自国の通貨に戻る", () => {
  const f = form({ 3: ["2"], 4: ["2", "7"] });
  f.elements.partner.value = "4";
  fillBlocCurrencies(f);
  f.elements.currency_of.value = "2";
  f.elements.partner.value = "3";
  fillBlocCurrencies(f);
  assert.equal(f.elements.currency_of.value, "2");
  f.elements.partner.value = "4";
  fillBlocCurrencies(f);
  f.elements.currency_of.value = "7";
  f.elements.partner.value = "3";
  fillBlocCurrencies(f);
  assert.equal(f.elements.currency_of.value, "self");
});

test("自国の通貨に戻ったときだけ知らせ、もう一度替えるか、通貨か値段を入れ直すと消える", () => {
  const f = form({ 3: ["2"], 4: ["2", "7"] });
  const change = (partner) => {
    f.elements.partner.value = partner;
    fillBlocCurrencies(f);
  };
  fillBlocCurrencies(f);
  assert.equal(f.note.textContent, ""); // 画面を開いただけでは出ない
  change("4");
  f.elements.currency_of.value = "2";
  change("3");
  assert.equal(f.note.textContent, ""); // 新しい相手でも選べる
  change("5");
  assert.equal(f.elements.currency_of.value, "self");
  assert.equal(f.note.textContent, "戻しました");
  change("3");
  assert.equal(f.note.textContent, "");
  f.elements.currency_of.value = "2";
  change("5");
  showCurrencyReset(f, false); // 通貨か値段を入れ直した
  assert.equal(f.note.textContent, "");
});

test("相手の国の通貨は、相手を替えても選んだまま", () => {
  const f = form({ 3: ["2"] });
  f.elements.currency_of.value = "partner";
  fillBlocCurrencies(f);
  f.elements.partner.value = "5";
  fillBlocCurrencies(f);
  assert.equal(f.elements.currency_of.value, "partner");
});

test("命令に書く通貨は国の番号。自国の通貨なら書かない", () => {
  assert.equal(currencyNumber("self", 3), undefined);
  assert.equal(currencyNumber("partner", 3), 3);
  assert.equal(currencyNumber("2", 3), 2);
  assert.equal(currencyNumber(undefined, 3), undefined); // 通貨の欄のない命令
});

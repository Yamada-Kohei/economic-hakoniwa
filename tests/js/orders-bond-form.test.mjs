// node --test tests/js/orders-bond-form.test.mjs
// 国債の命令の欄（set_bond_policy）: 自動の発行の期間の割合の決め方が、画面で分かること（国債 D）。
// 島の画面の「金融の命令」: 取引所の欄は、この島で意味のあるものだけ並ぶこと（設計書 16 SM-04）。
import test from "node:test";
import assert from "node:assert/strict";
import { OrderQueue } from "../../server/static/js/island/orders.js";

globalThis.document = {
  getElementById: () => null, querySelector: () => null, cookie: "", querySelectorAll: () => [],
};

// /jsi18n/ のカタログ（Django の JavaScriptCatalog）と同じ動きの代わり。訳が無い文言は原文のまま出る。
globalThis.gettext = (msgid) => msgid;
globalThis.ngettext = (one, _many, _n) => one;
globalThis.interpolate = (fmt, obj, named) =>
  named ? fmt.replace(/%\((\w+)\)s/g, (_m, k) => String(obj[k] ?? "")) : fmt;

function queue(extra = {}) {
  const q = Object.create(OrderQueue.prototype);
  q.defs = { goods: {} };
  q.policy = {
    has_economy: true,
    cb_independent: false,
    policy_rate: 2,
    cb_bond_trade: 0,
    cb_bond_trade_text: "買わない",
    cb_unlock_turn: null,
    cb_lock_turns: 12,
    bond_unsold: "cut",
    bond_unsold_choices: { underwrite: "中央銀行が引き受ける", cut: "支出を減らす" },
    bond_terms: {
      bond_1y: { name: "1年国債", turns: 12, share: 100 },
      bond_5y: { name: "5年国債", turns: 60, share: 0 },
      bond_10y: { name: "10年国債", turns: 120, share: 0 },
    },
    bonds: 0,
    default_turn: null,
    bank_entry: "",
    bank_entry_default: "closed",
    bank_entry_choices: { closed: "参入させない" },
    planned: false,
    deposit_insurance: -1,
    deposit_insurance_text: "無制限",
    store_application: null,
    large_store: "",
    large_store_choices: {},
    subsidies: [],
    subsidy_kinds: {},
    ...extra,
  };
  return q;
}

function bondForm() {
  return queue().financeForms().set_bond_policy;
}

/** 島の画面の「金融の命令」に並ぶ欄の種類（国の政策の欄は見ない）。 */
function islandFinanceForms(extra) {
  const q = queue(extra);
  q.open = {};
  q.policyForms = () => ({});
  return [...q.islandForms().matchAll(/data-form="([a-z_]+)"/g)].map((m) => m[1]);
}

test("国債の期間の割合の欄に、既定（1年だけ）と決め方が書いてある", () => {
  const form = bondForm();
  assert.match(form, /何も決めていなければ、自動の発行は1年国債だけです/);
  assert.match(form, /ここに期間ごとの割合を入れてください/);
  // 期間の長さ（ターン）が欄に出る
  assert.match(form, /1年国債（12ターン）/);
  assert.match(form, /5年国債（60ターン）/);
  assert.match(form, /10年国債（120ターン）/);
});

test("島の画面の金融の命令に、この島で出しても意味のない取引所の欄は並ばない", () => {
  // 市場経済で取引所がまだない島: 国営の取引所を開く欄だけ（許可は要らないので、許可の欄は出さない）
  const market = islandFinanceForms({ exchange_forms: { open: true, license: false } });
  assert.ok(market.includes("open_stock_exchange"));
  assert.ok(!market.includes("grant_exchange_license"));
  // 混合経済で取引所がまだない島: 両方
  const mixed = islandFinanceForms({ exchange_forms: { open: true, license: true } });
  assert.ok(mixed.includes("open_stock_exchange") && mixed.includes("grant_exchange_license"));
  // 計画経済の島・取引所がもうある島: どちらも出さない。ほかの金融の欄は残る
  const none = islandFinanceForms({ exchange_forms: { open: false, license: false } });
  assert.ok(!none.includes("open_stock_exchange") && !none.includes("grant_exchange_license"));
  assert.ok(none.includes("set_bond_policy") && none.includes("set_bank_policy"));
  // 株式市場の画面は、自分で選んだ欄をそのまま出す（絞るのは島の画面だけ）
  const q = queue({ exchange_forms: { open: false, license: false } });
  q.policyForms = () => ({});
  q.forms = ["open_stock_exchange", "grant_exchange_license"];
  assert.match(q.chosenForms(), /data-form="open_stock_exchange"/);
  assert.match(q.chosenForms(), /data-form="grant_exchange_license"/);
});

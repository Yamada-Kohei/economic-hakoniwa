// 為替と国際収支の画面: レート・貿易収支・外貨の持ち高・為替の売買量・国際収支のグラフと、持ち主には
// 為替と資本取引の命令（介入・固定相場・資本取引の制限・市中銀行の国債の購入停止・外国の国債の
// 売り買い。フェーズ3-3）。表の下の小さな入力欄（form[data-order]）から、命令の列（右の欄。島の画面と
// 同じ列）の後ろに足す。

import { AmountNote, confirmAmounts, currencies } from "./amount-note.js";
import { mountCurrencyCharts } from "./currency-charts.js";
import { mountOrders } from "./orders.js";
import { marketWarning } from "./fx-check.js";

// 入力欄の名前ごとの値の形（ほかは文字）
const INT_FIELDS = new Set(["currency", "issuer", "amount"]);
const NUMBER_FIELDS = new Set(["rate"]);

mountCurrencyCharts();

// 介入の額と固定相場のレートは選んだ通貨での、外国の国債の額面は出した国の通貨での数（UI-131）
const AMOUNTS = { set_fx_intervention: ["amount", "currency"], set_fx_peg: ["rate", "currency"], set_foreign_bonds: ["amount", "issuer"] };
const currencyOf = currencies();
for (const form of document.querySelectorAll("form[data-order]")) {
  const [amount, currency] = AMOUNTS[form.dataset.order] ?? [];
  if (amount) new AmountNote(form, amount, () => currencyOf(form.elements[currency].value));
}

const orders = await mountOrders();

/** 入力欄の値から命令の中身を作る。「売る」を選んだ額はマイナスにする（0 はやめる）。 */
function payloadOf(form) {
  const payload = {};
  for (const [key, value] of new FormData(form).entries()) {
    if (value === "" || key === "side") continue;
    if (INT_FIELDS.has(key)) payload[key] = Math.round(Number(value));
    else if (NUMBER_FIELDS.has(key)) payload[key] = Number(value);
    else if (key !== "lift") payload[key] = String(value).trim();
    else if (value === "true") payload.lift = true; // 購入停止をやめる（省くと始める。FX-120）
  }
  if ("amount" in payload && form.elements.side?.value === "sell") {
    payload.amount = -payload.amount || 0;
  }
  return payload;
}

document.addEventListener("submit", async (e) => {
  const form = e.target.closest("form[data-order]");
  if (!form || !orders) return;
  e.preventDefault();
  if (!form.reportValidity()) return;
  const notice = form.closest("section")?.querySelector(".fx-notice");
  const empty = marketWarning(form);
  if ((empty && !confirm(empty)) || !confirmAmounts(form)) {
    if (notice) notice.textContent = gettext("命令を追加しませんでした。");
    return;
  }
  await orders.add(form.dataset.order, payloadOf(form));
  if (notice) notice.textContent = orders.message;
});

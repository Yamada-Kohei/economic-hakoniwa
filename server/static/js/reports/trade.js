// 貿易の画面（概要と、契約・貿易圏・船と港・海外の商人のタブ）: 輸出・輸入と船のグラフと、
// 貿易の命令（貿易圏を作る・入る・抜ける・設定・代表を譲る・引き継ぐ、二国間契約の申し込み・
// 受ける・やめる・条件の変更の申し込みと受ける、入札の手続きと罰金の決定、
// フェーズ3-3 の関税・輸出補助・輸入の割り当て・禁輸・援助）。表の中の小さな
// 入力欄（form[data-order]）から、命令の列（右の欄か打てる手の箱。島の画面と同じ列）の後ろに足す。

import { mountCharts } from "./common.js";
import { currencyNumber, fillBlocCurrencies, showCurrencyReset } from "./contract-currency.js";
import { mountOrders } from "./orders.js";

// 入力欄の名前ごとの値の形（ほかは文字）
const INT_FIELDS = new Set(["bloc", "currency", "approve", "to", "contract", "partner", "turns", "change", "tender", "deadline"]);
// 値段と輸出補助は見せる単位で小数も書ける（W-30。サーバーが計算の単位に直して丸める）
const NUMBER_FIELDS = new Set(["quantity", "rate", "price", "amount", "fixed_price", "cap"]);
const FLAG_FIELDS = new Set(["open", "no_tariff", "lift", "indefinite"]); // "true" / "false"

// 前の URL（概要の #contracts などの欄）は、欄が移ったタブへ（W-247。#以降はサーバーに届かないので
// ここで送る）。開いた欄が畳んだ欄（産業政策と援助）なら開く
const moved = document.getElementById("trade-overview")?.dataset.moved;
const target = location.hash && moved ? JSON.parse(moved)[location.hash] : null;
if (target) location.replace(target + location.hash);
const folded = location.hash ? document.getElementById(location.hash.slice(1)) : null;
if (folded instanceof HTMLDetailsElement) folded.open = true;

mountCharts();
const orders = await mountOrders();

/** 入力欄の値から命令の中身を作る。空の欄は入れない。作れなければ null と、そのわけ。 */
function payloadOf(kind, form) {
  const payload = {};
  for (const [key, value] of new FormData(form).entries()) {
    if (value === "") continue;
    if (INT_FIELDS.has(key)) payload[key] = Math.round(Number(value));
    else if (NUMBER_FIELDS.has(key)) payload[key] = Number(value);
    else if (FLAG_FIELDS.has(key)) payload[key] = value === "true";
    else if (key !== "currency_of") payload[key] = String(value).trim();
  }
  if (["propose_contract", "send_aid"].includes(kind)) {
    // 契約と援助の通貨は、どちらかの国の通貨（省くとこちらの通貨）。契約は、両方の国が入っている
    // 貿易圏の決済通貨も選べる（FX-112）
    const currency = currencyNumber(form.elements.currency_of?.value, payload.partner);
    if (currency !== undefined) payload.currency = currency;
  }
  if (kind === "set_embargo" && !payload.lift) {
    delete payload.lift; // 省くと始める
  }
  if (kind === "bloc_settings" && ("fixed_good" in payload) !== ("fixed_price" in payload)) {
    return [null, "固定価格は、資源と値段の両方を入れてください。"];
  }
  if (["propose_contract", "propose_contract_change"].includes(kind) && payload.indefinite) {
    delete payload.turns; // 無期限の契約・変更は期間を書かない（FX-68・FX-70）
  } else if (kind === "propose_contract" && !payload.turns) {
    return [null, "期間を入れるか、無期限を選んでください。"];
  }
  if (kind === "propose_contract" && payload.side !== "buy") {
    delete payload.delivery; // 届いた物の行き先は、買う側が決める
  }
  if (kind === "bloc_settings" && Object.keys(payload).length < 2) {
    return [null, "変える項目を選んでください。"];
  }
  if (kind === "create_bloc" && !payload.name) {
    return [null, "名前を入れてください。"];
  }
  return [payload, ""];
}

document.addEventListener("submit", async (e) => {
  const form = e.target.closest("form[data-order]");
  if (!form || !orders) return;
  e.preventDefault();
  if (!form.reportValidity()) return;
  const kind = form.dataset.order;
  const notice = form.closest("section, details")?.querySelector(".trade-notice");
  const [payload, problem] = payloadOf(kind, form);
  if (!payload) {
    if (notice) notice.textContent = problem;
    return;
  }
  await orders.add(kind, payload);
  if (notice) notice.textContent = orders.message;
});

// 入札の札の値段（出した国の通貨）の横に、今のレートで自国の通貨にするといくらかを出す（W-322。
// 入力に合わせて変わる。画面の目安で、払いと受け取りは落札した後のレートで換わる）。
document.addEventListener("input", (e) => {
  const input = e.target;
  if (!(input instanceof HTMLInputElement) || !input.dataset.ownRate) return;
  const note = input.parentElement?.querySelector(".tender-own-bid");
  if (!note) return;
  const price = Number(input.value);
  if (input.value === "" || !Number.isFinite(price) || price <= 0) {
    note.textContent = "";
    return;
  }
  const own = price * Number(input.dataset.ownRate);
  const text = own.toLocaleString("ja-JP", { maximumSignificantDigits: 4 });
  const label = input.dataset.ownEstimate === "1" ? input.dataset.ownLabelEstimate : input.dataset.ownLabel;
  note.textContent = label.replace("{value}", `${input.dataset.ownSymbol}${text}`);
});

// 契約の申し込みの通貨の欄は、相手を替えるたびに、選べる貿易圏の決済通貨を並べ直す（FX-112）
const proposal = document.querySelector('form[data-order="propose_contract"]');
if (proposal) {
  proposal.elements.partner.addEventListener("change", () => fillBlocCurrencies(proposal));
  for (const name of ["currency_of", "price"]) { // 通貨か値段を入れ直したら、戻したという注意は消す
    proposal.elements[name].addEventListener("input", () => showCurrencyReset(proposal, false));
  }
  fillBlocCurrencies(proposal);
}

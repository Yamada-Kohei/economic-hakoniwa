// 貿易の画面（概要と、契約・貿易圏・船と港・海外の商人のタブ）: 輸出・輸入と船のグラフと、
// 貿易の命令（貿易圏を作る・入る・抜ける・設定・代表を譲る・引き継ぐ、二国間契約の申し込み・
// 受ける・やめる・条件の変更の申し込みと受ける・断る、入札の手続きと罰金の決定、
// フェーズ3-3 の関税・輸出補助・輸入の割り当て・禁輸・援助）。表の中の小さな
// 入力欄（form[data-order]）から、命令の列（右の欄か打てる手の箱。島の画面と同じ列）の後ろに足す。

import { AmountNote, confirmAmounts, currencies } from "./amount-note.js";
import { makeChart, mountCharts } from "./common.js";
import { currencyNumber, fillBlocCurrencies } from "./contract-currency.js";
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

// 貿易圏の比べ（UI-134）。表と一緒に届いた値段と約定した量を、同じ圏の順で描く。
const compare = document.getElementById("compare-charts");
if (compare) {
  const { turns, rows } = JSON.parse(document.getElementById("compare-recent").textContent);
  const { currency, unit } = compare.dataset;
  for (const figure of compare.querySelectorAll("figure[data-chart]")) {
    const field = figure.dataset.chart;
    const label = figure.querySelector("figcaption").textContent;
    const measure = field === "price_own" ? "money" : unit ? ` ${unit}` : "";
    const chart = makeChart(figure.querySelector(".line-chart"), measure, currency, label);
    chart.setData(turns, rows.map((row) => ({ key: String(row.id), label: row.name, values: row[field] })));
  }
}

// 契約の申し込みとお金の援助の額は、入れた後に相手の国を替えて通貨が替わったら知らせる（UI-131）。契約の
// 通貨の欄は、相手を替えるたびに、選べる貿易圏の決済通貨も並べ直す（FX-112）
for (const form of document.querySelectorAll("form[data-order][data-island]")) {
  const { currency_of: currency, partner, price } = form.elements;
  const currencyOf = currencies();
  const now = () => currencyOf(currencyNumber(currency.value, partner.value) ?? form.dataset.island);
  const note = new AmountNote(form, price ? "price" : "amount", now);
  partner.addEventListener("change", () => fillBlocCurrencies(form, note, currencyOf));
  currency.addEventListener("change", () => { note.lost = null; }); // 通貨を選び直したら、外した通貨へは戻さない
  fillBlocCurrencies(form, note, currencyOf);
}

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
    return [null, gettext("固定価格は、資源と値段の両方を入れてください。")];
  }
  if (["propose_contract", "propose_contract_change"].includes(kind) && payload.indefinite) {
    delete payload.turns; // 無期限の契約・変更は期間を書かない（FX-68・FX-70）
  } else if (kind === "propose_contract" && !payload.turns) {
    return [null, gettext("期間を入れるか、無期限を選んでください。")];
  }
  if (kind === "propose_contract" && payload.side !== "buy") {
    delete payload.delivery; // 届いた物の行き先は、買う側が決める
  }
  if (kind === "bloc_settings" && Object.keys(payload).length < 2) {
    return [null, gettext("変える項目を選んでください。")];
  }
  if (kind === "create_bloc" && !payload.name) {
    return [null, gettext("名前を入れてください。")];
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
  if (!confirmAmounts(form)) {
    if (notice) notice.textContent = gettext("命令を追加しませんでした。");
    return;
  }
  await orders.add(kind, payload);
  if (notice) notice.textContent = orders.message;
});

// 契約の申し込みの、運賃まで入れた 1 単位の値段の目安（SH-09）: 買う国が船を手配する時と、売る国が
// 手配する時を並べる。運賃は、相手の国ごとの荷 1 トンの運賃 × 品の重さ（サーバーが #contract-freight に
// 置く。表がない画面と、契約の荷の船の決まりが切の世界では何もしない）。
const freightForm = document.querySelector('form[data-order="propose_contract"]');
const freightTable = freightForm?.querySelector(".contract-freight");
const freightData = JSON.parse(document.getElementById("contract-freight")?.textContent || "null");

function showContractFreight() {
  const fields = freightForm.elements;
  const partner = freightData.partners[fields.partner.value];
  const weight = freightData.goods[fields.good.value];
  const rates = partner?.freight[fields.side.value];
  const chosen = fields.currency_of.value;
  const foreign = chosen === "partner";
  // 貿易圏の決済通貨（FX-112）。運賃は、自国の通貨の額を今のレートで直す
  const bloc = partner?.currencies?.[chosen];
  const symbol = bloc ? bloc.currency : foreign ? partner?.currency : freightData.currency;
  const price = fields.price.value === "" ? NaN : Number(fields.price.value);
  const text = (value) => (Number.isFinite(value)
    ? `${value < 0 ? "-" : ""}${symbol}${Math.abs(value).toLocaleString("ja-JP", { maximumSignificantDigits: 4 })}`
    : "-");
  for (const row of freightTable.querySelectorAll("tr[data-carriage]")) {
    const seller = row.dataset.carriage === "seller";
    const rate = rates?.[row.dataset.carriage][foreign ? "partner" : "own"];
    const freight = rate === undefined || weight === undefined ? NaN : (rate * weight) / (bloc?.rate ?? 1);
    const cells = {
      freight,
      pays: seller ? price : price + freight, // 買う国が払う 1 単位の値段（運賃まで）
      gets: seller ? price - freight : price, // 売る国に残る 1 単位の値段（運賃を引いて）
    };
    for (const [name, value] of Object.entries(cells)) {
      row.querySelector(`[data-cell="${name}"]`).textContent = text(value);
    }
  }
}
if (freightTable && freightData) {
  freightForm.addEventListener("input", showContractFreight);
  // 相手を替えると、上の見張りが通貨の欄を並べ直した後に、もう一度出す（選べなくなった通貨は自国の通貨に戻る）
  freightForm.addEventListener("change", showContractFreight);
  showContractFreight();
}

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

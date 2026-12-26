// 品目のページ（UI-72）: その資源の値段と量の推移（市場の API）と、直近のターンの約定・買えずに止まった
// 施設（島の持ち主だけ）。持ち主には打てる手の箱に命令の欄（国の倉庫の売り買い・決まった売り買い・
// 資源ごとの補助金）も出し、この資源を初めから選んでおく。

import { turnDate } from "../calendar.js";
import { getJson } from "../island/api.js";
import { attachRange, escapeHtml, formatValue, makeChart, rangeQuery } from "./common.js";
import { mountOrders } from "./orders.js";

mountOrders();

const detail = document.getElementById("market-detail");

if (detail) {
  const turn = Number(detail.dataset.turn || 0);
  const currency = detail.dataset.currency || "";
  const mine = detail.dataset.mine === "1";
  const slot = (name) => detail.querySelector(`[data-slot=${name}]`);
  const state = { good: detail.dataset.good, range: 120, request: 0 };

  /** 資源ごとに単位が違うので、切り替えるたびにグラフを作り直す。 */
  function freshChart(name, unit, label) {
    const figure = detail.querySelector(`[data-chart=${name}]`);
    figure.querySelector(".line-chart")?.remove();
    const body = document.createElement("div");
    body.className = "line-chart";
    figure.append(body);
    return makeChart(body, unit, currency, label);
  }

  async function load() {
    const request = ++state.request;
    const url = `${detail.dataset.url.replace(/[^/]+$/, encodeURIComponent(state.good))}?${rangeQuery(state.range, turn)}`;
    let data;
    try {
      data = await getJson(url);
    } catch {
      if (request === state.request) slot("title").textContent = "読み込めませんでした";
      return;
    }
    if (request !== state.request) return; // 待つ間に期間が変わった
    const unit = data.unit ? ` ${data.unit}` : "";
    slot("title").textContent = `${data.name}の推移`;
    freshChart("price", "money", `${data.name}の値段`).setData(data.turns, [
      { key: "price", label: `値段（1${data.unit}）`, values: data.price },
    ]);
    freshChart("volume", unit, `${data.name}の量`).setData(data.turns, [
      { key: "volume", label: "売買量", values: data.volume },
      { key: "demand", label: "買い注文", values: data.demand },
      { key: "supply", label: "売り注文", values: data.supply },
    ]);
    const l = data.latest;
    const kind = l && l.price_kind !== "trade"
      ? `（${escapeHtml(l.price_kind_name)}${l.observed_turn != null ? `。最後の約定 ${escapeHtml(turnDate(l.observed_turn))}` : "。約定なし"}）`
      : "";
    slot("latest").innerHTML = l
      ? `<p>${escapeHtml(turnDate(l.turn))}: 値段 ${escapeHtml(formatValue(l.price, "money", currency, true))}${kind}・売買量 ${escapeHtml(formatValue(l.volume, unit, "", true))}（買い注文 ${escapeHtml(formatValue(l.demand, unit, "", true))}・売り注文 ${escapeHtml(formatValue(l.supply, unit, "", true))}）</p>`
      : `<p class="muted">この資源の市場の記録はありません。</p>`;
    if (mine) {
      slot("trades").innerHTML = tradesHtml(data, unit);
      slot("groups").innerHTML = groupsHtml(data.groups || [], data.groups_total, unit) + reservedHtml(data.contract_reserved, unit);
      slot("short").innerHTML = shortHtml(data.short || []);
    }
  }

  // 買い手と売り手の別ごとの注文と約定（W-72・W-258）。誰が買えなかったかを見る。買えなかった量は
  // 「品物が足りなかった」と「指値が届かなかった」に分け（W-346）、売りが足りずに注文に出さなかった
  // 量も並べる（W-374。どちらも、残す前の記録は -）。
  // 欄の注意の色は warning-cell（段落用の warning は箱の形になり、2 つ続くと列がずれる）
  function groupsHtml(rows, total, unit) {
    if (!rows.length) return `<p class="muted">${escapeHtml(gettext("記録はありません。"))}</p>`;
    const q = (v) => escapeHtml(formatValue(v, unit, "", true));
    const part = (v) => (v == null ? "-" : q(v));
    const body = rows
      .map((r) => `<tr><td>${escapeHtml(r.name)}</td><td>${q(r.buy)}</td><td>${q(r.bought)}</td>
        <td${r.unfilled > 0 ? ' class="warning-cell"' : ""}>${q(r.unfilled)}</td>
        <td${r.short > 0 ? ' class="warning-cell"' : ""}>${part(r.short)}</td><td>${part(r.below)}</td>
        <td${r.unordered > 0 ? ' class="warning-cell"' : ""}>${part(r.unordered)}</td>
        <td>${q(r.sell)}</td><td>${q(r.sold)}</td></tr>`)
      .join("");
    const head = [
      gettext("別"),
      gettext("買い注文"),
      gettext("買えた量"),
      gettext("買えなかった量"),
      gettext("うち品物が足りなかった"),
      gettext("うち指値が届かなかった"),
      gettext("注文に出さなかった量"),
      gettext("売り注文"),
      gettext("売れた量"),
    ]
      .map((t) => `<th>${escapeHtml(t)}</th>`)
      .join("");
    const hint = gettext(
      "「品物が足りなかった」は、市場の値段以上の指値で買おうとしたのに物が足りずに買えなかった量です（売りが1つもなかったときは全部）。「指値が届かなかった」は、指値が市場の値段に届かずに買えなかった量です（売りがあっても1つも約定しなかったときは全部）。",
    );
    const unordered = gettext(
      "「注文に出さなかった量」は、買いたかったのに、売りに出ている量が足りない（1つも出ていない）ので注文しなかった量です。グラフと市場の一覧の「買い注文」には、この量も入っています。",
    );
    return `<table class="goods groups-table">
      <thead><tr>${head}</tr></thead>
      <tbody>${body}</tbody></table>
      ${totalHtml(total, unit)}
      <p class="hint">${escapeHtml(hint)}</p>
      <p class="hint">${escapeHtml(unordered)}</p>`;
  }

  // 別ごとの合計と、市場の一覧の「買えなかった量」のつながり（W-374）。一覧が数えない買いがあれば、
  // その量とわけも書く
  function totalHtml(total, unit) {
    if (!total || !(total.missing > 0)) return "";
    const q = (v) => formatValue(v, unit, "", true);
    const values = { missing: q(total.missing), apart: q(total.apart), unmet: q(total.unmet) };
    const text = total.apart > 0
      ? gettext("「買えなかった量」と「注文に出さなかった量」を全部の別で合わせると %(missing)sです。このうち %(apart)sは市場の一覧に数えない買い（国の倉庫の備蓄の買い足し・発電所の燃料の備え・指値が届かなかった海外の商人）で、残りの %(unmet)sが市場の一覧の「買えなかった量」です。")
      : gettext("「買えなかった量」と「注文に出さなかった量」を全部の別で合わせた %(missing)sが、市場の一覧の「買えなかった量」です。");
    return `<p>${escapeHtml(interpolate(text, values, true))}</p>`;
  }

  // 市場の前に、輸出の契約の分として作り手から国の倉庫へ移した量（W-303 の取り置き。W-346）
  function reservedHtml(amount, unit) {
    if (!(amount > 0)) return "";
    const text = interpolate(
      gettext("このほか市場の前に、輸出の契約の分として作り手の在庫の余りから国の倉庫へ %(amount)s を移しました（上の表の注文と約定には入りません）。"),
      { amount: formatValue(amount, unit, "", true) },
      true,
    );
    return `<p>${escapeHtml(text)}</p>`;
  }

  function tradesHtml(data, unit) {
    if (!data.trades?.length) return `<p class="muted">約定はありません。</p>`;
    const rows = data.trades
      .map((t) => `<tr><td>${escapeHtml(t.buyer_name)}</td><td>${escapeHtml(t.seller_name)}</td>
        <td>${escapeHtml(formatValue(t.quantity, unit, "", true))}</td>
        <td>${escapeHtml(formatValue(t.amount, "money", currency, true))}</td>
        <td>${escapeHtml(formatValue(t.price, "money", currency, true))}</td>
        <td>${t.note ? `<small class="muted">${escapeHtml(t.note)}</small>` : ""}</td></tr>`)
      .join("");
    return `<table class="goods trades-table">
      <thead><tr><th>買い手</th><th>売り手</th><th>量</th><th>代金</th><th>1${escapeHtml(data.unit)}あたり</th><th>中身</th></tr></thead>
      <tbody>${rows}</tbody></table>`;
  }

  function shortHtml(list) {
    if (!list.length) return `<p class="muted">ありません。</p>`;
    const base = detail.dataset.islandUrl;
    return `<ul class="plain-list">${list
      .map((f) => `<li><a href="${base}?x=${f.x}&amp;y=${f.y}">${escapeHtml(f.name)}</a>（${escapeHtml(f.owner_name)}） ・ ${escapeHtml(f.status_text)}${f.hint ? `<br><small class="hint">${escapeHtml(f.hint)}</small>` : ""}</li>`)
      .join("")}</ul>`;
  }

  attachRange(detail, (range) => {
    state.range = range;
    load();
  });
  load();
}

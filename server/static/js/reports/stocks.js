// 株式市場の画面（設計書 16 SM-24）: 株価指数・時価総額・売買の額のグラフ、銘柄ごとの値段の動き
// （小さな折れ線）、取引所の命令（国営の取引所を開く・民間の取引所を許す）。

import { mountCharts } from "./common.js";
import { mountOrders } from "./orders.js";

/** 銘柄ごとの月々の値段（data-values="1000,1200,…"）を小さな折れ線にする。 */
function drawSparks() {
  for (const el of document.querySelectorAll(".spark[data-values]")) {
    const values = el.dataset.values.split(",").map(Number).filter((v) => Number.isFinite(v));
    if (values.length < 2) {
      el.textContent = "-";
      continue;
    }
    const w = 120;
    const h = 28;
    const min = Math.min(...values);
    const max = Math.max(...values);
    const span = max - min || 1;
    const points = values
      .map((v, i) => `${((i * (w - 2)) / (values.length - 1) + 1).toFixed(1)},${(h - 2 - ((v - min) * (h - 4)) / span).toFixed(1)}`)
      .join(" ");
    const down = values[values.length - 1] < values[0];
    el.innerHTML = `<svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="${values[0]} → ${values[values.length - 1]}"><polyline fill="none" stroke="${down ? "#b3261e" : "#1a6e3a"}" stroke-width="1.5" points="${points}"/></svg>`;
  }
}

drawSparks();
if (document.getElementById("charts")) mountCharts();
await mountOrders();

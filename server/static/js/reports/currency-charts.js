// 為替の画面の「推移」: グラフに出す通貨を選ぶ欄（UI-126）。レート・中央銀行の買い・介入のグラフは選んだ通貨の
// 線だけ、売買量は選んだ通貨のグラフだけを出し、その系列だけを読み込む。初めに選んであるのは、使っている通貨
// （貿易圏の決済通貨と契約の通貨。サーバーが印を付ける）。前は全部の国の通貨を並べたので、線の名前と売買量の
// グラフで画面がとても長くなり（掲示板 t/25 #195）、頼む系列の数も API の上限を超えて、後ろのグラフ（経常収支
// など）が空になっていた。

import { mountCharts } from "./common.js";

function boxes(choice) {
  return [...choice.querySelectorAll('input[type="checkbox"]')];
}

/** 選んだ通貨の番号（文字）。欄に並んだ順。 */
export function pickedCurrencies(choice) {
  return boxes(choice).filter((box) => box.checked).map((box) => box.value);
}

/** 選んだ数が上限に届いたら、ほかの通貨は選べなくする（外せば、また選べる）。 */
export function limitCurrencies(choice) {
  const full = pickedCurrencies(choice).length >= Number(choice.dataset.limit || Infinity);
  for (const box of boxes(choice)) box.disabled = full && !box.checked;
}

/** 選んだ通貨 ids に合わせて、線を並べるグラフ（figure[data-currencies]。統計の名前の頭）と、出す売買量の
 * グラフ（figure[data-volume]）を決める。 */
export function applyCurrencies(root, ids) {
  for (const figure of root.querySelectorAll("figure[data-currencies]")) {
    figure.dataset.names = ids.map((id) => figure.dataset.currencies + id).join(",");
    figure.hidden = !ids.length;
  }
  for (const figure of root.querySelectorAll("figure[data-volume]")) {
    figure.hidden = !ids.includes(figure.dataset.volume);
  }
}

/** 線の名前は通貨の名前だけにする（何の数かは、グラフの見出しに書いてある）。 */
export function currencyLabels(root, choice) {
  const labels = {};
  for (const figure of root.querySelectorAll("figure[data-currencies]")) {
    for (const box of boxes(choice)) labels[figure.dataset.currencies + box.value] = box.dataset.name;
  }
  return labels;
}

export function mountCurrencyCharts(root = document.getElementById("charts")) {
  const choice = root?.querySelector("#chart-currencies");
  if (!choice) return mountCharts(root ?? undefined);
  const apply = () => {
    limitCurrencies(choice);
    applyCurrencies(root, pickedCurrencies(choice));
  };
  // 画面を読み直しても印が前のまま残るブラウザがあるので、サーバーの書いた形でなく今の印に合わせる
  apply();
  const group = mountCharts(root, undefined, currencyLabels(root, choice));
  choice.addEventListener("change", () => {
    apply();
    group.load();
  });
  return group;
}

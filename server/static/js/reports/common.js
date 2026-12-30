// 島の統計の画面（経済・市場・施設・財政・金融）で共通に使う道具: 数の書き方、期間の切り替え、
// 統計の系列の API（/api/islands/<id>/economy）を読んで複数のグラフをまとめて描くこと。

import { turnDate } from "../calendar.js";
import { LineChart } from "../chart/line.js";
import { PieChart } from "../chart/pie.js";
import { getJson } from "../island/api.js";
import { formatQuantity } from "../quantity.js";

// 目盛りの「万」「億」も画面の言語に合わせる。
const compact = new Intl.NumberFormat(globalThis.document?.documentElement?.lang || "ja-JP", {
  notation: "compact", maximumFractionDigits: 1,
});
const whole = new Intl.NumberFormat("ja-JP", { maximumFractionDigits: 0 });
const fine = new Intl.NumberFormat("ja-JP", { maximumFractionDigits: 2 });
// 丸めて 0 になる小さな減りに「-」を付けない（「-0.0%」や「-0」と書かない。display.py と同じ）
const fixed = (value, digits) => (Number(value.toFixed(digits)) + 0).toFixed(digits);
const plain = (number, value) => number.format(value).replace(/^-0$/, "0");

/**
 * 統計の値を文字にする。unit はサーバーの統計の単位（money・money:<記号>（ほかの国の通貨の額）・
 * %・rate・percent・index・ratio・fx（為替レート）、または数の後ろに付ける文字）。exact なら丸めずに（お金は1の位まで）書く。
 */
export function formatValue(value, unit, currency = "", exact = false) {
  if (value == null || !Number.isFinite(value)) return "-";
  const number = exact ? (Math.abs(value) >= 1000 ? whole : fine) : compact;
  if (unit?.startsWith("money:")) {
    // ほかの国の通貨の額（為替の売買量など。money:<記号>。W-70）
    currency = unit.slice(6);
    unit = "money";
  }
  const prefix = /[A-Za-z0-9]$/.test(currency) ? `${currency} ` : currency;
  switch (unit) {
    case "money": {
      const amount = number.format(Math.abs(value));
      return `${value < 0 && amount !== "0" ? "-" : ""}${prefix}${amount}`;
    }
    case "fx":
      return value.toFixed(exact ? 4 : 3);
    case "%":
      return `${fixed(value * 100, exact ? 1 : 0)}%`;
    case "rate":
      return `${fixed(value, 2)}%`;
    case "percent":
      return `${fixed(value, 1)}%`;
    case "index":
      return fixed(value, 1);
    case "ratio":
      return interpolate(gettext("%(ratio)s 倍"), { ratio: value.toFixed(2) }, true);
    default:
      // 量と数（単位の付く統計。W-343）は quantity.js の決まり（10 以上は整数、10 未満は小数第 1 位まで、
      // 1 に満たない量は有効数字 2 桁）。ここに来る単位は財の単位と人・台・隻・株・マス・㎡
      // のほか、順位（いつも整数なので字は同じ）と栄養不足の累積月数（10 か月以上は整数に丸まる）だけ。
      // 単位のない点数（幸福度・政情など）は今までどおり
      if (!unit) return plain(number, value);
      return withUnit(exact ? formatQuantity(value) : plain(number, value), unit, value);
  }
}

// reports.stat_label が今の言語で返す助数詞。数によって形の変わるものは数と一緒に訳し直す。
function withUnit(count, unit, value) {
  let text;
  switch (unit) {
    case gettext("人"):
      text = ngettext("%(count)s人", "%(count)s人", value);
      break;
    case gettext(" トン"):
      text = ngettext("%(count)s トン", "%(count)s トン", value);
      break;
    case gettext(" 個"):
      text = ngettext("%(count)s 個", "%(count)s 個", value);
      break;
    case gettext(" 組"):
      text = ngettext("%(count)s 組", "%(count)s 組", value);
      break;
    case gettext(" ガロン"):
      text = ngettext("%(count)s ガロン", "%(count)s ガロン", value);
      break;
    case gettext(" バレル"):
      text = ngettext("%(count)s バレル", "%(count)s バレル", value);
      break;
    case gettext(" 隻"):
      text = ngettext("%(count)s 隻", "%(count)s 隻", value);
      break;
    case gettext(" か月分"):
      text = ngettext("%(count)s か月分", "%(count)s か月分", value);
      break;
    case gettext(" 人月"):
      text = ngettext("%(count)s 人月", "%(count)s 人月", value);
      break;
    case gettext(" マス"):
      text = ngettext("%(count)s マス", "%(count)s マス", value);
      break;
    case gettext(" 台"):
      text = ngettext("%(count)s 台", "%(count)s 台", value);
      break;
    case gettext(" 株"):
      text = ngettext("%(count)s 株", "%(count)s 株", value);
      break;
    default:
      return `${count}${unit}`;
  }
  return interpolate(text, { count }, true);
}

/** 単位 unit のグラフ（目盛りは短く、吹き出しは細かく書く）。 */
export function makeChart(container, unit, currency, label) {
  return new LineChart(container, {
    label,
    format: (v) => formatValue(v, unit, currency),
    detail: (v) => formatValue(v, unit, currency, true),
    zero: unit === "money" || unit?.startsWith("money:") || unit === "%" || unit === "percent",
    integer: unit === "money" || unit?.startsWith("money:"),
  });
}

/** 単位 unit の円グラフ（値は細かく書く）。 */
export function makePie(container, unit, currency, label) {
  return new PieChart(container, { label, format: (v) => formatValue(v, unit, currency, true) });
}

/**
 * figure[data-slices]（[{ key, label, value }] の JSON を入れた script 要素の id）の円グラフを描く。
 * 今の値だけで、ターンを選ばない。
 */
export function mountStaticPies(root = document) {
  for (const figure of root.querySelectorAll("figure[data-slices]")) {
    const body = document.createElement("div");
    body.className = "pie-chart";
    figure.append(body);
    const label = figure.querySelector("figcaption")?.textContent.trim() || "";
    makePie(body, figure.dataset.unit || "", figure.dataset.currency || "", label).setData(JSON.parse(document.getElementById(figure.dataset.slices).textContent));
  }
}

/**
 * 期間の切り替えのボタン（data-range に ターン数 か all）。押すと onChange(ターン数 か null) を呼ぶ。
 * 選んだ期間は、同じ画面の別のボタンの組にもそろえる。
 */
export function attachRange(root, onChange) {
  root.addEventListener("click", (e) => {
    const button = e.target.closest("button[data-range]");
    if (!button) return;
    for (const b of root.querySelectorAll("button[data-range]")) {
      b.setAttribute("aria-pressed", String(b.dataset.range === button.dataset.range));
    }
    onChange(button.dataset.range === "all" ? null : Number(button.dataset.range));
  });
}

/** 期間（ターン数。null はすべて）と直近のターンから、API に渡す from。 */
export function rangeQuery(range, turn) {
  return range == null ? "from=0" : `from=${Math.max(0, turn - range + 1)}`;
}

/**
 * 統計のグラフの組: figure[data-names]（カンマ区切りの統計の名前。末尾の * はその頭の統計すべて）
 * ごとに折れ線を、figure[data-pie]（同じ書き方）ごとに円グラフを作り、名前をまとめて1回の API で読む。
 * 円グラフは、読んだ期間の中から選んだ1つのターン（初めは直近）の内訳を描き、つまみでターンを替える。
 * 隠してある figure（hidden。選んでいない通貨のグラフなど）は、読みも描きもしない。
 * options: url（統計の系列の API）、turn（直近のターン）、currency（通貨記号）、
 *          labels（折れ線の名前の上書き。統計の名前 → 短い名前）
 */
export class ChartGroup {
  constructor(figures, { url, turn, currency, labels = {} }) {
    this.url = url;
    this.turn = turn;
    this.currency = currency;
    this.labels = labels;
    this.range = 120;
    this.request = 0;
    this.items = [];
    for (const figure of figures) this.add(figure);
  }

  /** グラフを1つ足す（読み込むのは load のとき）。 */
  add(figure) {
    const item = { figure, chart: null };
    this.items.push(item);
    return item;
  }

  /** 出しているグラフ（隠してある figure を除く）。 */
  shown() {
    return this.items.filter((item) => !item.figure.hidden);
  }

  names() {
    const names = new Set();
    for (const { figure } of this.shown()) {
      for (const n of namesOf(figure)) names.add(n);
    }
    return [...names];
  }

  async load(range = this.range) {
    this.range = range;
    const request = ++this.request;
    const names = this.names();
    if (!names.length) return;
    let data;
    try {
      const q = `names=${encodeURIComponent(names.join(","))}&${rangeQuery(range, this.turn)}`;
      const separator = this.url.includes("?") ? "&" : "?";
      data = await getJson(`${this.url}${separator}${q}`);
    } catch {
      if (request !== this.request) return;
      for (const item of this.shown()) (item.figure.dataset.pie ? this.pieOf(item, "") : this.chartOf(item, "")).fail();
      return;
    }
    // 続けて選んだときは、後から頼んだ分だけを描く（前に頼んだ分が遅れて届いても上書きしない）
    if (request !== this.request) return;
    for (const item of this.shown()) {
      if (item.figure.dataset.pie) this.drawPie(item, data);
      else if (item.figure.dataset.names) this.draw(item, data);
    }
  }

  chartOf(item, unit) {
    if (!item.chart || item.unit !== unit) {
      item.figure.querySelector(".line-chart")?.remove();
      const body = document.createElement("div");
      body.className = "line-chart";
      item.figure.append(body);
      const caption = item.figure.querySelector("figcaption")?.textContent.trim() || "";
      const label = item.figure.dataset.label || caption;
      item.chart = makeChart(body, unit, this.currency, label);
      item.unit = unit;
    }
    return item.chart;
  }

  /** 円グラフ（と、ターンを選ぶつまみ）を作る。単位が変わったら作り直す。 */
  pieOf(item, unit) {
    if (!item.chart || item.unit !== unit) {
      item.figure.querySelector(".pie-chart")?.remove();
      const body = document.createElement("div");
      body.className = "pie-chart";
      const pick = document.createElement("label");
      pick.className = "pie-turn";
      const date = document.createElement("span");
      const slider = document.createElement("input");
      slider.type = "range";
      slider.min = "0";
      slider.step = "1";
      slider.setAttribute("aria-label", gettext("表示するターン"));
      pick.append(date, slider);
      body.append(pick);
      item.figure.append(body);
      const label = item.figure.querySelector("figcaption")?.textContent.trim() || "";
      item.chart = makePie(body, unit, this.currency, label);
      item.unit = unit;
      item.slider = slider;
      item.date = date;
      slider.addEventListener("input", () => this.showTurn(item, Number(slider.value)));
    }
    return item.chart;
  }

  drawPie(item, data) {
    const keys = keysOf(item.figure.dataset.pie, data);
    const unit = keys.length ? data.units[keys[0]] : "";
    this.pieOf(item, unit);
    // 値のあるターンだけを選べるようにする
    const used = data.turns.map((_, i) => keys.some((k) => data.series[k][i] != null));
    item.pie = {
      turns: data.turns.filter((_, i) => used[i]),
      series: keys.map((k) => ({ key: k, label: data.labels[k] || k, values: data.series[k].filter((_, i) => used[i]) })),
    };
    // 「収入・所得税」「収入・消費税」や「労働者階級の人数」「技術者の人数」のように頭か後ろが
    // そろっていれば、見出しで足りるので外す
    const many = item.pie.series.length > 1;
    if (many && keys.every((key) => /^layer\.[^.]+\.persons$/.test(key))) {
      const tail = gettext("の人数");
      if (tail && item.pie.series.every((s) => s.label.endsWith(tail) && s.label.length > tail.length)) {
        for (const s of item.pie.series) s.label = s.label.slice(0, -tail.length);
      }
    } else if (many) {
      // 英語の区切りは、国庫の収支（「収入・所得税」）と、予算や品目の系列とで違う（reports.stat_label）
      const separator = keys[0].startsWith("fiscal.")
        ? pgettext("歳入の系列", "・")
        : pgettext("歳出と品目の系列", "・");
      const first = item.pie.series[0].label;
      const index = first.indexOf(separator);
      const head = first.slice(0, index + separator.length);
      if (index > 0 && item.pie.series.every((s) => s.label.startsWith(head) && s.label.length > head.length)) {
        for (const s of item.pie.series) s.label = s.label.slice(head.length);
      }
    }
    const last = Math.max(0, item.pie.turns.length - 1);
    item.slider.max = String(last);
    item.slider.value = String(last);
    item.slider.disabled = item.pie.turns.length < 2;
    // 記録がまだ 1 ターンもない（足したばかりの統計など）ときは、空の目盛りを出さない
    item.slider.parentElement.hidden = !item.pie.turns.length;
    this.showTurn(item, last);
  }

  showTurn(item, index) {
    const { turns, series } = item.pie;
    item.date.textContent = turns.length ? turnDate(turns[index]) : "";
    item.chart.setData(series.map((s) => ({ key: s.key, label: s.label, value: s.values[index] })));
  }

  draw(item, data) {
    const keys = keysOf(item.figure.dataset.names, data);
    // 系列の単位がそろわない（通貨の違う為替の額を1つのグラフに並べた）ときは、縦軸に記号を付けない
    const units = new Set(keys.map((k) => data.units[k]));
    const mixed = units.size > 1 && [...units].some((u) => u?.startsWith("money:"));
    const unit = mixed ? "" : keys.length ? data.units[keys[0]] : "";
    const series = keys.map((k) => ({ key: k, label: this.labels[k] || data.labels[k] || k, values: data.series[k] }));
    // 系列ごとに、値のあるターンだけに詰める（全部の系列で値のないターンは描かない）
    const used = data.turns.map((_, i) => series.some((s) => s.values[i] != null));
    const turns = data.turns.filter((_, i) => used[i]);
    for (const s of series) s.values = s.values.filter((_, i) => used[i]);
    this.chartOf(item, unit).setData(turns, series);
  }
}

/** グラフの figure が読む統計の名前（折れ線は data-names、円グラフは data-pie）。 */
function namesOf(figure) {
  return (figure.dataset.names || figure.dataset.pie || "").split(",").filter(Boolean);
}

/** 名前の並び（末尾の * はその頭の統計すべて）を、API が返した系列の名前に開く。 */
function keysOf(names, data) {
  const keys = [];
  for (const n of (names || "").split(",")) {
    if (!n) continue;
    if (n.endsWith("*")) keys.push(...Object.keys(data.series).filter((k) => k.startsWith(n.slice(0, -1))).sort());
    else if (n in data.series) keys.push(n);
  }
  return keys;
}

/** 画面の #charts（data-url・data-turn・data-currency）のグラフを作り、指定した初期の期間で読み込む。
 * labels は折れ線の名前の上書き（ChartGroup と同じ）。 */
export function mountCharts(root = document.getElementById("charts"), range, labels) {
  if (!root) return null;
  const group = new ChartGroup(root.querySelectorAll("figure[data-names], figure[data-pie]"), {
    url: root.dataset.url,
    turn: Number(root.dataset.turn || 0),
    currency: root.dataset.currency || "",
    labels,
  });
  group.load(range);
  const section = root.closest("section") || document;
  attachRange(section, (range) => group.load(range));
  return group;
}

/** 文字を HTML に入れても安全な形にする。 */
export { escapeHtml } from "../island/api.js";

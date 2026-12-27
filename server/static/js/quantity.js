// 量と数の書き方（W-343・UI-116）。サーバーの hakoniwa_core.units.quantity_text と同じ決まり:
// 10 以上は整数に四捨五入して三桁区切り、10 未満は小数第 1 位まで（末尾の .0 は付けない）。
// 1 に満たない量は有効数字 2 桁で書く（小数第 1 位まででは、0.05 トンが倍の 0.1 トンになる）。

// 四捨五入（0.5 は 0 から遠い方へ。サーバーの ROUND_HALF_UP と同じ。既定と同じだが意図を書いておく）
const halfUp = { roundingMode: "halfExpand" };
const whole = new Intl.NumberFormat("ja-JP", { maximumFractionDigits: 0, ...halfUp });
const tenth = new Intl.NumberFormat("ja-JP", { maximumFractionDigits: 1, ...halfUp });
const tiny = new Intl.NumberFormat("ja-JP", { maximumSignificantDigits: 2, ...halfUp });

/** 量（トン・個・MWh・人など）の数を文字にする。数でなければ "-"（真偽値と空白だけの文字も）。 */
export function formatQuantity(value) {
  if (value == null || typeof value === "boolean") return "-";
  if (typeof value === "string" && value.trim() === "") return "-";
  const v = Number(value);
  if (!Number.isFinite(v)) return "-";
  if (v === 0) return "0";
  if (Math.abs(v) >= 10 || Number.isInteger(v)) return whole.format(v);
  if (Math.abs(v) >= 1) return tenth.format(v);
  return tiny.format(v);
}

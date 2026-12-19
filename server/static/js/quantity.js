// 量と数の書き方（W-343・UI-116）。サーバーの hakoniwa_core.units.quantity_text と同じ決まり:
// 10 以上は整数に四捨五入して三桁区切り、10 未満は小数第 1 位まで（末尾の .0 は付けない）。
// 四捨五入で 0 になってしまう小さな量（0.04 トンなど）だけ有効数字 2 桁で書く。

const whole = new Intl.NumberFormat("ja-JP", { maximumFractionDigits: 0 });
const tenth = new Intl.NumberFormat("ja-JP", { maximumFractionDigits: 1 });
const tiny = new Intl.NumberFormat("ja-JP", { maximumSignificantDigits: 2 });

/** 量（トン・個・MWh・人など）の数を文字にする。数でなければ "-"。 */
export function formatQuantity(value) {
  if (value == null || value === "" || !Number.isFinite(Number(value))) return "-";
  const v = Number(value);
  if (v === 0) return "0";
  if (Math.abs(v) >= 10 || Number.isInteger(v)) return whole.format(v);
  if (Math.abs(v) >= 0.05) return tenth.format(v);
  return tiny.format(v);
}

// 運賃: 陸のマスごとに、拠点（首都と大きな町）まで運ぶときの運賃。高いマスほど濃い赤。
// 計算が重いので、選んだときだけ地図の API に ?freight=1 を付けて読む（query と fields）。
// 単位は freight_unit が決める。"rate" は運賃の率（拠点まで運べないマスは上限 freight_max の率）、"ton" は
// 荷 1 トンを運ぶ運賃（game.yaml の freight.weight が入のとき。上限はなく、拠点まで運べないマスは null）。
// 率の上限に比べるとどのマスも薄くなるので、この島でいちばん高いマスを最も濃くする。
// 棒の高さも同じ物差しで、運賃に比例させる（UI-79）。
import { formatQuantity } from "../../quantity.js";
import { BARS } from "./bars.js";
import { heat } from "./scale.js";

/** 拠点まで運べるマス（上限に届かないマス）のうち、いちばん高い運賃。1 トンの運賃は 1 より小さい
 * こともある。 */
function highest(map) {
  const max = map.freight_max || Infinity;
  return Math.max(0, ...map.freight.filter((r) => r != null && r < max));
}

/** 色と棒の物差し（初めて使うときに求めておく）。どのマスも 0 の島では、0 で割らないように 1。 */
function topRate(map) {
  if (map._freightTop == null) map._freightTop = highest(map) || 1;
  return map._freightTop;
}

const byTon = (map) => map?.freight_unit === "ton";

/** 荷 1 トンの運賃の説明。棒では拠点（0）と陸でつながらないマスの見分けが付かないので、色のないマスの
 * 意味は塗り分けのときだけ書き、棒のときは物差しの文（scale）に書く。 */
function tonLegend(map, mode) {
  const about = interpolate(
    gettext("荷 1 トンを拠点（首都・大きな町・動いている港）まで運ぶ運賃（売り手と買い手の合計）です。この島でいちばん高いマスは %(top)s です。低いマスほど運賃が安く、重い荷を扱う施設ほど差が出ます。"),
    { top: formatQuantity(highest(map)) },
    true,
  );
  if (mode === BARS) return about;
  return `${about} ${gettext("赤が濃いマスほど高く、色のないマスは拠点まで陸でつながっていません。")}`;
}

export default {
  id: "freight",
  label: gettext("運賃"),
  legend: (map, mode) =>
    byTon(map)
      ? tonLegend(map, mode)
      : gettext("拠点（首都と大きな町）まで運ぶときの運賃の率です。赤が濃いマスほど高く、この島でいちばん高いマスを最も濃くしています。"),
  scale: (map) =>
    byTon(map)
      ? gettext("棒の高さは運賃に比例し、この島でいちばん高いマスを最も高くしています。拠点のマス（運賃 0）と、拠点まで陸でつながらないマスには棒が立ちません。見分けるには「棒で表示」を外してください。")
      : gettext("棒の高さは運賃の率に比例し、この島でいちばん高いマスを最も高くしています。"),
  query: "freight=1",
  fields: ["freight", "freight_max", "freight_unit"],
  color(map, i) {
    const rate = map.freight?.[i];
    if (rate == null) return null;
    return heat(rate / topRate(map), 0);
  },
  height(map, i) {
    const rate = map.freight?.[i];
    if (rate == null) return null;
    return Math.min(1, rate / topRate(map));
  },
};

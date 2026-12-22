// 運賃: 陸のマスごとに、拠点（首都と大きな町）まで運ぶときの運賃。高いマスほど濃い赤。
// 計算が重いので、選んだときだけ地図の API に ?freight=1 を付けて読む（query と fields）。
// 単位は freight_unit が決める。"rate" は運賃の率（拠点まで運べないマスは上限 freight_max の率）、"ton" は
// 荷 1 トンを運ぶ運賃（game.yaml の freight.weight が入のとき。上限はなく、拠点まで運べないマスは null）。
// 率の上限に比べるとどのマスも薄くなるので、この島でいちばん高いマスを最も濃くする。
// 棒の高さも同じ物差しで、運賃に比例させる（UI-79）。
import { heat } from "./scale.js";

/** 拠点まで運べるマスのうち、いちばん高い運賃（初めて使うときに求めておく）。 */
function topRate(map) {
  if (map._freightTop == null) {
    // 上限に届かない（拠点まで運べる）マスのうちいちばん高い率
    const max = map.freight_max || Infinity;
    map._freightTop = Math.max(1, ...map.freight.filter((r) => r != null && r < max));
  }
  return map._freightTop;
}

const byTon = (map) => map?.freight_unit === "ton";

export default {
  id: "freight",
  label: "運賃",
  legend: (map) =>
    byTon(map)
      ? gettext("荷 1 トンを拠点（首都・大きな町・動いている港）まで運ぶ運賃です。赤が濃いマスほど高く、この島でいちばん高いマスを最も濃くしています。色のないマスは、拠点まで陸でつながっていません。")
      : "拠点（首都と大きな町）まで運ぶときの運賃の率です。赤が濃いマスほど高く、この島でいちばん高いマスを最も濃くしています。",
  scale: (map) =>
    byTon(map)
      ? gettext("棒の高さは運賃に比例し、この島でいちばん高いマスを最も高くしています。")
      : "棒の高さは運賃の率に比例し、この島でいちばん高いマスを最も高くしています。",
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

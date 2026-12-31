// 地図に重ねて表示する情報の一覧。新しい重ね方は、このフォルダにファイルを1つ足してここに並べる。
// 各モジュールは { id, label, color(map, i, defs) } を持つ。color は色の文字列か null（塗らない）。
// legend（選んだときに出す説明）、query と fields（選んだときだけ地図の API に query を付けて読み、
// その fields を地図のデータに足す）も持てる。legend と scale は、地図のデータや表し方（棒か塗り分けか）で
// 文が変わるなら (map, mode) を受け取る関数でもよい（運賃）。
// 建物の値を表す重ね方（人口・幸福度・電力・工事中）は building(map, i, defs, f) も持ち、塗り分けのとき
// 建物のあるマスでは土地でなく建物をその色に染める（C6。12-04 本人）。土地の値（汚染・区域・インフラの
// 整備度・運賃）は building を持たず、土地を塗る。
// 量のある重ね方は height(map, i, defs)（0〜1 の棒の高さ。null や 0 は棒を立てない）と scale（高さの物差しを
// 凡例に書く文）も持ち、棒（UI-79。bars.js）で描ける。height のない重ね方（区域・工事中）は塗り分けだけ。

import freight from "./freight.js";
import happiness from "./happiness.js";
import health from "./health.js";
import { infraOverlays } from "./infra.js";
import pollution from "./pollution.js";
import population from "./population.js";
import power from "./power.js";
import works from "./works.js";
import zone from "./zone.js";

export const overlays = [population, happiness, power, pollution, zone];

/** 定義データから作る重ね方（インフラの種類ごと）も含めた一覧。医療は、病院のある世界だけ。 */
export function overlayList(defs) {
  const care = Object.values(defs.facilities || {}).some((f) => f.health) ? [health] : [];
  return [...overlays, ...care, ...infraOverlays(defs), freight, works];
}

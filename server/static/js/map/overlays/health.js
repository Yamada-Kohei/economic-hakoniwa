// 医療（PO-76・UI-145）: 住む人のうち病院の医療が届いた割合（届いていれば緑、届かなければ赤）。
// 棒は、届いていない人の多さ: 人の多い所に病院を建てると届く人が増えるので、割合でなく人数を高さに
// する（この島でいちばん多いマスを最も高く）。病院の出たり入ったりで数え直す値なので、選んだときだけ
// 地図の API に ?health=1 を付けて読む（query と fields）。病院のない世界（切り替えが切）では並べない。
import { goodBad } from "./scale.js";

/** マス i の、医療の届いていない人の数。 */
function missing(map, i) {
  const reached = map.health?.[i];
  return reached == null ? 0 : (map.population[i] * (100 - reached)) / 100;
}

/** 棒の物差し（初めて使うときに求めておく）。どのマスにも届いていれば、0 で割らないように 1。 */
function top(map) {
  if (map._healthTop == null) map._healthTop = map.population.reduce((most, _, i) => Math.max(most, missing(map, i)), 0) || 1;
  return map._healthTop;
}

export default {
  id: "health",
  label: gettext("医療の届いた割合"),
  legend: gettext("病院の医療が届いた人の割合です。緑は届いていて、赤は届いていません。人の住まないマスには色を付けません。"),
  scale: gettext("棒の高さは医療の届いていない人の数に比例し、この島でいちばん多いマスを最も高くしています。届いているマスには棒を立てません。"),
  query: "health=1",
  fields: ["health"],
  color(map, i) {
    const reached = map.health?.[i];
    return reached == null ? null : goodBad(reached / 100);
  },
  // 人の住む所の値なので、住宅の建物を染める（C6）
  building(map, i) {
    const reached = map.health?.[i];
    return reached == null ? null : goodBad(reached / 100);
  },
  height(map, i) {
    const people = missing(map, i);
    return people > 0 ? people / top(map) : null;
  },
};

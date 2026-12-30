// 幸福度: 低いマスは赤、高いマスは緑。棒の高さは幸福度に比例する（UI-79）。
import { goodBad } from "./scale.js";

const overlay = {
  id: "happiness",
  label: gettext("幸福度"),
  scale: gettext("棒の高さは幸福度に比例し、100 で最も高くなります。"),
  color(map, i) {
    const h = map.happiness[i];
    if (h === null || h === undefined) return null;
    return goodBad(h / 100);
  },
  // 幸福度は住民の値なので、住宅の建物を染める（C6）
  building(map, i, defs) {
    return overlay.color(map, i, defs);
  },
  height(map, i) {
    const h = map.happiness[i];
    if (h === null || h === undefined) return null;
    return h / 100;
  },
};

export default overlay;

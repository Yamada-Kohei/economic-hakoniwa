// 工事中: インフラの工事の列に並んだマス（橙）と、建設中の施設のマス（赤）。
const SITE = "hsla(0, 80%, 50%, 0.6)";

export default {
  id: "works",
  label: gettext("工事中"),
  legend: gettext("橙はインフラの工事の列に並んだマス、赤は建設中の施設のマスです。"),
  color(map, i) {
    if (!map._works) {
      // 初めて塗るときに、マスの位置の組を作っておく（地図を読み直すと作り直す）
      const n = map.size;
      map._works = {
        queued: new Set((map.infra_queue || []).map(([, x, y]) => y * n + x)),
        sites: new Set((map.facilities || []).filter((f) => !f.built).map((f) => f.y * n + f.x)),
      };
    }
    if (map._works.sites.has(i)) return SITE;
    if (map._works.queued.has(i)) return "hsla(30, 95%, 50%, 0.6)";
    return null;
  },
  // 建設中の施設は、工事の絵そのものを赤く染める（C6）。インフラの工事の列は土地に塗る
  building(map, i, defs, f) {
    return f && !f.built ? SITE : null;
  },
};

// 描画: 奥のマスから手前のマスへ（x + y の小さい順に）描き、高いものが奥を自然に隠すようにする。
// 重ね表示の棒（UI-79）は島を描いたあとにもう一度奥から手前へ描き、建物に隠れず、半透明で奥の棒も透けて見える。

import { detailLevel, isSmokeSource, phaseFor, SMOKE_CYCLE, SMOKE_PEAK_ALPHA, SMOKE_RGB, smokePuffs } from "./anim.js";
import { barPixels, barsBackToFront, drawsBars, solidColor } from "./overlays/bars.js";
import { CHANGE_COLORS } from "./changes.js";
import { drawMassifTile, massifTiles } from "./massif.js";
import { lift, tileToWorld } from "./projection.js";
import { drawSprite, drawTinted } from "./sprites.js";

/**
 * 島を描く。
 * options: selected（選んだマス {x, y}）、marked（印を付けるマスの Set "x,y"）、
 *          changeMarks（前のターンから変わったマスの Map "x,y" → 種類。changes.js）、
 *          overlay（重ねて表示する情報。overlays/ のモジュール）、
 *          overlayMode（"bars" で量のある重ね表示を棒にする。ほかは塗り分け。UI-79。塗り分けのとき、
 *                       建物を染める重ね表示（overlay.building）は建物のあるマスで土地でなく建物を染める。C6）、
 *          sprites（sprites.js の loadSprites が返す絵。施設の絵がないものは描かない）、
 *          flag（その国の旗の画像 { img, w, h }。sprites.js の loadFlag が返す。
 *                あれば首都のマスと、絵に旗の位置（flag_anchor）のある施設に小さく立てる。C3）、
 *          smoke（煙を出すか。案1）、animTime（アニメの時刻（秒）。anim.js）、
 *          light（軽量モード。煙を静止した姿で出す。案47）、
 *          glow（変化マスの光の強さ 0〜1。初回表示で一度だけ。案3 の動き）
 *          ships（停泊中の船の置き場所。ships.js の placeShips が返す "x,y" → 船の並び）
 *          stopMarks（false で止まった施設の印を出さない。既定は出す。drawStopped）
 */
export function drawIsland(ctx, map, defs, view, options = {}) {
  const theme = defs.theme;
  const { width, height } = ctx.canvas;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.setTransform(view.scale * view.dpr, 0, 0, view.scale * view.dpr, view.offsetX * view.dpr, view.offsetY * view.dpr);

  const sprites = options.sprites || new Map();
  const bars = drawsBars(options.overlay, options.overlayMode);
  const fill = options.overlay && !bars ? options.overlay : null;
  const n = map.size;
  const facilityAt = new Map();
  for (const f of map.facilities || []) facilityAt.set(f.y * n + f.x, f);
  const unitsAt = new Map();
  // 反乱軍の位置は持ち主だけ。通常の部隊とまとめて、同じマスでは印をずらす。
  const rebels = map.mine ? (map.civil_war?.groups || []).map((g) => ({ ...g, army: "rebels", rebel: true })) : [];
  for (const u of [...(map.units || []), ...rebels]) {
    const i = u.y * n + u.x;
    unitsAt.set(i, [...(unitsAt.get(i) || []), u]);
  }
  // 連なった山は一つの山に描く（massif.js）。絵を使うときだけ（絵なしの色の箱はこれまでどおり）
  const massifs = sprites.has("terrain/mountain") ? massifTiles(map, defs, facilityAt) : null;
  const stopped = [];

  for (let s = 0; s <= 2 * (n - 1); s++) {
    for (let x = Math.max(0, s - n + 1); x <= Math.min(s, n - 1); x++) {
      const y = s - x;
      const i = y * n + x;
      const terrain = map.terrain[i];
      const colors = theme.terrain[terrain] || theme.fallback;
      const h = lift(defs.terrain[terrain]?.height ?? 0, theme);
      const { px, py } = tileToWorld(x, y, theme);
      const f = facilityAt.get(i);
      // 施設のあるマスは地形の絵（木や山）を描かず、上面の色だけにする。施設の絵と重ならないように
      const massif = massifs?.tiles.get(i);
      const site = massifs?.sites.get(i);
      // 選んだマスの手前に立つ山は半分透かし、裏のマスが見えるようにする（12-04 本人「ちょっと透かして」）
      const ghost = terrain === MASSIF_GHOST_TERRAIN && coversSelected(options.selected, x, y);
      const tileSprite = f || massif ? null : terrainSprite(sprites, terrain, x, y);
      drawBlock(ctx, px, py, h, colors, theme, ghost ? null : tileSprite);
      if (ghost) {
        drawGhost(ctx, (c) => {
          if (tileSprite) drawSprite(c, tileSprite, px, py - h + theme.tile_height);
          if (massif) drawMassifTile(c, massif, x, y, px, py - h, theme);
        }, px, py - h, theme);
      } else if (massif) drawMassifTile(ctx, massif, x, y, px, py - h, theme);
      // 山塊の中に建つ施設は中腹の平らな所に建てる。このマスの印や施設はその高さに描く
      if (site) drawMassifTile(ctx, site.cluster, x, y, px, py - h, theme);
      const top = py - h - (site?.lift || 0);
      drawFallout(ctx, map.fallout?.[i], sprites.get("overlay/contaminated"), px, top, theme);
      // 建物を染める重ね表示（overlay.building。人口・幸福度など。C6）は、建物のあるマスでは土地を塗らず
      // 建物を染める。建物の色がない（電力の重ね表示で住民のいない施設など）マスは土地を塗る
      const tint = fill && f && fill.building ? fill.building(map, i, defs, f) : null;
      if (fill && !tint) {
        const color = fill.color(map, i, defs);
        if (color) {
          ctx.fillStyle = color;
          diamondPath(ctx, px, top, theme.tile_width / 2, theme.tile_height / 2);
          ctx.fill();
        }
      }
      if (map.zone?.[i] === "no_development") drawHatch(ctx, px, top, theme);
      // 区域の指定（工業団地・オフィス街・商業地）: まだ何も建っていないマスに柵と看板（docs/map-art.md）
      if (!f && ZONE_LOTS.has(map.zone?.[i])) drawOverlay(ctx, sprites.get(`overlay/zone_${map.zone[i]}`), px, top, theme);
      // 送電線は建物のないマスだけ（C5）
      if (map.power_line?.[i] && !facilityAt.has(i)) drawPowerLine(ctx, map, defs, x, y, px, top, facilityAt, sprites);
      const shipsHere = options.ships?.get(`${x},${y}`);
      if (shipsHere) drawShips(ctx, shipsHere, px, top, theme, sprites);
      // 陣地（塹壕）: 奥の2辺を施設・住宅より先に、手前の2辺をあとに描く（docs/map-art.md）
      const trench = map.trench?.[i];
      if (trench) drawOverlay(ctx, sprites.get("overlay/trench_back"), px, top, theme);
      if (f) {
        const building = drawFacility(ctx, f, map, defs, px, top, theme, sprites, options.flag, tint);
        // 止まった印は島を描き終えてから描く（手前のマスの建物や山に隠れないように）
        if (f.built && f.stopped && options.stopMarks !== false) stopped.push({ f, px, top, building });
      }
      // 首都のマスに建物がないときは、地面に直接旗を立てる
      if (!f && options.flag && map.capital && map.capital[0] === x && map.capital[1] === y) {
        drawCapitalFlag(ctx, options.flag, px, top + theme.tile_height / 2, theme);
      }
      // 煙は施設と同じ奥行きの位置で描く。島を描き終えてからまとめて描くと、
      // 手前の建物の上にも煙がかぶって見えた（重なり順の直し）
      if (options.smoke && f && isSmokeSource(f, defs)) {
        drawFacilitySmoke(ctx, f, map, defs, view, options, px, top);
      }
      if (f?.hidden && map.mine) drawUnderground(ctx, px, top, theme, options.undergroundLabel || "");
      if (trench) drawOverlay(ctx, sprites.get("overlay/trench_front"), px, top, theme);
      if (map.occupied?.[i]) {
        if (map.occupied[i] === -1) {
          ctx.fillStyle = "rgba(190, 35, 55, 0.35)";
          diamondPath(ctx, px, top, theme.tile_width / 2, theme.tile_height / 2);
          ctx.fill();
          outlineTop(ctx, px, top, theme, "#b51f38");
        } else if (sprites.has("overlay/occupied")) drawOverlay(ctx, sprites.get("overlay/occupied"), px, top, theme);
        else outlineTop(ctx, px, top, theme, "#c34b38");
      }
      if (unitsAt.has(i)) drawUnits(ctx, unitsAt.get(i), px, top, theme, sprites);
      const changeKind = options.changeMarks?.get(`${x},${y}`);
      if (changeKind) {
        drawChangeMark(ctx, changeKind, px, top, theme, options.glow || 0, detailLevel(view.scale));
      }
    }
  }
  if (bars) drawBars(ctx, map, defs, options.overlay, massifs);
  for (const m of stopped) drawStopped(ctx, m.f, defs, m.px, m.top, theme, sprites, m.building);
  // 印を付けたマスと選んだマスは、島と棒を描き終えてから一番上に描く。マスごとに描くと、手前のマスの
  // 山（連なった山は手前のマスにもはみ出す）や建物・木に上から塗られて、どこを選んだのか見えなかった
  for (const key of options.marked || []) {
    const [mx, my] = String(key).split(",").map(Number);
    if (inside(map, mx, my)) outlineTop(ctx, tileToWorld(mx, my, theme).px, tileTop(map, defs, mx, my, massifs), theme, "#ff5722");
  }
  const sel = options.selected;
  if (sel && inside(map, sel.x, sel.y)) {
    drawSelection(ctx, tileToWorld(sel.x, sel.y, theme).px, tileTop(map, defs, sel.x, sel.y, massifs), theme, view.scale);
  }
}

// 選んだマスを隠す山を透かす: 選んだマスと同じ列か手前（x + y が同じか大きい）で、画面の横の位置が近く、
// 山の高さ（上限 95 ピクセル。massif.js の PEAK_MAX）ぶん手前までのマス
const MASSIF_GHOST_TERRAIN = "mountain";
const GHOST_ALPHA = 0.35;
const GHOST_ROWS = 7; // 手前へ何列まで（1 列で上面の高さの半分 16 ピクセルずつ下がる）
const GHOST_SPREAD = 1; // 横へ（x − y の差で）どこまで。2 だと横に外れた山まで透けた

export function coversSelected(sel, x, y) {
  if (!sel) return false;
  const ds = x + y - (sel.x + sel.y);
  return ds >= 0 && ds <= GHOST_ROWS && Math.abs(x - y - (sel.x - sel.y)) <= GHOST_SPREAD;
}

const GHOST_RISE = 140; // 透かす絵がマスの上面から上へ出る高さの見込み（山の頂上 95 と木。世界のピクセル）
const ghostLayers = new WeakMap();

/** 透かす絵を一度別の canvas に描く。ブラウザでないとき（試験）は null。 */
function ghostCanvas(ctx) {
  if (typeof document === "undefined" || !ctx.canvas?.ownerDocument) return null;
  let layer = ghostLayers.get(ctx.canvas);
  if (!layer) {
    layer = document.createElement("canvas");
    ghostLayers.set(ctx.canvas, layer);
  }
  if (layer.width !== ctx.canvas.width) layer.width = ctx.canvas.width;
  if (layer.height !== ctx.canvas.height) layer.height = ctx.canvas.height;
  return layer;
}

/**
 * paint で描く絵（そのマスの山）を半透明で重ねる。三角形を 1 枚ずつ透かすと継ぎ目と裏の面が網目に見えるので、
 * 別の canvas に普通に描いてから、そのマスの範囲だけをまとめて透かして写す。
 */
function drawGhost(ctx, paint, px, top, theme) {
  const layer = ghostCanvas(ctx);
  if (!layer) {
    ctx.globalAlpha = GHOST_ALPHA;
    paint(ctx);
    ctx.globalAlpha = 1;
    return;
  }
  const m = ctx.getTransform();
  const hw = theme.tile_width / 2 + 4;
  const x0 = Math.max(0, Math.floor(m.a * (px - hw) + m.e));
  const x1 = Math.min(layer.width, Math.ceil(m.a * (px + hw) + m.e));
  const y0 = Math.max(0, Math.floor(m.d * (top - GHOST_RISE) + m.f));
  const y1 = Math.min(layer.height, Math.ceil(m.d * (top + theme.tile_height + 4) + m.f));
  if (x1 <= x0 || y1 <= y0) return;
  const g = layer.getContext("2d");
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.clearRect(x0, y0, x1 - x0, y1 - y0);
  g.setTransform(m);
  paint(g);
  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalAlpha = GHOST_ALPHA;
  ctx.drawImage(layer, x0, y0, x1 - x0, y1 - y0, x0, y0, x1 - x0, y1 - y0);
  ctx.restore();
}

function inside(map, x, y) {
  return Number.isInteger(x) && Number.isInteger(y) && x >= 0 && y >= 0 && x < map.size && y < map.size;
}

/** マスの上面のひし形の上の頂点の高さ（世界の座標）。山塊の中の施設は中腹の平らな所。 */
function tileTop(map, defs, x, y, massifs) {
  const i = y * map.size + x;
  const { py } = tileToWorld(x, y, defs.theme);
  return py - lift(defs.terrain[map.terrain[i]]?.height ?? 0, defs.theme) - (massifs?.sites.get(i)?.lift || 0);
}

// 選んだマスの印の色（明るい黄色を暗い縁取りで囲み、草地・森・雪・砂のどれの上でも見えるように）
const SELECT_COLOR = "#ffeb3b";
const SELECT_FILL = "rgba(255, 235, 59, 0.28)";
const SELECT_EDGE = "rgba(20, 20, 20, 0.85)";
const SELECT_PIN_RISE = 34; // 下向きの矢印の先がマスの上面の真ん中からどれだけ上か（世界のピクセル）

/**
 * 選んだマス: 上面のひし形を薄い黄色で塗って太い黄色の枠（外側に暗い縁取り）で囲み、真上に下向きの矢印を立てる。
 * 高い建物や山の陰になっても、矢印と枠が一番上に描かれるので見える。線の太さは縮めても細くなりすぎないよう
 * 画面の倍率で補う。
 */
export function drawSelection(ctx, px, top, theme, scale = 1) {
  const hw = theme.tile_width / 2;
  const hh = theme.tile_height / 2;
  const k = 1 / Math.max(0.35, Math.min(scale || 1, 2)); // 画面のピクセルでおよそ同じ太さにする
  ctx.save();
  ctx.lineJoin = "round";
  diamondPath(ctx, px, top, hw, hh);
  ctx.fillStyle = SELECT_FILL;
  ctx.fill();
  ctx.strokeStyle = SELECT_EDGE;
  ctx.lineWidth = 5 * k;
  ctx.stroke();
  ctx.strokeStyle = SELECT_COLOR;
  ctx.lineWidth = 2.5 * k;
  ctx.stroke();
  // マスの真ん中の真上に、下を指す矢印（ピン）
  const cy = top + hh;
  const tip = cy - SELECT_PIN_RISE * Math.min(1, k * 1.2);
  const w = 10 * k;
  const head = 13 * k;
  const stem = 12 * k;
  ctx.beginPath();
  ctx.moveTo(px, tip);
  ctx.lineTo(px + w, tip - head);
  ctx.lineTo(px + w * 0.4, tip - head);
  ctx.lineTo(px + w * 0.4, tip - head - stem);
  ctx.lineTo(px - w * 0.4, tip - head - stem);
  ctx.lineTo(px - w * 0.4, tip - head);
  ctx.lineTo(px - w, tip - head);
  ctx.closePath();
  ctx.strokeStyle = SELECT_EDGE;
  ctx.lineWidth = 2.5 * k;
  ctx.stroke();
  ctx.fillStyle = SELECT_COLOR;
  ctx.fill();
  ctx.restore();
}

// 棒の透け具合（上面と側面）。側面は黒を重ねて暗くし、角柱に見せる
const BAR_TOP_ALPHA = 0.7;
const BAR_SIDE_ALPHA = 0.55;
const BAR_SHADE_LEFT = "rgba(0, 0, 0, 0.18)";
const BAR_SHADE_RIGHT = "rgba(0, 0, 0, 0.36)";
const BAR_EDGE = "rgba(0, 0, 0, 0.45)";
const BAR_FOOT = 0.55; // 棒の足元の大きさ（マスに対する割合）。周りの地面と隣の棒が見えるように

/**
 * 重ね表示の棒: マスの上面の真ん中に、高さを重ね表示ごとの物差し（height）で決めた半透明の角柱を立てる。
 * 奥から手前へ描くので、手前の高い棒が奥の棒を覆っても、半透明なので奥の棒が透けて見える。
 * 選んだマスの印は drawIsland が棒のあとに描く。
 */
function drawBars(ctx, map, defs, overlay, massifs) {
  const theme = defs.theme;
  const hw = (theme.tile_width / 2) * BAR_FOOT;
  const hh = (theme.tile_height / 2) * BAR_FOOT;
  ctx.save();
  ctx.lineWidth = 0.75;
  ctx.strokeStyle = BAR_EDGE;
  for (const { x, y, i, value } of barsBackToFront(map, overlay, defs)) {
    const color = solidColor(overlay.color(map, i, defs) || "hsl(0, 0%, 50%)");
    const { px, py } = tileToWorld(x, y, theme);
    const ground = py - lift(defs.terrain[map.terrain[i]]?.height ?? 0, theme) - (massifs?.sites.get(i)?.lift || 0);
    // 足元のひし形の上の頂点（マスの真ん中に置く）と、棒の上面の上の頂点
    const base = ground + theme.tile_height / 2 - hh;
    const top = base - barPixels(value, theme);
    ctx.globalAlpha = BAR_SIDE_ALPHA;
    sides(ctx, px, top, base, hw, hh, color, color);
    sides(ctx, px, top, base, hw, hh, BAR_SHADE_LEFT, BAR_SHADE_RIGHT);
    ctx.globalAlpha = BAR_TOP_ALPHA;
    ctx.fillStyle = color;
    diamondPath(ctx, px, top, hw, hh);
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    for (const dx of [-hw, 0, hw]) {
      const dy = dx === 0 ? 2 * hh : hh;
      ctx.moveTo(px + dx, top + dy);
      ctx.lineTo(px + dx, base + dy);
    }
    ctx.stroke();
  }
  ctx.restore();
}

/** 1 点を超えてもなめらかに濃くする。表示の透明度であり、ゲームの数値ではない。 */
export function falloutOpacity(value) {
  return value > 0 ? 0.15 + 0.8 * value / (value + 3) : 0;
}
function drawFallout(ctx, value, sprite, px, top, theme) {
  const opacity = falloutOpacity(value);
  if (!opacity) return;
  ctx.save();
  ctx.globalAlpha = opacity;
  if (sprite) drawOverlay(ctx, sprite, px, top, theme);
  else {
    ctx.fillStyle = "#9a8d30";
    diamondPath(ctx, px, top, theme.tile_width / 2, theme.tile_height / 2);
    ctx.fill();
  }
  ctx.restore();
}
function drawUnderground(ctx, px, top, theme, label) {
  ctx.save();
  ctx.font = "bold 9px sans-serif";
  ctx.textAlign = "center";
  const y = top + theme.tile_height * 0.8;
  const width = Math.max(22, ctx.measureText(label).width + 6);
  ctx.fillStyle = "#283b4b";
  ctx.fillRect(px - width / 2, y - 9, width, 12);
  ctx.fillStyle = "#fff";
  ctx.fillText(label, px, y);
  ctx.restore();
}

/** マスいっぱいの重ねる絵（overlay/）。基準点を上面のひし形の下の頂点に合わせる。 */
// 柵と看板の絵を描く区域（overlay/zone_<区域>）
const ZONE_LOTS = new Set(["industrial", "office", "commercial"]);

function drawOverlay(ctx, sprite, px, top, theme) {
  if (sprite) drawSprite(ctx, sprite, px, top + theme.tile_height);
}

const OWN_RING = "#ffca28"; // 自国の部隊の印の下の輪（site.css の自国の区画の縁の色）

/**
 * 部隊の印（unit/<種類>）をマスの真ん中に立て、下に国の色の輪を描く。絵は国によらず同じ。
 * 絵がない種類は輪だけ。1 マスに複数いるときは横にずらす。
 */
function drawUnits(ctx, units, px, top, theme, sprites) {
  const hw = theme.tile_width / 5;
  const hh = theme.tile_height / 5;
  const cy = top + theme.tile_height / 2;
  units.forEach((u, k) => {
    const x = px + (k - (units.length - 1) / 2) * theme.tile_width * 0.22;
    ctx.strokeStyle = u.rebel ? "#b51f38" : OWN_RING;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.ellipse(x, cy, hw, hh, 0, 0, Math.PI * 2);
    ctx.stroke();
    const sprite = sprites.get(`unit/${u.army}`);
    if (sprite) drawSprite(ctx, sprite, x, cy + hh / 2);
    if (u.rebel) {
      ctx.save();
      ctx.font = "bold 9px sans-serif";
      ctx.textAlign = "center";
      const label = String(u.soldiers);
      const width = ctx.measureText(label).width + 6;
      ctx.fillStyle = "#92222a";
      ctx.fillRect(x - width / 2, cy + hh, width, 12);
      ctx.fillStyle = "#fff";
      ctx.fillText(label, x, cy + hh + 9);
      ctx.restore();
    }
  });
}

/**
 * 地形の絵。差分絵（terrain/plain@v2 のように @v<番号> の付いた絵）があれば、マスの座標から
 * 決定的に 1 つ選ぶ（同じマスはいつも同じ絵で、再描画や読み込み直しで変わらない）。
 * 差分絵がなければ名前のままの絵。座標の散らしは単純な整数の混ぜ合わせで、乱数は使わない。
 */
function terrainSprite(sprites, terrain, x, y) {
  const base = `terrain/${terrain}`;
  let count = 1;
  while (sprites.has(`${base}@v${count + 1}`)) count++;
  if (count === 1) return sprites.get(base);
  const hash = ((x * 73856093) ^ (y * 19349663)) >>> 0;
  const pick = hash % count;
  return sprites.get(pick === 0 ? base : `${base}@v${pick + 1}`);
}

/**
 * 停泊中の船（案6 の商船・W-100 の艦隊）: 海マスの真ん中に船の絵（ship/）を浮かべる。
 * 絵がない種類は色の楕円（商船は錆び色、艦隊は灰色）で描く。
 */
function drawShips(ctx, ships, px, top, theme, sprites) {
  const cy = top + theme.tile_height / 2;
  for (const s of ships) {
    const sprite = sprites.get(s.name);
    if (sprite && s.flip) {
      // 左下向きの辺（y 軸）に横付けするときは左右を反転する
      ctx.save();
      ctx.translate(2 * (px + s.dx), 0);
      ctx.scale(-1, 1);
      drawSprite(ctx, sprite, px + s.dx, cy + s.dy);
      ctx.restore();
    } else if (sprite) {
      drawSprite(ctx, sprite, px + s.dx, cy + s.dy);
    } else {
      ctx.save();
      ctx.fillStyle = s.fleet ? "#7e8a94" : "#9c4a2f";
      ctx.beginPath();
      ctx.ellipse(px + s.dx, cy + s.dy, theme.tile_width / 8, theme.tile_height / 8, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
  }
}

function drawBlock(ctx, px, py, h, colors, theme, sprite) {
  const hw = theme.tile_width / 2;
  const hh = theme.tile_height / 2;
  const top = py - h;
  if (h > 0) sides(ctx, px, top, py, hw, hh, colors.left, colors.right);
  if (sprite) {
    // 地形の絵は上面（とそこから上に出る木や岩）。側面は色で描く
    drawSprite(ctx, sprite, px, top + 2 * hh);
    return;
  }
  ctx.fillStyle = colors.top;
  diamondPath(ctx, px, top, hw, hh);
  ctx.fill();
}

/**
 * 施設の絵の名前。住宅は住宅地の段階ごと。作り方や段階で絵を分ける施設は lookSprite の絵。
 * 首都の官庁は、体制で決まる建物の組み合わせの絵
 * （capital/議事堂-王宮 など。map.capital_buildings を軸の順に "-" でつなぐ）、なければ capital/ の絵。
 * 複数パターンのある絵（theme.sprite_variants）は、施設の look（建てた時に決まる番号）でパターンを選ぶ。
 */
export function facilitySprite(f, defs, map, isCapital, sprites, theme) {
  if (!f.built) {
    // 工事中は施設の種類の絵（theme.construction_looks。農場は畑、鉱山は岩の斜面、港は岸壁の工事）
    const look = theme?.construction_looks?.[f.kind];
    return (look && sprites.get(`construction@${look}`)) || sprites.get("construction");
  }
  if (f.kind === defs.housing) {
    const level = defs.settlements[f.level] ? f.level : Object.keys(defs.settlements)[0];
    const key = `housing/${level}`;
    const pattern = variantMark(theme, key, f.look);
    return (pattern && sprites.get(`${key}${pattern}`)) || sprites.get(key);
  }
  const name = defs.facilities[f.kind]?.sprite || f.kind;
  if (!isCapital) {
    return coastalSprite(f, defs, map, name, sprites, theme) || lookSprite(f, defs, map, theme, name, sprites)
      || sprites.get(`facility/${name}`);
  }
  const buildings = defs.facilities[f.kind]?.category === "admin" ? map.capital_buildings || [] : [];
  const regime = buildings.length ? sprites.get(`capital/${buildings.join("-")}`) : null;
  return regime || sprites.get(`capital/${name}`) || sprites.get(`facility/${name}`);
}

/**
 * 複数パターンの絵の印（docs/map-art.md「複数パターン」）。theme.sprite_variants に、印の付かない名前
 * （facility/trading、facility/trading=planned、housing/city など）→ パターンの数（パターン 1 を含む）を書く。
 * パターンは施設の look（地図の API が返す、建てた時に決まって変わらない番号）から look % 数 + 1 で選び、
 * パターン 1 は "" （名前のままの絵）、2 からは "~<番号>"。数が 1 以下か look がなければ ""。
 */
export function variantMark(theme, key, look) {
  const count = theme?.sprite_variants?.[key] || 1;
  if (count <= 1 || !Number.isInteger(look) || look < 0) return "";
  const pattern = (look % count) + 1;
  return pattern > 1 ? `~${pattern}` : "";
}

/**
 * 体制で絵を替える施設の印（theme.regime_looks。施設の sprite → 体制の id の並び）。島の体制
 * （map.regime の軸ごとの値）のどれかが並びにあれば "=<体制の id>"（計画経済の商社 facility/trading=planned）。
 */
function regimeMark(theme, map, name) {
  const wanted = theme?.regime_looks?.[name];
  if (!wanted || !map?.regime) return "";
  const hit = Object.values(map.regime).find((r) => wanted.includes(r));
  return hit ? `=${hit}` : "";
}

/**
 * 作り方・体制・パターン・段階・規模で分けた絵（docs/map-art.md）。theme.sprite_looks の財が作り方の産出か
 * 投入にあれば +<財>（綿の畑・銅の鉱山・油の火力など）、theme.regime_looks の体制なら =<体制>、
 * 複数パターンなら ~<番号>、段階（農場の FM-50）があれば @g<段階>、建て増しの規模（FM-47）が
 * theme.size_tiers の区切りを超えれば @s<段>を、この順に名前の後ろに付ける（facility/department_store~2@s3 など）。
 * 付けられる物を全部付けた名前から順に、後ろの物（規模 → 段階 → パターン → 体制 → 作り方）を外しながら探し、
 * どれもなければ null（名前のままの絵）。パターンは規模より後まで残すので、規模の絵が足りなくても
 * 同じ施設の見た目のパターンは変わらない。
 */
function lookSprite(f, defs, map, theme, name, sprites) {
  const recipe = defs.facilities[f.kind]?.recipes?.[f.recipe];
  const goods = theme?.sprite_looks?.[f.kind] || [];
  const look = recipe ? goods.find((g) => g in recipe.outputs || g in recipe.inputs) : undefined;
  const tier = 1 + (theme?.size_tiers || []).filter((n) => (f.size || 1) >= n).length;
  const regime = regimeMark(theme, map, name);
  const looks = look ? [`+${look}`, ""] : [""];
  const regimes = regime ? [regime, ""] : [""];
  const grades = f.grade ? [`@g${f.grade}`, ""] : [""];
  const sizes = tier > 1 ? [`@s${tier}`, ""] : [""];
  for (const l of looks) {
    for (const r of regimes) {
      const pattern = variantMark(theme, `facility/${name}${l}${r}`, f.look);
      for (const v of pattern ? [pattern, ""] : [""]) {
        for (const g of grades) {
          for (const s of sizes) {
            if (!l && !r && !v && !g && !s) continue;
            const sprite = sprites.get(`facility/${name}${l}${r}${v}${g}${s}`);
            if (sprite) return sprite;
          }
        }
      }
    }
  }
  return null;
}

// 海沿いの施設の絵の向き: 海のあるマスの向きと、その絵の名前に付ける印（docs/map-art.md）。
// 海が手前（右下・左下）の絵は水面と岸壁が見えるので先に選ぶ
const SEA_SIDES = [["", 1, 0], ["@sw", 0, 1], ["@ne", 0, -1], ["@nw", -1, 0]];

/**
 * 海沿いの施設（coastal）は、隣の海のある向きの絵（facility/port@sw など）。なければ null。
 * 向きは SEA_SIDES の優先順で先に決め（パターン 1 の基本絵のある最初の向き）、パターンと建て増しの
 * 規模の段はその向きの中でだけ探す（facility/port~2@sw@s3 → ~2@sw → @sw@s3 → @sw。海が右下なら
 * facility/port~2@s3 など）。優先した向きの段絵が無ければその向きの基本絵に落ち、別の向きの段絵には回らない
 * （段絵やパターンの絵の有無で向きが変わらないようにするため。グラフィック強化 案17・案A）。
 */
function coastalSprite(f, defs, map, name, sprites, theme) {
  if (!defs.facilities[f.kind]?.coastal) return null;
  const n = map.size;
  const tier = 1 + (theme?.size_tiers || []).filter((t) => (f.size || 1) >= t).length;
  const pattern = variantMark(theme, `facility/${name}`, f.look);
  for (const [suffix, dx, dy] of SEA_SIDES) {
    const x = f.x + dx;
    const y = f.y + dy;
    if (x < 0 || y < 0 || x >= n || y >= n) continue;
    if (defs.terrain[map.terrain[y * n + x]]?.land) continue;
    const base = sprites.get(`facility/${name}${suffix}`);
    if (!base) continue;
    for (const v of pattern ? [pattern, ""] : [""]) {
      if (tier > 1) {
        const tiered = sprites.get(`facility/${name}${v}${suffix}@s${tier}`);
        if (tiered) return tiered;
      }
      if (v) {
        const patterned = sprites.get(`facility/${name}${v}${suffix}`);
        if (patterned) return patterned;
      }
    }
    return base;
  }
  return null;
}

/** 施設: 絵で描く。工事中は工事の絵。旗の画像（flag）があれば、首都の建物の上と、絵に国旗の位置
 * （theme.yaml の flag_anchor）の書いてある施設（兵舎・建国記念碑・慰霊碑など。C3）にその国の旗を立てる。
 * tint（重ね表示の色。C6）があれば、建物をその色に染めて描く。
 * 絵がない（まだ読み込み中・絵の置き忘れ）ときは何も描かない。前は色付きの箱で代わりに描いていたが、
 * 12-04 本人「色付きの箱はこれいらない」で廃止した（読み込みの途中に箱が並んでから絵に替わるのが
 * 遅く見える元だった。docs/map-art.md）。首都の旗だけは地面に立てて、首都の場所が分かるようにする。
 * 返すのは描いた絵（止まった印を建物の右上に置くのに使う）。絵がなければ null。 */
function drawFacility(ctx, f, map, defs, px, ground, theme, sprites, flag, tint) {
  const isCapital = map.capital && map.capital[0] === f.x && map.capital[1] === f.y;
  const sprite = facilitySprite(f, defs, map, isCapital, sprites, theme);
  if (!sprite) {
    if (isCapital && f.built && flag) drawCapitalFlag(ctx, flag, px, ground + theme.tile_height / 2, theme);
    return null;
  }
  if (tint) drawTinted(ctx, sprite, px, ground + theme.tile_height, tint);
  else drawSprite(ctx, sprite, px, ground + theme.tile_height);
  if (!f.built || !flag) return sprite;
  if (sprite.flagAnchor) {
    // 絵ごとに決めた旗の位置（theme.yaml の flag_anchor。竿の下端）: 首都の建物は屋根の上、兵舎は練兵場、
    // 記念碑は台座の上。描く位置は絵の基準点（ax, ay）から数える。屋根の上でなく地面や台座に立てる
    // 旗（首都の建物でない施設）は、竿を長くして掲揚台の旗に見せる
    drawCapitalFlag(ctx, flag, px - sprite.ax + sprite.flagAnchor.x,
      ground + theme.tile_height - sprite.ay + sprite.flagAnchor.y, theme,
      isCapital ? ROOF_POLE : theme.tile_height * GROUND_POLE);
  } else if (isCapital) {
    // 首都の建物で位置の書いていない絵: 絵の上の余白ぶん、竿の下端を屋根に少し沈める
    drawCapitalFlag(ctx, flag, px, ground + theme.tile_height - sprite.h + FLAG_SINK, theme);
  }
  return sprite;
}

// 首都の旗の竿の下端を、建物のてっぺんに少し沈める量（ピクセル）
const FLAG_SINK = 3;
// 旗の下に見える竿の長さ。屋根の上の旗はピクセル、地面や台座に立てる旗（兵舎・記念碑）はマスの高さに対する割合
const ROOF_POLE = 3;
const GROUND_POLE = 0.4;

/**
 * 首都の旗を描くときの大きさ。建物の屋根に立つ小旗として、幅はマスの幅の 8 分の 1、縦は画像の縦横比どおり。
 * 背の高い画像はマスの高さの 4 分の 1 までに収め、幅もそれに合わせて縮める。
 * （11-26 本人「もっとずっと小さく」: 最初の版はマスの半分の幅で、建物より目立っていた）
 */
export function capitalFlagSize(flag, theme) {
  let w = theme.tile_width / 8;
  let h = (w * flag.h) / flag.w;
  if (h > theme.tile_height / 4) {
    h = theme.tile_height / 4;
    w = (h * flag.w) / flag.h;
  }
  return { w, h };
}

/**
 * 国旗（首都の建物・兵舎・記念碑）: (x, base) を竿の下端として竿を立て、竿の上から右へ旗を広げる（静止画）。
 * pole は旗の下に見える竿の長さ（ピクセル）。
 * 旗の上下の辺は場面のひし形の右の辺と同じ傾き（右へ行くほどマスの高さ÷幅だけ下がる）にし、
 * 平らな四角のまま貼ったときの、場面から浮いた感じを無くす。旗の後ろに縁は置かない。
 */
export function drawCapitalFlag(ctx, flag, x, base, theme, pole = ROOF_POLE) {
  if (!flag || !flag.w || !flag.h) return;
  const { w, h } = capitalFlagSize(flag, theme);
  const poleTop = base - h - pole;
  ctx.save();
  ctx.translate(x, poleTop);
  ctx.transform(1, theme.tile_height / theme.tile_width, 0, 1, 0, 0);
  ctx.drawImage(flag.img, 0, 0, w, h);
  ctx.restore();
  ctx.save();
  ctx.strokeStyle = "#4a3520";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(x, base);
  ctx.lineTo(x, poleTop);
  ctx.stroke();
  ctx.restore();
}

/**
 * 前のターンから変わったマスの印（案3 の静止版＋案10 の衰退の印）: 種類の色の静止枠と、
 * 上の頂点に色丸＋白い記号。
 * 記号は 建設=＋、撤去=×、段階=◆、衰退=▼（住宅の段階が下がったマス）。
 * 色は changes.js の CHANGE_COLORS（凡例と同じ色）。
 * top はマスの上面の上の頂点。丸は枠の角に重ね、白い縁を付けて建物や地形の絵に埋もれないようにする。
 * 止まった施設の印（建物の右上。drawStopped）とは置く場所を分け、重なっても両方読めるようにする。
 * glow（0〜1、第2波の動き）がある間は、静止枠の外に広がる光の枠を重ねる。
 * 遠く（detail が "far"）では丸と記号を省き、枠だけにする（案46 のズーム別の詳しさ）。
 */
function drawChangeMark(ctx, kind, px, top, theme, glow = 0, detail = "near") {
  const color = CHANGE_COLORS[kind];
  if (!color) return;
  const hw = theme.tile_width / 2;
  const hh = theme.tile_height / 2;
  if (glow > 0) {
    ctx.save();
    ctx.globalAlpha = glow * 0.55;
    ctx.strokeStyle = color;
    ctx.lineWidth = 3;
    diamondPath(ctx, px, top - glow * hh * 0.5, hw + glow * hw * 0.45, hh + glow * hh * 0.45);
    ctx.stroke();
    ctx.restore();
  }
  ctx.strokeStyle = color;
  ctx.lineWidth = 2.5;
  diamondPath(ctx, px, top, hw, hh);
  ctx.stroke();
  if (detail === "far") return;
  const r = Math.max(5, hh * 0.42);
  ctx.beginPath();
  ctx.arc(px, top, r, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.strokeStyle = "#fff";
  ctx.lineWidth = 1.5;
  ctx.stroke();
  const g = r * 0.52;
  ctx.save();
  ctx.strokeStyle = "#fff";
  ctx.fillStyle = "#fff";
  ctx.lineWidth = 2;
  ctx.lineCap = "round";
  ctx.beginPath();
  if (kind === "built") {
    ctx.moveTo(px - g, top);
    ctx.lineTo(px + g, top);
    ctx.moveTo(px, top - g);
    ctx.lineTo(px, top + g);
    ctx.stroke();
  } else if (kind === "removed") {
    ctx.moveTo(px - g, top - g);
    ctx.lineTo(px + g, top + g);
    ctx.moveTo(px + g, top - g);
    ctx.lineTo(px - g, top + g);
    ctx.stroke();
  } else if (kind === "decline") {
    ctx.moveTo(px - g, top - g);
    ctx.lineTo(px + g, top - g);
    ctx.lineTo(px, top + g);
    ctx.closePath();
    ctx.fill();
  } else {
    ctx.moveTo(px, top - g);
    ctx.lineTo(px + g, top);
    ctx.lineTo(px, top + g);
    ctx.lineTo(px - g, top);
    ctx.closePath();
    ctx.fill();
  }
  ctx.restore();
}

/**
 * 建物のてっぺんの y（地図の座標）。絵の上端。絵がまだなければ null（煙を出さない）。
 * drawFacility の置き方に合わせた近似で、煙の出る位置を決めるためだけに使う。
 */
function facilityTopY(f, defs, map, ground, theme, sprites) {
  const isCapital = map.capital && map.capital[0] === f.x && map.capital[1] === f.y;
  const sprite = facilitySprite(f, defs, map, isCapital, sprites, theme);
  return sprite ? ground + theme.tile_height - sprite.h : null;
}

// 煙の粒の絵: 濃さの段ごとに、最初に1枚ずつだけ描いておいて使い回す。
// 粒ごとに放射グラデーションを塗ると重い（実測 #6192: 煙源約40件で1コマ
// 約33ms が粒の塗り）。絵が作れない環境（テスト用の疑似キャンバス等）では
// null を返し、呼び出し側が従来どおり粒ごとに塗る。
const SMOKE_SPRITE_SIZE = 128;
const SMOKE_ALPHA_STEPS = 16;
let smokeSpriteCache = null;

function smokeSprites() {
  if (smokeSpriteCache) return smokeSpriteCache;
  const makeCanvas = () => {
    if (typeof OffscreenCanvas !== "undefined") return new OffscreenCanvas(SMOKE_SPRITE_SIZE, SMOKE_SPRITE_SIZE);
    if (typeof document !== "undefined") {
      const c = document.createElement("canvas");
      c.width = SMOKE_SPRITE_SIZE;
      c.height = SMOKE_SPRITE_SIZE;
      return c;
    }
    return null;
  };
  const half = SMOKE_SPRITE_SIZE / 2;
  const sprites = [];
  for (let k = 0; k < SMOKE_ALPHA_STEPS; k++) {
    const canvas = makeCanvas();
    if (!canvas) return null;
    const g = canvas.getContext("2d");
    if (!g) return null;
    const a = (SMOKE_PEAK_ALPHA * k) / (SMOKE_ALPHA_STEPS - 1);
    const grad = g.createRadialGradient(half, half, 0, half, half, half);
    grad.addColorStop(0, `rgba(${SMOKE_RGB}, ${a})`);
    grad.addColorStop(0.5, `rgba(${SMOKE_RGB}, ${a * 0.72})`);
    grad.addColorStop(1, `rgba(${SMOKE_RGB}, 0)`);
    g.fillStyle = grad;
    g.fillRect(0, 0, SMOKE_SPRITE_SIZE, SMOKE_SPRITE_SIZE);
    sprites.push(canvas);
  }
  smokeSpriteCache = sprites;
  return sprites;
}

/**
 * 煙（案1）: 稼働中の工場・火力発電所の煙突から、粒がもくもくと湧き出して
 * 昇り、広がりながら薄れていく。粒の決め方は anim.js（位相・詳しさ）。
 * 色は一段濃い灰色（anim.js の SMOKE_RGB）。粒の絵は濃さの段ごとに作った
 * ものを drawImage で使い回す（上の smokeSprites）。
 * 描く位置は島の奥から手前への流れの中（drawIsland の施設の直後）で、
 * 手前の建物が煙を隠すようにする。
 * 軽量モード（options.light）では時刻を位相ぶんだけ進めて止め、静止した姿にする。
 */
function drawFacilitySmoke(ctx, f, map, defs, view, options, px, ground) {
  const theme = defs.theme;
  const sprites = options.sprites || new Map();
  const detail = detailLevel(view.scale);
  const topY = facilityTopY(f, defs, map, ground, theme, sprites);
  if (topY === null) return;
  const t = options.light ? phaseFor(f.x, f.y) * SMOKE_CYCLE : options.animTime || 0;
  const puffSprites = smokeSprites();
  for (const puff of smokePuffs(f, t, detail)) {
    const cx = px + puff.dx * theme.tile_width;
    const cy = topY + puff.dy * theme.tile_height;
    const r = Math.max(1.5, puff.r * theme.tile_width);
    if (puffSprites) {
      const k = Math.round((puff.alpha / SMOKE_PEAK_ALPHA) * (SMOKE_ALPHA_STEPS - 1));
      const img = puffSprites[Math.max(0, Math.min(SMOKE_ALPHA_STEPS - 1, k))];
      ctx.drawImage(img, cx - r, cy - r, r * 2, r * 2);
    } else {
      const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
      grad.addColorStop(0, `rgba(${SMOKE_RGB}, ${puff.alpha})`);
      grad.addColorStop(0.5, `rgba(${SMOKE_RGB}, ${puff.alpha * 0.72})`);
      grad.addColorStop(1, `rgba(${SMOKE_RGB}, 0)`);
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.fill();
    }
  }
}

/** 止まっている施設の印（12-05 本人が選んだ案 1「朱の丸札」）。白い縁の朱の丸に、止まった理由の組
 * （電力・原料・人手・お金など）の記号の絵 overlay/stop_<組>（tools/sprites/stop_marks.py）を、建物の
 * 右上に置く。前は建物の真ん中に赤い点を描いていて、建物が隠れ、なぜ止まったかも分からなかった。
 * 止まりかと組はサーバーの理由の表（hakoniwa_core/stops.py）で決めた f.stopped と f.stop を読み、理由の
 * 一覧をここに写さない（W-34）。稼働率 0 で、稼働準備中（W-219）・扱う荷や客に合わせた操業でないもの。
 * 売れ行きに合わせて 0 まで下げて止まった施設（生産停止中（買い注文不足））にも描き、下げても
 * 作り続けている生産調整中には描かない（UI-84）。
 * top はマスのひし形の上の頂点、building は描いた建物の絵（なければ null）。印の高さは建物の絵の上の端から
 * 少し下だが、背の高い建物（煙突など）でもマスの上の頂点より上へ離れすぎないように抑える。
 * 印の絵がない（読み込み中・古いテーマ）ときは、前と同じ赤い点を描く。 */
export function drawStopped(ctx, f, defs, px, top, theme, sprites, building = null) {
  if (f.kind === defs.housing || !f.stopped) return;
  const th = theme.tile_height;
  const mark = sprites?.get(`overlay/stop_${f.stop || "other"}`) || sprites?.get("overlay/stop_other");
  if (!mark) {
    ctx.fillStyle = "#e53935";
    ctx.beginPath();
    ctx.arc(px, top + th / 2, Math.max(2, (th / 2) * 0.35), 0, Math.PI * 2);
    ctx.fill();
    return;
  }
  const roof = building ? top + th - building.ay : top;
  const x = px + theme.tile_width * STOP_MARK_RIGHT;
  const y = Math.max(roof + th * STOP_MARK_BELOW_ROOF, top - th * STOP_MARK_ABOVE_TOP);
  drawSprite(ctx, mark, x, y);
}

// 止まった印の置き場所: マスの真ん中から右へマスの幅の割合、建物の絵の上の端から下へマスの高さの割合、
// 背の高い建物でもマスの上の頂点からマスの高さの割合より上へは出さない
const STOP_MARK_RIGHT = 0.28;
const STOP_MARK_BELOW_ROOF = 0.25;
const STOP_MARK_ABOVE_TOP = 0.375;

// 送電線でつなぐ隣のマスの向き（x が増えると右下、y が増えると左下）
const POWER_DIRS = [[1, 0], [-1, 0], [0, 1], [0, -1]];
// 送電の鉄塔の絵（overlay/pylon。tools/sprites/silhouette.py）の、電線を掛ける所。足元（マスの真ん中の地面）から
// の高さ（絵のピクセル）と、腕木の先の真ん中からの離れ（腕木の向きに 1 マス進む量に対する割合）。上の腕木ほど短い
const PYLON_ARMS = [[21, 0.2], [27, 0.14]];
// 電線のたるみ（絵のピクセル）。鉄塔と鉄塔の真ん中でこれだけ下がる
const WIRE_SAG = 2.5;

/** 送電線でつなぐ隣のマス: 送電網が通っていて、建物のないマスだけ（C5。建物のマスには線を出さない）。 */
function powerLinks(map, x, y, facilityAt) {
  const n = map.size;
  return POWER_DIRS.filter(([dx, dy]) => {
    const nx = x + dx;
    const ny = y + dy;
    if (nx < 0 || ny < 0 || nx >= n || ny >= n) return false;
    const j = ny * n + nx;
    return Boolean(map.power_line[j]) && !facilityAt.has(j);
  });
}

/**
 * 鉄塔の向き: 電線が x の向きにだけ通るマスは腕木が y の向きの絵（overlay/pylon@y）、ほか（y の向き・
 * 曲がり角・分かれ目・ひとつだけのマス）は腕木が x の向きの絵（overlay/pylon）。返すのは腕木の向き。
 */
function pylonAxis(links) {
  const alongX = links.some(([dx]) => dx !== 0);
  const alongY = links.some(([, dy]) => dy !== 0);
  return alongX && !alongY ? "y" : "x";
}

/**
 * 鉄塔の腕木の先（電線を掛ける点）。k は PYLON_ARMS の段、sign は腕木の左右（+1 か -1）。
 * 電線の向き（wire、"x" か "y"）と腕木の向きが同じ（曲がり角や分かれ目の鉄塔で、腕木が電線に沿う）ときは、
 * 腕木の先でなく塔の真ん中に掛ける（左右の電線が交差して見えないように）。
 */
function armTip(cx, cy, axis, k, sign, theme, wire) {
  const unit = theme.sprite_scale ?? 1;
  const [height, armReach] = PYLON_ARMS[k];
  const reach = axis === wire ? 0 : armReach;
  const hw = theme.tile_width / 2;
  const hh = theme.tile_height / 2;
  // x の向きに 1 マス進むと (hw, hh)、y の向きに 1 マス進むと (-hw, hh) だけ画面で動く
  const vx = axis === "x" ? hw : -hw;
  return { x: cx + sign * reach * vx, y: cy + sign * reach * hh - height * unit };
}

/**
 * 送電線（C5。12-04 本人「別のグラフィックにした上で、建物があるところには表示しないでほしい」）。
 * 建物のあるマスには描かず（呼び出し側で除く）、隣の建物のマスへ向けた線も引かない。
 * 鉄塔の絵（overlay/pylon・overlay/pylon@y）があれば、マスの真ん中に鉄塔を立て、奥の隣の鉄塔との間に
 * 電線を張る（奥から手前へ描くので、手前のマスの番で張れば両端の鉄塔の位置が決まっている）。
 * 鉄塔の絵がなければ、前と同じく隣の送電網のマスへ向けて線を引く。
 */
function drawPowerLine(ctx, map, defs, x, y, px, top, facilityAt, sprites) {
  const theme = defs.theme;
  const links = powerLinks(map, x, y, facilityAt);
  const cx = px;
  const cy = top + theme.tile_height / 2;
  const axis = pylonAxis(links);
  const pylon = sprites.get(axis === "y" ? "overlay/pylon@y" : "overlay/pylon") || sprites.get("overlay/pylon");
  if (pylon) {
    ctx.save();
    ctx.strokeStyle = theme.power_line;
    ctx.lineWidth = 0.7;
    ctx.beginPath();
    for (const [dx, dy] of links) {
      if (dx > 0 || dy > 0) continue; // 手前の隣への電線は、手前のマスの番で張る
      const nx = x + dx;
      const ny = y + dy;
      const nLinks = powerLinks(map, nx, ny, facilityAt);
      const nAxis = pylonAxis(nLinks);
      const wire = dx !== 0 ? "x" : "y";
      const { px: npx, py: npy } = tileToWorld(nx, ny, theme);
      const nGround = npy - lift(defs.terrain[map.terrain[ny * map.size + nx]]?.height ?? 0, theme) + theme.tile_height / 2;
      for (let k = 0; k < PYLON_ARMS.length; k++) {
        for (const sign of [1, -1]) {
          const a = armTip(npx, nGround, nAxis, k, sign, theme, wire);
          const b = armTip(cx, cy, axis, k, sign, theme, wire);
          ctx.moveTo(a.x, a.y);
          ctx.quadraticCurveTo((a.x + b.x) / 2, (a.y + b.y) / 2 + WIRE_SAG * (theme.sprite_scale ?? 1), b.x, b.y);
        }
      }
    }
    ctx.stroke();
    ctx.restore();
    drawSprite(ctx, pylon, px, top + theme.tile_height);
    return;
  }
  const hw = theme.tile_width / 2;
  const hh = theme.tile_height / 2;
  ctx.strokeStyle = theme.power_line;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  for (const [dx, dy] of links) {
    const ex = cx + (dx - dy) * hw * 0.5;
    const ey = cy + (dx + dy) * hh * 0.5;
    ctx.moveTo(cx, cy);
    ctx.lineTo(ex, ey);
  }
  ctx.stroke();
  if (!links.length) {
    ctx.fillStyle = theme.power_line;
    ctx.fillRect(cx - 1.5, cy - 1.5, 3, 3);
  }
}

function drawHatch(ctx, px, top, theme) {
  const hw = theme.tile_width / 2;
  const hh = theme.tile_height / 2;
  ctx.save();
  diamondPath(ctx, px, top, hw, hh);
  ctx.clip();
  ctx.strokeStyle = theme.no_development;
  ctx.lineWidth = 2;
  ctx.beginPath();
  for (let d = -hw * 2; d <= hw * 2; d += 8) {
    ctx.moveTo(px + d, top);
    ctx.lineTo(px + d + hh * 2, top + hh * 2);
  }
  ctx.stroke();
  ctx.restore();
}

function sides(ctx, px, top, bottom, hw, hh, left, right) {
  ctx.fillStyle = left;
  ctx.beginPath();
  ctx.moveTo(px - hw, top + hh);
  ctx.lineTo(px, top + 2 * hh);
  ctx.lineTo(px, bottom + 2 * hh);
  ctx.lineTo(px - hw, bottom + hh);
  ctx.closePath();
  ctx.fill();
  ctx.fillStyle = right;
  ctx.beginPath();
  ctx.moveTo(px + hw, top + hh);
  ctx.lineTo(px, top + 2 * hh);
  ctx.lineTo(px, bottom + 2 * hh);
  ctx.lineTo(px + hw, bottom + hh);
  ctx.closePath();
  ctx.fill();
}

function outlineTop(ctx, px, top, theme, color) {
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  diamondPath(ctx, px, top, theme.tile_width / 2, theme.tile_height / 2);
  ctx.stroke();
}

function diamondPath(ctx, px, top, hw, hh) {
  ctx.beginPath();
  ctx.moveTo(px, top);
  ctx.lineTo(px + hw, top + hh);
  ctx.lineTo(px, top + 2 * hh);
  ctx.lineTo(px - hw, top + hh);
  ctx.closePath();
}

/** "#rrggbb" の色を factor 倍に暗くする。 */
export function shade(hex, factor) {
  const v = parseInt(hex.slice(1), 16);
  const r = Math.round(((v >> 16) & 255) * factor);
  const g = Math.round(((v >> 8) & 255) * factor);
  const b = Math.round((v & 255) * factor);
  return `rgb(${r}, ${g}, ${b})`;
}

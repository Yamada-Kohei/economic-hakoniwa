// 島の画面: 定義データと島のマスを読み込み、俯瞰図・小さな地図・マスの情報・命令の列を動かす。
// マスの情報は、押したマスのそばに出す小さな窓（ポップオーバー）に出す。右上の × と Esc で閉じ、
// ほかのマスを押すとそのマスの情報だけに替わる。地図を動かすと窓もマスに付いて動く。

import { attachControls } from "./controls.js";
import { GLOW_SECONDS, glowAlpha, readLightMode, readSmokeShown, writeLightMode, writeSmokeShown } from "./anim.js";
import { changeMarks, readChangesShown, writeChangesShown } from "./changes.js";
import { readFlagShown, writeFlagShown } from "./flagtoggle.js";
import { readStopMarksShown, writeStopMarksShown } from "./stopmarktoggle.js";
import { massifSiteSteps } from "./massif.js";
import { drawMinimap, minimapTile } from "./minimap.js";
import { BARS, FILL, overlayLegend, readOverlayMode, writeOverlayMode } from "./overlays/bars.js";
import { overlayList } from "./overlays/index.js";
import { lift, tileToWorld, worldToTile } from "./projection.js";
import { drawIsland } from "./renderer.js";
import { drawRuler, readRulerShown, writeRulerShown } from "./ruler.js";
import { placeShips, readFleetShown, readMerchantShown, shipCounts, writeFleetShown, writeMerchantShown } from "./ships.js";
import { loadFlag, loadSprites, spritePriorityKeys } from "./sprites.js";
import { OrderQueue } from "../island/orders.js";
import { TilePanel } from "../island/panel.js";
import { MissileTarget } from "../island/missiles.js";
import { words } from "../military/common.js";
import { getJson } from "../island/api.js";


const canvas = document.getElementById("island-map");
const ctx = canvas.getContext("2d");
const minimap = document.getElementById("minimap");
const overlaySelect = document.getElementById("overlay");
const legendBox = document.getElementById("overlay-legend");
const barsToggle = document.getElementById("overlay-bars");
const popover = document.getElementById("tile-popover");
const narrow = window.matchMedia("(max-width: 760px)"); // 狭い画面では窓を下から出す板にする（site.css）
const POPOVER_GAP = 12; // マスと窓の間（ピクセル）
const MAP_EDGE = 8; // 窓を地図の端からこれだけ離す（右は拡大縮小のボタンを避ける）

function showLoadFailure() {
  document.getElementById("map-load-notice").hidden = false;
}

let defs, map;
try {
  [defs, map] = await Promise.all([
    getJson(canvas.dataset.defs),
    getJson(canvas.dataset.api),
  ]);
} catch (error) {
  showLoadFailure();
  throw error;
}
const theme = defs.theme;
const view = { scale: 1, offsetX: 0, offsetY: 0, dpr: window.devicePixelRatio || 1 };
// 重ね表示の表し方（棒か塗り分けか。UI-79）はブラウザに覚える。覚えていなければ棒
const storage = (() => {
  try {
    return window.localStorage;
  } catch {
    return null; // 覚えられない窓では毎回棒に戻る
  }
})();
/** 軽量モードの既定（#6050）: 画面が狭い（幅760px以下）ときだけ入。 */
function lightDefault() {
  return narrow.matches;
}
const state = {
  selected: null, marked: new Set(), overlay: null, overlayMode: readOverlayMode(storage),
  sprites: new Map(), flag: null, undergroundLabel: words().hidden,
  ruler: readRulerShown(storage), // 縁の目盛りと座標（UI-85）。既定は出さない
  changes: readChangesShown(storage), changeMarks: null, // 前のターンから変わったマスの印（案3）。既定は出さない
  flagShown: readFlagShown(storage), // 首都の旗（案23）を出すか。既定は出す
  stopMarks: readStopMarksShown(storage), // 止まった施設の印（12-05 案 1「朱の丸札」）を出すか。既定は出す
  // 第2波の表示（anim.js）: 煙（案1。既定は出す）、軽量モード（案47。
  // 既定は画面が狭いときだけ入。#6050）
  smoke: readSmokeShown(storage),
  light: readLightMode(storage, lightDefault()), animTime: 0, glow: 0,
  merchantShown: readMerchantShown(storage), // 港の商船（案6）を出すか。既定は出す
  fleetShown: readFleetShown(storage), // 母港の艦隊（W-100）を出すか。既定は出す
};
let pending = false;

function heightOf(x, y) {
  // 山塊の中の施設は中腹の平らな所に描く（massif.js）。押した所が絵と合うよう、その高さも足す
  const raise = state.sprites.has("terrain/mountain") ? massifSiteSteps(map, defs, x, y) : 0;
  return (defs.terrain[map.terrain[y * map.size + x]]?.height ?? 0) + raise;
}

function redraw() {
  if (pending) return;
  pending = true;
  requestAnimationFrame(() => {
    pending = false;
    try {
      const shipsShown = { merchant: state.merchantShown, fleet: state.fleetShown };
      drawIsland(ctx, map, defs, view, {
        ...state,
        flag: state.flagShown ? state.flag : null,
        ships: placeShips(map, defs, shipsShown),
      });
      refreshShipsLegend(shipCounts(map, defs, shipsShown));
      if (state.ruler) drawRuler(ctx, map, view, theme);
      if (minimap) drawMinimap(minimap, map, defs, state.selected);
      placePopover();
      canvas.dataset.ready = "1";
      document.getElementById("map-load-notice").hidden = true;
    } catch {
      showLoadFailure();
    }
  });
}

// 動きの駆動（第2波）: 煙と変化マスの光に要るときだけ、約100ミリ秒に1回描き直す。
// 軽量モードでは駆動しない（煙は静止した姿で描かれる）。光は初回表示で一度だけ。
let animFrame = null;
let lastAnimDraw = 0;
let glowStartMs = null;
let glowPending = false;

function animNeeded() {
  return !state.light && (state.smoke || glowPending || glowStartMs !== null);
}

function animStep(now) {
  animFrame = null;
  if (glowPending) {
    glowPending = false;
    glowStartMs = now;
  }
  if (glowStartMs !== null) {
    state.glow = glowAlpha((now - glowStartMs) / 1000);
    if (now - glowStartMs >= GLOW_SECONDS * 1000) {
      glowStartMs = null;
      state.glow = 0;
    }
  }
  if (now - lastAnimDraw >= 100) {
    lastAnimDraw = now;
    state.animTime = now / 1000;
    redraw();
  }
  if (animNeeded()) animFrame = requestAnimationFrame(animStep);
}

function syncAnim() {
  if (animNeeded() && animFrame === null) animFrame = requestAnimationFrame(animStep);
  if (!animNeeded() && animFrame !== null) {
    cancelAnimationFrame(animFrame);
    animFrame = null;
  }
}

/** マスの中ほどの、地図の上の位置（CSS ピクセル）。 */
function screenOf({ x, y }) {
  const p = tileToWorld(x + 0.5, y + 0.5, theme);
  return { sx: p.px * view.scale + view.offsetX, sy: (p.py - lift(heightOf(x, y), theme)) * view.scale + view.offsetY };
}

/** 狭い画面で、下から出した板に隠れないように、選んだマスを画面の上のほうまで送る。 */
function revealAboveSheet(tile) {
  const top = canvas.getBoundingClientRect().top + screenOf(tile).sy;
  const limit = window.innerHeight - popover.offsetHeight - 24;
  if (top < 8 || top > limit) window.scrollBy({ top: top - Math.min(limit, window.innerHeight / 4), behavior: "smooth" });
}

/**
 * マスの情報の窓を、選んだマスのそばに置く。マスの右に入らなければ左に、どちらにも入らなければ広い方に
 * 寄せ、上下は地図の中に収める。狭い画面では CSS が下に留めるので位置を決めない。
 */
function placePopover() {
  popover.hidden = !state.selected;
  if (!state.selected || narrow.matches) {
    popover.style.left = popover.style.top = "";
    return;
  }
  const r = canvas.getBoundingClientRect();
  const { sx, sy } = screenOf(state.selected);
  const w = popover.offsetWidth;
  const h = popover.offsetHeight;
  const gap = (theme.tile_width / 2) * view.scale + POPOVER_GAP;
  const right = r.width - MAP_EDGE - 48; // 拡大縮小のボタンの幅を空ける
  let left = sx + gap;
  if (left + w > right) {
    const leftSide = sx - gap - w;
    left = leftSide >= MAP_EDGE ? leftSide : sx > r.width / 2 ? MAP_EDGE : right - w;
  }
  popover.style.left = `${Math.max(MAP_EDGE, Math.min(left, right - w))}px`;
  popover.style.top = `${Math.max(MAP_EDGE, Math.min(sy - h / 2, r.height - MAP_EDGE - h))}px`;
}

function resize() {
  const r = canvas.getBoundingClientRect();
  view.dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(r.width * view.dpr);
  canvas.height = Math.round(r.height * view.dpr);
  redraw();
}

function fit() {
  // 陸地（と浅瀬）が収まるように拡大率と位置を決める。周りの海は少しだけ見せる
  const r = canvas.getBoundingClientRect();
  const n = map.size;
  let [x0, y0, x1, y1] = [n, n, -1, -1];
  for (let i = 0; i < n * n; i++) {
    if (map.terrain[i] === map.terrain[0]) continue; // 角のマス（外洋）と同じ地形は除く
    const x = i % n;
    const y = Math.floor(i / n);
    [x0, y0, x1, y1] = [Math.min(x0, x), Math.min(y0, y), Math.max(x1, x), Math.max(y1, y)];
  }
  if (x1 < 0) [x0, y0, x1, y1] = [0, 0, n - 1, n - 1];
  const span = x1 - x0 + y1 - y0 + 2;
  view.scale = Math.min(r.width / (span * theme.tile_width / 2), r.height / (span * theme.tile_height / 2)) * 0.9;
  centerOn((x0 + x1 + 1) / 2, (y0 + y1 + 1) / 2);
}

function centerOn(x, y) {
  const r = canvas.getBoundingClientRect();
  const p = tileToWorld(x, y, theme);
  view.offsetX = r.width / 2 - p.px * view.scale;
  view.offsetY = r.height / 2 - (p.py - lift(heightOf(Math.floor(x), Math.floor(y)), theme)) * view.scale;
}

const orders = map.mine ? new OrderQueue(document.getElementById("orders"), defs, map) : null;
const missiles = new MissileTarget(document.getElementById("missile-target"), defs, orders);
const overlays = overlayList(defs);
const panel = new TilePanel(document.getElementById("tile-panel"), defs, map, {
  orders,
  marked: state.marked,
  onMarkedChange: redraw,
  tools: document.getElementById("mark-tools"),
  notice: document.getElementById("order-notice"),
  // インフラの工事のマスを選ぶ間は、その種類の整備度を重ねて見せる
  onInfraKind: (kind) => showOverlay(`infra:${kind}`),
});

async function select(tile) {
  state.selected = tile;
  missiles.select(tile);
  redraw();
  await panel.show(tile);
  if (tile && narrow.matches && state.selected === tile) revealAboveSheet(tile);
}

// 地図の拡大の大きさと位置をブラウザに覚え、次に開いたときに戻す（UI-85）。位置は地図の真ん中に
// 見えている所（拡大前の位置）で覚えるので、窓の大きさが変わってもだいたい同じ所が出る
const VIEW_KEY = `hakoniwa:map-view:${canvas.dataset.island}`;
let saveTimer = null;

function saveView() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    const r = canvas.getBoundingClientRect();
    const center = { px: (r.width / 2 - view.offsetX) / view.scale, py: (r.height / 2 - view.offsetY) / view.scale };
    try {
      localStorage.setItem(VIEW_KEY, JSON.stringify({ scale: view.scale, ...center }));
    } catch {
      // 覚えられない（プライベートの窓など）ときは毎回島の全体を出す
    }
  }, 300);
}

/** 覚えた拡大と位置に戻す。覚えていなければ false。 */
function restoreView() {
  let saved = null;
  try {
    saved = JSON.parse(localStorage.getItem(VIEW_KEY) || "null");
  } catch {
    return false;
  }
  if (!saved || ![saved.scale, saved.px, saved.py].every(Number.isFinite) || saved.scale <= 0) return false;
  const r = canvas.getBoundingClientRect();
  view.scale = saved.scale;
  view.offsetX = r.width / 2 - saved.px * view.scale;
  view.offsetY = r.height / 2 - saved.py * view.scale;
  return true;
}

// 指（カーソル）の下のマスの座標を地図の隅に出す（UI-85）。縁の目盛りと一緒に「座標」のボタンで出し入れする
const coord = document.getElementById("map-coord");
const rulerToggle = document.getElementById("map-ruler-toggle");
function tileAtScreen(sx, sy) {
  return worldToTile((sx - view.offsetX) / view.scale, (sy - view.offsetY) / view.scale, map, heightOf, theme);
}
if (coord) {
  canvas.addEventListener("pointermove", (e) => {
    if (!state.ruler) return;
    const r = canvas.getBoundingClientRect();
    const tile = tileAtScreen(e.clientX - r.left, e.clientY - r.top);
    coord.hidden = !tile;
    if (tile) coord.textContent = `(${tile.x}, ${tile.y})`;
  });
  canvas.addEventListener("pointerleave", () => (coord.hidden = true));
}
if (rulerToggle) {
  rulerToggle.setAttribute("aria-pressed", String(state.ruler));
  rulerToggle.addEventListener("click", () => {
    state.ruler = !state.ruler;
    writeRulerShown(storage, state.ruler);
    rulerToggle.setAttribute("aria-pressed", String(state.ruler));
    if (!state.ruler && coord) coord.hidden = true;
    redraw();
  });
}

const controls = attachControls(canvas, view, {
  onChange() {
    saveView();
    redraw();
  },
  onTap(sx, sy) {
    const tile = tileAtScreen(sx, sy);
    if (tile && panel.marking) {
      panel.toggleMark(tile);
      return;
    }
    select(tile);
  },
});

document.querySelectorAll("[data-zoom]").forEach((button) => {
  button.addEventListener("click", () => {
    const r = canvas.getBoundingClientRect();
    controls.zoomAt(button.dataset.zoom === "in" ? 1.25 : 0.8, r.width / 2, r.height / 2);
  });
});

function showLegend(text) {
  if (legendBox) legendBox.textContent = text;
}

/** 重ね表示を切り替える。要るデータ（運賃など）は、初めて選んだときに地図の API から読む。 */
async function showOverlay(id) {
  const overlay = overlays.find((o) => o.id === id) || null;
  if (overlaySelect) overlaySelect.value = overlay ? overlay.id : "";
  showLegend(overlayLegend(overlay, state.overlayMode, map));
  if (overlay?.query && overlay.fields.some((f) => map[f] === undefined)) {
    showLegend(gettext("読み込み中…"));
    try {
      const extra = await fetch(`${canvas.dataset.api}?${overlay.query}`).then((r) => r.json());
      for (const f of overlay.fields) map[f] = extra[f];
    } catch {
      showLegend(gettext("読み込めませんでした。"));
      return;
    }
    if (overlaySelect && overlaySelect.value !== overlay.id) return; // 待つ間に別のものが選ばれた
    showLegend(overlayLegend(overlay, state.overlayMode, map));
  }
  state.overlay = overlay;
  redraw();
}

if (overlaySelect) {
  for (const o of overlays) overlaySelect.add(new Option(o.label, o.id));
  overlaySelect.addEventListener("change", () => showOverlay(overlaySelect.value));
}

// 前のターンから変わったマスの印（案3 の静止版）。材料は初めて出したときに地図の API から読む。
// 出すかどうかは覚え、次に開いたときも使う（座標の目盛りと同じ流儀）
const changesToggle = document.getElementById("map-changes");
const changesLegend = document.getElementById("changes-legend");
async function applyChanges() {
  if (changesLegend) changesLegend.hidden = !state.changes;
  if (state.changes && map.changed === undefined) {
    try {
      const extra = await fetch(`${canvas.dataset.api}?changes=1`).then((r) => r.json());
      map.changed = extra.changed || [];
    } catch {
      map.changed = [];
    }
  }
  state.changeMarks = state.changes ? changeMarks(map) : null;
  // 初回表示で一度だけ光らせる（第2波）。軽量モードでは光らせない
  if (state.changes && state.changeMarks?.size && !state.light) glowPending = true;
  syncAnim();
  redraw();
}
if (changesToggle) {
  changesToggle.checked = state.changes;
  changesToggle.addEventListener("change", () => {
    state.changes = changesToggle.checked;
    writeChangesShown(storage, state.changes);
    applyChanges();
  });
  if (state.changes) applyChanges();
}

// 首都の旗（案23）の表示の切り替え（案44 の旗の分）。出すかどうかは覚え、
// 次に開いたときも使う（変わったマスと同じ流儀）
const flagToggle = document.getElementById("map-flag");
if (flagToggle) {
  flagToggle.checked = state.flagShown;
  flagToggle.addEventListener("change", () => {
    state.flagShown = flagToggle.checked;
    writeFlagShown(storage, state.flagShown);
    redraw();
  });
}

// 止まった施設の印（12-05 案 1「朱の丸札」）の切り替え。出すかどうかは覚え、次に開いたときも使う。
// 出しているときだけ、記号の意味（止まった理由）の凡例を出す
const stopToggle = document.getElementById("map-stop-marks");
const stopLegend = document.getElementById("stop-marks-legend");
if (stopToggle) {
  stopToggle.checked = state.stopMarks;
  if (stopLegend) stopLegend.hidden = !state.stopMarks;
  stopToggle.addEventListener("change", () => {
    state.stopMarks = stopToggle.checked;
    writeStopMarksShown(storage, state.stopMarks);
    if (stopLegend) stopLegend.hidden = !state.stopMarks;
    redraw();
  });
}

// 煙（案1）と軽量モード（案47）の切り替え（第2波、案44 の表示の切り替え）。
// 出すかどうかは覚え、次に開いたときも使う（変わったマスと同じ流儀）
const smokeToggle = document.getElementById("map-smoke");
const smokeLegend = document.getElementById("smoke-legend");
function applySmoke() {
  if (smokeLegend) smokeLegend.hidden = !state.smoke;
  syncAnim();
  redraw();
}
if (smokeToggle) {
  smokeToggle.checked = state.smoke;
  smokeToggle.addEventListener("change", () => {
    state.smoke = smokeToggle.checked;
    writeSmokeShown(storage, state.smoke);
    applySmoke();
  });
}
applySmoke();

const lightToggle = document.getElementById("map-light");
if (lightToggle) {
  lightToggle.checked = state.light;
  lightToggle.addEventListener("change", () => {
    state.light = lightToggle.checked;
    writeLightMode(storage, state.light);
    if (state.light) {
      glowPending = false;
      glowStartMs = null;
      state.glow = 0;
    }
    syncAnim();
    redraw();
  });
}
// 沖の商船（案6。貿易の荷の量に応じた隻数）と母港の艦隊（W-100）の表示の切り替え。出すかどうかは別々に覚え、
// 次に開いたときも使う（首都の旗と同じ流儀）。凡例は、材料のある側だけを出す。
// 商船の隻数は「停泊中の商船（推計）N隻／地図にM隻」の形で、データの隻数と
// 地図に描けた隻数を分けて出す（掲示板 #6148）。描き直しのたびに割り当てを
// 計算し直すので、凡例の隻数も描き直しのたびに更新する（refreshShipsLegend）
const shipsMerchantToggle = document.getElementById("map-ships-merchant");
const shipsFleetToggle = document.getElementById("map-ships-fleet");
const shipsLegend = document.getElementById("ships-legend");
const shipsMerchantPart = document.getElementById("ships-merchant-part");
const shipsMerchantTotal = document.getElementById("ships-merchant-total");
const shipsMerchantPlaced = document.getElementById("ships-merchant-placed");
const shipsFleetPart = document.getElementById("ships-fleet-part");
const shipsOmitNote = document.getElementById("ships-omit-note");
let lastShipCounts = null;
function refreshShipsLegend(counts) {
  lastShipCounts = counts;
  if (!shipsLegend) return;
  const merchantVisible = state.merchantShown && counts.merchantKnown;
  const fleetVisible = state.fleetShown && counts.fleetTotal > 0;
  if (shipsMerchantPart) shipsMerchantPart.hidden = !merchantVisible;
  if (shipsFleetPart) shipsFleetPart.hidden = !fleetVisible;
  if (shipsMerchantTotal) shipsMerchantTotal.textContent = String(counts.merchantTotal);
  if (shipsMerchantPlaced) shipsMerchantPlaced.textContent = String(counts.merchantPlaced);
  if (shipsOmitNote) {
    shipsOmitNote.hidden = !(
      counts.merchantPlaced < counts.merchantTotal || counts.fleetPlaced < counts.fleetTotal
    );
  }
  shipsLegend.hidden = !(merchantVisible || fleetVisible);
}
function applyShipsLegend() {
  // 地図を読み終わるまでは隻数が分からないので、その間は隠したままにする
  if (lastShipCounts) refreshShipsLegend(lastShipCounts);
  else if (shipsLegend) shipsLegend.hidden = true;
}
if (shipsMerchantToggle) {
  shipsMerchantToggle.checked = state.merchantShown;
  shipsMerchantToggle.addEventListener("change", () => {
    state.merchantShown = shipsMerchantToggle.checked;
    writeMerchantShown(storage, state.merchantShown);
    applyShipsLegend();
    redraw();
  });
}
if (shipsFleetToggle) {
  shipsFleetToggle.checked = state.fleetShown;
  shipsFleetToggle.addEventListener("change", () => {
    state.fleetShown = shipsFleetToggle.checked;
    writeFleetShown(storage, state.fleetShown);
    applyShipsLegend();
    redraw();
  });
}
applyShipsLegend();

// 棒と塗り分けの切り替え（UI-79）。選んだ表し方は覚え、次に開いたときも使う
if (barsToggle) {
  barsToggle.checked = state.overlayMode === BARS;
  barsToggle.addEventListener("change", () => {
    state.overlayMode = barsToggle.checked ? BARS : FILL;
    writeOverlayMode(storage, state.overlayMode);
    if (state.overlay) showLegend(overlayLegend(state.overlay, state.overlayMode, map));
    redraw();
  });
}

if (minimap) {
  minimap.addEventListener("click", (e) => {
    const tile = minimapTile(minimap, map, e.clientX, e.clientY);
    if (!tile) return;
    centerOn(tile.x + 0.5, tile.y + 0.5);
    saveView();
    if (panel.marking) {
      panel.toggleMark(tile);
      return;
    }
    select(tile);
  });
}

popover.querySelector("[data-close]").addEventListener("click", () => { select(null); canvas.focus({ preventScroll: true }); });

// 矢印のキーで選んだマスを隣へ動かす。山や高い建物の裏に隠れたマスも、手前のマスから辿って選べる。
// ↑ は奥（y を減らす。画面の右上）、→ は x を増やす（右下）、↓ は手前（左下）、← は左上
const ARROW_STEPS = { ArrowUp: [0, -1], ArrowRight: [1, 0], ArrowDown: [0, 1], ArrowLeft: [-1, 0] };
canvas.addEventListener("keydown", (e) => {
  const step = ARROW_STEPS[e.key];
  if (!step || !state.selected || e.altKey || e.ctrlKey || e.metaKey) return;
  const x = state.selected.x + step[0];
  const y = state.selected.y + step[1];
  e.preventDefault();
  if (x < 0 || y < 0 || x >= map.size || y >= map.size) return;
  select({ x, y });
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && panel.marking) {
    panel.endMarking();
    return;
  }
  // 入力欄で書いている途中は閉じない（書きかけを消さないように）
  if (e.key === "Escape" && state.selected && !e.target.closest?.("input, select, textarea")) {
    select(null);
    canvas.focus({ preventScroll: true });
  }
});
// 窓の中身を読み込んだり書き換えたりして大きさが変わったら、置き直す
new ResizeObserver(() => placePopover()).observe(popover);
narrow.addEventListener("change", () => placePopover());

window.addEventListener("resize", resize);
if (!restoreView()) fit();
resize();

// 地図の API にない反乱軍の位置は、持ち主だけが軍の要約から読む。
if (map.mine) {
  getJson(document.getElementById("tile-panel").dataset.militaryUrl).then(({ military }) => {
    map.civil_war = military.civil_war;
    redraw();
  }).catch(() => {
    const notice = document.getElementById("rebel-map-notice");
    notice.textContent = words().error;
    notice.hidden = false;
  });
}

// 絵は 1 枚読めるごとに描き直す（読み込むまでは地面の色だけで、施設は描かない）。この島で使う絵を先に読み、
// 残りはあとに回す。redraw は requestAnimationFrame でまとめられるので描き直しは増えすぎない。
// 読み始めるのは最初の地図を描いたあと（同じコマの描き直しのあと、画面に出してから）。先に読み始めると、
// 遅い携帯では絵の読み込みで手がふさがり、最初の地図が出るのが遅れた（C4 の測り）
requestAnimationFrame(() => setTimeout(() => {
  loadSprites(theme, { into: state.sprites, priority: spritePriorityKeys(theme, map, defs), onLoad: () => redraw() });
}, 0));

// 首都のマスに立てる旗（その国の旗の画像）。読めたら描き直す
if (canvas.dataset.flag) loadFlag(canvas.dataset.flag, (flag) => { state.flag = flag; redraw(); });

// ターンログのリンクなどから ?x=..&y=.. で来たら、そのマスを選ぶ
const params = new URLSearchParams(location.search);
if (params.has("missile_base")) {
  const id = Number(params.get("missile_base"));
  if (Number.isInteger(id) && id > 0) missiles.start(id, true);
}
document.getElementById("tile-panel").addEventListener("click", (event) => {
  const button = event.target.closest("[data-missile-base]");
  if (button) missiles.start(Number(button.dataset.missileBase));
});
if (params.has("x") && params.has("y")) {
  const tile = { x: Number(params.get("x")), y: Number(params.get("y")) };
  if (Number.isInteger(tile.x) && Number.isInteger(tile.y) && tile.x >= 0 && tile.y >= 0 && tile.x < map.size && tile.y < map.size) {
    centerOn(tile.x + 0.5, tile.y + 0.5);
    select(tile);
  }
}

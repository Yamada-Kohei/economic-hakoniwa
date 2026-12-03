// 絵（スプライト）: テーマの sprites に並べた画像を読み込む。
// 絵がない・読めないものは、地形は色のひし形で描き、施設は描かない（renderer.js）。
// 絵の決まり（大きさ・基準点・名前）は docs/map-art.md にまとめています。

/**
 * テーマの sprites を読み込み、名前 → { img, w, h, ax, ay } の Map を返す。
 * w, h は描くときの大きさ、(ax, ay) は基準点（マスの上面のひし形の下の頂点に合わせる点）。
 * 項目に flag_anchor があれば、国旗の竿の下端 flagAnchor（絵の左上から）も付く（首都の建物・兵舎・記念碑など）。
 * どれも拡大前のピクセルで、倍率（項目の scale か、テーマの sprite_scale）を掛けた値。
 *
 * options:
 * - into: 読み込んだ絵を入れる Map。渡すと、読み込みが終わる前から読めた絵がこの Map に
 *   順に入る（呼び出し側はこの Map をそのまま描画に使える）。渡さなければ新しい Map を作る。
 * - priority: 先に読む絵の名前の Set。残りは、これを全部読み終えてから読み始める。
 * - onLoad: 絵が 1 枚読めるごとに呼ばれる。描き直しの合図に使う。
 * 返り値の Promise は全部の絵の読み込みが終わったら解決する（読めない絵があっても解決する）。
 */
export async function loadSprites(theme, options = {}) {
  const sprites = options.into || new Map();
  const entries = Object.entries(theme.sprites || {});
  // SVG の絵はまとめた 1 本（theme.bundle。サーバーが 1 枚ずつのファイルから作る）から読む。
  // 読めなければ 1 枚ずつのファイルを取りに行く
  const bundled = await fetchBundle(theme.bundle);
  const priority = options.priority;
  // priority の絵を全部読み終えてから、残りを読み始める。全部を一度に読み始めると、遅い携帯では
  // 絵の読み込み（SVG の解釈）で手がふさがり、最初の地図が出るのが 0.7 秒から 3 秒に延びていた
  // （C4 の測り。CPU を 4 分の 1 にしたヘッドレスの Chromium）
  if (priority) {
    await loadEntries(theme, entries.filter(([key]) => priority.has(key)), sprites, options, bundled);
    await loadEntries(theme, entries.filter(([key]) => !priority.has(key)), sprites, options, bundled);
  } else {
    await loadEntries(theme, entries, sprites, options, bundled);
  }
  return sprites;
}

/**
 * まとめた SVG の絵（名前 → SVG の中身）を読む。URL がない・読めないときは空の Map。
 * 絵のファイル 225 本を 1 本ずつ取りに行くと、それだけで絵がそろうまで約 2 秒かかっていた（C4 の測り）。
 */
async function fetchBundle(url) {
  if (!url || typeof fetch !== "function") return new Map();
  try {
    const response = await fetch(url, { credentials: "same-origin" });
    if (!response.ok) return new Map();
    const data = await response.json();
    return new Map(Object.entries(data.sprites || {}));
  } catch {
    return new Map();
  }
}

function loadEntries(theme, entries, sprites, options, bundled = new Map()) {
  return Promise.all(
    entries.map(
      ([key, spec]) =>
        new Promise((resolve) => {
          const s = typeof spec === "string" ? { file: spec } : spec;
          const scale = s.scale ?? theme.sprite_scale ?? 1;
          const img = new Image();
          img.onload = () => {
            const w = img.naturalWidth * scale;
            const h = img.naturalHeight * scale;
            const [ax, ay] = s.anchor ? [s.anchor[0] * scale, s.anchor[1] * scale] : [w / 2, h];
            const sprite = { img, w, h, ax, ay };
            // SVG は描くたびに描き直されて重いので、描く倍率ごとに 1 度だけ画像に焼いて使い回す（drawSprite）
            if (/\.svg$/i.test(s.file)) sprite.vector = true;
            // 国旗の竿の下端の位置（絵の左上から。theme.yaml の flag_anchor で、首都の建物・兵舎・
            // 建国記念碑・慰霊碑など国旗を立てる絵にだけ付く。renderer.js の drawFacility が使う）
            if (s.flag_anchor) sprite.flagAnchor = { x: s.flag_anchor[0] * scale, y: s.flag_anchor[1] * scale };
            sprites.set(key, sprite);
            if (options.onLoad) options.onLoad(key);
            resolve();
          };
          img.onerror = () => {
            console.warn(`絵を読み込めませんでした: ${key} (${s.file})`);
            resolve();
          };
          const svg = bundled.get(key);
          img.src = svg ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}` : (theme.base || "") + s.file;
        }),
    ),
  );
}

/**
 * その島の地図で使う絵の名前の Set（loadSprites の priority 用）。
 * 地図データと定義から、描画（renderer.js）が実際に引く名前を集める。施設の絵は
 * 作り方・体制・パターン・段階・規模・向きで後ろに印（+ = ~ @）が付くので、名前で始まるものを全部先にする。
 * ここに挙がらなかった絵はあとから読まれるだけで、描画の結果は変わらない。
 */
export function spritePriorityKeys(theme, map, defs) {
  const keys = new Set();
  const all = Object.keys(theme.sprites || {});
  const add = (key) => { if (key in (theme.sprites || {})) keys.add(key); };
  const addFacility = (name) => {
    const prefix = `facility/${name}`;
    for (const key of all) {
      const rest = key.startsWith(prefix) ? key.slice(prefix.length) : null;
      if (rest === "" || /^[+=~@]/.test(rest ?? "")
        || key === `capital/${name}` || key.startsWith(`capital/${name}-`)) keys.add(key);
    }
  };
  for (const terrain of new Set(map.terrain || [])) {
    // 地形の差分絵（terrain/plain@v2 など）も先に読み始める
    for (const key of all) if (key === `terrain/${terrain}` || key.startsWith(`terrain/${terrain}@`)) keys.add(key);
  }
  if ((map.fallout || []).some((v) => v > 0)) add("overlay/contaminated");
  for (const zone of new Set(map.zone || [])) if (zone) add(`overlay/zone_${zone}`);
  if ((map.trench || []).some(Boolean)) { add("overlay/trench_back"); add("overlay/trench_front"); }
  if ((map.occupied || []).some(Boolean)) add("overlay/occupied");
  if ((map.power_line || []).some(Boolean)) { add("overlay/pylon"); add("overlay/pylon@y"); } // 送電の鉄塔（C5）
  for (const u of map.units || []) add(`unit/${u.army}`);
  if (map.sea_traffic > 0) add("ship/merchant"); // 沖の商船（案6）
  for (const f of map.harbor_fleets || []) add(`ship/${f.army}`); // 母港の艦隊（W-100）
  if (map.mine) add("unit/rebels"); // 反乱軍の位置はあとから軍の要約で届く
  for (const f of map.facilities || []) {
    if (!f.built) {
      add("construction");
      const look = theme?.construction_looks?.[f.kind];
      if (look) add(`construction@${look}`);
    } else if (f.kind === defs.housing) {
      add(`housing/${f.level}`);
      // 住宅地の複数パターン（housing/city~2 など）も先に読み始める
      for (const key of all) if (key.startsWith(`housing/${f.level}~`)) keys.add(key);
    } else {
      addFacility(defs.facilities[f.kind]?.sprite || f.kind);
    }
  }
  return keys;
}

/** 絵を、基準点が (x, y) に来るように描く。 */
export function drawSprite(ctx, sprite, x, y) {
  ctx.drawImage(rasterOf(sprite, ctx) || sprite.img, x - sprite.ax, y - sprite.ay, sprite.w, sprite.h);
}

// SVG を画像に焼いておく倍率の上限。これより大きく拡大したときは SVG のまま描く
// （焼いた画像の大きさは倍率の 2 乗で増えるので、携帯の記憶を食わないように）
const RASTER_MAX = 4;

/**
 * SVG の絵を、いま描く倍率（画面の拡大率 × 画面の密度）以上の 2 の累乗の倍率（1・2・4）で 1 度だけ
 * 画像（canvas）に焼き、その画像を返す。焼けない（SVG でない・倍率が RASTER_MAX を超える・canvas が
 * 作れない試験の環境）ときは null で、呼び出し側は元の絵をそのまま描く。
 *
 * C4（12-04 本人「表示に時間がかかる」）の測り: 32×32 の島に施設 155 件で、描き直し 1 回が SVG のままだと
 * 約 74ms、焼いた画像だと約 3ms（ヘッドレスの Chromium。煙を出すと 0.1 秒ごとに描き直すので、
 * SVG のままでは手が 7 割ふさがっていた）。測り方は docs/map-art.md「描画の重さ」。
 */
export function rasterOf(sprite, ctx) {
  if (!sprite.vector || !sprite.img?.naturalWidth) return null;
  const m = typeof ctx.getTransform === "function" ? ctx.getTransform() : null;
  if (!m || !Number.isFinite(m.a)) return null;
  const scale = Math.hypot(m.a, m.b);
  const bucket = 2 ** Math.max(0, Math.ceil(Math.log2(Math.max(scale, 1e-6)) - 1e-9));
  if (bucket > RASTER_MAX) return null;
  sprite.rasters ??= new Map();
  if (!sprite.rasters.has(bucket)) sprite.rasters.set(bucket, bake(sprite, bucket));
  return sprite.rasters.get(bucket);
}

function bake(sprite, bucket) {
  const w = Math.max(1, Math.ceil(sprite.w * bucket));
  const h = Math.max(1, Math.ceil(sprite.h * bucket));
  const canvas = makeCanvas(w, h);
  const g = canvas?.getContext("2d");
  if (!g) return null;
  try {
    g.drawImage(sprite.img, 0, 0, w, h);
  } catch {
    return null;
  }
  return canvas;
}

// 重ね表示の色に染めた絵を、絵ごとに覚えておく数。色は重ね表示の値ごとに違うので、
// これを超えたら覚えた物を捨てて作り直す（記憶を食い続けないように）
const TINT_KEEP = 96;
// 染める強さ。1 で色そのもの、0 で元の絵。窓や屋根の陰影が少し残るくらいにする。重ね表示の色に透明度が
// あれば（値の小さいマスほど薄い heat の色など）、その濃さを強さに写して、値の大小が建物の色の濃さでも分かるようにする
const TINT_STRENGTH = 0.62;
const TINT_MIN = 0.3;
const TINT_MAX = 0.85;

/**
 * 重ね表示（人口・幸福度など）の色に染めた絵を、基準点が (x, y) に来るように描く（C6。12-04 本人
 * 「重ねの表示をした時に、建物の色が変わるようにしたい。土地ではなくて」）。
 * 絵の形はそのままに、絵のある所だけを色で塗り重ねる（陰影は少し残す）。染めた絵は倍率と色ごとに
 * 1 度だけ作って使い回す。染められない（canvas が作れない試験の環境など）ときは元の絵のまま描く。
 */
export function drawTinted(ctx, sprite, x, y, color) {
  const tinted = tintOf(sprite, ctx, color);
  if (!tinted) {
    drawSprite(ctx, sprite, x, y);
    return;
  }
  ctx.drawImage(tinted, x - sprite.ax, y - sprite.ay, sprite.w, sprite.h);
}

function tintOf(sprite, ctx, color) {
  const raster = rasterOf(sprite, ctx);
  const source = raster || sprite.img;
  if (!source || !color) return null;
  const bucket = raster ? raster.width / sprite.w : vectorBucket(sprite, ctx);
  const key = `${bucket}|${color}`;
  sprite.tints ??= new Map();
  if (sprite.tints.has(key)) return sprite.tints.get(key);
  if (sprite.tints.size >= TINT_KEEP) sprite.tints.clear();
  const w = Math.max(1, Math.ceil(sprite.w * bucket));
  const h = Math.max(1, Math.ceil(sprite.h * bucket));
  const canvas = makeCanvas(w, h);
  const g = canvas?.getContext("2d");
  let made = null;
  if (g) {
    try {
      g.drawImage(source, 0, 0, w, h);
      g.globalCompositeOperation = "source-atop";
      g.globalAlpha = tintStrength(color);
      g.fillStyle = opaque(color);
      g.fillRect(0, 0, w, h);
      made = canvas;
    } catch {
      made = null;
    }
  }
  sprite.tints.set(key, made);
  return made;
}

/** 焼いた画像のない SVG（倍率が RASTER_MAX を超える拡大）を染めるときの倍率。拡大してもぼやけないよう、
 * いまの倍率以上の 2 の累乗（8 まで）で作る。SVG でない絵は 1。 */
function vectorBucket(sprite, ctx) {
  const m = sprite.vector && typeof ctx.getTransform === "function" ? ctx.getTransform() : null;
  if (!m || !Number.isFinite(m.a)) return 1;
  const scale = Math.hypot(m.a, m.b);
  return Math.min(8, 2 ** Math.max(0, Math.ceil(Math.log2(Math.max(scale, 1e-6)) - 1e-9)));
}

/** 染める強さ: 色の透明度 a（0〜1）から TINT_MIN + a × 0.6（TINT_MAX まで）。透明度のない色は TINT_STRENGTH。 */
export function tintStrength(color) {
  const m = /^(?:hsl|rgb)a\(.*,\s*([\d.]+)\)$/.exec(color || "");
  if (!m) return TINT_STRENGTH;
  return Math.min(TINT_MAX, TINT_MIN + Number(m[1]) * 0.6);
}

/** "hsla(…, a)"・"rgba(…, a)" の透明度を外した色（染める強さは tintStrength で決める）。 */
function opaque(color) {
  const m = /^(hsl|rgb)a\((.*),\s*[\d.]+\)$/.exec(color || "");
  return m ? `${m[1]}(${m[2]})` : color;
}

function makeCanvas(w, h) {
  if (typeof OffscreenCanvas !== "undefined") return new OffscreenCanvas(w, h);
  if (typeof document !== "undefined") {
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    return canvas;
  }
  return null;
}

/**
 * その国の旗の画像（上げた PNG か仮の旗）を読む。首都のマスに立てる旗に使う。
 * 読めたら { img, w, h }（画像そのものの大きさ）を onLoad に渡して Promise もそれで解決し、
 * 読めなければ null で解決する（旗なしで描く）。
 */
export function loadFlag(url, onLoad) {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      const flag = { img, w: img.naturalWidth, h: img.naturalHeight };
      if (onLoad) onLoad(flag);
      resolve(flag);
    };
    img.onerror = () => {
      console.warn(`旗を読み込めませんでした: ${url}`);
      resolve(null);
    };
    img.src = url;
  });
}

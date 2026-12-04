// 絵がマスからはみ出して描いている所を数える（docs/map-art.md「見直しの観点」）。
//
//   python tools/sprites/spill_check.py        # こちらから呼ぶ（theme.yaml を読んで、この台本に渡す）
//
// 絵を基準点（anchor）でマスに置いたとき、上面のひし形の手前の 2 辺より下、またはマスの幅より横に
// 描いた不透明の画素を数える。そこは手前・横の隣のマスの上で、描く順によっては隣の地面の上に浮いて見える
// （12-04 港の船の横の緑の箱。ブラウザは手前のマスの地形があとから隠すが、Steam 版は地形を先に全部描く）。
// 海が手前の海沿いの絵（名前のまま・@sw）は、水面を海の高さまで下げて描くので、海の側（名前のままは右、
// @sw は左）のはみ出しは数えない。Playwright の Chromium で描いて数える。
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

// playwright は入っている所から読む（require は NODE_PATH・全体に入れた物も探す）
const { chromium } = createRequire(import.meta.url)("playwright");

const list = JSON.parse(readFileSync(process.argv[2], "utf8"));
const TOL = 1; // 縁のにじみ（ピクセル）
const MIN_AREA = 1; // これより小さいはみ出しは数えない（平方ピクセル）

const browser = await chromium.launch();
const page = await browser.newPage();
const found = [];
for (const it of list) {
  const svg = readFileSync(it.file, "utf8");
  const r = await page.evaluate(async ({ svg, anchor, seaSide, TOL }) => {
    const img = new Image();
    img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
    await img.decode();
    const S = 4;
    const W = img.naturalWidth;
    const H = img.naturalHeight;
    const c = document.createElement("canvas");
    c.width = W * S;
    c.height = H * S;
    const g = c.getContext("2d");
    g.drawImage(img, 0, 0, W * S, H * S);
    const a = g.getImageData(0, 0, W * S, H * S).data;
    const [ax, ay] = anchor || [W / 2, H];
    let left = 0, right = 0, side = 0, depth = 0;
    for (let y = 0; y < H * S; y++) {
      for (let x = 0; x < W * S; x++) {
        if (a[(y * W * S + x) * 4 + 3] < 96) continue;
        const dx = (x + 0.5) / S - ax;
        const dy = (y + 0.5) / S - (ay - 16);
        if (Math.abs(dx) > 32 + TOL) { side++; continue; }
        const edge = 16 - (16 * Math.abs(dx)) / 32;
        if (dy <= edge + TOL) continue;
        if ((seaSide === "right" && dx > 0) || (seaSide === "left" && dx < 0)) continue;
        if (dx < 0) left++; else right++;
        depth = Math.max(depth, dy - edge);
      }
    }
    const k = S * S;
    return { left: left / k, right: right / k, side: side / k, depth };
  }, { svg, anchor: it.anchor, seaSide: it.sea_side, TOL });
  if (r.left + r.right + r.side >= MIN_AREA) found.push({ key: it.key, ...r });
}
await browser.close();
for (const f of found) {
  console.log(`${f.key}: 手前の左 ${f.left.toFixed(0)}・手前の右 ${f.right.toFixed(0)}・横 ${f.side.toFixed(0)} 平方ピクセル（深さ ${f.depth.toFixed(1)}）`);
}
console.log(`点検した絵 ${list.length} 枚、はみ出し ${found.length} 枚`);
process.exitCode = found.length ? 1 : 0;
